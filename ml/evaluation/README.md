# Evaluation

**Owner:** R3 — Diego (with R6 — Dylan)  
**Status:** Offline test set and scoring script done. Pi latency and degraded-image inputs are still to do.

Offline evaluation of the smoke-detection models on a fixed, git-tracked test set.

## test_v1

`test_v1/` is the split v1 test split, small enough to keep in git:

- 79 fires, 6,238 frames (5,838 scored, 400 `ignore`)
- every frame shrunk to 224 x 224 the same way `FrameDataset` does (PIL draft to 448, RGB, `Resize((224, 224))`), saved as JPEG quality 95
- `frames/<sequence_id>/<frame>.jpg`, about 103 MB
- `labels.csv`: `sequence_id`, `file` (relative to `frames/`), `offset_s`, `is_night`, `label` (`no_smoke` / `smoke` / `ignore`), `smoke` (0 / 1, empty for `ignore`)

The originals in `datasets/hpwren/FIgLib/` are 3.55 GB for these fires, which is too big for git.

Rebuild it (needs the original FIgLib frames and `ml/eda/outputs/frame_labels_v1.parquet`):

```
.venv\Scripts\python ml\evaluation\make_test_set.py
```

## Scoring a model

```
.venv\Scripts\python ml\evaluation\evaluate.py --model mobilenetv3-small/v1_buf300
```

- `--model` loads `ml/models/<model>/model.pt` (a checkpoint saved by `train_baseline.py`) and names the results file.
- `--weights <path>` loads a different checkpoint, for example `ml\training\runs\v1_buf300\best.pt`.
- `--device cpu|cuda` (default cuda if there is a GPU).

Every scored frame is run in fp32 (no autocast), the same as the API and the Pi. The metric functions come from `ml/training/train_baseline.py`. The script prints a table and writes `results/<model with / as ->.json` (for example `results/mobilenetv3-small-v1_buf300.json`).

## Results: MobileNetV3-Small v1_buf300

| Metric | test_v1 (224 px JPEG) | Original frames |
| --- | --- | --- |
| Frame accuracy | 0.6523 | 0.6737 |
| Precision | 0.6306 | 0.6498 |
| Recall | 0.6339 | 0.6680 |
| F1 | 0.6322 | 0.6588 |
| Night F1 | 0.7585 | 0.7525 |
| Fires detected | 70 of 79 | 71 of 79 |
| Fires with a false alarm | 52 | 45 |
| Median time to detection | 6.00 min | 5.98 min |
| Pre-ignition frames flagged | 1,022 of 3,085 | 991 of 3,085 |

Both columns are fp32. The original-frames column scores the full-resolution FIgLib frames.

## Gap vs the original frames

test_v1 scores about 0.027 F1 lower and has 7 more fires with a false alarm. The cause is the second JPEG compression at 224 px. Without it the numbers match exactly. The model is sensitive to this: quality 95 moves each frame's smoke probability by 0.10 on average.

Each save format was tested on all 5,838 scored frames (JPEG is 4:2:0 chroma unless it says 4:4:4):

| Saved as | Size | F1 | Detected | False-alarm fires |
| --- | --- | --- | --- | --- |
| JPEG q90, 4:4:4 | ~88 MB | 0.6433 | 71 | 56 |
| JPEG q95 (used) | ~103 MB | 0.6322 | 70 | 52 |
| JPEG q95, 4:4:4 | ~130 MB | 0.6375 | 71 | 54 |
| JPEG q100 | ~218 MB | 0.6424 | 70 | 44 |
| JPEG q100, 4:4:4 | ~347 MB | 0.6496 | 70 | 45 |
| PNG | ~431 MB | 0.6588 | 71 | 45 |

Only PNG matches exactly, and it is too big for git. Compare models on test_v1 against each other, not against the original-frame numbers.
