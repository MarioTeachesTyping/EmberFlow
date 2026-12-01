# mobilenetv3-small / v1_buf300

Binary smoke / no-smoke frame classifier: MobileNetV3-Small (ImageNet weights) with a one-logit head, built by `build_model()` in `ml/training/train_baseline.py`. The inference service serves it as `model_version` `mobilenetv3-small-v1_buf300`.

## Files

| File | What it is |
|---|---|
| `model.pt` | Copy of `ml/training/runs/v1_buf300/best.pt`: a dict with `model` (state_dict), `epoch` and `args` (5.9 MB) |
| `metrics.json` | Validation and test results from the training run |
| `history.csv` | Per-epoch train loss and validation metrics |

## Training

- Data: FIgLib frames, split v1 (`frame_labels_v1.parquet`), with the 300 s fallback `BUFFER_S`: frames from ignition to +300 s are labeled `ignore` and left out of training and frame metrics.
- Settings: 224 px input, AdamW lr 3e-4 with a one-cycle schedule, batch 64, 12 epochs, seed 42.
- Best epoch 4 by validation F1 (0.649).

## Test results (v1 test split)

| Metric | Value |
|---|---|
| Frame accuracy | 67.7% |
| Frame precision / recall | 0.653 / 0.672 |
| Frame F1 | 0.662 |
| Night frame F1 | 0.741 |
| Fires detected | 71 of 79 |
| Fires with a false alarm before ignition | 46 |
| Time to detection, median / mean | 6.0 / 8.4 min |

These numbers come from `metrics.json`, where training scored the test set in fp16 on the GPU. In fp32 (what the inference service and the Pi use) the test set gives F1 0.659, accuracy 67.4%, 71 of 79 fires detected and 45 fires with a false alarm.
