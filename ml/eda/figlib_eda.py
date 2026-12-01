"""Step 1 of the EDA: scan every FIgLib archive once and build the sequence table.

    .venv\\Scripts\\python.exe ml\\eda\\figlib_eda.py

Writes sequence_index.csv (one row per fire camera, every later script starts here) and
three overview figures. Other scripts and notebook 01 import the helpers below.
"""

from __future__ import annotations

import io
import re
import tarfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from paths import EDA_OUTPUTS, REPO_ROOT, SEQUENCE_INDEX
from PIL import Image

TAR_DIR = REPO_ROOT / "datasets" / "hpwren" / "FIgLib-Tar"
LABEL_CSV_DIR = REPO_ROOT / "datasets" / "hpwren" / "Labels" / "HPWREN-BB" / "CSV"

FRAME_NAME_RE = re.compile(r"(?P<unix_ts>\d+)_(?P<offset_s>[+-]\d+)\.jpe?g$", re.IGNORECASE)
CAMERA_TYPE_RE = re.compile(r"^(mobo|iqeye|axis)$", re.IGNORECASE)
DIRECTION_RE = re.compile(r"^([nsew]{1,2}|tcs\d+)$", re.IGNORECASE)

JPEG_SUFFIXES = (".jpg", ".jpeg")
PICK_OFFSETS_S = (-2400, -600, -60, 0, 600, 2400)


def parse_sequence_name(sequence_id: str) -> dict:
    """Split a name like 20160604_FIRE_rm-n-mobo-c into date, event, camera and site.

    Separators aren't consistent, so we find the camera brand (mobo) and read backwards.
    """
    tokens = re.split(r"[_-]", sequence_id)
    date = pd.to_datetime(tokens[0][:8], format="%Y%m%d", errors="coerce")
    type_position = next(
        (position for position, token in enumerate(tokens) if CAMERA_TYPE_RE.match(token)), None
    )
    if type_position is None:
        return {"date": date, "event": None, "camera": None, "site": None}
    has_direction = DIRECTION_RE.match(tokens[type_position - 1]) is not None
    camera_start = type_position - 2 if has_direction else type_position - 1
    return {
        "date": date,
        "event": "-".join(tokens[1:camera_start]) or None,
        "camera": "-".join(tokens[camera_start:]),
        "site": tokens[camera_start],
    }


def parse_frame_name(name: str) -> dict | None:
    """Read 1465065600_+00060.jpg as unix time and seconds from ignition (None if no match)."""
    match = FRAME_NAME_RE.search(name)
    if not match:
        return None
    return {"unix_ts": int(match["unix_ts"]), "offset_s": int(match["offset_s"])}


def load_csv_labels() -> pd.DataFrame:
    """All smoke boxes from the HPWREN-BB CSVs, one row per box."""
    tables = []
    for csv_path in sorted(LABEL_CSV_DIR.glob("*.csv")):
        table = pd.read_csv(csv_path)
        table.insert(0, "sequence_id", csv_path.stem)
        tables.append(table)
    labels = pd.concat(tables, ignore_index=True)
    labels["frame"] = labels["Filename"].str.rsplit("/", n=1).str[-1]
    return labels


def scan_archive(archive_path: Path) -> dict:
    """Summarize one archive as one row. Only the first image is opened, for its size."""
    jpeg_names, other_names, top_level_dirs = [], [], set()
    width = height = channels = None
    error = None
    try:
        with tarfile.open(archive_path, "r|gz") as archive:
            for member in archive:
                top_level_dirs.add(member.name.split("/")[0])
                if not member.isfile():
                    continue
                if not member.name.lower().endswith(JPEG_SUFFIXES):
                    other_names.append(member.name)
                    continue
                jpeg_names.append(member.name)
                if width is None:
                    pixels = np.asarray(Image.open(io.BytesIO(archive.extractfile(member).read())))
                    height, width = pixels.shape[:2]
                    channels = pixels.shape[2] if pixels.ndim == 3 else 1
    except (tarfile.TarError, OSError, EOFError) as scan_error:
        error = f"{type(scan_error).__name__}: {scan_error}"

    offsets = np.array([parsed["offset_s"] for name in jpeg_names
                        if (parsed := parse_frame_name(name))])
    return {
        "sequence_id": archive_path.stem,
        **parse_sequence_name(archive_path.stem),
        "archive_mb": round(archive_path.stat().st_size / 2**20, 1),
        "archive_root": ";".join(sorted(top_level_dirs)),
        "n_frames": len(jpeg_names),
        "n_unparsed_frames": len(jpeg_names) - len(offsets),
        "n_other_files": len(other_names),
        "min_offset_s": int(offsets.min()) if offsets.size else None,
        "max_offset_s": int(offsets.max()) if offsets.size else None,
        "n_before_ignition": int((offsets < 0).sum()),
        "n_at_or_after_ignition": int((offsets >= 0).sum()),
        "width": width,
        "height": height,
        "channels": channels,
        "error": error,
    }


def build_sequence_index(workers: int = 8) -> pd.DataFrame:
    """Scan every archive in parallel and build the sequence table (one row per fire camera)."""
    archive_paths = sorted(TAR_DIR.glob("*.tgz"))
    with ThreadPoolExecutor(workers) as executor:
        rows = list(executor.map(scan_archive, archive_paths))
    index = pd.DataFrame(rows)
    labeled = {csv_path.stem for csv_path in LABEL_CSV_DIR.glob("*.csv")}
    index["has_bbox_labels"] = index["sequence_id"].isin(labeled)
    for column in ("min_offset_s", "max_offset_s", "width", "height", "channels"):
        index[column] = index[column].astype("Int64")
    return index


def list_frames(sequence_id: str) -> pd.DataFrame:
    """The frames of one sequence in time order."""
    with tarfile.open(TAR_DIR / f"{sequence_id}.tgz", "r:gz") as archive:
        jpeg_names = [name for name in archive.getnames()
                      if name.lower().endswith(JPEG_SUFFIXES)]
    rows = [{"sequence_id": sequence_id, "member": name, "frame": name.rsplit("/", 1)[-1],
             **parsed}
            for name in jpeg_names if (parsed := parse_frame_name(name))]
    frames = pd.DataFrame(rows).sort_values("offset_s", ignore_index=True)
    frames["after_ignition"] = frames["offset_s"] >= 0
    return frames


def read_frames(sequence_id: str, members: list[str]) -> dict[str, np.ndarray]:
    """Open the chosen frames from the archive as RGB images."""
    images = {}
    with tarfile.open(TAR_DIR / f"{sequence_id}.tgz", "r:gz") as archive:
        for name in members:
            jpeg_bytes = archive.extractfile(name).read()
            images[name] = np.asarray(Image.open(io.BytesIO(jpeg_bytes)).convert("RGB"))
    return images


def pick_frames(frames: pd.DataFrame, offsets=PICK_OFFSETS_S) -> pd.DataFrame:
    """The closest frame to each target time, e.g. 10 min before ignition."""
    nearest_rows = [int((frames["offset_s"] - offset).abs().idxmin()) for offset in offsets]
    return frames.loc[sorted(set(nearest_rows))]


def save_figure(fig: plt.Figure, path: Path) -> None:
    fig.tight_layout()
    fig.savefig(path, dpi=90)
    plt.close(fig)


def plot_frame_grid(
    sequence_id: str, picked: pd.DataFrame, images: dict[str, np.ndarray], path: Path
) -> None:
    """A few frames from before and after ignition, side by side."""
    frame_count = len(picked)
    column_count = (frame_count + 1) // 2
    fig, axes = plt.subplots(2, column_count, figsize=(4 * column_count, 5.2))
    for ax, (_, frame) in zip(axes.ravel(), picked.iterrows(), strict=False):
        ax.imshow(images[frame["member"]][::4, ::4])
        side = "after" if frame["after_ignition"] else "before"
        ax.set_title(f"{frame['offset_s']:+d} s ({side})", fontsize=10)
        ax.axis("off")
    for ax in axes.ravel()[frame_count:]:
        ax.axis("off")
    fig.suptitle(f"{sequence_id}: frames before vs after ignition", fontsize=11)
    save_figure(fig, path)


def plot_frames_hist(index: pd.DataFrame, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.hist(index["n_frames"], bins=40, color="#4C72B0")
    ax.set_xlabel("frames per sequence")
    ax.set_ylabel("sequences")
    ax.set_title(f"FIgLib: frames per sequence (n={len(index)})")
    save_figure(fig, path)


def plot_offset_balance(index: pd.DataFrame, path: Path) -> None:
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.scatter(index["n_before_ignition"], index["n_at_or_after_ignition"], s=10, alpha=0.6)
    ax.set_xlabel("frames before ignition")
    ax.set_ylabel("frames at/after ignition")
    ax.set_title("Before vs after ignition, per sequence")
    save_figure(fig, path)


def main() -> None:
    """Write the sequence index and three overview figures to ml/eda/outputs."""
    EDA_OUTPUTS.mkdir(exist_ok=True)
    index = build_sequence_index()
    index.to_parquet(SEQUENCE_INDEX.with_suffix(".parquet"), index=False)
    index.to_csv(SEQUENCE_INDEX, index=False)

    readable = index[index["error"].isna() & (index["n_frames"] > 0)]
    grid_sequence = readable.loc[readable["has_bbox_labels"], "sequence_id"].iloc[0]
    picked = pick_frames(list_frames(grid_sequence))
    images = read_frames(grid_sequence, list(picked["member"]))

    plot_frame_grid(grid_sequence, picked, images, EDA_OUTPUTS / "frame_grid_before_after.png")
    plot_frames_hist(index, EDA_OUTPUTS / "frames_per_sequence_hist.png")
    plot_offset_balance(index, EDA_OUTPUTS / "ignition_balance_scatter.png")

    print(f"{len(index)} sequences, {index['n_frames'].sum()} frames, "
          f"{index['has_bbox_labels'].sum()} box-labeled, "
          f"{index['error'].notna().sum()} archives with errors")
    print(f"wrote sequence_index.csv/.parquet and 3 figures to {EDA_OUTPUTS}")


if __name__ == "__main__":
    main()
