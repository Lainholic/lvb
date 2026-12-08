# lvb (Local Video Blueprint) — 한글 한 줄 → 그림 → 영상 (로컬 파이프라인)

한글 문장 한 줄을 입력하면 **시작 그림을 먼저 생성하고, 그 그림을 움직여서 짧은 영상**을 만드는 로컬 파이프라인입니다.  
이미 생성된 그림을 시작 프레임으로 쓰기 때문에 영상 끝까지 그림체가 유지됩니다.

![예시 결과 (고양이가 구르면서 장난치는 영상)](assets/example_cat.gif)

---

## 내 AI 에이전트에게 세팅 시키기

이 저장소는 특정 PC에 맞춘 원클릭 설치 파일 대신, **사용자의 AI 코딩 에이전트(Claude Code, Cursor, Antigravity, Codex 등)에게 그대로 넘겨 본인 환경과 보유 모델에 맞게 세팅**할 수 있도록 구성했습니다.

이 저장소를 클론하거나 내려받은 뒤, 사용 중인 에이전트에게 아래 문장을 그대로 전달하세요.

```text
이 저장소의 AGENT_SETUP.md를 읽고, 먼저 내 PC 사양(GPU VRAM·RAM)과 이미 설치된 ComfyUI·모델·로컬 LLM 환경을 확인해 줘. 그다음 내가 원하는 그림체와 사양에 맞는 모델 조합을 추천해 주고, 내가 고른 모델에 맞춰 config.json과 워크플로를 세팅해 줘.
```

> **꼭 이 저장소의 예시 모델과 똑같은 모델을 쓸 필요는 없습니다.**  
> 에이전트가 PC 사양과 취향(2D 애니 / 실사 / 속도 우선 등)에 맞춰 모델 조합을 추천하거나, 이미 보유한 체크포인트·LoRA·영상 모델에 맞춰 설정과 워크플로를 조정해 줍니다.

---

## 파이프라인 구성

```text
한글 문장
  ① 로컬 LLM(PromptMill 등)이 그림 지시서를 보고 그림용 영어 프롬프트 작성
  ② ComfyUI가 시작 그림(첫 장면) 생성
  ③ WD Tagger가 생성된 그림을 태그로 읽고, 로컬 LLM이 영상 지시서를 보고 움직임 프롬프트 작성
  ④ ComfyUI(I2V 모델)가 ②의 그림을 첫 장면으로 받아 영상 생성
```

---

## 참고용 예시 조합 (Reference Stack)

아래는 실제 동작을 확인한 조합 예시이며, 각 단계는 본인 환경의 다른 모델로 자유롭게 교체할 수 있습니다.

- **프롬프트 작성:** PromptMill + Dolphin 3.0 Llama 3.1 8B (GGUF)
- **그림 생성:** ComfyUI + WAI-Illustrious + LoRA 3개 (Stabilizer, USNR, Detail Tweaker)
- **그림 읽기:** WD ViT Tagger v3 (CPU ONNX, `tagger/tag.py`)
- **영상 생성:** ComfyUI + ComfyUI-GGUF + Wan 2.2 Remix I2V (GGUF)

---

## 폴더 구조

```text
.
├── AGENT_SETUP.md                  # AI 에이전트용 설치·커스터마이징 명세서
├── config.example.json             # 경로·모델 설정 템플릿 (복사 후 config.json으로 사용)
├── make_video.py                   # 4단계 전체 실행 스크립트 (Python 표준 라이브러리만 사용)
├── launcher.pyw                    # GUI 실행기 (Windows)
├── prompts/
│   ├── image_instruction.txt       # 1단계 그림 프롬프트 지시서
│   └── video_instruction.txt       # 3단계 영상 프롬프트 지시서
├── workflows/
│   ├── image_workflow_api.json     # 그림 생성 ComfyUI API 워크플로 예시
│   └── video_workflow_api.json     # 영상 생성 ComfyUI API 워크플로 예시
├── tagger/
│   └── tag.py                      # WD v3 이미지 태거 스크립트 (CPU)
└── assets/
    └── example_cat.gif             # 예시 결과물
```

---

## 사용법

1. `AGENT_SETUP.md` 기준으로 본인 PC 환경에 맞게 `config.json` 및 워크플로 설정
2. 실행:
   - CLI: `python make_video.py "고양이가 구르면서 장난치는 영상을 만들어줘"`
   - 빠른 시험(약 3초): `python make_video.py "장면 설명" --frames 49`
   - GUI (Windows): `launcher.pyw` 실행
3. 그림체·카메라·동작 느낌을 바꾸고 싶으면 `prompts/image_instruction.txt`, `prompts/video_instruction.txt`를 수정하면 다음 실행부터 바로 반영됩니다.

## 라이선스

이 저장소의 스크립트와 지시서는 [MIT License](LICENSE)를 따릅니다.  
연동하는 각 AI 모델과 서드파티 툴(ComfyUI, PromptMill, WD Tagger 등)은 각 프로젝트의 라이선스를 확인해 주세요.
