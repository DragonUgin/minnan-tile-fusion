"""类内残差共享收缩协方差与带容差 Moore–Penrose 伪逆。

- 残差 = 训练样本相对本类原型之差，所有类别共享一个 Σ；
- 估计器 LedoitWolf 或 OAS（assume_centered=True，残差类内均值严格为 0）；
- 奇异/秩亏协方差绝不直接求逆：SVD 截断小方向，容差/有效秩入模型报告；
- 有效秩为零、非有限参数或非有限距离 → COVARIANCE_NUMERICALLY_UNSTABLE。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from sklearn.covariance import OAS, LedoitWolf

from .config import CovarianceConfig
from .errors import CovarianceUnstableError


@dataclass
class SharedCovariance:
    """以紧凑 SVD 因子保存 Σ⁺：Σ⁺ = basis @ diag(inv_eig) @ basisᵀ。"""

    basis: np.ndarray  # (D, r) float64，保留特征方向
    inverse_eigenvalues: np.ndarray  # (r,) float64
    effective_rank: int
    tolerance: float
    estimator: str
    shrinkage: float
    residual_count: int

    @property
    def dimension(self) -> int:
        return int(self.basis.shape[0])

    def mahalanobis_squared(self, diffs: np.ndarray) -> np.ndarray:
        """d² = yᵀΣ⁺y，y 为（可选经 G 加权的）差向量；支持批量。"""
        y = np.asarray(diffs, dtype=np.float64)
        if y.shape[-1] != self.dimension:
            raise CovarianceUnstableError(
                "马氏距离维度与协方差不一致",
                {"actual": int(y.shape[-1]), "expected": self.dimension},
            )
        projected = y @ self.basis
        d2 = np.sum(projected * projected * self.inverse_eigenvalues, axis=-1)
        if not np.all(np.isfinite(d2)):
            raise CovarianceUnstableError("马氏距离产生非有限值，不静默退化")
        # 负零/微小负数数值修正
        return np.maximum(d2, 0.0)


def fit_shared_covariance(
    residuals: np.ndarray, config: CovarianceConfig
) -> SharedCovariance:
    x = np.asarray(residuals, dtype=np.float64)
    if x.ndim != 2 or x.shape[0] < 1 or not np.all(np.isfinite(x)):
        raise CovarianceUnstableError("协方差残差矩阵必须非空且有限")
    estimator = (
        LedoitWolf(assume_centered=True)
        if config.estimator == "ledoit_wolf"
        else OAS(assume_centered=True)
    )
    try:
        estimator.fit(x)
    except Exception as exc:
        raise CovarianceUnstableError(
            "收缩协方差估计失败", {"reason": type(exc).__name__}
        ) from exc
    cov = np.asarray(estimator.covariance_, dtype=np.float64)
    if not np.all(np.isfinite(cov)):
        raise CovarianceUnstableError("协方差含非有限值")
    cov = (cov + cov.T) / 2.0  # 数值对称化
    try:
        u, singular, _ = np.linalg.svd(cov, hermitian=True)
    except np.linalg.LinAlgError as exc:
        raise CovarianceUnstableError("协方差 SVD 失败") from exc
    if singular.size == 0 or singular[0] <= 0:
        raise CovarianceUnstableError("协方差最大特征值非正，有效秩为零")
    tolerance = max(float(config.atol), float(config.rcond) * float(singular[0]))
    rank = int(np.sum(singular > tolerance))
    if rank == 0:
        raise CovarianceUnstableError(
            "伪逆截断后有效秩为零", {"tolerance": tolerance}
        )
    basis = np.ascontiguousarray(u[:, :rank], dtype=np.float64)
    inverse = 1.0 / singular[:rank]
    if not (np.all(np.isfinite(basis)) and np.all(np.isfinite(inverse))):
        raise CovarianceUnstableError("伪逆因子含非有限值")
    return SharedCovariance(
        basis=basis,
        inverse_eigenvalues=np.ascontiguousarray(inverse, dtype=np.float64),
        effective_rank=rank,
        tolerance=tolerance,
        estimator=config.estimator,
        shrinkage=float(getattr(estimator, "shrinkage_", float("nan"))),
        residual_count=int(x.shape[0]),
    )