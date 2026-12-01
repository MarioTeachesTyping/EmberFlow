"""Checks for the inference service. Run from the repo root:

    .venv\\Scripts\\python -m pytest ml\\inference -q

Needs ml/models/mobilenetv3-small/v1_buf300/model.pt, test_predictions.csv from
ml/training/runs/v1_buf300, the FIgLib frames and ml/inference/demo_frames.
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
from train_baseline import RUNS, FrameDataset

REPO_ROOT = Path(__file__).resolve().parents[2]
TEST_PREDICTIONS = RUNS / "v1_buf300" / "test_predictions.csv"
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


def test_loads_the_default_model_from_ml_models():
    """With no EMBERFLOW_MODEL set, the service serves ml/models/mobilenetv3-small/v1_buf300."""
    assert service.MODEL_NAME == "mobilenetv3-small/v1_buf300"
    assert service.MODEL_VERSION == "mobilenetv3-small-v1_buf300"
    assert (service.MODELS_DIR / service.MODEL_NAME / "model.pt").is_file()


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


def test_demo_fires_in_playback_order():
    """/demo/fires lists the 3 working fires, then the broken one, without frame arrays."""
    fires = client.get("/demo/fires").json()
    assert [fire["id"] for fire in fires] == [
        "20161113_FIRE_bm-w-mobo-c",
        "20180612_FIRE_rm-w-mobo-c",
        "20220210-EmeraldFire-stgo-w-mobo-c",
        "20160619_FIRE_om-e-mobo-c",
    ]
    assert [fire["kind"] for fire in fires] == ["working", "working", "working", "broken"]
    assert [fire["night"] for fire in fires] == [False, False, True, False]
    for fire in fires:
        assert "frames" not in fire
        assert fire["frame_count"] == 81
        assert fire["first_after_ignition_index"] == 40


def test_demo_frames_for_one_fire():
    """A fire's frames come back in time order with URLs under /demo/frames."""
    fire_id = "20161113_FIRE_bm-w-mobo-c"
    frames = client.get(f"/demo/fires/{fire_id}/frames").json()
    assert [frame["index"] for frame in frames] == list(range(81))
    offsets = [frame["offset_s"] for frame in frames]
    assert offsets == sorted(offsets)
    assert offsets[0] == -2400 and offsets[40] == 0 and offsets[-1] == 2400
    assert all(frame["url"].startswith(f"/demo/frames/{fire_id}/") for frame in frames)


def test_demo_frames_unknown_fire():
    """An unknown fire id gets a 404."""
    response = client.get("/demo/fires/no-such-fire/frames")
    assert response.status_code == 404
    assert "unknown demo fire" in response.json()["detail"]


def test_demo_frame_url_serves_a_jpeg():
    """A frame URL from the frames list returns the JPEG, and /predict accepts it."""
    url = client.get("/demo/fires/20160619_FIRE_om-e-mobo-c/frames").json()[0]["url"]
    response = client.get(url)
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    scored = client.post("/predict", files={"image": ("frame.jpg", response.content, "image/jpeg")})
    assert scored.status_code == 200


def test_root_redirects_to_docs():
    """The bare address redirects to the interactive docs."""
    response = client.get("/", follow_redirects=False)
    assert response.status_code in (307, 302)
    assert response.headers["location"] == "/docs"


def test_demo_page_or_clear_404():
    """/demo serves demo_ui/index.html when it exists, and otherwise says it is missing."""
    response = client.get("/demo")
    if service.DEMO_PAGE.is_file():
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/html")
    else:
        assert response.status_code == 404
        assert "demo_ui/index.html" in response.json()["detail"]
