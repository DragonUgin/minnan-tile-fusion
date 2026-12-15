"""加权马氏距离、对照距离与 Top-K 排序门控。

主路线：d_c² = (GΔ)ᵀΣ⁺(GΔ)，Δ = x - μ_c。
特征组对角权重 G 在拼接特征空间按组施加（每组同标量，未标定 G = I），
PCA 在加权后的特征空间拟合，因此进入本模块的差向量已是 y = GΔ 的投影；
不直接计算奇异矩阵逆，使用 SharedCovariance 的截断伪逆因子。

对照：PCA 后欧氏距离、L2 归一化特征余弦距离、无权重马氏（G = I）。
权重未标定时“无权重马氏”与主路线数值一致，不虚构提升；
若未来标定非单位权重，无权重对照须用 G = I 重建特征管线。

similarity_score = exp(-λ d²)：非概率、未校准，仅排序/展示。
margin = d_2 - d_1；候选不足两个时 margin = null，不得视为无穷大而通过。
"""
from __future__ import annotations

import math

import numpy as np

from .config import DistanceConfig, ThresholdConfig
from .covariance import SharedCovariance
from .dto import Candidate

DISTANCE_MODES = ("weighted_mahalanobis", "mahalanobis", "euclidean", "cosine")
MAHALANOBIS_MODES = ("weighted_mahalanobis", "mahalanobis")


class DistanceRanker:
    def __init__(
        self,
        prototypes: np.ndarray,
        class_labels: list[str],
        covariance: SharedCovariance,
        distance_config: DistanceConfig,
        thresholds: ThresholdConfig,
        *,
        model_version: str,
        config_version: str,
    ) -> None:
        self.prototypes = np.asarray(prototypes, dtype=np.float64)
        self.class_labels = list(class_labels)
        self.covariance = covariance
        self.config = distance_config
        self.thresholds = thresholds
        self.model_version = model_version
        self.config_version = config_version
        if self.prototypes.ndim != 2 or self.prototypes.shape[0] != len(self.class_labels):
            raise ValueError("类原型与类别标签数量不一致")

    def compute_distances(self, x: np.ndarray, mode: str = "weighted_mahalanobis"):
        """返回 (d, d_squared)，形状均为 (C,)。"""
        if mode not in DISTANCE_MODES:
            raise ValueError(f"未知距离模式: {mode}")
        vector = np.asarray(x, dtype=np.float64).reshape(-1)
        diffs = vector[None, :] - self.prototypes  # Δ = x - μ_c
        if mode in MAHALANOBIS_MODES:
            d2 = self.covariance.mahalanobis_squared(diffs)
            return np.sqrt(d2), d2
        if mode == "euclidean":
            d2 = np.sum(diffs * diffs, axis=1)
            return np.sqrt(np.maximum(d2, 0.0)), d2
        # 余弦：L2 归一化特征后的余弦距离；零范数样本距离定义为 1
        x_norm = float(np.linalg.norm(vector))
        p_norms = np.linalg.norm(self.prototypes, axis=1)
        if x_norm <= 0:
            distances = np.ones(len(self.class_labels), dtype=np.float64)
        else:
            normalized = self.prototypes / np.maximum(p_norms, 1e-300)[:, None]
            similarity = normalized @ (vector / x_norm)
            distances = 1.0 - np.clip(similarity, -1.0, 1.0)
            distances[p_norms <= 0] = 1.0
        if not np.all(np.isfinite(distances)):
            raise ValueError("余弦距离产生非有限值")
        return distances, distances**2

    def rank(
        self,
        x: np.ndarray,
        *,
        mode: str = "weighted_mahalanobis",
        top_k: int | None = None,
        thresholds: ThresholdConfig | None = None,
        evidence: dict | None = None,
    ) -> list[Candidate]:
        distances, distances_squared = self.compute_distances(x, mode)
        k = min(top_k or self.config.top_k, len(self.class_labels))
        order = np.argsort(distances, kind="stable")[:k]
        active_thresholds = thresholds or self.thresholds
        candidates: list[Candidate] = []
        for rank_index, class_index in enumerate(order):
            distance = float(distances[class_index])
            distance_squared = float(distances_squared[class_index])
            margin = (
                float(distances[order[rank_index + 1]] - distance)
                if rank_index + 1 < len(order)
                else None
            )
            gate_passed = False
            if rank_index == 0:
                gate_passed = self._gate(distance, margin, active_thresholds)
            similarity = (
                float(math.exp(-self.config.similarity_lambda * distance_squared))
                if mode in MAHALANOBIS_MODES
                else None
            )
            candidates.append(
                Candidate(
                    pattern_id=self.class_labels[int(class_index)],
                    rank=rank_index + 1,
                    distance=distance,
                    distance_squared=distance_squared,
                    margin=margin,
                    similarity_score=similarity,
                    gate_passed=gate_passed,
                    model_version=self.model_version,
                    config_version=self.config_version,
                    evidence={
                        "distance_mode": mode,
                        "effective_rank": self.covariance.effective_rank,
                        **(evidence or {}),
                    },
                )
            )
        return candidates

    @staticmethod
    def _gate(
        top1_distance: float, margin: float | None, thresholds: ThresholdConfig
    ) -> bool:
        """Top-1 门控：阈值未标定或候选不足两个（margin=null）均不通过。"""
        if thresholds.tau_distance is None or thresholds.tau_margin is None:
            return False
        if margin is None:
            return False
        return bool(
            top1_distance <= thresholds.tau_distance and margin >= thresholds.tau_margin
        )


def apply_gate_to_candidates(
    candidates: list[Candidate], thresholds: ThresholdConfig
) -> list[Candidate]:
    """评估层按指定阈值重放门控（验证/测试共用同一判定代码）。"""
    for index, candidate in enumerate(candidates):
        candidate.gate_passed = index == 0 and DistanceRanker._gate(
            candidate.distance, candidate.margin, thresholds
        )
    return candidates