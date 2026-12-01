# EDA

Exploratory data analysis of the HPWREN Fire Ignition images Library (FIgLib), plus the labeling rule and fire-level splits that `ml/training/` trains on.

## Data

Raw data is **not** in Git. It lives under the git-ignored `datasets/hpwren/` at the repo root:

- `FIgLib-Tar/`, `FIgLib/` — 526 fire sequences (≈40 min before/after ignition, ~1 frame/min); source: https://cdn.hpwren.ucsd.edu/HPWREN-FIgLib-Data/Tar/index.html
- `Labels/HPWREN-BB/` — bounding-box labels (CSV + VOC) for a small subset of sequences, plus HPWREN's `labelem.py`. The VOC `.xml` files are S3 AccessDenied error pages, not annotations, so only the CSV labels are used.
- `HPWREN-FIgLib-LongDurations/` — one long-duration sequence (useful for weather/lighting false positives)
- `HPWREN-FIgLib-Motionvectors/` — motion-vector images for 42 fires

Source page: https://www.hpwren.ucsd.edu/FIgLib/

## Contents

| File | What it does |
|---|---|
| `paths.py` | Shared file locations (repo root, FIgLib folder, `outputs/`, onset labels), imported by every script here and in `ml/training/`. |
| `figlib_eda.py` | Part 1: first pass over the downloaded archives. Writes `outputs/sequence_index.csv` (one row per sequence) and sample figures. Also holds `parse_frame_name`, which the other scripts import. |
| `01_figlib_overview.ipynb` | Part 1 figures: label coverage, cameras, sample frames. |
| `make_onset_sample.py` | Picks the 40 sequences for hand-labeling smoke onset and writes `labels/onset_labels.csv`. |
| `make_onset_sheets.py` | One contact sheet per onset sequence, for labeling by eye. |
| `build_frame_table.py` | The per-frame metadata table (41,448 frames from 524 sequences). |
| `make_labels_and_split.py` | Labeling rule v0 and fire-level split v0. Split v1 reuses its label rule. |
| `make_split_v1.py` | Split v1, balanced on night share and boxed fires. **Training uses v1.** |
| `02_frames_labels_split.ipynb` | Part 2 figures: image stats, local hour, onset delay, split balance (reads split v1). |
| `labels/onset_labels.csv` | The 40 onset sequences. `frame_dir` is relative to the repo root. `first_visible_offset_s`, `confidence` and `notes` are filled in by hand. |

## Boundaries

Read-only on `datasets/`. Do not commit images, extracted frames or bulk output; publish summaries in `docs/`.

## Run order

Run from the repo root with `.venv\Scripts\python` (Windows desktop, see `requirements.txt`), in this order:

1. `ml/eda/figlib_eda.py`: `outputs/sequence_index.csv` and the part 1 figures.
2. `ml/eda/make_onset_sample.py`: picks 40 sequences (all box-labeled ones, then one per site, then random fill, seed 42) into `labels/onset_labels.csv`. It refuses to overwrite an existing file, so hand labels are safe.
3. `ml/eda/make_onset_sheets.py`: one contact sheet per sequence in `labels/onset_labels.csv` (frames from -60 s to +1200 s, about 640 px wide, captioned with the offset) in `outputs/onset_sheets/<sequence_id>.jpg`, plus `outputs/onset_sheets/index.html` for scrolling through them. Use these to fill `first_visible_offset_s`, `confidence` and `notes`. Existing sheets are skipped unless you pass `--force`.
4. `ml/eda/build_frame_table.py` (about 1 min, 16 workers): `outputs/frame_table.parquet` with one row per frame (camera, site, path, unix_ts, offset_s, minutes_from_ignition, local_hour in America/Los_Angeles, is_night = hour < 6 or >= 19, width, height, has_bbox_sequence, label_time, and mean_brightness, contrast and blur computed on a 640x480 grayscale copy). It also writes `outputs/frame_table_sample.csv` (200 rows) and `outputs/excluded_sequences.csv` (dropped or trimmed sequences, with the reason).
5. `ml/eda/make_labels_and_split.py`: labeling rule v0 (`smoke=0` before ignition, `smoke=1` from `BUFFER_S` on, `ignore` in between; `BUFFER_S` is the p75 hand-labeled onset delay rounded up to 60 s, or 300 s while fewer than 10 rows are labeled), plus a fire-level 70/15/15 split (seed 42) grouped by event date so that no fire crosses splits. It writes `outputs/split_v0.csv`, `outputs/frame_labels_v0.parquet` and `outputs/labeling_rule_v0.json`, and prints a per-split balance table.
6. `ml/eda/make_split_v1.py`: same label rule and grouping as v0, but groups are handed out so night frames and boxed fires are spread across train/val/test. Night share train/val/test is 8.5/9.2/8.9% (v0 was 5.7/29.4/1.4%), boxed fires 3/2/4 (v0 had all 9 in train). It writes `outputs/split_v1.csv`, `outputs/frame_labels_v1.parquet` and `outputs/labeling_rule_v1.json`.
7. `ml/eda/02_frames_labels_split.ipynb` (kernel `emberflow-eda`): figures for image stats, local hour, onset delay and split balance.

Rerun steps 5 and 6 whenever more onset labels are added, then retrain (see `ml/training/README.md`).

Everything in `outputs/` is generated and git-ignored.
