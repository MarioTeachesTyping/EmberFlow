"""Step 2 of the EDA: one row per frame, with its time, night flag and image stats.

    .venv\\Scripts\\python ml\\eda\\build_frame_table.py [--workers 16] [--limit N]

Writes frame_table.parquet, a 200-row sample CSV, and excluded_sequences.csv (what was dropped).
"""

from __future__ import annotations

import argparse
import time
from multiprocessing import Pool

import cv2
import numpy as np
import pandas as pd
from figlib_eda import parse_frame_name
from paths import EDA_OUTPUTS, FIGLIB_DIR, FRAME_TABLE, REPO_ROOT, SEQUENCE_INDEX
from PIL import Image

TIMEZONE = "America/Los_Angeles"
NIGHT_START_HOUR = 19
NIGHT_END_HOUR = 6
STATS_WIDTH, STATS_HEIGHT = 640, 480
MIN_FRAMES = 2

COLUMNS = [
    "sequence_id",
    "camera",
    "site",
    "path",
    "unix_ts",
    "offset_s",
    "minutes_from_ignition",
    "local_hour",
    "is_night",
    "width",
    "height",
    "has_bbox_sequence",
    "label_time",
    "mean_brightness",
    "contrast",
    "blur",
    "read_error",
]
LOG_COLUMNS = ["sequence_id", "status", "reason", "n_frames_dropped"]


def image_stats(relative_path: str) -> dict:
    """Size, brightness, contrast and sharpness (blur) of one frame, on a 640x480 gray copy."""
    try:
        with Image.open(REPO_ROOT / relative_path) as image:
            width, height = image.size
            image.draft("L", (STATS_WIDTH, STATS_HEIGHT))
            gray = np.asarray(image.convert("L"))
        gray = cv2.resize(gray, (STATS_WIDTH, STATS_HEIGHT), interpolation=cv2.INTER_AREA)
        return {
            "width": width,
            "height": height,
            "mean_brightness": float(gray.mean()),
            "contrast": float(gray.std()),
            "blur": float(cv2.Laplacian(gray, cv2.CV_64F).var()),
            "read_error": None,
        }
    except Exception as error:
        return {
            "width": None,
            "height": None,
            "mean_brightness": np.nan,
            "contrast": np.nan,
            "blur": np.nan,
            "read_error": f"{type(error).__name__}: {error}",
        }


def decode_plus_sign(file_name: str) -> str:
    """Turn 1754081774_%2B02400.jpg back into 1754081774_+02400.jpg."""
    return file_name.replace("%%2B", "+").replace("%2B", "+").replace("%2b", "+")


def log_entry(sequence_id: str, status: str, reason: str, frames_dropped: int = 0) -> dict:
    """One row for excluded_sequences.csv."""
    return {
        "sequence_id": sequence_id,
        "status": status,
        "reason": reason,
        "n_frames_dropped": frames_dropped,
    }


def list_sequence(sequence: pd.Series) -> tuple[list[dict], dict | None]:
    """Table rows for one sequence, plus a log row if anything was dropped or fixed."""
    sequence_id = sequence.sequence_id
    folder = FIGLIB_DIR / sequence_id

    if isinstance(sequence.error, str):
        return [], log_entry(sequence_id, "excluded", f"archive error: {sequence.error}")
    if not folder.exists():
        return [], log_entry(sequence_id, "excluded", "folder missing under FIgLib/")

    jpeg_paths = [path for path in folder.rglob("*") if path.suffix.lower() in (".jpg", ".jpeg")]
    parsed_frames = []
    unparsed_paths = []
    for path in jpeg_paths:
        parsed_name = parse_frame_name(decode_plus_sign(path.name))
        if parsed_name:
            parsed_frames.append((path, parsed_name))
        else:
            unparsed_paths.append(path)

    if not jpeg_paths:
        return [], log_entry(sequence_id, "excluded", "0 frames on disk")
    if len(parsed_frames) < MIN_FRAMES:
        if unparsed_paths:
            counts = f"{len(unparsed_paths)} of {len(jpeg_paths)}"
            example = unparsed_paths[0].name
            reason = f"frame names have no ignition offset ({counts}), e.g. {example}"
        else:
            reason = "too few frames"
        return [], log_entry(sequence_id, "excluded", reason, len(jpeg_paths))

    encoded_count = sum("%" in path.name for path, _ in parsed_frames)
    seen_offsets = set()
    unique_frames = []
    for path, parsed_name in sorted(parsed_frames, key=lambda frame: frame[0].name):
        if parsed_name["offset_s"] not in seen_offsets:
            seen_offsets.add(parsed_name["offset_s"])
            unique_frames.append((path, parsed_name))
    duplicate_count = len(parsed_frames) - len(unique_frames)

    log = None
    if duplicate_count or encoded_count:
        log = log_entry(
            sequence_id,
            "partial" if duplicate_count else "note",
            f"{encoded_count} frame names URL-encode '+' (%2B), decoded; "
            f"{duplicate_count} duplicate offsets dropped",
            duplicate_count,
        )
    if unparsed_paths:
        log = log_entry(
            sequence_id,
            "partial",
            f"dropped frames without offset in name, e.g. {unparsed_paths[0].name}",
            len(unparsed_paths),
        )

    rows = [
        {
            "sequence_id": sequence_id,
            "camera": sequence.camera,
            "site": sequence.site,
            "path": path.relative_to(REPO_ROOT).as_posix(),
            "unix_ts": parsed_name["unix_ts"],
            "offset_s": parsed_name["offset_s"],
            "has_bbox_sequence": bool(sequence.has_bbox_labels),
        }
        for path, parsed_name in unique_frames
    ]
    return rows, log


def add_image_stats(frames: pd.DataFrame, workers: int) -> pd.DataFrame:
    """Measure every frame in parallel and add the stats as columns."""
    started = time.time()
    stats = []
    with Pool(workers) as pool:
        for done, frame_stats in enumerate(pool.imap(image_stats, frames["path"], chunksize=64), 1):
            stats.append(frame_stats)
            if done % 5000 == 0:
                print(f"  stats {done}/{len(frames)}  {time.time() - started:.0f} s", flush=True)
    print(f"image stats in {time.time() - started:.1f} s", flush=True)
    return pd.concat([frames, pd.DataFrame(stats)], axis=1)


def add_time_columns(frames: pd.DataFrame) -> pd.DataFrame:
    """Add minutes from ignition, local hour, is_night (before 6 AM or after 7 PM), label_time."""
    local_time = pd.to_datetime(frames["unix_ts"], unit="s", utc=True).dt.tz_convert(TIMEZONE)
    frames["minutes_from_ignition"] = frames["offset_s"] / 60.0
    frames["local_hour"] = local_time.dt.hour.astype("int8")
    hour = frames["local_hour"]
    frames["is_night"] = (hour < NIGHT_END_HOUR) | (hour >= NIGHT_START_HOUR)
    frames["label_time"] = (frames["offset_s"] >= 0).astype("int8")
    return frames


def main() -> None:
    """Build the frame table and write it to ml/eda/outputs."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument(
        "--limit", type=int, default=0, help="only do the first N sequences, for a quick test run"
    )
    args = parser.parse_args()
    started = time.time()

    sequences = pd.read_csv(SEQUENCE_INDEX)
    if args.limit:
        sequences = sequences.head(args.limit)

    rows, logs = [], []
    for _, sequence in sequences.iterrows():
        sequence_rows, log = list_sequence(sequence)
        rows += sequence_rows
        if log:
            logs.append(log)
    frames = pd.DataFrame(rows)
    print(
        f"listed {len(frames)} frames from {frames.sequence_id.nunique()} sequences "
        f"in {time.time() - started:.1f} s",
        flush=True,
    )

    frames = add_image_stats(frames, args.workers)
    frames = add_time_columns(frames)
    frames["width"] = frames["width"].astype("Int32")
    frames["height"] = frames["height"].astype("Int32")
    frames = frames[COLUMNS].sort_values(["sequence_id", "offset_s"], ignore_index=True)

    frames.to_parquet(FRAME_TABLE, index=False)
    sample = frames.sample(min(200, len(frames)), random_state=42).sort_index()
    sample.to_csv(EDA_OUTPUTS / "frame_table_sample.csv", index=False)
    excluded = pd.DataFrame(logs, columns=LOG_COLUMNS)
    excluded.to_csv(EDA_OUTPUTS / "excluded_sequences.csv", index=False)

    excluded_count = sum(1 for log in logs if log["status"] == "excluded")
    print(
        f"rows: {len(frames)}  sequences: {frames.sequence_id.nunique()}  "
        f"excluded: {excluded_count}  partial/note: {len(logs) - excluded_count}  "
        f"read errors: {frames.read_error.notna().sum()}"
    )
    print(
        f"label_time=1 share: {frames.label_time.mean():.3f}  "
        f"night share: {frames.is_night.mean():.3f}"
    )
    print(frames[["mean_brightness", "contrast", "blur"]].describe().round(1).to_string())
    print(f"total runtime: {time.time() - started:.1f} s")


if __name__ == "__main__":
    main()
