# Models

**Owner:** R3 — Diego  
**Status:** One trained model, the v1 baseline (Dec 2026).

Trained smoke-detection models, one folder per version:

```
ml/models/<model-type>/<version>/
    model.pt        weights (checkpoint dict with "model", "epoch", "args")
    metrics.json    validation and test results
    history.csv     per-epoch training history
    README.md       model card
```

`<model-type>` is the architecture (for example `mobilenetv3-small`) and `<version>` is the training run it came from. The inference service loads `ml/models/<EMBERFLOW_MODEL>/model.pt` and reports `model_version` as the folder path with `/` replaced by `-`.

## Models

| Folder | Notes |
|---|---|
| `mobilenetv3-small/v1_buf300` | MobileNetV3-Small baseline, split v1, 300 s buffer. Test F1 0.662, 71 of 79 fires detected |

`model.pt` files here are tracked in Git (a `.gitignore` exception for `ml/models/**/model.pt`); other weight files stay ignored. Training runs in `ml/training/runs/` are not tracked, so copy a run's `best.pt`, `metrics.json` and `history.csv` here to publish it.
