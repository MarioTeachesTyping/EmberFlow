# Training

**Owner:** R3 — Diego  
**Status:** Baseline implemented (MobileNetV3-Small, Nov 2026).

Fine-tuning of pretrained models for the smoke / no-smoke frame classifier. Inputs come from `ml/eda/outputs/` (see `ml/eda/README.md`). Weights and run output are never committed.

## Setup

Windows desktop, repo `.venv`, RTX 2080 (CUDA 12.6). See the header of `requirements.txt`:

```
.venv\Scripts\python -m pip install -r ml/eda/requirements.txt
.venv\Scripts\python -m pip install -r ml/training/requirements.txt --extra-index-url https://download.pytorch.org/whl/cu126
```

## Scripts

| File | What it does |
|---|---|
| `train_baseline.py` | Fine-tunes MobileNetV3-Small (ImageNet weights) on whole frames. Frame level only: no tiles, no temporal input. Reports frame metrics and per-fire time to detection. |

## Baseline

```
.venv\Scripts\python ml\training\train_baseline.py --run v1_buf300
```

Defaults: `--labels frame_labels_v1.parquet --epochs 12 --batch-size 64 --lr 3e-4 --size 224 --workers 8`, seed 42, AdamW with a one-cycle schedule. The best epoch is picked by validation F1. `ignore` frames are dropped from training and from frame metrics.

Output in `ml/training/runs/<run>/` (git-ignored): `train.log`, `history.csv`, `best.pt`, `test_predictions.csv`, `metrics.json`.

## Results so far (Nov 19, 2026)

Both runs use the 300 s fallback `BUFFER_S` (no onset labels yet). The same code and settings; only the split differs.

| Run | Split | Test acc | Test F1 | Fires detected | Fires with a false alarm before ignition |
|---|---|---|---|---|---|
| `v0_buf300` | v0 | 65.5% | 0.620 | 64 / 79 | 44 / 79 |
| `v1_buf300` | v1 | 67.7% | 0.662 | 71 / 79 | 46 / 79 |

The v0 and v1 test sets hold different fires, so the two rows are not a model comparison. From here on compare runs on the v1 test set only. The model overfits early (best epoch 4 on v1), and time to detection has a 5 min floor because frames from 0 to 300 s after ignition are labeled `ignore`.
