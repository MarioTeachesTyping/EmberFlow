"""Split v1: like v0, but it also spreads night frames and boxed fires evenly.

    .venv\\Scripts\\python ml\\eda\\make_split_v1.py [--buffer-s 300]

v0 put 29% night frames in val but 1% in test, and all 9 boxed fires in train.
"""

from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd
from make_labels_and_split import (
    DATE_PREFIX_LENGTH,
    FRACTIONS,
    GROUP_KEY_DESCRIPTION,
    SEED,
    balance,
    choose_buffer,
    label_frames,
    load_readable_frames,
    onset_stats,
)
from paths import EDA_OUTPUTS

BOX_TARGET = {"train": 5, "val": 2, "test": 2}
SEQUENCE_SLACK = 1


def summarize_groups(frames: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Count fires, night frames and boxed fires per date group, with each group's shuffle order."""
    sequences = (
        frames.groupby("sequence_id")
        .agg(
            night_frames=("is_night", "sum"),
            frames=("is_night", "size"),
            boxed=("has_bbox_sequence", "max"),
        )
        .reset_index()
    )
    sequences["group"] = sequences["sequence_id"].str[:DATE_PREFIX_LENGTH]
    groups = (
        sequences.groupby("group")
        .agg(
            sequence_count=("sequence_id", "size"),
            night_frames=("night_frames", "sum"),
            boxed_fires=("boxed", "sum"),
        )
        .reset_index()
    )
    shuffled = np.random.default_rng(SEED).permutation(groups["group"].to_numpy())
    groups["shuffle_rank"] = groups["group"].map(
        {group: rank for rank, group in enumerate(shuffled)}
    )
    return sequences, groups


def shortfall(target: float, current: float) -> float:
    """How far a split is below its target, as a fraction (1 = empty, 0 = on target)."""
    return (target - current) / target if target else 0.0


def add_to_totals(totals: dict, group, split_name: str) -> None:
    """Count a date group's fires, night frames and boxed fires toward one split."""
    totals["sequences"][split_name] += int(group.sequence_count)
    totals["night"][split_name] += float(group.night_frames)
    totals["boxed"][split_name] += int(group.boxed_fires)


def make_split_v1(frames: pd.DataFrame) -> pd.DataFrame:
    """Boxed groups first (5/2/2), then the rest, most night frames first."""
    sequences, groups = summarize_groups(frames)
    total_night_frames = float(groups["night_frames"].sum())
    sequence_target = {name: share * len(sequences) for name, share in FRACTIONS.items()}
    night_target = {name: share * total_night_frames for name, share in FRACTIONS.items()}
    totals = {
        "sequences": dict.fromkeys(FRACTIONS, 0),
        "night": dict.fromkeys(FRACTIONS, 0.0),
        "boxed": dict.fromkeys(FRACTIONS, 0),
    }
    split_by_group = {}

    for group in groups[groups["boxed_fires"] > 0].sort_values("shuffle_rank").itertuples():
        scores = {name: shortfall(BOX_TARGET[name], totals["boxed"][name]) for name in FRACTIONS}
        split_by_group[group.group] = max(scores, key=scores.get)
        add_to_totals(totals, group, split_by_group[group.group])

    other_groups = groups[groups["boxed_fires"] == 0].sort_values(
        ["night_frames", "shuffle_rank"], ascending=[False, True]
    )
    for group in other_groups.itertuples():
        open_splits = [
            name
            for name in FRACTIONS
            if totals["sequences"][name] + group.sequence_count
            <= sequence_target[name] + SEQUENCE_SLACK
        ] or list(FRACTIONS)
        has_night = group.night_frames > 0
        scores = {
            name: (shortfall(night_target[name], totals["night"][name]) if has_night else 0.0)
            + shortfall(sequence_target[name], totals["sequences"][name])
            for name in open_splits
        }
        split_by_group[group.group] = max(scores, key=scores.get)
        add_to_totals(totals, group, split_by_group[group.group])

    split = sequences[["sequence_id", "group"]].copy()
    split["split"] = split["group"].map(split_by_group)
    return split.sort_values("sequence_id").reset_index(drop=True)


def main() -> None:
    """Make split v1 and the v1 labels, and write them to ml/eda/outputs."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--buffer-s", type=int, default=None)
    args = parser.parse_args()

    stats = onset_stats()
    buffer_s, buffer_source = choose_buffer(stats, args.buffer_s)
    print(
        f"onset labels: {stats['n_labeled']}/{stats['n_rows']} filled; "
        f"BUFFER_S = {buffer_s} s ({buffer_source})"
    )

    frames, _ = load_readable_frames()
    split = make_split_v1(frames)
    split.to_csv(EDA_OUTPUTS / "split_v1.csv", index=False)

    frame_labels = label_frames(frames, split, buffer_s)
    frame_labels.to_parquet(EDA_OUTPUTS / "frame_labels_v1.parquet", index=False)

    balance_table = balance(frame_labels)
    crossing_count = split.groupby("group")["split"].nunique().gt(1).sum()
    rule = {
        "split": "v1 (stratified: boxed fires 5/2/2, night frames, sequence count)",
        "buffer_s": buffer_s,
        "buffer_source": buffer_source,
        "seed": SEED,
        "fractions": FRACTIONS,
        "box_target": BOX_TARGET,
        "group_key": GROUP_KEY_DESCRIPTION,
        "date_groups_crossing_splits": int(crossing_count),
        "balance": json.loads(balance_table.to_json(orient="index")),
        **stats,
    }
    (EDA_OUTPUTS / "labeling_rule_v1.json").write_text(json.dumps(rule, indent=2))

    split_sizes = split["split"].value_counts().reindex(list(FRACTIONS)).to_dict()
    print(
        f"split: {split_sizes} sequences, "
        f"{split['group'].nunique()} date groups, {crossing_count} crossing splits"
    )
    print(f"labels: {frame_labels['label'].value_counts().to_dict()}")
    print("\n=== balance per split (v1) ===")
    print(balance_table.to_string())


if __name__ == "__main__":
    main()
