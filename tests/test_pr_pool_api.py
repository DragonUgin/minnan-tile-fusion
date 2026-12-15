from __future__ import annotations

import uuid

from conftest import unique_image


def _content(image_factory, published_model) -> bytes:
    label = published_model["labels"][0]
    return unique_image(image_factory(label, "normal"), seed=uuid.uuid4().hex)


def test_user_feedback_enters_pr_pool_and_admin_reviews(
    api, image_factory, published_model
):
    response = api.post(
        "user",
        "/api/v1/tasks",
        files={"file": ("tile.png", _content(image_factory, published_model), "image/png")},
        headers={"Idempotency-Key": f"pr-{uuid.uuid4().hex}"},
    )
    assert response.status_code == 201, response.text
    task_id = response.json()["data"]["task_id"]

    feedback = api.post(
        "user",
        "/api/v1/pr-pool",
        json={
            "task_id": task_id,
            "candidate_pattern_id": None,
            "match_level": "none",
            "user_label": "not_in_library",
        },
    )
    assert feedback.status_code == 201, feedback.text
    item_id = feedback.json()["data"]["id"]

    listing = api.get("admin", "/api/v1/pr-pool?status=pending&page=1&page_size=20")
    assert listing.status_code == 200, listing.text
    ids = [item["id"] for item in listing.json()["data"]["items"]]
    assert item_id in ids

    review = api.post(
        "admin",
        f"/api/v1/pr-pool/{item_id}/review",
        json={"status": "accepted", "note": "测试采纳"},
    )
    assert review.status_code == 200, review.text
    assert review.json()["data"]["status"] == "accepted"