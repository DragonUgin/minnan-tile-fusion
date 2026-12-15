"""识别层 MVP：可选文字说明、DB_HIT/DB_MISS 与入库草稿双签审批。"""
from __future__ import annotations

import io
import uuid

from conftest import unique_image, upload_task
from PIL import Image

APPROVE = "/api/v1/intake-drafts/{draft_id}/approve"
REJECT = "/api/v1/intake-drafts/{draft_id}/reject"
DETAIL = "/api/v1/intake-drafts/{draft_id}"


def _flat_png(value: int = 127, size=(160, 160)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (value, value, value)).save(buffer, format="PNG")
    return buffer.getvalue()


def _miss_upload(api, *, description: str | None = None) -> dict:
    """纯色图无有效描述子 -> 空候选 -> DB_MISS，并应生成待入库草稿。"""
    content = unique_image(_flat_png(), seed=uuid.uuid4().hex)
    response = upload_task(
        api,
        "user",
        content,
        filename=f"flat-{uuid.uuid4().hex}.png",
        description=description,
    )
    assert response.status_code == 201, response.text
    return response.json()["data"]


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, response.text
    return body["error"]


def test_upload_description_roundtrip_and_db_miss_creates_draft(api):
    data = _miss_upload(api, description="  这是象形的花砖  ")

    assert data["match_decision"] == "DB_MISS"
    assert data["intake_description"] == "这是象形的花砖"
    assert data["intake_draft_id"]
    assert data["intake_draft_status"] == "pending"

    detail = api.get("user", f"/api/v1/tasks/{data['task_id']}").json()["data"]
    assert detail["match_decision"] == "DB_MISS"
    assert detail["intake_draft_id"] == data["intake_draft_id"]

    draft = api.get("reviewer", DETAIL.format(draft_id=data["intake_draft_id"]))
    assert draft.status_code == 200, draft.text
    body = draft.json()["data"]
    assert body["status"] == "pending"
    assert body["intake_description"] == "这是象形的花砖"
    assert body["proposed_name"] == "这是象形的花砖"
    assert body["approvals"]["admin"]["user_id"] is None
    assert body["approvals"]["reviewer"]["user_id"] is None


def test_db_miss_without_description_still_creates_draft(api):
    data = _miss_upload(api)

    assert data["intake_description"] is None
    body = api.get("admin", DETAIL.format(draft_id=data["intake_draft_id"])).json()["data"]
    assert body["status"] == "pending"
    assert body["proposed_name"] is None
    assert body["resulting_pattern_id"] is None


def test_draft_requires_admin_and_reviewer_approval(api, accounts):
    data = _miss_upload(api, description="青绿色几何砖，中心对称")
    draft_id = data["intake_draft_id"]
    code = f"draft-{uuid.uuid4().hex[:6]}"

    denied = api.get("user", DETAIL.format(draft_id=draft_id))
    assert denied.status_code == 403
    assert _error(denied)["code"] == "FORBIDDEN"

    first = api.post(
        "reviewer",
        APPROVE.format(draft_id=draft_id),
        json={"proposed_code": code},
    )
    assert first.status_code == 200, first.text
    body = first.json()["data"]
    assert body["status"] == "pending"
    assert body["approvals"]["reviewer"]["user_id"] == accounts["reviewer"]["id"]
    assert body["approvals"]["admin"]["user_id"] is None
    assert body["resulting_pattern_id"] is None

    repeated = api.post("reviewer", APPROVE.format(draft_id=draft_id), json={})
    assert repeated.status_code == 409
    assert _error(repeated)["code"] == "DRAFT_ALREADY_APPROVED"

    final = api.post(
        "admin",
        APPROVE.format(draft_id=draft_id),
        json={"proposed_name": "青绿几何砖", "description": "双签批准后的图案描述"},
    )
    assert final.status_code == 200, final.text
    approved = final.json()["data"]
    assert approved["status"] == "approved"
    assert approved["approvals"]["admin"]["user_id"] == accounts["admin"]["id"]
    assert approved["resulting_pattern_id"]
    assert approved["decided_at"]

    pattern = api.get(
        "admin", f"/api/v1/patterns/{approved['resulting_pattern_id']}"
    ).json()["data"]
    assert pattern["code"] == code.upper()
    assert pattern["name"] == "青绿几何砖"
    assert pattern["description"] == "双签批准后的图案描述"

    after = api.post("admin", APPROVE.format(draft_id=draft_id), json={})
    assert after.status_code == 409
    assert _error(after)["code"] == "DRAFT_NOT_PENDING"


def test_reject_blocks_materialization(api):
    data = _miss_upload(api, description="重复纹样候选")
    draft_id = data["intake_draft_id"]

    rejected = api.post(
        "reviewer", REJECT.format(draft_id=draft_id), json={"reason": "与既有纹样重复"}
    )
    assert rejected.status_code == 200, rejected.text
    body = rejected.json()["data"]
    assert body["status"] == "rejected"
    assert body["decision_note"] == "与既有纹样重复"

    approve_after = api.post("admin", APPROVE.format(draft_id=draft_id), json={})
    assert approve_after.status_code == 409
    assert _error(approve_after)["code"] == "DRAFT_NOT_PENDING"


def test_list_drafts_filters_by_status(api):
    data = _miss_upload(api, description="列表筛选测试")
    listing = api.get("admin", "/api/v1/intake-drafts", params={"status": "pending"})
    assert listing.status_code == 200, listing.text
    items = listing.json()["data"]["items"]
    assert any(item["draft_id"] == data["intake_draft_id"] for item in items)
    assert all(item["status"] == "pending" for item in items)


def test_description_length_is_guarded(api):
    response = upload_task(
        api,
        "user",
        unique_image(_flat_png(), seed=uuid.uuid4().hex),
        description="字" * 2001,
    )
    assert response.status_code == 400
    assert _error(response)["code"] == "VALIDATION_ERROR"


def test_match_decision_db_hit_requires_gate_and_active_pattern():
    from app.db.session import SessionLocal
    from app.models import Pattern
    from app.services import recognition

    code = f"HIT-{uuid.uuid4().hex[:8].upper()}"
    with SessionLocal() as session:
        with session.begin():
            pattern = Pattern(code=code, name="命中纹样", description="演示")
            session.add(pattern)
            session.flush()
            pattern_id = pattern.id

        hit, matched, hit_assessment = recognition._decide_match(
            session,
            [
                {
                    "pattern_id": pattern_id,
                    "gate_passed": True,
                    "rank": 1,
                    "distance": 1.0,
                    "margin": 2.0,
                }
            ],
        )
        assert hit == "DB_HIT"
        assert matched["code"] == code
        assert matched["display_image_url"].endswith(
            f"/patterns/{pattern_id}/reference-image"
        )
        assert hit_assessment["level"] == "match"

        miss_no_gate, matched_none, gate_assessment = recognition._decide_match(
            session, [{"pattern_id": pattern_id, "gate_passed": False, "rank": 1}]
        )
        assert miss_no_gate == "DB_MISS"
        assert matched_none is None
        assert gate_assessment["level"] in {"candidate", "novel"}

        empty, empty_matched, empty_assessment = recognition._decide_match(session, [])
        assert empty == "DB_MISS"
        assert empty_matched is None
        assert empty_assessment["level"] == "novel"

def test_colorway_decision_covers_single_same_and_uncertain():
    from app.db.session import SessionLocal
    from app.models import Pattern
    from app.services import recognition

    prefix = f"CW{uuid.uuid4().hex[:6].upper()}"
    solo_code = f"SOLO{uuid.uuid4().hex[:6].upper()}-1"
    with SessionLocal() as session:
        with session.begin():
            session.add(Pattern(code=f"{prefix}-1", name="配色测试 1"))
            session.add(Pattern(code=f"{prefix}-2", name="配色测试 2"))
            session.add(Pattern(code=solo_code, name="单配色"))

        same_rows = [
            {"rank": 1, "evidence_json": {"pattern_code": f"{prefix}-1", "color_similarity": 0.93}},
            {"rank": 2, "evidence_json": {"pattern_code": f"{prefix}-2", "color_similarity": 0.61}},
        ]
        same = recognition._decide_colorway(session, same_rows)
        assert same["status"] == "same"
        assert same["top_code"] == f"{prefix}-1"

        close_rows = [
            {"rank": 1, "evidence_json": {"pattern_code": f"{prefix}-1", "color_similarity": 0.80}},
            {"rank": 2, "evidence_json": {"pattern_code": f"{prefix}-2", "color_similarity": 0.78}},
        ]
        assert recognition._decide_colorway(session, close_rows)["status"] == "uncertain"

        single_rows = [{"rank": 1, "evidence_json": {"pattern_code": solo_code}}]
        assert recognition._decide_colorway(session, single_rows)["status"] == "single"
        assert recognition._decide_colorway(session, []) is None
# --------------------------------------------------- 双通道融合（v2，2026-12-02）

def test_only_b_hit_is_db_hit_without_draft(api, monkeypatch):
    """只有结构指纹通道命中也应判 DB_HIT，且不新建入库草稿（改之前被判 DB_MISS）。"""
    from app.services import channel_b as channel_b_adapter
    from app.services import recognition as recognition_service

    kuan = "9%02d" % (uuid.uuid4().int % 90 + 10)          # 910-999，避开真实款号
    created = api.post(
        "admin",
        "/api/v1/patterns",
        json={"code": f"{kuan}-1", "name": "结构指纹测试款", "description": "融合 v2 测试"},
    )
    assert created.status_code == 201, created.text

    monkeypatch.setattr(
        channel_b_adapter,
        "identify",
        lambda *args, **kwargs: {
            "available": True,
            "decision": "match",
            "pattern_id": kuan,
            "structure": 0.71,
            "elapsed_ms": 1.0,
        },
        raising=True,
    )
    # 确认 recognition 模块用的是同一个对象（它 import 的是模块而非函数）
    assert recognition_service.channel_b_adapter is channel_b_adapter

    data = _miss_upload(api)                                # 纯色图：主通道无描述子
    assert data["match_decision"] == "DB_HIT", data
    assert data["intake_draft_id"] is None, data
    assert data["matched_pattern"]["code"] == f"{kuan}-1"


def test_both_channels_miss_still_creates_draft(api, monkeypatch):
    """两路都不命中时保持原行为：DB_MISS + 一条待入库草稿。"""
    from app.services import channel_b as channel_b_adapter

    monkeypatch.setattr(
        channel_b_adapter,
        "identify",
        lambda *args, **kwargs: {
            "available": True,
            "decision": "novel",
            "pattern_id": None,
            "structure": 0.21,
            "elapsed_ms": 1.0,
        },
        raising=True,
    )
    data = _miss_upload(api)
    assert data["match_decision"] == "DB_MISS", data
    assert data["intake_draft_id"] is not None
