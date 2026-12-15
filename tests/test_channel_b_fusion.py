"""双通道融合规则（v2）：任一路点头即命中，两路一致才免二次确认。

2026-12-02 变更：原规则"两路都必须点头"把 28/69 张两路同款的结果降级成不命中，
实测自动命中率仅 37.7%；放宽后 88.4%，精度 98.4%，且仍进人工复核。
"""
from __future__ import annotations

from app.services import channel_b


def _b(decision: str = "match", pattern_id: str = "048", available: bool = True) -> dict:
    return {"available": available, "decision": decision, "pattern_id": pattern_id}


# ------------------------------------------------------------------ 命中/不命中

def test_agreement_requires_same_kuan() -> None:
    fusion = channel_b.fuse(True, "048-1", _b())
    assert fusion["hit"] is True
    assert fusion["agreement"] is True
    assert fusion["needs_confirm"] is False
    assert fusion["level"] == "agreement"
    assert fusion["same_kuan"] is True


def test_only_a_is_hit_but_needs_confirm() -> None:
    """主通道过门控、B 判候选：命中，但标"请确认"（旧规则判不命中）。"""
    fusion = channel_b.fuse(True, "048-1", _b(decision="candidate"))
    assert fusion["hit"] is True
    assert fusion["needs_confirm"] is True
    assert fusion["level"] == "only_a"
    assert fusion["agreement"] is False


def test_only_b_is_hit_and_colorway_unresolved() -> None:
    """只有 B 命中：命中，但 B 只给款号，配色要回查。"""
    fusion = channel_b.fuse(False, None, _b())
    assert fusion["hit"] is True
    assert fusion["needs_confirm"] is True
    assert fusion["colorway_unresolved"] is True
    assert fusion["level"] == "only_b"


def test_conflict_is_hit_but_flagged() -> None:
    fusion = channel_b.fuse(True, "048-1", _b(pattern_id="049"))
    assert fusion["hit"] is True
    assert fusion["needs_confirm"] is True
    assert fusion["agreement"] is False
    assert fusion["same_kuan"] is False
    assert fusion["level"] == "conflict"


def test_both_miss_is_not_hit() -> None:
    fusion = channel_b.fuse(False, None, _b(decision="novel"))
    assert fusion["hit"] is False
    assert fusion["needs_confirm"] is False
    assert fusion["level"] == "both_miss"


# ------------------------------------------------------------------ 降级

def test_unavailable_channel_b_degrades_to_channel_a() -> None:
    fusion = channel_b.fuse(True, "048-1", {"available": False, "error": "package_missing"})
    assert fusion["hit"] is True  # 单通道 A 仍然命中
    assert fusion["level"] == "only_a"
    assert fusion["channel_b_available"] is False


def test_unavailable_channel_b_and_miss_is_not_hit() -> None:
    fusion = channel_b.fuse(False, None, {"available": False, "error": "package_missing"})
    assert fusion["hit"] is False
    assert fusion["level"] == "channel_b_unavailable"


# ------------------------------------------------------------------ 文案

def test_reasons_are_readable() -> None:
    assert "一致" in channel_b.fusion_reason({"level": "agreement"}, _b())
    conflict = channel_b.fusion_reason(
        {"level": "conflict", "channel_a_kuan": "048", "channel_b_kuan": "049"}, _b()
    )
    assert "不一致" in conflict
    only_b = channel_b.fusion_reason({"level": "only_b", "channel_b_kuan": "048"}, _b())
    assert "请确认" in only_b
    only_a = channel_b.fusion_reason(
        {"level": "only_a", "channel_a_kuan": "048"}, _b(decision="candidate")
    )
    assert "请确认" in only_a
    both = channel_b.fusion_reason({"level": "both_miss"}, _b(decision="novel"))
    assert "新纹样" in both
    down = channel_b.fusion_reason({"level": "channel_b_unavailable"}, {})
    assert "不可用" in down


def test_disabled_adapter_is_unavailable(monkeypatch) -> None:
    monkeypatch.setenv("APP_CHANNEL_B_ENABLED", "false")
    assert channel_b.status()["available"] is False
    assert channel_b.identify(b"not-an-image")["available"] is False
