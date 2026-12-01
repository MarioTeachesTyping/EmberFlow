# Inference

**Owner:** R3 — Diego  
**Status:** FastAPI service working with the v1 baseline (Dec 2026). ONNX export and the Pi 5 benchmark are next.

A small HTTP service the edge agent can call: send one camera frame, get back the `detection` payload from `docs/api/contracts.md` section 3.2.

## Setup

On top of the EDA and training requirements:

```
.venv\Scripts\python -m pip install -r ml/inference/requirements.txt
```

It loads `ml/models/<EMBERFLOW_MODEL>/model.pt` (see `ml/models/README.md`).

## Run

```
.venv\Scripts\python -m uvicorn service:app --app-dir ml\inference --port 8000
```

| Setting | Default | Meaning |
|---|---|---|
| `EMBERFLOW_MODEL` | `mobilenetv3-small/v1_buf300` | Which folder under `ml/models` to serve. `model_version` is this path with `/` replaced by `-` |
| `EMBERFLOW_DEVICE` | `cpu` | `cpu` (like the Pi) or `cuda` |

Interactive docs are at `http://localhost:8000/docs` (`/` redirects there).

## Endpoints

| Method | Path | What it does |
|---|---|---|
| `GET` | `/health` | `{"status": "ok", "model_version": ..., "device": ...}` once the model is loaded |
| `POST` | `/predict` | Multipart form: `image` (JPEG or PNG) and optional `snapshot_ref`. Returns the detection payload |
| `GET` | `/demo` | The demo page, `demo_ui/index.html` (404 if it isn't there) |
| `GET` | `/demo/fires` | Demo fires in playback order: `id`, `title`, `kind` (`working` or `broken`), `night`, `frame_count`, `first_after_ignition_index` |
| `GET` | `/demo/fires/{fire_id}/frames` | That fire's frames in time order: `index`, `offset_s` (seconds from ignition), `url`. 404 for an unknown fire |
| `GET` | `/demo/frames/{fire_id}/{file}` | One demo frame (JPEG) |

Example response:

```json
{"prediction": "no_smoke", "confidence": 0.1627, "model_version": "mobilenetv3-small-v1_buf300",
 "inference_latency_ms": 24.3, "snapshot_ref": "1644496950_+02160.jpg"}
```

- `confidence` is the smoke probability, 0 to 1.
- `prediction` is `smoke` when that probability is 0.5 or more.
- `inference_latency_ms` covers decoding, preprocessing and the model, not the network.

Errors: `400` for an empty or unreadable image, `413` over 20 MB, `422` if the `image` field is missing.

## Demo

`demo_frames/` holds every frame of 4 test-split fires (81 each, 40 min before to 40 min after ignition), resized to 960 px wide, and `fires.json` lists them in playback order. Rebuild it with:

```
.venv\Scripts\python ml\inference\make_demo_frames.py
```

| Fire | Title | What the model does (fp32, CPU) |
|---|---|---|
| `20161113_FIRE_bm-w-mobo-c` | Day fire 1 | No alarm before ignition, smoke from +3 min |
| `20180612_FIRE_rm-w-mobo-c` | Day fire 2 | No alarm before ignition, smoke from +5 min |
| `20220210-EmeraldFire-stgo-w-mobo-c` | Night fire | No alarm before ignition, smoke from +1 min |
| `20160619_FIRE_om-e-mobo-c` | False alarm example | Flags smoke on 39 of 40 frames before ignition |

The page at `/demo` plays a fire by fetching each frame's `url` and posting it to `/predict`. At 640 px the night fire picked up 3 false alarms before ignition, so the frames are kept at 960 px, which scores like the originals.

## Tests

```
.venv\Scripts\python -m pytest ml\inference -q
```

They check `/health`, that the response has exactly the contract's payload fields, that the API scores frames the same as the training code, that bad uploads get a 400, and the demo endpoints.

## Measured (desktop CPU, Dec 1 2026)

30 test frames: median `inference_latency_ms` 20 ms, max 38 ms. The Pi 5 will be slower; that benchmark is still to do.

## Still to agree with R2

- Whether the station sends `no_smoke` results at all.
- Frame size, encoding and where preprocessing runs (this service does it).
