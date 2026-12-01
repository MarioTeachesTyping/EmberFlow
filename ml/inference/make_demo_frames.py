"""Copy the demo fires' frames, resized for the browser, into ml/inference/demo_frames.

    .venv\\Scripts\\python ml\\inference\\make_demo_frames.py

Writes demo_frames/<sequence_id>/<original filename> for every frame of each fire in
frame_labels_v1.parquet, plus demo_frames/fires.json listing the fires in playback order.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

import pandas as pd
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eda"))
from paths import EDA_OUTPUTS, REPO_ROOT

DEMO_FRAMES = Path(__file__).resolve().parent / "demo_frames"
FRAME_LABELS = EDA_OUTPUTS / "frame_labels_v1.parquet"
JPEG_QUALITY = 85
DEMO_FIRES = [
    {"id": "20161113_FIRE_bm-w-mobo-c", "title": "Day fire 1", "kind": "working"},
    {"id": "20180612_FIRE_rm-w-mobo-c", "title": "Day fire 2", "kind": "working"},
    {"id": "20220210-EmeraldFire-stgo-w-mobo-c", "title": "Night fire", "kind": "working"},
    {"id": "20160619_FIRE_om-e-mobo-c", "title": "False alarm example", "kind": "broken"},
]


def save_resized(source: Path, target: Path, width: int) -> None:
    """Save the frame as a JPEG scaled to the given width, keeping its aspect ratio."""
    with Image.open(source) as image:
        height = round(image.height * width / image.width)
        resized = image.convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
    resized.save(target, "JPEG", quality=JPEG_QUALITY)


def export_fire(fire: dict, frames: pd.DataFrame, width: int) -> dict:
    """Write one fire's frames in offset order and return its fires.json entry."""
    fire_dir = DEMO_FRAMES / fire["id"]
    fire_dir.mkdir(parents=True)
    listed = []
    for path, offset in zip(frames["path"], frames["offset_s"], strict=True):
        source = REPO_ROOT / path
        save_resized(source, fire_dir / source.name, width)
        listed.append({"file": source.name, "offset_s": int(offset)})
    return {**fire, "night": bool(frames["is_night"].iloc[0]), "frames": listed}


def parse_args() -> argparse.Namespace:
    """Command-line options: the output width in pixels."""
    parser = argparse.ArgumentParser(description="Build ml/inference/demo_frames.")
    parser.add_argument("--width", type=int, default=960, help="output width in pixels")
    return parser.parse_args()


def main() -> None:
    """Rebuild demo_frames from scratch and report its size."""
    args = parse_args()
    table = pd.read_parquet(FRAME_LABELS)
    shutil.rmtree(DEMO_FRAMES, ignore_errors=True)
    fires = []
    for fire in DEMO_FIRES:
        frames = table[table["sequence_id"] == fire["id"]].sort_values("offset_s")
        if frames.empty:
            raise SystemExit(f"{fire['id']} is not in {FRAME_LABELS.name}")
        fires.append(export_fire(fire, frames, args.width))
        print(f"{fire['id']}: {len(frames)} frames")
    (DEMO_FRAMES / "fires.json").write_text(json.dumps(fires, indent=2) + "\n")
    total = sum(file.stat().st_size for file in DEMO_FRAMES.rglob("*") if file.is_file())
    print(f"wrote {DEMO_FRAMES} ({total / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
