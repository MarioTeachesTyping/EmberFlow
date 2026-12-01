"""Checks for the inference service. Run from the repo root:

    .venv\\Scripts\\python -m pytest ml\\inference -q

Needs ml/training/runs/v1_buf300 (best.pt and test_predictions.csv) and the FIgLib frames.
"""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest
import torch
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent))
import service
from train_baseline import FrameDataset

REPO_ROOT = Path(__file__).resolve().parents[2]
TEST_PREDICTIONS = service.RUNS / service.RUN / "test_predictions.csv"
DETECTION_FIXTURE = REPO_ROOT / "testing" / "fixtures" / "contracts" / "valid" / "detection.json"

client = TestClient(service.app)


def sample_frames(count: int = 6) -> pd.DataFrame:
    """A few test-split frames with the probability training saved for them, smoke and no smoke."""
    predictions = pd.read_csv(TEST_PREDICTIONS)
    smoke = predictions[predictions["prob"] >= 0.5].sample(count // 2, random_state=0)
    clear = predictions[predictions["prob"] < 0.5].sample(count // 2, random_state=0)
    return pd.concat([smoke, clear])


def post_frame(path: Path, **form) -> dict:
    """POST one frame to /predict and return the JSON body."""
    with open(path, "rb") as image:
        response = client.post("/predict", files={"image": (path.name, image, "image/jpeg")},
                               data=form)
    assert response.status_code == 200, response.text
    return response.json()


def test_health():
    """/health answers ok with the model version."""
    body = client.get("/health").json()
    assert body == {"status": "ok", "model_version": service.MODEL_VERSION, "device": "cpu"}


def test_payload_has_the_contract_fields():
    """The response has exactly the payload fields of the contract's example detection."""
    expected = set(json.loads(DETECTION_FIXTURE.read_text())["payload"])
    frame = REPO_ROOT / sample_frames(2)["path"].iloc[0]
    body = post_frame(frame, snapshot_ref="snap-001")
    assert set(body) == expected
    assert body["snapshot_ref"] == "snap-001"
    assert 0 <= body["confidence"] <= 1
    assert body["prediction"] == ("smoke" if body["confidence"] >= 0.5 else "no_smoke")
    assert body["inference_latency_ms"] > 0


def reference_probabilities(frames: pd.DataFrame) -> list[float]:
    """Smoke probabilities from the training code's own FrameDataset, in full precision."""
    dataset = FrameDataset(frames.assign(smoke=0), service.INPUT_SIZE, train=False)
    with torch.no_grad():
        batch = torch.stack([dataset[index][0] for index in range(len(dataset))])
        return torch.sigmoid(service.MODEL(batch.to(service.DEVICE))).squeeze(1).tolist()


def test_matches_the_training_preprocessing():
    """The API scores frames exactly like the training code, so nothing is lost in serving."""
    frames = sample_frames()
    for path, expected in zip(frames["path"], reference_probabilities(frames), strict=True):
        body = post_frame(REPO_ROOT / path)
        assert body["confidence"] == pytest.approx(expected, abs=1e-3), path


def test_rejects_a_file_that_is_not_an_image():
    """A non-image upload gets a 400 with a reason, not a crash."""
    response = client.post("/predict", files={"image": ("notes.txt", b"not a jpeg", "text/plain")})
    assert response.status_code == 400
    assert "not a readable image" in response.json()["detail"]


def test_rejects_an_empty_upload():
    """An empty file gets a 400."""
    response = client.post("/predict", files={"image": ("empty.jpg", b"", "image/jpeg")})
    assert response.status_code == 400
