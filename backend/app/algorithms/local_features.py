"""SIFT / RootSIFT 局部特征。

SIFT 输出浮点描述子矩阵 X ∈ R^(n×128)（维度以所锁 OpenCV 版本实测校验）；
RootSIFT：非零向量 L1 归一化后逐分量开平方，零向量保持零并计数。
无有效描述子时返回空矩阵，由上层产生 NO_VALID_DESCRIPTORS 警告与空候选，
绝不制造零向量类别。禁止 ORB 二值描述子混入欧氏 KMeans 路线。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .config import SiftConfig
from .errors import ModelBuildError

DESCRIPTOR_DIM = 128  # 以 cv2.SIFT_create 实际输出校验


@dataclass
class LocalFeatures:
    keypoints: np.ndarray  # (n, 2) float32，工作图像素坐标 (x, y)
    descriptors: np.ndarray  # (n, 128) float32；n=0 时 shape 为 (0, 128)
    zero_rootsift_vectors: int = 0
    responses: np.ndarray = field(default_factory=lambda: np.zeros((0,), np.float32))

    @property
    def count(self) -> int:
        return int(self.descriptors.shape[0])

    @classmethod
    def empty(cls) -> LocalFeatures:
        return cls(
            keypoints=np.zeros((0, 2), np.float32),
            descriptors=np.zeros((0, DESCRIPTOR_DIM), np.float32),
        )


class SIFTExtractor:
    """冻结配置的 SIFT/RootSIFT 提取器。"""

    def __init__(self, config: SiftConfig) -> None:
        if config.descriptor_type not in ("sift", "rootsift"):
            raise ModelBuildError("仅支持 SIFT/RootSIFT，禁止 ORB")
        self.config = config
        self._sift = cv2.SIFT_create(
            nfeatures=config.n_features,
            nOctaveLayers=config.n_octave_layers,
            contrastThreshold=config.contrast_threshold,
            edgeThreshold=config.edge_threshold,
            sigma=config.sigma,
        )

    def extract(self, rgb: np.ndarray) -> LocalFeatures:
        if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.dtype != np.uint8:
            raise ModelBuildError("局部特征输入必须为 (H,W,3) uint8 RGB")
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        keypoints, descriptors = self._sift.detectAndCompute(gray, None)
        if descriptors is None or len(keypoints) == 0:
            return LocalFeatures.empty()
        descriptors = np.asarray(descriptors, dtype=np.float32)
        if descriptors.ndim != 2 or descriptors.shape[1] != DESCRIPTOR_DIM:
            raise ModelBuildError(
                "SIFT 描述子维度与锁定假设不一致",
                {"actual_shape": list(descriptors.shape), "expected_dim": DESCRIPTOR_DIM},
            )
        responses = np.array([kp.response for kp in keypoints], dtype=np.float32)
        points = np.array([kp.pt for kp in keypoints], dtype=np.float32).reshape(-1, 2)
        # 描述子总数上限：按响应强度保留（nfeatures 之外的二次约束）
        if descriptors.shape[0] > self.config.max_descriptors:
            order = np.argsort(-responses)[: self.config.max_descriptors]
            order = np.sort(order)
            descriptors = descriptors[order]
            points = points[order]
            responses = responses[order]
        zero_vectors = 0
        if self.config.descriptor_type == "rootsift":
            descriptors, zero_vectors = _rootsift(descriptors)
        if not np.all(np.isfinite(descriptors)):
            raise ModelBuildError("局部描述子含非有限值")
        return LocalFeatures(
            keypoints=points.astype(np.float32),
            descriptors=np.ascontiguousarray(descriptors, dtype=np.float32),
            zero_rootsift_vectors=zero_vectors,
            responses=responses,
        )


def _rootsift(descriptors: np.ndarray) -> tuple[np.ndarray, int]:
    sums = descriptors.sum(axis=1, keepdims=True, dtype=np.float64)
    zero_mask = sums[:, 0] <= 0
    result = np.zeros_like(descriptors, dtype=np.float32)
    nonzero = ~zero_mask
    if np.any(nonzero):
        l1 = descriptors[nonzero] / sums[nonzero]
        result[nonzero] = np.sqrt(l1).astype(np.float32)
    # 零向量保持零并记录数量
    return result, int(zero_mask.sum())