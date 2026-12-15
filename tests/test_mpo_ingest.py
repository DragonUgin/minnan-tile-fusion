from __future__ import annotations

import io
import uuid

from app.algorithms.preprocessing import normalize_upload_image
from PIL import Image


def _mpo() -> bytes:
    first = Image.new("RGB", (192, 192), (220, 80, 70))
    second = Image.new("RGB", (192, 192), (70, 90, 220))
    buffer = io.BytesIO()
    first.save(
        buffer,
        format="MPO",
        save_all=True,
        append_images=[second],
        quality=88,
    )
    return buffer.getvalue()


def test_mpo_is_converted_to_single_frame_jpeg():
    normalized, meta = normalize_upload_image(_mpo())
    assert meta["source_format"] == "MPO"
    assert meta["source_frames"] == 2
    assert meta["converted"] is True
    with Image.open(io.BytesIO(normalized)) as image:
        assert image.format == "JPEG"
        assert getattr(image, "n_frames", 1) == 1
        assert image.size == (192, 192)


def test_api_accepts_mpo_after_ingest_conversion(api, published_model):
    response = api.post(
        "user",
        "/api/v1/tasks",
        files={"file": ("wechat.jpg", _mpo(), "image/jpeg")},
        data={"clean_mode": "none"},
        headers={"Idempotency-Key": f"mpo-{uuid.uuid4().hex}"},
    )
    assert response.status_code == 201, response.text