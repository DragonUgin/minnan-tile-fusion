"""PCA 投影：仅在训练集拟合，验证/测试只调用 transform。

模型包只保存数值数组（mean/components/whitening scale），
不序列化 sklearn 对象；小样本时维数自动限制到安全秩。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from sklearn.decomposition import PCA

from .config import PCAConfig
from .errors import ModelBuildError


@dataclass
class PCAModel:
    mean: np.ndarray  # (D,)
    components: np.ndarray  # (n_components, D)
    whitening_scale: np.ndarray | None  # (n_components,) 或 None
    explained_variance_ratio_sum: float = 0.0
    params: dict = field(default_factory=dict)

    @property
    def input_dim(self) -> int:
        return int(self.components.shape[1])

    @property
    def output_dim(self) -> int:
        return int(self.components.shape[0])

    @classmethod
    def identity(cls, dim: int) -> PCAModel:
        """PCA 禁用（消融 no_pca）时的恒等投影，不减均值、不改基。"""
        return cls(
            mean=np.zeros(dim, dtype=np.float64),
            components=np.eye(dim, dtype=np.float64),
            whitening_scale=None,
            explained_variance_ratio_sum=1.0,
            params={"enabled": False, "n_components": dim},
        )

    @classmethod
    def fit(cls, features: np.ndarray, config: PCAConfig) -> PCAModel:
        x = np.asarray(features, dtype=np.float64)
        if x.ndim != 2 or not np.all(np.isfinite(x)):
            raise ModelBuildError("PCA 训练特征必须为有限二维矩阵")
        n_samples, n_features = x.shape
        if not config.enabled:
            return cls.identity(n_features)
        if n_samples < 2:
            raise ModelBuildError("PCA 至少需要 2 个训练样本", {"n_samples": n_samples})
        # 均值中心化后秩 <= min(n_samples-1, n_features)，小样本维数安全
        max_components = min(n_samples - 1, n_features)
        n_components = max(1, min(config.n_components, max_components))
        pca = PCA(
            n_components=n_components,
            svd_solver=config.svd_solver,
            whiten=False,
            random_state=config.seed,
        )
        pca.fit(x)
        components = np.asarray(pca.components_, dtype=np.float64)
        mean = np.asarray(pca.mean_, dtype=np.float64)
        whitening_scale = None
        if config.whiten:
            variance = np.maximum(np.asarray(pca.explained_variance_, dtype=np.float64), 1e-12)
            whitening_scale = 1.0 / np.sqrt(variance)
        if not (np.all(np.isfinite(components)) and np.all(np.isfinite(mean))):
            raise ModelBuildError("PCA 参数含非有限值")
        return cls(
            mean=mean,
            components=components,
            whitening_scale=whitening_scale,
            explained_variance_ratio_sum=float(np.sum(pca.explained_variance_ratio_)),
            params={
                "enabled": True,
                "requested_components": config.n_components,
                "n_components": n_components,
                "max_safe_components": max_components,
                "n_train_samples": n_samples,
                "whiten": config.whiten,
                "svd_solver": config.svd_solver,
                "seed": config.seed,
            },
        )

    def transform(self, features: np.ndarray) -> np.ndarray:
        x = np.asarray(features, dtype=np.float64)
        if x.shape[-1] != self.input_dim:
            raise ModelBuildError(
                "PCA 输入维度不一致",
                {"actual": int(x.shape[-1]), "expected": self.input_dim},
            )
        projected = (x - self.mean) @ self.components.T
        if self.whitening_scale is not None:
            projected = projected * self.whitening_scale
        if not np.all(np.isfinite(projected)):
            raise ModelBuildError("PCA 投影结果含非有限值")
        return projected