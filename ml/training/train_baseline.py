"""Train the baseline smoke / no-smoke model: MobileNetV3-Small, fine-tuned from ImageNet.

    .venv\\Scripts\\python ml\\training\\train_baseline.py --run v1_buf300

One whole frame at a time. Ignored frames are left out. Results go to ml/training/runs/<run>/.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import torch
from PIL import Image
from sklearn.metrics import accuracy_score, f1_score, precision_score, recall_score
from torch import nn
from torch.utils.data import DataLoader, Dataset
from torchvision import models, transforms

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "eda"))
from paths import EDA_OUTPUTS, REPO_ROOT

RUNS = REPO_ROOT / "ml" / "training" / "runs"

IMAGENET_MEAN = [0.485, 0.456, 0.406]
IMAGENET_STD = [0.229, 0.224, 0.225]
SEED = 42
WEIGHT_DECAY = 1e-4
SMOKE_THRESHOLD = 0.5
SPLITS = ("train", "val", "test")


class FrameDataset(Dataset):
    """One (image, smoke 0/1) pair at a time, with random flips and color jitter when training."""

    def __init__(self, frames: pd.DataFrame, size: int, train: bool):
        self.paths = frames["path"].tolist()
        self.targets = frames["smoke"].astype("float32").to_numpy()
        augmentations = (
            [transforms.RandomHorizontalFlip(), transforms.ColorJitter(0.2, 0.2, 0.1)]
            if train
            else []
        )
        self.transform = transforms.Compose(
            [
                transforms.Resize((size, size)),
                *augmentations,
                transforms.ToTensor(),
                transforms.Normalize(IMAGENET_MEAN, IMAGENET_STD),
            ]
        )
        self.size = size

    def __len__(self):
        return len(self.paths)

    def __getitem__(self, index):
        image = Image.open(REPO_ROOT / self.paths[index])
        image.draft("RGB", (self.size * 2, self.size * 2))
        return self.transform(image.convert("RGB")), self.targets[index]


def build_model(pretrained: bool = True) -> nn.Module:
    """MobileNetV3-Small with one smoke output; ImageNet weights only when training starts."""
    weights = models.MobileNet_V3_Small_Weights.IMAGENET1K_V1 if pretrained else None
    model = models.mobilenet_v3_small(weights=weights)
    model.classifier[3] = nn.Linear(model.classifier[3].in_features, 1)
    return model


def autocast(device: torch.device):
    """Half precision on the GPU (faster), nothing on the CPU."""
    return torch.autocast("cuda", dtype=torch.float16, enabled=device.type == "cuda")


@torch.no_grad()
def predict(model: nn.Module, loader: DataLoader, device: torch.device) -> np.ndarray:
    """Smoke probability (0 to 1) for every frame."""
    model.eval()
    probabilities = []
    for images, _ in loader:
        with autocast(device):
            logits = model(images.to(device, non_blocking=True)).float().squeeze(1)
            probabilities.append(torch.sigmoid(logits).cpu().numpy())
    return np.concatenate(probabilities)


def frame_metrics(targets, probabilities, threshold=SMOKE_THRESHOLD) -> dict:
    """Accuracy, precision, recall and F1 over frames."""
    predicted = (probabilities >= threshold).astype(int)
    return {
        "accuracy": accuracy_score(targets, predicted),
        "precision": precision_score(targets, predicted, zero_division=0),
        "recall": recall_score(targets, predicted, zero_division=0),
        "f1": f1_score(targets, predicted, zero_division=0),
    }


def fire_metrics(predictions: pd.DataFrame, threshold=SMOKE_THRESHOLD) -> dict:
    """Per fire: detected or missed, minutes to detection, and false alarms before ignition."""
    minutes_to_detection, missed, false_alarms = [], 0, 0
    for _, fire in predictions.sort_values("offset_s").groupby("sequence_id"):
        is_smoke = fire["prob"] >= threshold
        if ((fire["offset_s"] < 0) & is_smoke).any():
            false_alarms += 1
        hits = fire[(fire["offset_s"] >= 0) & is_smoke]
        if len(hits):
            minutes_to_detection.append(hits["offset_s"].iloc[0] / 60.0)
        else:
            missed += 1
    fire_count = predictions["sequence_id"].nunique()
    return {
        "fires": fire_count,
        "detected": fire_count - missed,
        "missed": missed,
        "fires_with_false_alarm": false_alarms,
        "mean_ttd_min": float(np.mean(minutes_to_detection)) if minutes_to_detection else None,
        "median_ttd_min": float(np.median(minutes_to_detection)) if minutes_to_detection else None,
    }


def train_one_epoch(model, loader, loss_fn, optimizer, scheduler, scaler, device) -> float:
    """One pass over the training frames. Returns the average loss."""
    model.train()
    total_loss, frame_count = 0.0, 0
    for images, targets in loader:
        images = images.to(device, non_blocking=True)
        targets = targets.to(device, non_blocking=True)
        optimizer.zero_grad(set_to_none=True)
        with autocast(device):
            loss = loss_fn(model(images).squeeze(1), targets)
        scaler.scale(loss).backward()
        scaler.step(optimizer)
        scaler.update()
        scheduler.step()
        total_loss += loss.item() * len(targets)
        frame_count += len(targets)
    return total_loss / frame_count


def make_loader(frames: pd.DataFrame, args: argparse.Namespace, is_train: bool) -> DataLoader:
    """Batches of frames for one split. Only the training loader shuffles."""
    return DataLoader(
        FrameDataset(frames, args.size, is_train),
        batch_size=args.batch_size,
        shuffle=is_train,
        num_workers=args.workers,
        pin_memory=True,
        persistent_workers=True,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--labels",
        default="frame_labels_v1.parquet",
        help="which labels file from ml/eda/outputs to train on",
    )
    parser.add_argument(
        "--run",
        default="v1_buf300",
        help="name of the run folder; v1 = split v1, buf300 = 300 s buffer",
    )
    parser.add_argument(
        "--epochs",
        type=int,
        default=12,
        help="how many times to go through all the training frames",
    )
    parser.add_argument("--batch-size", type=int, default=64, help="frames per training step")
    parser.add_argument("--lr", type=float, default=3e-4, help="peak learning rate")
    parser.add_argument(
        "--size", type=int, default=224, help="frames are resized to size x size pixels"
    )
    parser.add_argument(
        "--workers", type=int, default=8, help="CPU processes loading images in the background"
    )
    return parser.parse_args()


def main() -> None:
    """Train, keep the best epoch by val F1, then score it once on test."""
    args = parse_args()

    run_dir = RUNS / args.run
    run_dir.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(message)s",
        handlers=[logging.FileHandler(run_dir / "train.log"), logging.StreamHandler()],
    )
    log = logging.info
    torch.manual_seed(SEED)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    frame_labels = pd.read_parquet(EDA_OUTPUTS / args.labels)
    buffer_s = int(frame_labels["buffer_s"].iloc[0])
    labeled = frame_labels[frame_labels["label"] != "ignore"].reset_index(drop=True)
    splits = {name: labeled[labeled["split"] == name].reset_index(drop=True) for name in SPLITS}
    log(
        f"run={args.run} labels={args.labels} buffer_s={buffer_s} device={device} "
        + " ".join(f"{name}={len(frames)}" for name, frames in splits.items())
    )

    loaders = {name: make_loader(frames, args, name == "train") for name, frames in splits.items()}

    model = build_model().to(device)
    optimizer = torch.optim.AdamW(model.parameters(), lr=args.lr, weight_decay=WEIGHT_DECAY)
    scheduler = torch.optim.lr_scheduler.OneCycleLR(
        optimizer, max_lr=args.lr, epochs=args.epochs, steps_per_epoch=len(loaders["train"])
    )
    scaler = torch.amp.GradScaler(enabled=device.type == "cuda")
    loss_fn = nn.BCEWithLogitsLoss()

    best_f1, history = -1.0, []
    for epoch in range(1, args.epochs + 1):
        started = time.time()
        train_loss = train_one_epoch(
            model, loaders["train"], loss_fn, optimizer, scheduler, scaler, device
        )
        val_metrics = frame_metrics(
            splits["val"]["smoke"].to_numpy(), predict(model, loaders["val"], device)
        )
        history.append(
            {
                "epoch": epoch,
                "train_loss": train_loss,
                **{f"val_{key}": value for key, value in val_metrics.items()},
                "sec": time.time() - started,
            }
        )
        log(
            f"epoch {epoch}/{args.epochs} loss={train_loss:.4f} val_f1={val_metrics['f1']:.4f} "
            f"val_acc={val_metrics['accuracy']:.4f} ({time.time() - started:.0f}s)"
        )
        pd.DataFrame(history).to_csv(run_dir / "history.csv", index=False)
        if val_metrics["f1"] > best_f1:
            best_f1 = val_metrics["f1"]
            checkpoint = {"model": model.state_dict(), "epoch": epoch, "args": vars(args)}
            torch.save(checkpoint, run_dir / "best.pt")

    model.load_state_dict(torch.load(run_dir / "best.pt", map_location=device)["model"])
    test = splits["test"].copy()
    test["prob"] = predict(model, loaders["test"], device)
    prediction_columns = ["sequence_id", "path", "offset_s", "is_night", "smoke", "prob"]
    test[prediction_columns].to_csv(run_dir / "test_predictions.csv", index=False)

    night = test[test.is_night]
    metrics = {
        "run": args.run,
        "labels": args.labels,
        "buffer_s": buffer_s,
        "best_val_f1": best_f1,
        "best_epoch": int(pd.DataFrame(history)["val_f1"].idxmax() + 1),
        "test_frame": frame_metrics(test["smoke"].to_numpy(), test["prob"].to_numpy()),
        "test_frame_night": frame_metrics(night["smoke"].to_numpy(), night["prob"].to_numpy()),
        "test_fire": fire_metrics(test),
        "args": vars(args),
    }
    (run_dir / "metrics.json").write_text(json.dumps(metrics, indent=2, default=float))
    log("TEST " + json.dumps(metrics["test_frame"], default=float))
    log("TEST fires " + json.dumps(metrics["test_fire"], default=float))
    log("done")


if __name__ == "__main__":
    main()
