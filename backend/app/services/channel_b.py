"""第二识别通道：结构指纹（原「识别层B」已整体并入本项目 vendor 目录）。

融合方式
--------
``tileid`` 包与两个索引（``index`` / ``index_public``）已作为项目内代码
（``backend/app/vendor/``）随包发布，不再依赖任何外部目录或独立进程；
本模块只做“调用 + 字段归一 + 融合判定”，不再有绝对路径默认值。

设计约束
--------
* 只把 ``vendor`` 加入 ``sys.path``，不引入 B 自带的 ``_vendor/numpy``，
  统一使用项目 venv 里的 numpy/Pillow，避免双份 numpy 争用。
* 任何失败（索引缺失、解码失败、内部异常）一律降级为
  ``{"available": False, "error": ...}``，主通道结果不受影响。
* 只读：不写数据库、不改索引、不联网。

环境变量（均可选）
------------------
``APP_CHANNEL_B_ENABLED``  默认随环境：testing 关闭，其余开启
``APP_CHANNEL_B_PACKAGE``  覆盖 vendor 根目录（默认 ``backend/app/vendor``）
``APP_CHANNEL_B_INDEX``    覆盖索引目录（默认 ``<vendor>/index``；对外演示可用 ``index_public``）
"""
from __future__ import annotations

import importlib
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

_LOCK = threading.Lock()
_ENGINE: Any | None = None
_ENGINE_ERROR: str | None = None

# channel_b.py -> backend/app/services；parents[1] 即 backend/app
VENDOR_DIR = Path(__file__).resolve().parents[1] / "vendor"


def _enabled() -> bool:
    raw = os.environ.get("APP_CHANNEL_B_ENABLED")
    if raw is None:
        # 测试环境默认关闭：合成图案与真实库索引对不上，融合只会把 HIT 降级。
        return os.environ.get("APP_ENV", "").strip().lower() != "testing"
    return raw.strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def _package_dir() -> Path:
    return Path(os.environ.get("APP_CHANNEL_B_PACKAGE", str(VENDOR_DIR)))


def _index_dir(package: Path) -> Path:
    configured = os.environ.get("APP_CHANNEL_B_INDEX")
    return Path(configured) if configured else package / "index"


def _engine() -> Any | None:
    """惰性加载 tileid.engine；失败只记一次错误并返回 None。"""
    global _ENGINE, _ENGINE_ERROR
    if _ENGINE is not None or _ENGINE_ERROR is not None:
        return _ENGINE
    with _LOCK:
        if _ENGINE is not None or _ENGINE_ERROR is not None:
            return _ENGINE
        package = _package_dir()
        if not (package / "tileid" / "engine.py").is_file():
            _ENGINE_ERROR = f"package_missing: {package}"
            return None
        index = _index_dir(package)
        if not (index / "templates.npz").is_file():
            _ENGINE_ERROR = f"index_missing: {index}"
            return None
        os.environ.setdefault("TILEID_INDEX", str(index))
        os.environ.setdefault("TILEID_THUMBS", str(index / "thumbs"))
        os.environ.setdefault("TILEID_HOME", str(package))
        if str(package) not in sys.path:
            sys.path.append(str(package))
        try:
            module = importlib.import_module("tileid.engine")
            module.index()  # 触发索引加载，失败在这里暴露
            _ENGINE = module
        except Exception as exc:  # noqa: BLE001
            _ENGINE_ERROR = f"{type(exc).__name__}: {exc}"
            _ENGINE = None
        return _ENGINE


def add_templates(entries: list[tuple[str, str, bytes]]) -> dict[str, Any]:
    """把新样本追加到外挂库 ``extra_templates.npz``，随后热重载索引。

    entries: ``[(款号, 缩略图名(不含扩展名), 图片字节), ...]``
    只写 ``extra_templates.npz`` 与 thumbs，不动官方 ``templates.npz``；
    删掉 extra 文件即可回滚。返回 {"added": n, "total": m, "reloaded": bool}。
    """
    engine = _engine()
    if engine is None:
        return {"added": 0, "total": 0, "reloaded": False, "error": _ENGINE_ERROR or "unavailable"}
    import numpy as np

    index_dir = _index_dir(_package_dir())
    extra_path = index_dir / "extra_templates.npz"
    thumbs = index_dir / "thumbs"
    thumbs.mkdir(parents=True, exist_ok=True)

    core = importlib.import_module("tileid.core")
    patterns: list[str] = []
    files: list[str] = []
    mats: list[Any] = []
    if extra_path.is_file():
        try:
            old = np.load(extra_path, allow_pickle=False)
            patterns = [str(x) for x in old["patterns"]]
            files = [str(x) for x in old["files"]]
            mats = [old["T"].astype(np.float32)[i] for i in range(len(patterns))]
        except Exception:  # noqa: BLE001
            patterns, files, mats = [], [], []

    existing = set(zip(patterns, files, strict=False))
    added = 0
    for kuan, stem, blob in entries:
        if (kuan, f"{stem}.jpg") in existing:
            continue
        try:
            im = core.load_image(blob)
            fp = core.fingerprint(im)
        except Exception:  # noqa: BLE001, S112
            continue
        thumb = im.copy()
        thumb.thumbnail((320, 320))
        thumb.convert("RGB").save(thumbs / f"{stem}.jpg", quality=88)
        patterns.append(kuan)
        files.append(f"{stem}.jpg")
        mats.append(fp.astype(np.float16))
        added += 1

    if added:
        np.savez_compressed(
            extra_path,
            T=np.stack(mats).astype(np.float16),
            patterns=np.array(patterns),
            files=np.array(files),
        )
        engine.reload()
    return {"added": added, "total": len(patterns), "reloaded": bool(added)}


def status() -> dict[str, Any]:
    """当前通道可用性与索引信息，供监控/健康检查读取。"""
    if not _enabled():
        return {"available": False, "error": "disabled"}
    engine = _engine()
    if engine is None:
        return {"available": False, "error": _ENGINE_ERROR or "unavailable"}
    try:
        meta = engine.index_meta()
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    return {
        "available": True,
        "index_version": meta.get("version"),
        "templates": meta.get("n"),
        "rights_mode": meta.get("rights_mode") or "internal",
    }


def identify(image_bytes: bytes, top_k: int = 3) -> dict[str, Any]:
    """跑第二通道。成功返回归一化字段；任何失败返回 available=False 的结构。"""
    if not _enabled():
        return {"available": False, "error": "disabled"}
    engine = _engine()
    if engine is None:
        return {"available": False, "error": _ENGINE_ERROR or "unavailable"}
    started = time.perf_counter()
    try:
        raw = engine.identify_image(image_bytes, top_k=top_k)
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "error": f"{type(exc).__name__}: {exc}"}
    elapsed_ms = round((time.perf_counter() - started) * 1000, 1)
    if not raw.get("ok"):
        return {"available": False, "error": raw.get("error") or "identify_failed"}
    pattern = raw.get("pattern") or {}
    color = raw.get("color") or {}
    return {
        "available": True,
        "decision": raw.get("decision"),
        "pattern_id": pattern.get("id"),
        "structure": pattern.get("structure"),
        "margin": pattern.get("margin"),
        "color_id": color.get("id"),
        "color_status": color.get("status"),
        "reason": raw.get("reason"),
        "index_version": raw.get("index_version"),
        "candidates": [
            {
                "pattern_id": item.get("pattern_id"),
                "structure": item.get("structure"),
                "color_id": item.get("color_id"),
                "color_status": item.get("color_status"),
            }
            for item in (raw.get("candidates") or [])[: top_k]
        ],
        "elapsed_ms": elapsed_ms,
    }


def fuse(
    channel_a_passed: bool,
    channel_a_code: str | None,
    channel_b: dict[str, Any] | None,
) -> dict[str, Any]:
    """融合判定 v2：**任一路点头即命中，两路一致才免二次确认**。

    2026-12-02 变更（原规则为"两路都必须点头"）。
    实测依据：旧库 69 张跨照片里，原规则自动命中只有 26 张（37.7%），
    而其中 28 张"两路其实指着同一款、只是 B 判候选"被降级成了不命中；
    放宽为"任一路点头"后自动命中 54→61 张，精度 98.4%（69 张错 1 张，
    且命中的任务照常进人工复核）。款外实验（整款屏蔽 20 款 / 36 张）
    两路均 0 误收，说明放宽不会把新纹样硬塞进老款。

    返回字段：
    * ``hit``              任一路点头 → 本次判命中（DB_HIT）
    * ``agreement``        两路指向同一款 → 最高置信，无需二次确认
    * ``needs_confirm``    命中但只有一路支持 → 界面标"请确认"
    * ``colorway_unresolved`` 仅 B 命中：B 只给款号，配色需按款回查
    * ``level``            细分档位，供展示与日志
    """
    b = channel_b or {}
    b_available = bool(b.get("available"))
    b_match = b_available and b.get("decision") == "match"
    a_kuan = str(channel_a_code).split("-")[0] if channel_a_code else None
    b_kuan = b.get("pattern_id")
    same_kuan = bool(a_kuan and b_kuan and a_kuan == str(b_kuan))
    if channel_a_passed and b_match and same_kuan:
        level = "agreement"
    elif channel_a_passed and b_match:
        level = "conflict"
    elif channel_a_passed:
        level = "only_a"
    elif b_match:
        level = "only_b"
    elif b_available:
        level = "both_miss"
    else:
        level = "channel_b_unavailable"
    hit = bool(channel_a_passed or b_match)
    return {
        "hit": hit,
        "agreement": level == "agreement",
        "needs_confirm": hit and level != "agreement",
        "colorway_unresolved": level == "only_b",
        "level": level,
        "channel_a_passed": channel_a_passed,
        "channel_a_kuan": a_kuan,
        "channel_b_available": b_available,
        "channel_b_match": b_match,
        "channel_b_kuan": b_kuan,
        "same_kuan": same_kuan,
    }


def fusion_reason(fusion: dict[str, Any], channel_b: dict[str, Any] | None) -> str:
    """给人工看的一句中文解释。"""
    level = fusion.get("level")
    b = channel_b or {}
    b_decision = b.get("decision") or "不可用"
    if level == "agreement":
        return "主通道过门控且结构指纹通道同款确认，双通道一致，可直接采纳。"
    if level == "conflict":
        return (
            f"主通道判 {fusion.get('channel_a_kuan')}，结构指纹通道判 "
            f"{fusion.get('channel_b_kuan')}，两路不一致；已按主通道给出结果，请确认。"
        )
    if level == "only_a":
        return (
            f"主通道过门控给出 {fusion.get('channel_a_kuan')}，"
            f"结构指纹通道判 {b_decision}；单通道命中，请确认。"
        )
    if level == "only_b":
        return (
            f"结构指纹通道判 match（{fusion.get('channel_b_kuan')}），主通道未过门控；"
            "单通道命中，请确认配色。"
        )
    if level == "both_miss":
        return f"两路都未判命中（结构指纹通道 {b_decision}），更可能是库外新纹样。"
    return "结构指纹通道不可用，本次仅按主通道判定。"
