#!/usr/bin/env python3
"""WD v3 image tagger. CPU only (CPUExecutionProvider)."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import onnxruntime as ort
import pandas as pd
from PIL import Image

DEFAULT_MODEL_DIR = Path(__file__).resolve().parent / "models" / "wd-vit-tagger-v3"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".jfif"}

# Underscores in these tags are part of the face, not word separators.
KAOMOJI = {
    "0_0",
    "(o)_(o)",
    "+_+",
    "+_-",
    "._.",
    "<o>_<o>",
    "<|>_<|>",
    "=_=",
    ">_<",
    "3_3",
    "6_9",
    ">_o",
    "@_@",
    "^_^",
    "o_o",
    "u_u",
    "x_x",
    "|_|",
    "||_||",
    "o_0",
    "0_o",
}

# selected_tags.csv category values used by SmilingWolf WD taggers
CAT_GENERAL = 0
CAT_CHARACTER = 4
CAT_RATING = 9

INTRA_OP_THREADS = 4


def format_tag(name: str) -> str:
    if name in KAOMOJI:
        return name
    return name.replace("_", " ")


def list_images(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if not path.is_dir():
        raise FileNotFoundError(f"not found: {path}")
    files = [p for p in path.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
    return sorted(files, key=lambda p: p.name.lower())


def load_tags(csv_path: Path) -> pd.DataFrame:
    df = pd.read_csv(csv_path)
    needed = {"name", "category"}
    missing = needed - set(df.columns)
    if missing:
        raise ValueError(f"{csv_path} missing columns: {sorted(missing)}")
    return df


def make_session(model_path: Path) -> ort.InferenceSession:
    so = ort.SessionOptions()
    so.intra_op_num_threads = INTRA_OP_THREADS
    so.inter_op_num_threads = 1
    so.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    return ort.InferenceSession(
        str(model_path),
        sess_options=so,
        providers=["CPUExecutionProvider"],
    )


def input_size(session: ort.InferenceSession) -> int:
    shape = session.get_inputs()[0].shape

    def _dim(v, default: int) -> int:
        try:
            return int(v)
        except (TypeError, ValueError):
            return default

    # WD v3 is NHWC: [N, H, W, C]
    h = _dim(shape[1], 0) if len(shape) >= 4 else 0
    w = _dim(shape[2], 0) if len(shape) >= 4 else 0
    if h > 0 and w > 0:
        return h
    return 448


def preprocess(image: Image.Image, size: int) -> np.ndarray:
    # Flatten alpha onto white, then pad to a white square and resize.
    rgba = image.convert("RGBA")
    canvas = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
    canvas.alpha_composite(rgba)
    rgb = canvas.convert("RGB")

    max_dim = max(rgb.size)
    padded = Image.new("RGB", (max_dim, max_dim), (255, 255, 255))
    pad_left = (max_dim - rgb.size[0]) // 2
    pad_top = (max_dim - rgb.size[1]) // 2
    padded.paste(rgb, (pad_left, pad_top))

    if padded.size != (size, size):
        padded = padded.resize((size, size), Image.Resampling.BICUBIC)

    arr = np.asarray(padded, dtype=np.float32)[:, :, ::-1]  # RGB -> BGR, 0-255
    return np.expand_dims(arr, 0)


def sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))


def as_probs(raw: np.ndarray) -> np.ndarray:
    arr = np.asarray(raw, dtype=np.float32)
    # Some WD ONNX graphs already end with Sigmoid (values in 0-1).
    if arr.size and float(arr.min()) >= 0.0 and float(arr.max()) <= 1.0:
        return arr
    return sigmoid(arr)


def run_model(session: ort.InferenceSession, batch: np.ndarray) -> np.ndarray:
    inp = session.get_inputs()[0]
    out = session.get_outputs()[0]
    raw = session.run([out.name], {inp.name: batch})[0]
    probs = as_probs(raw)
    return probs[0]


def tag_probs(
    df: pd.DataFrame,
    probs: np.ndarray,
    thresh: float,
    char_thresh: float,
) -> dict:
    if len(probs) != len(df):
        raise ValueError(f"tag count mismatch: model={len(probs)} csv={len(df)}")

    ratings = []
    general = []
    character = []
    for i, row in df.iterrows():
        score = float(probs[i])
        name = str(row["name"])
        cat = int(row["category"])
        item = {"tag": format_tag(name), "raw": name, "score": score}
        if cat == CAT_RATING:
            ratings.append(item)
        elif cat == CAT_CHARACTER:
            if score >= char_thresh:
                character.append(item)
        elif cat == CAT_GENERAL:
            if score >= thresh:
                general.append(item)

    ratings.sort(key=lambda x: x["score"], reverse=True)
    general.sort(key=lambda x: x["score"], reverse=True)
    character.sort(key=lambda x: x["score"], reverse=True)

    top_rating = ratings[0] if ratings else None
    return {
        "rating": top_rating,
        "ratings": ratings,
        "general": general,
        "character": character,
    }


def sd_line(result: dict) -> str:
    parts = []
    if result["rating"]:
        parts.append(result["rating"]["tag"])
    parts.extend(t["tag"] for t in result["character"])
    parts.extend(t["tag"] for t in result["general"])
    return ", ".join(parts)


def print_human(path: Path, result: dict, seconds: float) -> None:
    print(f"file: {path.name}")
    if result["rating"]:
        r = result["rating"]
        print(f"rating: {r['tag']} ({r['score']:.3f})")
    else:
        print("rating: (none)")
    if result["character"]:
        chars = ", ".join(f"{t['tag']} ({t['score']:.3f})" for t in result["character"])
        print(f"character: {chars}")
    else:
        print("character: (none)")
    gens = ", ".join(t["tag"] for t in result["general"])
    print(f"general: {gens}" if gens else "general: (none)")
    print(f"seconds: {seconds:.3f}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="WD v3 image tagger (CPU only)")
    p.add_argument("path", nargs="+", help="image file(s) or folder")
    p.add_argument("--thresh", type=float, default=0.35, help="general tag threshold")
    p.add_argument("--char-thresh", type=float, default=0.85, help="character tag threshold")
    p.add_argument("--json", action="store_true", dest="as_json", help="print JSON")
    p.add_argument("--sd", action="store_true", help="print one comma-separated prompt line per image")
    p.add_argument(
        "--model-dir",
        default=str(DEFAULT_MODEL_DIR),
        help="folder with model.onnx and selected_tags.csv",
    )
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    model_dir = Path(args.model_dir)
    model_path = model_dir / "model.onnx"
    tags_path = model_dir / "selected_tags.csv"
    if not model_path.is_file():
        print(f"missing model: {model_path}", file=sys.stderr)
        return 1
    if not tags_path.is_file():
        print(f"missing tags csv: {tags_path}", file=sys.stderr)
        return 1

    images = []
    for raw in args.path:
        images.extend(list_images(Path(raw)))
    # keep order, drop duplicates
    seen = set()
    unique = []
    for img in images:
        key = str(img.resolve())
        if key not in seen:
            seen.add(key)
            unique.append(img)
    images = unique
    if not images:
        print(f"no images in {args.path}", file=sys.stderr)
        return 1

    df = load_tags(tags_path)
    session = make_session(model_path)
    size = input_size(session)
    providers = session.get_providers()
    if providers != ["CPUExecutionProvider"]:
        print(f"refusing to run; providers={providers}", file=sys.stderr)
        return 1

    outputs = []
    for img_path in images:
        im = Image.open(img_path)
        batch = preprocess(im, size)
        t0 = time.perf_counter()
        probs = run_model(session, batch)
        elapsed = time.perf_counter() - t0
        result = tag_probs(df, probs, args.thresh, args.char_thresh)
        result["file"] = str(img_path)
        result["name"] = img_path.name
        result["seconds"] = round(elapsed, 4)
        result["sd"] = sd_line(result)
        outputs.append(result)

        if args.as_json:
            continue
        if args.sd:
            print(result["sd"])
        else:
            print_human(img_path, result, elapsed)
            if len(images) > 1:
                print()

    if args.as_json:
        print(json.dumps(outputs, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
