"""TF-IDF 空间金字塔 BoVW + HSV 颜色特征。

- 关键点按所在空间金字塔 cell 归属，最近词典中心硬分配直方图 h_rj；
- IDF 仅由训练文档 fit：idf_j = ln((N+1)/(df_j+1)) + 1；
- b_rj = h_rj × idf_j × 层级权重；可选子线性 TF；
- 归一化次序冻结：每个 cell L2 → 拼接 → 全图特征组 L2；
- HSV 直方图独立归一化；灰度输入颜色组置零并标记无颜色证据；
- 拼接向量记录特征组边界，供对角权重 G 使用。
"""
from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .config import ColorConfig, PyramidConfig
from .dto import FeatureGroupBoundary
from .errors import ModelBuildError

#: include_low_saturation=False 时剔除 S < 26（约 10%）的像素，规则入快照。
LOW_SATURATION_THRESHOLD = 26


def _l2_normalize_rows(mat: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(mat, axis=-1, keepdims=True)
    return np.divide(mat, norms, out=np.zeros_like(mat), where=norms > 0)


def _l2_normalize(vec: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vec))
    return vec / norm if norm > 0 else vec


class SpatialPyramidBoVW:
    def __init__(self, centers: np.ndarray, config: PyramidConfig) -> None:
        self.centers = np.asarray(centers, dtype=np.float32)
        self.config = config
        self.idf: np.ndarray | None = None
        self.idf_stats: dict = {}
        self._offsets: list[int] = []
        offset = 0
        for level in config.levels:
            self._offsets.append(offset)
            offset += level * level
        self.n_cells = offset
        self.dimension = self.n_cells * int(self.centers.shape[0])

    def fit_idf(self, word_assignments: list[np.ndarray]) -> np.ndarray:
        """仅用训练文档计算 IDF。N 为训练图像数（含被排除前的空文档由上层剔除）。"""
        n_docs = len(word_assignments)
        if n_docs < 1:
            raise ModelBuildError("IDF 拟合需要至少一个训练文档")
        k = int(self.centers.shape[0])
        df = np.zeros(k, dtype=np.float64)
        for words in word_assignments:
            if words.size:
                df[np.unique(words)] += 1.0
        self.idf = np.log((n_docs + 1.0) / (df + 1.0)) + 1.0
        self.idf_stats = {
            "n_train_documents": n_docs,
            "df_min": float(df.min()),
            "df_max": float(df.max()),
            "formula": "ln((N+1)/(df+1))+1",
        }
        return self.idf

    def transform(
        self, keypoints: np.ndarray, words: np.ndarray, image_size: tuple[int, int]
    ) -> np.ndarray:
        if self.idf is None:
            raise ModelBuildError("IDF 未拟合")
        k = int(self.centers.shape[0])
        hist = np.zeros((self.n_cells, k), dtype=np.float64)
        if words.size:
            width, height = image_size
            if width <= 0 or height <= 0:
                raise ModelBuildError("图像尺寸必须为正")
            xs = np.clip(keypoints[:, 0] / width, 0.0, 1.0)
            ys = np.clip(keypoints[:, 1] / height, 0.0, 1.0)
            for layer_index, level in enumerate(self.config.levels):
                cx = np.minimum((xs * level).astype(np.int64), level - 1)
                cy = np.minimum((ys * level).astype(np.int64), level - 1)
                cell = self._offsets[layer_index] + cy * level + cx
                flat_index = cell * k + words.astype(np.int64)
                np.add.at(hist.reshape(-1), flat_index, 1.0)
        if self.config.sublinear_tf:
            nonzero = hist > 0
            hist[nonzero] = 1.0 + np.log(hist[nonzero])
        weighted = hist * self.idf[None, :]
        for layer_index, level in enumerate(self.config.levels):
            start = self._offsets[layer_index]
            weighted[start : start + level * level] *= self.config.level_weights[layer_index]
        cell_normalized = _l2_normalize_rows(weighted)  # 每个空间 cell L2
        return _l2_normalize(cell_normalized.reshape(-1))  # 全图 BoVW 组 L2


class HSVEncoder:
    def __init__(self, config: ColorConfig) -> None:
        self.config = config
        bins = tuple(int(b) for b in config.hsv_bins)
        self.bins = bins
        self.dimension = bins[0] * bins[1] * bins[2] * config.cells_per_side**2

    def transform(self, rgb: np.ndarray, *, color_evidence: bool = True) -> np.ndarray:
        if not color_evidence:
            # 灰度输入：颜色证据缺失，置零，绝不伪造彩色证据
            return np.zeros(self.dimension, dtype=np.float64)
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
        hb, sb, vb = self.bins
        h_idx = np.minimum(h.astype(np.int64) * hb // 180, hb - 1)
        s_idx = np.minimum(s.astype(np.int64) * sb // 256, sb - 1)
        v_idx = np.minimum(v.astype(np.int64) * vb // 256, vb - 1)
        valid = np.ones(h.shape, dtype=bool)
        if not self.config.include_low_saturation:
            valid = s >= LOW_SATURATION_THRESHOLD
        cells = self.config.cells_per_side
        height, width = h.shape
        ys = np.arange(height)[:, None]
        xs = np.arange(width)[None, :]
        cy = np.minimum(ys * cells // height, cells - 1)
        cx = np.minimum(xs * cells // width, cells - 1)
        cell_map = cy * cells + cx  # (H,1) 与 (1,W) 广播为 (H,W) cell 索引
        bin_index = (h_idx * sb + s_idx) * vb + v_idx
        per_cell = hb * sb * vb
        flat = (cell_map * per_cell + bin_index)[valid]
        hist = np.bincount(flat, minlength=cells * cells * per_cell).astype(np.float64)
        cell_normalized = _l2_normalize_rows(hist.reshape(cells * cells, per_cell))
        return _l2_normalize(cell_normalized.reshape(-1))


@dataclass
class FeatureLayout:
    groups: list[FeatureGroupBoundary]

    @property
    def dimension(self) -> int:
        return self.groups[-1].end if self.groups else 0

    def group_weight_vector(self) -> np.ndarray:
        """拼接特征空间的对角权重 G（每组同标量，未标定全 1）。"""
        weights = np.zeros(self.dimension, dtype=np.float64)
        for group in self.groups:
            weights[group.start : group.end] = group.weight
        return weights

    def to_list(self) -> list[dict]:
        return [g.to_dict() for g in self.groups]


def build_layout(
    bovw_dim: int, color_dim: int | None, group_weights: dict[str, float]
) -> FeatureLayout:
    groups = [
        FeatureGroupBoundary(
            name="bovw", start=0, end=bovw_dim, weight=float(group_weights.get("bovw", 1.0))
        )
    ]
    if color_dim is not None:
        groups.append(
            FeatureGroupBoundary(
                name="color",
                start=bovw_dim,
                end=bovw_dim + color_dim,
                weight=float(group_weights.get("color", 1.0)),
            )
        )
    return FeatureLayout(groups=groups)


def assemble_features(
    bovw: np.ndarray, color: np.ndarray | None, layout: FeatureLayout
) -> np.ndarray:
    parts = [np.asarray(bovw, dtype=np.float64)]
    if color is not None:
        parts.append(np.asarray(color, dtype=np.float64))
    vector = np.concatenate(parts)
    if vector.shape[0] != layout.dimension:
        raise ModelBuildError(
            "拼接特征维度与布局不一致",
            {"actual": int(vector.shape[0]), "layout": layout.dimension},
        )
    if not np.all(np.isfinite(vector)):
        raise ModelBuildError("拼接特征含非有限值")
    return vector