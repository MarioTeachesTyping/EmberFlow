"""Step 3 of the EDA: label every frame and split the fires into train / val / test (v0).

    .venv\\Scripts\\python ml\\eda\\make_labels_and_split.py [--buffer-s 300]

Before ignition = no smoke, BUFFER_S or more after = smoke, the gap in between is ignored.
Fires from the same date stay in the same split, so nothing leaks between them.
"""

from __future__ import annotations

import argparse
import json
import math

import numpy as np
import pandas as pd
from paths import EDA_OUTPUTS, FRAME_TABLE, ONSET_LABELS

SEED = 42
FRACTIONS = {"train": 0.70, "val": 0.15, "test": 0.15}
MIN_LABELED = 10
DEFAULT_BUFFER_S = 300
BUFFER_STEP_S = 60
DATE_PREFIX_LENGTH = 8
GROUP_KEY_DESCRIPTION = "event date (sequence_id[:8])"
SMOKE_BY_LABEL = {"no_smoke": 0, "smoke": 1}


def onset_stats() -> dict:
    """Summarize the hand onset labels (seconds until smoke was visible), skipping blanks."""
    onset_labels = pd.read_csv(ONSET_LABELS, dtype=str)
    delays = pd.to_numeric(onset_labels["first_visible_offset_s"], errors="coerce").dropna()
    stats = {"n_labeled": int(len(delays)), "n_rows": int(len(onset_labels))}
    if len(delays):
        stats.update(
            median_s=float(delays.median()),
            p75_s=float(delays.quantile(0.75)),
            p90_s=float(delays.quantile(0.90)),
            min_s=float(delays.min()),
            max_s=float(delays.max()),
        )
    stats["delays_s"] = [float(delay) for delay in delays]
    return stats


def choose_buffer(stats: dict, override: int | None) -> tuple[int, str]:
    """BUFFER_S = p75 of the onset labels rounded up to a minute (300 s until 10 labels)."""
    if override is not None:
        return override, "override (--buffer-s)"
    if stats["n_labeled"] < MIN_LABELED:
        print(
            f"WARNING: only {stats['n_labeled']} onset rows labeled (< {MIN_LABELED}); "
            f"using fallback BUFFER_S={DEFAULT_BUFFER_S} s"
        )
        return DEFAULT_BUFFER_S, f"fallback (< {MIN_LABELED} labels)"
    rounded_up = int(math.ceil(stats["p75_s"] / float(BUFFER_STEP_S)) * BUFFER_STEP_S)
    return max(BUFFER_STEP_S, rounded_up), "p75 of onset delay, rounded up to 60 s"


def load_readable_frames() -> tuple[pd.DataFrame, int]:
    """The frame table without frames that couldn't be opened."""
    frames = pd.read_parquet(FRAME_TABLE)
    unreadable_count = int(frames["read_error"].notna().sum())
    frames = frames[frames["read_error"].isna()].reset_index(drop=True)
    return frames, unreadable_count


def make_split(sequence_ids: pd.Series) -> pd.DataFrame:
    """Split v0: shuffle the date groups and give each to the split furthest below 70/15/15."""
    split = pd.DataFrame({"sequence_id": sorted(sequence_ids.unique())})
    split["group"] = split["sequence_id"].str[:DATE_PREFIX_LENGTH]
    group_sizes = split.groupby("group").size()
    group_order = np.random.default_rng(SEED).permutation(group_sizes.index.to_numpy())

    total_sequences = len(split)
    sequence_counts = {split_name: 0 for split_name in FRACTIONS}
    split_by_group = {}
    for group in group_order:
        split_name = max(
            FRACTIONS, key=lambda name: FRACTIONS[name] * total_sequences - sequence_counts[name]
        )
        split_by_group[group] = split_name
        sequence_counts[split_name] += int(group_sizes[group])
    split["split"] = split["group"].map(split_by_group)
    return split


def label_frames(frames: pd.DataFrame, split: pd.DataFrame, buffer_s: int) -> pd.DataFrame:
    """Add the split and a label (no_smoke / smoke / ignore) to every frame."""
    frame_labels = frames.merge(split[["sequence_id", "split"]], on="sequence_id", how="left")
    offset_s = frame_labels["offset_s"]
    frame_labels["label"] = np.where(
        offset_s < 0, "no_smoke", np.where(offset_s >= buffer_s, "smoke", "ignore")
    )
    frame_labels["smoke"] = frame_labels["label"].map(SMOKE_BY_LABEL).astype("Int8")
    frame_labels["buffer_s"] = buffer_s
    return frame_labels


def balance(frame_labels: pd.DataFrame) -> pd.DataFrame:
    """One row per split to check they look alike: fires, frames, smoke, night, boxes."""
    labeled = frame_labels[frame_labels["label"] != "ignore"]
    ignored = frame_labels[frame_labels["label"] == "ignore"]
    sequences = frame_labels.drop_duplicates("sequence_id")
    table = pd.DataFrame(
        {
            "sequences": sequences.groupby("split").size(),
            "frames": frame_labels.groupby("split").size(),
            "labeled_frames": labeled.groupby("split").size(),
            "smoke_share": labeled.groupby("split")["smoke"].mean().round(3),
            "ignore_frames": ignored.groupby("split").size(),
            "sites": sequences.groupby("split")["site"].nunique(),
            "night_share": frame_labels.groupby("split")["is_night"].mean().round(3),
            "box_sequences": sequences.groupby("split")["has_bbox_sequence"].sum(),
        }
    ).reindex(list(FRACTIONS))
    return table.fillna(0)


def main() -> None:
    """Make split v0 and the v0 labels, and write them to ml/eda/outputs."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--buffer-s", type=int, default=None)
    args = parser.parse_args()

    stats = onset_stats()
    print(f"onset labels: {stats['n_labeled']}/{stats['n_rows']} rows filled")
    if stats["n_labeled"]:
        print(
            f"onset delay (s): median={stats['median_s']:.0f}  p75={stats['p75_s']:.0f}  "
            f"p90={stats['p90_s']:.0f}"
        )
    buffer_s, buffer_source = choose_buffer(stats, args.buffer_s)
    print(f"BUFFER_S = {buffer_s} s ({buffer_source})")

    frames, unreadable_count = load_readable_frames()
    print(f"dropped {unreadable_count} unreadable frame(s)")
    split = make_split(frames["sequence_id"])
    split.to_csv(EDA_OUTPUTS / "split_v0.csv", index=False)

    frame_labels = label_frames(frames, split, buffer_s)
    frame_labels.to_parquet(EDA_OUTPUTS / "frame_labels_v0.parquet", index=False)

    rule = {
        "buffer_s": buffer_s,
        "buffer_source": buffer_source,
        "seed": SEED,
        "fractions": FRACTIONS,
        "group_key": GROUP_KEY_DESCRIPTION,
        **stats,
    }
    (EDA_OUTPUTS / "labeling_rule_v0.json").write_text(json.dumps(rule, indent=2))

    split_sizes = split["split"].value_counts().reindex(list(FRACTIONS)).to_dict()
    crossing_count = split.groupby("group")["split"].nunique().gt(1).sum()
    print(f"\nsplit: {split_sizes} sequences, {split['group'].nunique()} date groups")
    print(f"date groups crossing splits: {crossing_count}")
    print(f"labels: {frame_labels['label'].value_counts().to_dict()}")
    print("\n=== balance per split ===")
    print(balance(frame_labels).to_string())
    print(f"\nwrote split_v0.csv, frame_labels_v0.parquet, labeling_rule_v0.json to {EDA_OUTPUTS}")


if __name__ == "__main__":
    main()
