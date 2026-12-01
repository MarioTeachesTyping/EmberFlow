"""Smoke detection API: send one camera frame, get back a detection payload.

    .venv\\Scripts\\python -m uvicorn service:app --app-dir ml\\inference --port 8000

GET /health says whether the model is loaded. POST /predict takes a JPEG or PNG and returns
the five payload fields from docs/api/contracts.md section 3.2. The /demo routes list and serve
the demo fires' frames. EMBERFLOW_MODEL picks the model under ml/models (default
mobilenetv3-small/v1_buf300) and EMBERFLOW_DEVICE picks cpu or cuda (default cpu).
"""

from __future__ import annotations

import io
import json
import os
import sys
import time
from pathlib import Path
from typing import Annotated, Literal

import torch
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from torchvision import transforms

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))
from train_baseline import (
    IMAGENET_MEAN,
    IMAGENET_STD,
    SMOKE_THRESHOLD,
    build_model,
)

INFERENCE_DIR = Path(__file__).resolve().parent
MODELS_DIR = INFERENCE_DIR.parent / "models"
DEMO_FRAMES = INFERENCE_DIR / "demo_frames"
DEMO_PAGE = INFERENCE_DIR / "demo_ui" / "index.html"
MODEL_NAME = os.environ.get("EMBERFLOW_MODEL", "mobilenetv3-small/v1_buf300").strip("/")
DEVICE = torch.device(os.environ.get("EMBERFLOW_DEVICE", "cpu"))
MODEL_VERSION = MODEL_NAME.replace("/", "-")
MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class Detection(BaseModel):
    """The detection payload, field for field as in the contract."""

    prediction: Literal["smoke", "no_smoke"]
    confidence: float = Field(ge=0, le=1)
    model_version: str
    inference_latency_ms: float = Field(ge=0)
    snapshot_ref: str | None = None


class Health(BaseModel):
    """Whether the service is ready, and which model it is running."""

    status: Literal["ok"]
    model_version: str
    device: str


class DemoFire(BaseModel):
    """One demo fire, without its frame list."""

    id: str
    title: str
    kind: Literal["working", "broken"]
    night: bool
    frame_count: int
    first_after_ignition_index: int | None


class DemoFrame(BaseModel):
    """One frame of a demo fire and the URL that serves it."""

    index: int
    offset_s: int
    url: str


def load_model(name: str, device: torch.device) -> tuple[torch.nn.Module, int]:
    """Load ml/models/<name>/model.pt and return the model in eval mode plus its input size."""
    checkpoint = torch.load(MODELS_DIR / name / "model.pt", map_location=device)
    model = build_model(pretrained=False)
    model.load_state_dict(checkpoint["model"])
    return model.to(device).eval(), int(checkpoint["args"]["size"])


def make_transform(size: int) -> transforms.Compose:
    """The same resize and normalization the model saw on val and test frames."""
    return transforms.Compose(
        [
            transforms.Resize((size, size)),
            transforms.ToTensor(),
            transforms.Normalize(IMAGENET_MEAN, IMAGENET_STD),
        ]
    )


def read_image(data: bytes, size: int) -> Image.Image:
    """Decode an uploaded frame to RGB, or raise 400 if it isn't an image."""
    try:
        image = Image.open(io.BytesIO(data))
        image.draft("RGB", (size * 2, size * 2))
        return image.convert("RGB")
    except (UnidentifiedImageError, OSError) as error:
        raise HTTPException(400, f"not a readable image: {error}") from error


@torch.no_grad()
def smoke_probability(image: Image.Image) -> float:
    """Run the model on one frame and return the probability of smoke (0 to 1)."""
    batch = TRANSFORM(image).unsqueeze(0).to(DEVICE)
    return float(torch.sigmoid(MODEL(batch)).item())


def to_detection(probability: float, latency_ms: float, snapshot_ref: str | None) -> Detection:
    """Turn a smoke probability into the payload. Confidence is the smoke probability itself."""
    return Detection(
        prediction="smoke" if probability >= SMOKE_THRESHOLD else "no_smoke",
        confidence=round(probability, 4),
        model_version=MODEL_VERSION,
        inference_latency_ms=round(latency_ms, 1),
        snapshot_ref=snapshot_ref,
    )


def load_demo_fires() -> list[dict]:
    """Read demo_frames/fires.json, or raise 404 if the demo frames were never built."""
    fires_file = DEMO_FRAMES / "fires.json"
    if not fires_file.is_file():
        raise HTTPException(404, "no demo frames: run ml/inference/make_demo_frames.py")
    return json.loads(fires_file.read_text())


def first_after_ignition(frames: list[dict]) -> int | None:
    """Index of the first frame at or after ignition (offset_s >= 0), or None if there is none."""
    return next((index for index, frame in enumerate(frames) if frame["offset_s"] >= 0), None)


MODEL, INPUT_SIZE = load_model(MODEL_NAME, DEVICE)
TRANSFORM = make_transform(INPUT_SIZE)
app = FastAPI(title="EmberFlow smoke detection", version=MODEL_VERSION)
app.mount("/demo/frames", StaticFiles(directory=DEMO_FRAMES, check_dir=False), name="demo-frames")


@app.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    """Send the bare address to the interactive docs."""
    return RedirectResponse("/docs")


@app.get("/health")
def health() -> Health:
    """Ready check for the station: the model is loaded once at startup."""
    return Health(status="ok", model_version=MODEL_VERSION, device=str(DEVICE))


@app.post("/predict")
async def predict(
    image: Annotated[UploadFile, File()],
    snapshot_ref: Annotated[str | None, Form()] = None,
) -> Detection:
    """Classify one uploaded frame. Latency covers decoding, preprocessing and the model."""
    data = await image.read(MAX_UPLOAD_BYTES + 1)
    if not data:
        raise HTTPException(400, "empty upload")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "image is larger than 20 MB")
    started = time.perf_counter()
    probability = smoke_probability(read_image(data, INPUT_SIZE))
    return to_detection(probability, (time.perf_counter() - started) * 1000, snapshot_ref)


@app.get("/demo", include_in_schema=False)
def demo_page() -> FileResponse:
    """The demo page from demo_ui/index.html, or 404 if it isn't there."""
    if not DEMO_PAGE.is_file():
        raise HTTPException(404, "demo page not found: ml/inference/demo_ui/index.html is missing")
    return FileResponse(DEMO_PAGE)


@app.get("/demo/fires")
def demo_fires() -> list[DemoFire]:
    """The demo fires in playback order, with frame counts but not the frames."""
    return [
        DemoFire(
            **{key: value for key, value in fire.items() if key != "frames"},
            frame_count=len(fire["frames"]),
            first_after_ignition_index=first_after_ignition(fire["frames"]),
        )
        for fire in load_demo_fires()
    ]


@app.get("/demo/fires/{fire_id}/frames")
def demo_fire_frames(fire_id: str) -> list[DemoFrame]:
    """One demo fire's frames in time order, each with the URL that serves it."""
    fire = next((fire for fire in load_demo_fires() if fire["id"] == fire_id), None)
    if fire is None:
        raise HTTPException(404, f"unknown demo fire: {fire_id}")
    return [
        DemoFrame(
            index=index, offset_s=frame["offset_s"], url=f"/demo/frames/{fire_id}/{frame['file']}"
        )
        for index, frame in enumerate(fire["frames"])
    ]
