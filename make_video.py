# -*- coding: utf-8 -*-
"""한글 한 문장 -> 그림 -> 영상 (전부 내 PC 안에서).

흐름:
 1) Dolphin(PromptMill)이 한글 요청을 그림 프롬프트(태그)로 바꿈
 2) ComfyUI(WAI-Illustrious)가 그림을 그림
 3) WD 태거가 그 그림을 읽고, Dolphin이 원래 요청 + 그림 태그로 영상(움직임) 프롬프트를 씀
 4) ComfyUI(Wan 2.2 Remix)가 그 그림을 움직여 영상을 만듦
 5) output/<시간>/ 에 image.png, image_prompt.txt, video_prompt.txt, video.mp4 저장

사용법:  python make_video.py "고양이가 구르면서 장난치는 영상을 만들어줘"
옵션:    --frames 49 (기본은 config.json 값)  --seed 1234  --config 다른설정.json
표준 라이브러리만 씁니다.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import random
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent
NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW

try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    sys.stderr.reconfigure(encoding="utf-8", line_buffering=True)
except Exception:
    pass

T0 = time.time()


def say(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


class Fail(Exception):
    pass


# ------------------------------------------------------------------ 설정
def load_config(path: Path) -> dict:
    cfg = json.loads(path.read_text(encoding="utf-8"))

    def fix(p: str) -> Path:
        q = Path(os.path.expandvars(os.path.expanduser(p)))
        return q if q.is_absolute() else (BASE / q)

    cfg["_path"] = fix
    return cfg


# ------------------------------------------------------------------ HTTP
def http(method: str, url: str, body=None, timeout: float = 10, raw: bool = False):
    data, headers = None, {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        content = r.read()
    if raw:
        return content
    return json.loads(content.decode("utf-8")) if content.strip() else {}


def alive(url: str, timeout: float = 4) -> bool:
    try:
        urllib.request.urlopen(url, timeout=timeout).read()
        return True
    except Exception:
        return False


def start_hidden(cmdline: str, cwd: str) -> int:
    """창 없이 백그라운드로 켜고 프로세스 번호를 돌려줌.
    conhost --headless 는 부모 프로세스에 따라 아무것도 실행하지 않아서
    WMI(Win32_Process.Create, 창 숨김)로 켬. 이 방식은 어느 부모에서 불러도 동작함."""
    ps = (
        "$ErrorActionPreference='Stop';"
        "$si = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ShowWindow=[uint16]0};"
        "$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments "
        "@{CommandLine=$env:H2V_CMD; CurrentDirectory=$env:H2V_CWD; ProcessStartupInformation=$si};"
        "Write-Output ('RC=' + $r.ReturnValue + ' PID=' + $r.ProcessId)"
    )
    env = dict(os.environ, H2V_CMD=cmdline, H2V_CWD=str(cwd))
    r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=NO_WINDOW, env=env, timeout=60)
    m = re.search(r"RC=(\d+) PID=(\d+)", r.stdout or "")
    if not m or m.group(1) != "0":
        raise Fail(f"창 없이 켜기 실패: {((r.stdout or '') + (r.stderr or '')).strip()[-300:]}")
    return int(m.group(2))


def cmd_logged(args: list[str], log: Path) -> str:
    """cmd /s /c "프로그램 ... > 기록 2>&1" 형태의 명령줄."""
    return 'cmd.exe /s /c "' + subprocess.list2cmdline(args) + f' >> "{log}" 2>&1"'


def wait_until(check, seconds: float, step: float = 2.0) -> bool:
    """check()가 참이 될 때까지 최대 seconds초 기다림 (실제 시계 기준)."""
    end = time.time() + seconds
    while True:
        if check():
            return True
        if time.time() >= end:
            return False
        time.sleep(step)


# ------------------------------------------------------------------ ComfyUI
class Comfy:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.url = cfg["comfy"]["url"].rstrip("/")

    def ensure(self) -> None:
        if alive(self.url + "/system_stats"):
            return
        c = self.cfg["comfy"]
        log = self.cfg["_path"](c["log"])
        log.parent.mkdir(parents=True, exist_ok=True)
        py = str(self.cfg["_path"](c["python"]))
        host, port = urllib.parse.urlparse(self.url).hostname, urllib.parse.urlparse(self.url).port
        say("ComfyUI가 꺼져 있어서 창 없이 켜는 중... (1~3분)")
        start_hidden(cmd_logged([py, "-u", "main.py", "--listen", host, "--port", str(port)], log),
                     cwd=str(self.cfg["_path"](c["dir"])))
        if wait_until(lambda: alive(self.url + "/system_stats"), 360):
            say("ComfyUI 켜짐")
            return
        raise Fail(f"ComfyUI가 6분 안에 안 켜졌어요. 기록: {log}")

    def free(self) -> None:
        try:
            http("POST", self.url + "/free", {"unload_models": True, "free_memory": True}, timeout=15)
        except Exception as e:
            say(f"(ComfyUI 메모리 비우기 실패: {e})")

    def wait_idle(self, limit: float = 3600) -> None:
        end = time.time() + limit
        warned = False
        while time.time() < end:
            q = http("GET", self.url + "/queue", timeout=8)
            if not q.get("queue_running") and not q.get("queue_pending"):
                return
            if not warned:
                say("ComfyUI가 다른 작업 중이라 끝날 때까지 기다리는 중...")
                warned = True
            time.sleep(5)
        raise Fail("ComfyUI 다른 작업이 너무 오래 걸려요.")

    def upload(self, file: Path, subfolder: str) -> str:
        boundary = uuid.uuid4().hex
        parts = []
        for k, v in (("subfolder", subfolder), ("overwrite", "true"), ("type", "input")):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="image"; filename="{file.name}"\r\n'
            f"Content-Type: image/png\r\n\r\n".encode() + file.read_bytes() + b"\r\n"
        )
        parts.append(f"--{boundary}--\r\n".encode())
        req = urllib.request.Request(
            self.url + "/upload/image", data=b"".join(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}, method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as r:
            res = json.loads(r.read().decode("utf-8"))
        return (res.get("subfolder") + "/" if res.get("subfolder") else "") + res["name"]

    def run(self, wf: dict, label: str, limit: float) -> list[dict]:
        try:
            pid = http("POST", self.url + "/prompt", {"prompt": wf, "client_id": "hangul2video"}, timeout=30)["prompt_id"]
        except urllib.error.HTTPError as e:
            raise Fail(f"ComfyUI가 {label} 작업을 거절했어요: {e.read().decode('utf-8', 'replace')[:800]}")
        start, last = time.time(), 0.0
        while time.time() - start < limit:
            time.sleep(3)
            try:
                hist = http("GET", f"{self.url}/history/{pid}", timeout=10)
            except Exception:
                continue
            if pid in hist:
                h = hist[pid]
                st = h.get("status", {})
                if st.get("status_str") == "error":
                    msgs = [m for m in st.get("messages", []) if m and m[0] == "execution_error"]
                    detail = msgs[0][1].get("exception_message", "") if msgs else ""
                    raise Fail(f"ComfyUI {label} 중 오류: {detail[:500]}")
                files = []
                for out in h.get("outputs", {}).values():
                    for v in out.values():
                        if isinstance(v, list):
                            files += [x for x in v if isinstance(x, dict) and "filename" in x]
                if files or st.get("completed"):
                    return files
            if time.time() - last > 60:
                say(f"  {label} 만드는 중... {int(time.time() - start)}초 지남")
                last = time.time()
        raise Fail(f"{label}이(가) {int(limit/60)}분 안에 안 끝났어요.")

    def download(self, f: dict, dest: Path) -> None:
        q = urllib.parse.urlencode({"filename": f["filename"], "subfolder": f.get("subfolder", ""), "type": f.get("type", "output")})
        dest.write_bytes(http("GET", f"{self.url}/view?{q}", timeout=120, raw=True))


# ------------------------------------------------------------------ PromptMill (Dolphin)
class Dolphin:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.url = cfg["promptmill"]["url"].rstrip("/")
        self.started_by_us = False
        self.proc = None

    def health(self):
        try:
            return http("GET", self.url + "/health", timeout=6)
        except Exception:
            return None

    def ensure(self) -> None:
        if self.health() is not None:
            return
        p = self.cfg["promptmill"]
        launcher = self.cfg["_path"](p["launcher"])
        say("Dolphin(PromptMill)이 꺼져 있어서 창 없이 켜는 중... (1~2분)")
        log = self.cfg["_path"](p.get("log", "logs\\promptmill.log"))
        log.parent.mkdir(parents=True, exist_ok=True)
        # 출력 파일로 보내야 안 죽음 (출력을 버리면 PromptMill이 바로 꺼짐)
        self.proc = start_hidden(
            cmd_logged(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(launcher)], log),
            cwd=str(launcher.parent))
        self.started_by_us = True

        def ready() -> bool:
            h = self.health()
            return h is not None and bool(h.get("status"))

        if wait_until(ready, 300):
            say("Dolphin 켜짐")
            return
        raise Fail(f"PromptMill이 5분 안에 안 켜졌어요. 기록: {log}")

    def pick_target(self, want: str) -> str:
        try:
            names = [t["display_name"] for t in http("GET", self.url + "/api/targets", timeout=10)]
        except Exception:
            return want
        if want in names:
            return want
        key = re.sub(r"\W", "", want.split("]")[-1]).lower()
        for n in names:
            if key and key in re.sub(r"\W", "", n).lower():
                return n
        raise Fail(f"PromptMill에 '{want}' 대상이 없어요. 있는 것: {names[:10]}")

    def write(self, idea: str, target: str, max_tokens: int = 400, temperature: float = 0.7) -> str:
        body = {"input": idea, "target": self.pick_target(target), "temperature": temperature, "max_tokens": max_tokens}
        for attempt in range(2):
            try:
                res = http("POST", self.url + "/api/generate", body, timeout=600)
            except urllib.error.HTTPError as e:
                raise Fail(f"PromptMill 오류: {e.read().decode('utf-8', 'replace')[:500]}")
            text = clean_prompt(res.get("prompt") or "")
            if text:
                return text
        raise Fail("Dolphin이 빈 프롬프트를 돌려줬어요.")

    def wait_unload(self, limit: float = 60) -> None:
        end = time.time() + limit
        while time.time() < end:
            h = self.health()
            if h is None or not h.get("model_loaded"):
                return
            time.sleep(2)

    def stop_if_ours(self) -> None:
        """영상 단계 전에 RAM을 비우려고, 우리가 켠 PromptMill만 끔."""
        if not (self.started_by_us and self.proc):
            return
        r = subprocess.run(["taskkill", "/PID", str(self.proc), "/T", "/F"],
                           creationflags=NO_WINDOW, capture_output=True)
        self.proc = None
        if r.returncode == 0:
            say("RAM 확보를 위해 Dolphin을 껐어요 (다음 실행 때 다시 켜져요).")


def clean_prompt(text: str) -> str:
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"```+\w*", " ", text)
    neg = re.compile(r"(?i)\bnegative\s*prompts?\s*:")
    pos = re.compile(r"(?i)\b(?:positive\s*)?prompts?\s*:")
    m = pos.search(text)
    if m and not neg.match(text[m.start():]):
        text = neg.split(text[m.end():], maxsplit=1)[0]
    else:
        blocks = [b for b in re.split(r"\n\s*\n", text) if b.strip()]
        kept = [b for b in blocks if not neg.match(b.strip())]
        text = neg.split(" ".join(kept), maxsplit=1)[0]
    text = " ".join(line.strip() for line in text.split("\n") if line.strip())
    text = " ".join(text.split()).strip()
    if len(text) > 1 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text.strip(" ,")


PEOPLE = re.compile(
    r"(?i)\b(\d+\s*(girl|boy|woman|man|other)s?|girls?|boys?|wom[ae]n|m[ae]n|person|people|human|humans|"
    r"female|male|lady|guy|couple|character)\b"
)
BAD_STYLE = re.compile(r"(?i)\b(photo|photograph|photography|photorealistic|realistic|realism|3d|cgi|render)\b")
PEOPLE_KO = re.compile(r"(사람|여자|남자|여성|남성|소녀|소년|아가씨|주인|커플|아내|남편|엄마|아빠|언니|오빠|누나|캐릭터|그녀|손님|직원|애기|아기)")


# ------------------------------------------------------------------ 지시서 (Dolphin에게 주는 지시)
SLOT = re.compile(r"\{(request|image_tags|image_prompt)\}")


def read_instruction(path: Path) -> str:
    """지시서 파일을 읽어요. '#' 으로 시작하는 줄(설명)은 건너뛰어요."""
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise Fail(f"지시서 파일이 없어요: {path}")
    except UnicodeDecodeError:
        raise Fail(f"지시서를 읽을 수 없어요. 메모장에서 'UTF-8'로 다시 저장해 주세요: {path}")
    kept = [ln for ln in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            if not ln.lstrip().startswith("#")]
    text = "\n".join(kept).strip()
    if not text:
        raise Fail(f"지시서가 비어 있어요 (# 설명만 있음): {path}")
    return text


def fill_slots(template: str, **values: str) -> str:
    """지시서의 {request}, {image_tags}, {image_prompt} 자리에 값을 넣어요.
    {request} 가 지워져 있으면 맨 앞에 사용자 요청을 붙여서 요청이 빠지지 않게 해요."""
    text = SLOT.sub(lambda m: values.get(m.group(1), m.group(0)), template)
    if "request" in values and "{request}" not in template:
        text = f"User request (may be Korean): {values['request']}\n\n" + text
    return text


def image_idea(template: str, request: str, wants_people: bool) -> str:
    text = fill_slots(template, request=request)
    # 요청에 사람이 있는지 없는지는 프로그램이 판단해서 알려 줌 (코드의 사람 태그 제거와 같은 기준)
    note = ("Note: the request DOES mention a person." if wants_people
            else "Note: the request does NOT mention any person.")
    return text + "\n\n" + note


def video_idea(template: str, request: str, image_tags: str, image_prompt: str) -> str:
    return fill_slots(template, request=request, image_tags=image_tags, image_prompt=image_prompt)


def main() -> int:
    ap = argparse.ArgumentParser(description="한글 한 문장으로 그림 -> 영상")
    ap.add_argument("request", nargs="+", help="만들고 싶은 장면 (한글)")
    ap.add_argument("--frames", type=int, default=None, help="영상 프레임 수 (16fps, 81=약 5초)")
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--config", default=str(BASE / "config.json"))
    a = ap.parse_args()
    request = " ".join(a.request).strip()
    cfg = load_config(Path(a.config))
    P = cfg["_path"]
    ic, vc = cfg["image"], cfg["video"]
    frames = a.frames or vc["frames"]
    frames = max(5, (frames - 1) // 4 * 4 + 1)  # Wan은 4n+1 프레임
    seed = a.seed if a.seed is not None else random.randint(1, 2**31 - 1)

    # 지시서 확인 (그림·영상을 만들기 전에 먼저 확인해서, 지시서 문제가 있으면 바로 멈춰요)
    ins = cfg.get("instructions", {})
    try:
        image_template = read_instruction(P(ins.get("image", "prompts/image_instruction.txt")))
        video_template = read_instruction(P(ins.get("video", "prompts/video_instruction.txt")))
    except Fail as e:
        say(f"실패: {e}")
        return 1

    stamp = time.strftime("%Y%m%d_%H%M%S")
    out = P(cfg["output_dir"]) / stamp
    out.mkdir(parents=True, exist_ok=True)
    (out / "request.txt").write_text(request, encoding="utf-8")
    times: dict[str, float] = {}
    say(f"요청: {request}")
    say(f"저장 폴더: {out}")

    comfy, dolphin = Comfy(cfg), Dolphin(cfg)
    try:
        # 1) 그림 프롬프트
        t = time.time()
        comfy.ensure()
        dolphin.ensure()
        comfy.wait_idle()
        comfy.free()  # 그래픽카드 비우고 Dolphin 올림
        time.sleep(1.5)
        say("1/4 Dolphin이 그림 프롬프트를 쓰는 중...")
        wants_people = bool(PEOPLE_KO.search(request) or PEOPLE.search(request))
        img_prompt = dolphin.write(image_idea(image_template, request, wants_people), cfg["promptmill"]["image_target"])
        img_prompt = ", ".join(x.strip() for x in img_prompt.split(",")
                               if x.strip() and not BAD_STYLE.search(x))
        negative = ic["negative"]
        if not wants_people:
            img_prompt = ", ".join(x.strip() for x in img_prompt.split(",")
                                   if x.strip() and (x.strip().lower() == "no humans" or not PEOPLE.search(x)))
            if "no humans" not in img_prompt:
                img_prompt += ", no humans"
            negative += ", " + ic["negative_no_people"]
        (out / "image_prompt.txt").write_text(img_prompt + "\n\n[negative]\n" + negative, encoding="utf-8")
        times["1_image_prompt"] = time.time() - t
        say(f"  그림 프롬프트: {img_prompt}")

        # 2) 그림
        t = time.time()
        say("2/4 ComfyUI가 그림을 그리는 중... (약 30초~1분)")
        dolphin.wait_unload()
        wf = json.loads(P(ic["workflow"]).read_text(encoding="utf-8"))
        wf["4"]["inputs"]["text"] = img_prompt
        wf["5"]["inputs"]["text"] = negative
        wf["6"]["inputs"].update({"width": ic["width"], "height": ic["height"], "batch_size": 1})
        wf["7"]["inputs"].update({"seed": seed, "steps": ic["steps"], "cfg": ic["cfg"],
                                  "sampler_name": ic["sampler"], "scheduler": ic["scheduler"]})
        wf["9"]["inputs"]["filename_prefix"] = ic["save_prefix"]
        files = comfy.run(wf, "그림", 900)
        if not files:
            raise Fail("그림 파일이 안 나왔어요.")
        img = out / "image.png"
        comfy.download(files[0], img)
        times["2_image"] = time.time() - t
        say(f"  그림 완성: {img}")

        # 3) 그림 읽기 + 영상 프롬프트
        t = time.time()
        say("3/4 태거가 그림을 읽고 Dolphin이 영상 프롬프트를 쓰는 중...")
        tg = cfg["tagger"]
        r = subprocess.run([str(P(tg["python"])), str(P(tg["script"])), str(img), "--sd"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           creationflags=NO_WINDOW, timeout=300)
        tags = (r.stdout or "").strip().splitlines()
        tags = tags[-1] if tags else ""
        if r.returncode != 0 or not tags:
            say(f"  (태거 실패, 그림 프롬프트로 대신함: {(r.stderr or '')[-200:]})")
            tags = img_prompt
        (out / "image_tags.txt").write_text(tags, encoding="utf-8")
        comfy.free()
        time.sleep(1.5)
        vid_prompt = dolphin.write(video_idea(video_template, request, tags, img_prompt), cfg["promptmill"]["video_target"], max_tokens=300)
        suffix = vc["style_suffix"].strip()
        # Dolphin이 이미 그림체 고정 문장으로 끝냈으면 두 번 붙이지 않음
        # 문장부호 차이와 상관없이 그림체 고정 문장을 모두 빼고 끝에 한 번만 붙임
        if suffix:
            import re as _re
            _norm = lambda s: _re.sub(r"[^a-z0-9]", "", s.lower())
            _sents = _re.split(r"(?<=[.!?])\s+", vid_prompt.strip())
            _sents = [s for s in _sents if s.strip() and _norm(s) != _norm(suffix)]
            vid_prompt = " ".join(_sents).rstrip(". ") + ". " + suffix
        (out / "video_prompt.txt").write_text(vid_prompt + "\n\n[negative]\n" + vc["negative"], encoding="utf-8")
        times["3_tag_and_video_prompt"] = time.time() - t
        say(f"  영상 프롬프트: {vid_prompt}")

        # 4) 영상
        t = time.time()
        say("  Dolphin을 메모리에서 내리는 중...")
        dolphin.wait_unload()
        if cfg["promptmill"].get("stop_before_video_if_started", True):
            dolphin.stop_if_ours()
        comfy.free()
        time.sleep(2)
        name = comfy.upload(img, "hangul2video")
        W, H = vc["width"], vc["height"]
        sw = vc["switch_step"]
        vwf = {
            "1": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": vc["high_model"]}},
            "3": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["1", 0], "shift": vc["shift"]}},
            "4": {"class_type": "UnetLoaderGGUF", "inputs": {"unet_name": vc["low_model"]}},
            "6": {"class_type": "ModelSamplingSD3", "inputs": {"model": ["4", 0], "shift": vc["shift"]}},
            "7": {"class_type": "CLIPLoader", "inputs": {"clip_name": vc["text_encoder"], "type": "wan"}},
            "8": {"class_type": "CLIPTextEncode", "inputs": {"text": vid_prompt, "clip": ["7", 0]}},
            "9": {"class_type": "CLIPTextEncode", "inputs": {"text": vc["negative"], "clip": ["7", 0]}},
            "10": {"class_type": "VAELoader", "inputs": {"vae_name": vc["vae"]}},
            "11": {"class_type": "LoadImage", "inputs": {"image": name}},
            "12": {"class_type": "ImageScale", "inputs": {"image": ["11", 0], "upscale_method": "lanczos", "width": W, "height": H, "crop": "center"}},
            "13": {"class_type": "WanImageToVideo", "inputs": {"positive": ["8", 0], "negative": ["9", 0], "vae": ["10", 0],
                   "width": W, "height": H, "length": frames, "batch_size": 1, "start_image": ["12", 0]}},
            "14": {"class_type": "KSamplerAdvanced", "inputs": {"model": ["3", 0], "add_noise": "enable", "noise_seed": seed,
                   "steps": vc["steps"], "cfg": vc["cfg"], "sampler_name": vc["sampler"], "scheduler": vc["scheduler"],
                   "positive": ["13", 0], "negative": ["13", 1], "latent_image": ["13", 2],
                   "start_at_step": 0, "end_at_step": sw, "return_with_leftover_noise": "enable"}},
            "15": {"class_type": "KSamplerAdvanced", "inputs": {"model": ["6", 0], "add_noise": "disable", "noise_seed": seed,
                   "steps": vc["steps"], "cfg": vc["cfg"], "sampler_name": vc["sampler"], "scheduler": vc["scheduler"],
                   "positive": ["13", 0], "negative": ["13", 1], "latent_image": ["14", 0],
                   "start_at_step": sw, "end_at_step": 10000, "return_with_leftover_noise": "disable"}},
            "16": {"class_type": "VAEDecode", "inputs": {"samples": ["15", 0], "vae": ["10", 0]}},
            "17": {"class_type": "CreateVideo", "inputs": {"images": ["16", 0], "fps": float(vc["fps"])}},
            "18": {"class_type": "SaveVideo", "inputs": {"video": ["17", 0], "filename_prefix": f"{vc['save_prefix']}_{stamp}",
                   "format": "mp4", "codec": "h264"}},
        }
        say(f"4/4 Wan이 그림을 움직이는 중... ({frames}프레임, 8GB 그래픽카드에서 약 8~15분)")
        files = comfy.run(vwf, "영상", vc.get("timeout_minutes", 60) * 60)
        mp4 = [f for f in files if str(f["filename"]).lower().endswith(".mp4")] or files
        if not mp4:
            raise Fail("영상 파일이 안 나왔어요.")
        comfy.download(mp4[0], out / "video.mp4")
        times["4_video"] = time.time() - t
        comfy.free()
    except Fail as e:
        say(f"실패: {e}")
        (out / "error.txt").write_text(str(e), encoding="utf-8")
        return 1
    finally:
        times["total"] = time.time() - T0
        (out / "times.json").write_text(json.dumps({k: round(v, 1) for k, v in times.items()}, ensure_ascii=False, indent=1), encoding="utf-8")
        (out / "settings.json").write_text(json.dumps({"seed": seed, "frames": frames}, indent=1), encoding="utf-8")

    say("완성! " + str(out / "video.mp4"))
    say("걸린 시간: " + ", ".join(f"{k} {v/60:.1f}분" for k, v in times.items()))
    print("OUTPUT_DIR=" + str(out), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
