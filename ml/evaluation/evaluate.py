"""Score a smoke model on test_v1 in full precision and save its metrics.

    .venv\\Scripts\\python ml\\evaluation\\evaluate.py --model mobilenetv3-small/v1_buf300

Loads ml/models/<model>/model.pt (or --weights <path>).
Writes ml/evaluation/results/<model with / as ->.json.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from torch import nn
from torch.utils.data import DataLoader

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))
from train_baseline import (
    REPO_ROOT,
    SMOKE_THRESHOLD,
    FrameDataset,
    build_model,
    fire_metrics,
    frame_metrics,
)

EVALUATION_DIR = Path(__file__).resolve().parent
TEST_SET_DIR = EVALUATION_DIR / "test_v1"
RESULTS_DIR = EVALUATION_DIR / "results"
MODELS_DIR = REPO_ROOT / "ml" / "models"
IMAGE_SIZE = 224


def load_test_frames() -> pd.DataFrame:
    """Scored test_v1 frames (ignore left out), with a repo-relative path for FrameDataset."""
    labels = pd.read_csv(TEST_SET_DIR / "labels.csv")
    scored = labels[labels["label"] != "ignore"].reset_index(drop=True)
    frames_dir = (TEST_SET_DIR / "frames").relative_to(REPO_ROOT)
    scored["path"] = [str(frames_dir / file) for file in scored["file"]]
    scored["smoke"] = scored["smoke"].astype(int)
    return scored


def load_model(weights: Path, device: torch.device) -> nn.Module:
    """Load a train_baseline checkpoint; stop if it was trained at a size other than 224 px."""
    checkpoint = torch.load(weights, map_location="cpu")
    size = int(checkpoint.get("args", {}).get("size", IMAGE_SIZE))
    if size != IMAGE_SIZE:
        raise SystemExit(f"{weights} was trained at {size} px, but test_v1 is {IMAGE_SIZE} px")
    model = build_model(pretrained=False)
    model.load_state_dict(checkpoint["model"])
    return model.to(device).eval()


@torch.no_grad()
def predict_fp32(model: nn.Module, loader: DataLoader, device: torch.device) -> np.ndarray:
    """Smoke probability (0 to 1) for every frame, in float32 with no autocast."""
    probabilities = []
    for images, _ in loader:
        logits = model(images.to(device)).squeeze(1)
        probabilities.append(torch.sigmoid(logits).cpu().numpy())
    return np.concatenate(probabilities)


def summarize(frames: pd.DataFrame) -> dict:
    """Frame metrics (all and night), fire metrics, and pre-ignition frames flagged as smoke."""
    night = frames[frames["is_night"]]
    pre_ignition = frames[frames["offset_s"] < 0]
    return {
        "test_frame": frame_metrics(frames["smoke"].to_numpy(), frames["prob"].to_numpy()),
        "test_frame_night": frame_metrics(night["smoke"].to_numpy(), night["prob"].to_numpy()),
        "test_fire": fire_metrics(frames),
        "pre_ignition_flagged": int((pre_ignition["prob"] >= SMOKE_THRESHOLD).sum()),
        "pre_ignition_frames": len(pre_ignition),
    }


def format_minutes(minutes: float | None) -> str:
    """Two decimals, or n/a when no fire was detected."""
    return "n/a" if minutes is None else f"{minutes:.2f}"


def print_table(metrics: dict) -> None:
    """Compact plain-text table of the headline numbers."""
    frame, night, fire = metrics["test_frame"], metrics["test_frame_night"], metrics["test_fire"]
    rows = [
        ("frames scored", metrics["frames"]),
        ("accuracy", f"{frame['accuracy']:.4f}"),
        ("precision", f"{frame['precision']:.4f}"),
        ("recall", f"{frame['recall']:.4f}"),
        ("F1", f"{frame['f1']:.4f}"),
        ("night F1", f"{night['f1']:.4f}"),
        ("fires", fire["fires"]),
        ("detected", fire["detected"]),
        ("missed", fire["missed"]),
        ("fires with false alarm", fire["fires_with_false_alarm"]),
        ("median TTD (min)", format_minutes(fire["median_ttd_min"])),
        (
            "pre-ignition flagged",
            f"{metrics['pre_ignition_flagged']} of {metrics['pre_ignition_frames']}",
        ),
    ]
    width = max(len(name) for name, _ in rows)
    for name, value in rows:
        print(f"{name:<{width}}  {value}")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--model",
        default="mobilenetv3-small/v1_buf300",
        help="folder under ml/models holding model.pt; also names the results",
    )
    parser.add_argument(
        "--weights", type=Path, help="checkpoint to load instead of ml/models/<model>/model.pt"
    )
    parser.add_argument(
        "--device", choices=["cpu", "cuda"], default="cuda" if torch.cuda.is_available() else "cpu"
    )
    parser.add_argument("--batch-size", type=int, default=128, help="frames per forward pass")
    parser.add_argument(
        "--workers", type=int, default=4, help="CPU processes loading images in the background"
    )
    return parser.parse_args()


def main() -> None:
    """Score every test_v1 frame, print the table and write the results JSON."""
    args = parse_args()
    device = torch.device(args.device)
    weights = args.weights or MODELS_DIR / args.model / "model.pt"
    frames = load_test_frames()
    loader = DataLoader(
        FrameDataset(frames, IMAGE_SIZE, train=False),
        batch_size=args.batch_size,
        num_workers=args.workers,
    )
    frames["prob"] = predict_fp32(load_model(weights, device), loader, device)

    metrics = {
        "model": args.model,
        "weights": str(weights),
        "test_set": "test_v1",
        "device": args.device,
        "dtype": "float32",
        "frames": len(frames),
        **summarize(frames),
    }
    RESULTS_DIR.mkdir(exist_ok=True)
    results_path = RESULTS_DIR / f"{args.model.replace('/', '-')}.json"
    results_path.write_text(json.dumps(metrics, indent=2, default=float))
    print_table(metrics)
    print(f"saved {results_path}")


if __name__ == "__main__":
    main()
