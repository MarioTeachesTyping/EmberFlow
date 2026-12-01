"""Smoke detection API: send one camera frame, get back a detection payload.

    .venv\\Scripts\\python -m uvicorn service:app --app-dir ml\\inference --port 8000

GET /health says whether the model is loaded. POST /predict takes a JPEG or PNG and returns
the five payload fields from docs/api/contracts.md section 3.2. EMBERFLOW_RUN picks the
training run (default v1_buf300) and EMBERFLOW_DEVICE picks cpu or cuda (default cpu).
"""
from __future__ import annotations

import io
import os
import sys
import time
from pathlib import Path
from typing import Annotated, Literal

import torch
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel, Field
from torchvision import transforms

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))
from train_baseline import (
    IMAGENET_MEAN,
    IMAGENET_STD,
    RUNS,
    SMOKE_THRESHOLD,
    build_model,
)

RUN = os.environ.get("EMBERFLOW_RUN", "v1_buf300")
DEVICE = torch.device(os.environ.get("EMBERFLOW_DEVICE", "cpu"))
MODEL_VERSION = f"mobilenetv3-small-{RUN}"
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


def load_model(run: str, device: torch.device) -> tuple[torch.nn.Module, int]:
    """Load runs/<run>/best.pt and return the model in eval mode plus its input size."""
    checkpoint = torch.load(RUNS / run / "best.pt", map_location=device)
    model = build_model()
    model.load_state_dict(checkpoint["model"])
    return model.to(device).eval(), int(checkpoint["args"]["size"])


def make_transform(size: int) -> transforms.Compose:
    """The same resize and normalization the model saw on val and test frames."""
    return transforms.Compose([
        transforms.Resize((size, size)),
        transforms.ToTensor(),
        transforms.Normalize(IMAGENET_MEAN, IMAGENET_STD),
    ])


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


MODEL, INPUT_SIZE = load_model(RUN, DEVICE)
TRANSFORM = make_transform(INPUT_SIZE)
app = FastAPI(title="EmberFlow smoke detection", version=MODEL_VERSION)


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
