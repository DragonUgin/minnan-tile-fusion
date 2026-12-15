"""合成评估：预测记录、指标、阈值标定、耗时统计与 JSON/CSV 报告。

指标定义严格遵循 docs/algorithm.md 第 10 节：
Accuracy=|C|/|K|、Coverage=|A|/|K|、条件准确率=|C|/|A|（|A|>0）、
宏召回（已知类等权）、KnownMisclassRate=|W|/|K|、FAR=accepted(U)/|U|、
FRR=rejected(K)/|K|、TopK@k（不看门控）、nearest-rank P50/P95。
阈值只在 validation（已知+未知）标定，测试集仅运行冻结阈值。
所有报告显著携带 SYNTHETIC_ONLY 警告。
"""
from __future__ import annotations

import csv
import json
import math
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from .config import ThresholdConfig
from .dataset import SampleRecord
from .dto import SYNTHETIC_ONLY_WARNING, Candidate

TIMING_STAGES = (
    "decode_ms",
    "preprocess_ms",
    "local_features_ms",
    "encoding_ms",
    "projection_distance_ms",
    "total_algorithm_ms",
)

CALIBRATION_RULE = (
    "预声明选择规则：仅在 validation 已知+未知样本联合网格上，"
    "满足 FAR <= far_ceiling 的组合中依次最大化 macro_recall、accuracy、coverage，"
    "平手取较小 tau_distance、再取较小 tau_margin；测试集不参与阈值选择。"
)


@dataclass
class PredictionRecord:
    sample_id: str
    true_pattern: str
    split: str
    variant: str
    is_unknown: bool
    candidates: list[Candidate] = field(default_factory=list)
    accepted: bool = False
    timings: dict[str, float] = field(default_factory=dict)
    descriptor_count: int = 0
    warning_codes: list[str] = field(default_factory=list)

    @property
    def top1_pattern(self) -> str | None:
        return self.candidates[0].pattern_id if self.candidates else None

    def candidate_patterns(self, k: int) -> list[str]:
        return [c.pattern_id for c in self.candidates[:k]]


def predict_samples(
    recognizer,
    samples: Sequence[SampleRecord],
    *,
    distance_mode: str = "weighted_mahalanobis",
    top_k: int | None = None,
    thresholds: ThresholdConfig | None = None,
) -> list[PredictionRecord]:
    """对样本逐张识别；空候选（无描述子）保留记录并计为拒识。"""
    predictions: list[PredictionRecord] = []
    for sample in samples:
        if sample.image is None:
            raise ValueError(f"样本 {sample.sample_id} 缺少图像内容")
        result = recognizer.recognize(
            rgb=sample.image,
            distance_mode=distance_mode,
            top_k=top_k,
            thresholds=thresholds,
        )
        candidates = result.candidates
        predictions.append(
            PredictionRecord(
                sample_id=sample.sample_id,
                true_pattern=sample.pattern_id,
                split=sample.split,
                variant=sample.variant,
                is_unknown=sample.is_unknown,
                candidates=candidates,
                accepted=bool(candidates and candidates[0].gate_passed),
                timings=dict(result.diagnostics.get("timing_ms", {})),
                descriptor_count=result.quality.descriptor_count,
                warning_codes=[w.code for w in result.warnings],
            )
        )
    return predictions


def apply_thresholds(
    predictions: Iterable[PredictionRecord], thresholds: ThresholdConfig
) -> None:
    """按给定阈值重放接受/拒识判定（验证网格与测试冻结共用同一代码）。"""
    for prediction in predictions:
        accepted = False
        if prediction.candidates:
            top1 = prediction.candidates[0]
            accepted = bool(
                thresholds.tau_distance is not None
                and thresholds.tau_margin is not None
                and top1.margin is not None  # 单候选不得当作无穷大通过
                and top1.distance <= thresholds.tau_distance
                and top1.margin >= thresholds.tau_margin
            )
        prediction.accepted = accepted
        for index, candidate in enumerate(prediction.candidates):
            candidate.gate_passed = index == 0 and accepted


def compute_metrics(
    predictions: Sequence[PredictionRecord], *, topk_list: Sequence[int] = (1, 3, 5)
) -> dict[str, Any]:
    known = [p for p in predictions if not p.is_unknown]
    unknown = [p for p in predictions if p.is_unknown]
    k_total, u_total = len(known), len(unknown)
    accepted_known = [p for p in known if p.accepted]
    a_total = len(accepted_known)
    c_total = sum(1 for p in accepted_known if p.top1_pattern == p.true_pattern)
    w_total = a_total - c_total
    accepted_unknown = sum(1 for p in unknown if p.accepted)

    per_class: dict[str, Any] = {}
    recalls: list[float] = []
    for label in sorted({p.true_pattern for p in known}):
        subset = [p for p in known if p.true_pattern == label]
        k_c = len(subset)
        c_c = sum(1 for p in subset if p.accepted and p.top1_pattern == label)
        recall = c_c / k_c if k_c else None
        per_class[label] = {"n": k_c, "correct_accepted": c_c, "recall": recall}
        if k_c:
            recalls.append(c_c / k_c)
    notes: list[str] = []
    far = accepted_unknown / u_total if u_total else None
    if u_total == 0:
        notes.append("FAR 不可报告：无未知类样本")
    if a_total == 0:
        notes.append("条件准确率不可报告：无被接受样本")
    topk = {}
    for k in topk_list:
        hits = sum(1 for p in known if p.true_pattern in p.candidate_patterns(k))
        topk[f"TopK@{k}"] = hits / k_total if k_total else None
    per_variant: dict[str, Any] = {}
    for variant in sorted({p.variant for p in known}):
        subset = [p for p in known if p.variant == variant]
        accepted = [p for p in subset if p.accepted]
        correct = sum(1 for p in accepted if p.top1_pattern == p.true_pattern)
        per_variant[variant] = {
            "n": len(subset),
            "accuracy": correct / len(subset) if subset else None,
            "coverage": len(accepted) / len(subset) if subset else None,
        }
    return {
        "counts": {
            "known": k_total,
            "unknown": u_total,
            "accepted_known": a_total,
            "correct_accepted": c_total,
            "wrong_accepted": w_total,
            "accepted_unknown": accepted_unknown,
            "known_without_candidates": sum(1 for p in known if not p.candidates),
            "known_classes": len(per_class),
        },
        "accuracy": c_total / k_total if k_total else None,
        "coverage": a_total / k_total if k_total else None,
        "conditional_accuracy": c_total / a_total if a_total else None,
        "macro_recall": float(np.mean(recalls)) if recalls else None,
        "known_misclass_rate": w_total / k_total if k_total else None,
        "FAR": far,
        "FRR": (k_total - a_total) / k_total if k_total else None,
        "topk": topk,
        "per_class": per_class,
        "per_variant": per_variant,
        "class_distribution": {label: info["n"] for label, info in per_class.items()},
        "notes": notes,
    }


def nearest_rank(values: Sequence[float], percentile: float) -> float | None:
    """nearest-rank：第 ceil(p×N) 个排序值；N=0 返回 None。"""
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    rank = max(1, math.ceil(percentile * len(ordered)))
    return ordered[rank - 1]


def timing_summary(predictions: Sequence[PredictionRecord]) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for stage in TIMING_STAGES:
        values = [p.timings[stage] for p in predictions if stage in p.timings]
        summary[stage] = {
            "unit": "ms",
            "n": len(values),
            "p50": nearest_rank(values, 0.50),
            "p95": nearest_rank(values, 0.95),
            "mean": float(np.mean(values)) if values else None,
        }
    return summary


def default_grids(
    validation_predictions: Sequence[PredictionRecord],
) -> tuple[list[float], list[float]]:
    """固定网格生成规则：距离取验证已知 Top-1 距离分位，间隔取其分位并含 0。"""
    distances = sorted(
        p.candidates[0].distance
        for p in validation_predictions
        if not p.is_unknown and p.candidates
    )
    margins = sorted(
        p.candidates[0].margin
        for p in validation_predictions
        if not p.is_unknown and p.candidates and p.candidates[0].margin is not None
    )
    if distances:
        distance_grid = sorted(
            {float(np.quantile(distances, q)) for q in np.linspace(0.05, 0.95, 10)}
        )
    else:
        distance_grid = []
    margin_grid = [0.0]
    if margins:
        margin_grid = sorted(
            {0.0}
            | {float(np.quantile(margins, q)) for q in (0.25, 0.5, 0.75, 0.9)}
        )
    return distance_grid, margin_grid


@dataclass
class CalibrationResult:
    best: dict[str, Any] | None
    rows: list[dict[str, Any]]
    distance_grid: list[float]
    margin_grid: list[float]
    rule: str = CALIBRATION_RULE
    far_ceiling: float = 0.05

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule": self.rule,
            "far_ceiling": self.far_ceiling,
            "distance_grid": self.distance_grid,
            "margin_grid": self.margin_grid,
            "selected": self.best,
            "n_combinations": len(self.rows),
        }


def calibrate_thresholds(
    validation_predictions: Sequence[PredictionRecord],
    *,
    far_ceiling: float = 0.05,
    distance_grid: Sequence[float] | None = None,
    margin_grid: Sequence[float] | None = None,
) -> CalibrationResult:
    """在 validation 上网格搜索；无满足 FAR 上限组合时 best=None，不伪造阈值。"""
    if distance_grid is None or margin_grid is None:
        auto_d, auto_m = default_grids(validation_predictions)
        distance_grid = list(distance_grid) if distance_grid is not None else auto_d
        margin_grid = list(margin_grid) if margin_grid is not None else auto_m
    rows: list[dict[str, Any]] = []
    best: dict[str, Any] | None = None
    best_key: tuple | None = None
    for tau_distance in distance_grid:
        for tau_margin in margin_grid:
            thresholds = ThresholdConfig(
                tau_distance=float(tau_distance),
                tau_margin=float(tau_margin),
                far_ceiling=far_ceiling,
                calibration_version="validation-grid/v1",
            )
            apply_thresholds(validation_predictions, thresholds)
            metrics = compute_metrics(validation_predictions, topk_list=(1,))
            row = {
                "tau_distance": float(tau_distance),
                "tau_margin": float(tau_margin),
                "accuracy": metrics["accuracy"],
                "macro_recall": metrics["macro_recall"],
                "FAR": metrics["FAR"],
                "FRR": metrics["FRR"],
                "coverage": metrics["coverage"],
                "conditional_accuracy": metrics["conditional_accuracy"],
                "known_misclass_rate": metrics["known_misclass_rate"],
                "accepted_known": metrics["counts"]["accepted_known"],
                "accepted_unknown": metrics["counts"]["accepted_unknown"],
            }
            rows.append(row)
            far = metrics["FAR"]
            if far is None or far > far_ceiling:
                continue
            key = (
                metrics["macro_recall"] or 0.0,
                metrics["accuracy"] or 0.0,
                metrics["coverage"] or 0.0,
                -float(tau_distance),
                -float(tau_margin),
            )
            if best_key is None or key > best_key:
                best_key = key
                best = row
    return CalibrationResult(
        best=best,
        rows=rows,
        distance_grid=[float(v) for v in distance_grid],
        margin_grid=[float(v) for v in margin_grid],
        far_ceiling=far_ceiling,
    )


def create_report_dir(output_root: str | Path) -> Path:
    """默认写 var/evaluation/<UTC时间戳_随机后缀>，不覆盖历史报告。"""
    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    name = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:8]
    directory = root / name
    directory.mkdir(exist_ok=False)
    return directory


def csv_safe(value: Any) -> Any:
    """CSV 公式注入转义：以 = + - @ 开头的字符串前加单引号。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return "" if not math.isfinite(value) else repr(value)
    text = str(value)
    if text.startswith(("=", "+", "-", "@")):
        return "'" + text
    return text


def write_csv(
    path: str | Path,
    fieldnames: Sequence[str],
    rows: Iterable[dict[str, Any]],
    *,
    banner: str | None = None,
) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        if banner:
            fh.write("# " + banner + "\n")
        writer = csv.DictWriter(fh, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: csv_safe(row.get(key)) for key in fieldnames})


def flatten_metrics(section: str, metrics: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for key in (
        "accuracy",
        "coverage",
        "conditional_accuracy",
        "macro_recall",
        "known_misclass_rate",
        "FAR",
        "FRR",
    ):
        rows.append({"section": section, "metric": key, "value": metrics.get(key)})
    for key, value in (metrics.get("topk") or {}).items():
        rows.append({"section": section, "metric": key, "value": value})
    for key, value in (metrics.get("counts") or {}).items():
        rows.append({"section": section, "metric": f"count:{key}", "value": value})
    for variant, info in (metrics.get("per_variant") or {}).items():
        rows.append(
            {
                "section": section,
                "metric": f"variant:{variant}:accuracy",
                "value": info.get("accuracy"),
            }
        )
        rows.append(
            {
                "section": section,
                "metric": f"variant:{variant}:coverage",
                "value": info.get("coverage"),
            }
        )
    return rows


def prediction_rows(mode: str, predictions: Sequence[PredictionRecord]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for prediction in predictions:
        top1 = prediction.candidates[0] if prediction.candidates else None
        rows.append(
            {
                "mode": mode,
                "sample_id": prediction.sample_id,
                "split": prediction.split,
                "variant": prediction.variant,
                "true_pattern": prediction.true_pattern,
                "is_unknown": prediction.is_unknown,
                "accepted": prediction.accepted,
                "top1_pattern": prediction.top1_pattern or "",
                "top1_distance": top1.distance if top1 else None,
                "top1_margin": top1.margin if top1 else None,
                "top1_similarity_non_probability": top1.similarity_score if top1 else None,
                "candidate_count": len(prediction.candidates),
                "descriptor_count": prediction.descriptor_count,
                "warnings": ";".join(prediction.warning_codes),
                "total_algorithm_ms": prediction.timings.get("total_algorithm_ms"),
            }
        )
    return rows


PREDICTION_FIELDS = (
    "mode",
    "sample_id",
    "split",
    "variant",
    "true_pattern",
    "is_unknown",
    "accepted",
    "top1_pattern",
    "top1_distance",
    "top1_margin",
    "top1_similarity_non_probability",
    "candidate_count",
    "descriptor_count",
    "warnings",
    "total_algorithm_ms",
)


def write_evaluation_outputs(
    report_dir: str | Path,
    report: dict[str, Any],
    *,
    predictions_by_mode: dict[str, Sequence[PredictionRecord]],
    sweep_rows: Sequence[dict[str, Any]],
    summary_rows: Sequence[dict[str, Any]],
) -> None:
    """输出 evaluation_report.json + 三个 CSV；报告标题含 SYNTHETIC_ONLY。"""
    directory = Path(report_dir)
    report = dict(report)
    report["title"] = SYNTHETIC_ONLY_WARNING
    report["synthetic_only"] = True
    report["synthetic_warning"] = SYNTHETIC_ONLY_WARNING
    with open(directory / "evaluation_report.json", "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2, sort_keys=True)
    all_predictions: list[dict[str, Any]] = []
    for mode, predictions in predictions_by_mode.items():
        all_predictions.extend(prediction_rows(mode, predictions))
    write_csv(directory / "sample_predictions.csv", PREDICTION_FIELDS, all_predictions)
    sweep_fields = (
        "tau_distance",
        "tau_margin",
        "accuracy",
        "macro_recall",
        "FAR",
        "FRR",
        "coverage",
        "conditional_accuracy",
        "known_misclass_rate",
        "accepted_known",
        "accepted_unknown",
    )
    write_csv(
        directory / "threshold_sensitivity.csv",
        sweep_fields,
        sweep_rows,
        banner=SYNTHETIC_ONLY_WARNING,
    )
    write_csv(
        directory / "metrics_summary.csv",
        ("section", "metric", "value"),
        summary_rows,
        banner=SYNTHETIC_ONLY_WARNING,
    )