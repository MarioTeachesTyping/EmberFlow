"""Pick the 40 fires we hand-label for smoke onset and write a blank onset_labels.csv.

    .venv\\Scripts\\python ml\\eda\\make_onset_sample.py

It refuses to overwrite the file, so hand labels can't get wiped.
"""

import pandas as pd
from paths import FIGLIB_DIR, ONSET_LABELS, REPO_ROOT, SEQUENCE_INDEX

SEED = 42
SAMPLE_SIZE = 40
MIN_FRAMES = 41


def frame_dir(sequence_id: str) -> str:
    """The folder with this fire's images, relative to the repo root ("" if missing)."""
    base = FIGLIB_DIR / sequence_id
    if not base.exists():
        return ""
    first_jpeg = next(base.rglob("*.jpg"), None)
    return first_jpeg.parent.relative_to(REPO_ROOT).as_posix() if first_jpeg else ""


def usable_sequences() -> pd.DataFrame:
    """Fires with enough frames, readable names and no archive error."""
    sequences = pd.read_csv(SEQUENCE_INDEX)
    return sequences[
        (sequences.n_frames >= MIN_FRAMES)
        & (sequences.n_unparsed_frames == 0)
        & sequences.error.isna()
    ]


def pick_sample(candidates: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Every boxed fire, then one per site, then random fires up to 40."""
    boxed = candidates[candidates.has_bbox_labels]
    rest = candidates[~candidates.has_bbox_labels]

    per_site = rest.groupby("site", group_keys=False).apply(
        lambda site_rows: site_rows.sample(1, random_state=SEED)
    )
    fill_count = max(SAMPLE_SIZE - len(boxed) - len(per_site), 0)
    per_site = per_site.sample(min(len(per_site), SAMPLE_SIZE - len(boxed)), random_state=SEED)
    fill = rest.drop(per_site.index).sample(fill_count, random_state=SEED)

    sample = pd.concat([boxed, per_site, fill]).drop_duplicates("sequence_id")
    return sample.sort_values("sequence_id"), len(boxed)


def label_sheet(sample: pd.DataFrame) -> pd.DataFrame:
    """The labeling table: fire info plus blank columns to fill in by hand."""
    return pd.DataFrame(
        {
            "sequence_id": sample.sequence_id,
            "site": sample.site,
            "camera": sample.camera,
            "has_bbox_labels": sample.has_bbox_labels,
            "frame_dir": [frame_dir(sequence_id) for sequence_id in sample.sequence_id],
            "first_visible_offset_s": "",
            "confidence": "",
            "notes": "",
        }
    )


def main() -> None:
    """Write onset_labels.csv, unless it already exists."""
    sample, boxed_count = pick_sample(usable_sequences())
    labels = label_sheet(sample)

    ONSET_LABELS.parent.mkdir(parents=True, exist_ok=True)
    if ONSET_LABELS.exists():
        raise SystemExit(f"{ONSET_LABELS} already exists; not overwriting hand labels.")
    labels.to_csv(ONSET_LABELS, index=False)
    missing_dir_count = (labels.frame_dir == "").sum()
    print(
        f"wrote {len(labels)} rows to {ONSET_LABELS}  "
        f"(boxed={boxed_count}, missing dirs={missing_dir_count})"
    )


if __name__ == "__main__":
    main()
