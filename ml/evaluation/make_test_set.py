"""Build test_v1: every split v1 test frame saved at 224 x 224, small enough to keep in git.

    .venv\\Scripts\\python ml\\evaluation\\make_test_set.py

Reads ml/eda/outputs/frame_labels_v1.parquet and the original FIgLib frames.
Writes ml/evaluation/test_v1/frames/<sequence_id>/<frame>.jpg and ml/evaluation/test_v1/labels.csv.
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd
from PIL import Image
from torchvision import transforms

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eda"))
from paths import EDA_OUTPUTS, REPO_ROOT

TEST_SET_DIR = Path(__file__).resolve().parent / "test_v1"
FRAMES_DIR = TEST_SET_DIR / "frames"
LABEL_COLUMNS = ["sequence_id", "file", "offset_s", "is_night", "label", "smoke"]


def resize_frame(source: Path, size: int) -> Image.Image:
    """Open a frame and shrink it the same way FrameDataset does before scoring."""
    image = Image.open(source)
    image.draft("RGB", (size * 2, size * 2))
    return transforms.Resize((size, size))(image.convert("RGB"))


def save_frame(job: tuple[str, str, int, int]) -> None:
    """Resize one original frame and write it as a JPEG under test_v1/frames."""
    source_path, file, size, quality = job
    destination = FRAMES_DIR / file
    destination.parent.mkdir(parents=True, exist_ok=True)
    resize_frame(REPO_ROOT / source_path, size).save(destination, "JPEG", quality=quality)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--labels",
        default="frame_labels_v1.parquet",
        help="which labels file from ml/eda/outputs to take the test split from",
    )
    parser.add_argument("--size", type=int, default=224, help="frames are saved at size x size")
    parser.add_argument("--quality", type=int, default=95, help="JPEG quality (1 to 100)")
    parser.add_argument("--workers", type=int, default=8, help="processes resizing frames")
    return parser.parse_args()


def main() -> None:
    """Resize every test frame and write labels.csv next to them."""
    args = parse_args()
    frame_labels = pd.read_parquet(EDA_OUTPUTS / args.labels)
    test = frame_labels[frame_labels["split"] == "test"].reset_index(drop=True)
    test["file"] = [
        f"{sequence_id}/{Path(path).stem}.jpg"
        for sequence_id, path in zip(test["sequence_id"], test["path"], strict=True)
    ]
    jobs = [
        (path, file, args.size, args.quality)
        for path, file in zip(test["path"], test["file"], strict=True)
    ]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        list(pool.map(save_frame, jobs, chunksize=64))

    test["smoke"] = test["smoke"].astype("Int64")
    test[LABEL_COLUMNS].to_csv(TEST_SET_DIR / "labels.csv", index=False)
    total_bytes = sum(path.stat().st_size for path in FRAMES_DIR.rglob("*.jpg"))
    print(
        f"{len(test)} frames from {test['sequence_id'].nunique()} fires, "
        f"{total_bytes / 1e6:.1f} MB, quality {args.quality}, {TEST_SET_DIR}"
    )


if __name__ == "__main__":
    main()
