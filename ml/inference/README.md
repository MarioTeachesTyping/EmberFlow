# Inference

**Owner:** R3 — Diego  
**Status:** FastAPI service working with the v1 baseline (Dec 2026). ONNX export and the Pi 5 benchmark are next.

A small HTTP service the edge agent can call: send one camera frame, get back the `detection` payload from `docs/api/contracts.md` section 3.2.

## Setup

On top of the EDA and training requirements:

```
.venv\Scripts\python -m pip install -r ml/inference/requirements.txt
```

It loads `ml/training/runs/<run>/best.pt`, so a training run has to exist on the machine (weights are not in Git).

## Run

```
.venv\Scripts\python -m uvicorn service:app --app-dir ml\inference --port 8000
```

| Setting | Default | Meaning |
|---|---|---|
| `EMBERFLOW_RUN` | `v1_buf300` | Which training run's weights to serve |
| `EMBERFLOW_DEVICE` | `cpu` | `cpu` (like the Pi) or `cuda` |

Interactive docs are at `http://localhost:8000/docs`.

## Endpoints

| Method | Path | What it does |
|---|---|---|
| `GET` | `/health` | `{"status": "ok", "model_version": ..., "device": ...}` once the model is loaded |
| `POST` | `/predict` | Multipart form: `image` (JPEG or PNG) and optional `snapshot_ref`. Returns the detection payload |

Example response:

```json
{"prediction": "no_smoke", "confidence": 0.1627, "model_version": "mobilenetv3-small-v1_buf300",
 "inference_latency_ms": 24.3, "snapshot_ref": "1644496950_+02160.jpg"}
```

- `confidence` is the smoke probability, 0 to 1.
- `prediction` is `smoke` when that probability is 0.5 or more.
- `inference_latency_ms` covers decoding, preprocessing and the model, not the network.

Errors: `400` for an empty or unreadable image, `413` over 20 MB, `422` if the `image` field is missing.

## Tests

```
.venv\Scripts\python -m pytest ml\inference -q
```

They check `/health`, that the response has exactly the contract's payload fields, that the API scores frames the same as the training code, and that bad uploads get a 400.

## Measured (desktop CPU, Dec 1 2026)

30 test frames: median `inference_latency_ms` 20 ms, max 38 ms. The Pi 5 will be slower; that benchmark is still to do.

## Still to agree with R2

- Whether the station sends `no_smoke` results at all.
- Frame size, encoding and where preprocessing runs (this service does it).
