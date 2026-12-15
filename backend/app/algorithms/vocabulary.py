"""视觉词典训练：OpenCV cv.kmeans + KMEANS_PP_CENTERS。

仅使用训练划分合格样本的浮点描述子；每图与总量采样有界；
调用前固定并记录 OpenCV RNG seed，同时记录 Python/NumPy 种子（由上层快照）。
聚类样本不足、空簇、非有限结果均构建失败，不发布残缺模型。
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

from .config import VocabularyConfig
from .errors import ModelBuildError


@dataclass
class Vocabulary:
    centers: np.ndarray  # (K, 128) float32
    params: dict = field(default_factory=dict)

    @property
    def size(self) -> int:
        return int(self.centers.shape[0])


def sample_training_descriptors(
    descriptor_arrays: list[np.ndarray], config: VocabularyConfig
) -> tuple[np.ndarray, dict]:
    """有界采样：先每图上限、再总量上限；使用 NumPy 固定种子均匀无放回抽样。"""
    rng = np.random.default_rng(config.seed)
    per_image: list[np.ndarray] = []
    total_available = 0
    for arr in descriptor_arrays:
        if arr is None or arr.size == 0:
            continue
        arr = np.ascontiguousarray(arr, dtype=np.float32)
        total_available += int(arr.shape[0])
        if arr.shape[0] > config.max_per_image:
            idx = rng.choice(arr.shape[0], size=config.max_per_image, replace=False)
            arr = arr[np.sort(idx)]
        per_image.append(arr)
    if not per_image:
        raise ModelBuildError("训练划分没有任何有效描述子，无法构建视觉词典")
    data = np.concatenate(per_image, axis=0)
    if data.shape[0] > config.max_total_descriptors:
        idx = rng.choice(data.shape[0], size=config.max_total_descriptors, replace=False)
        data = data[np.sort(idx)]
    data = np.ascontiguousarray(data, dtype=np.float32)
    if not np.all(np.isfinite(data)):
        raise ModelBuildError("采样描述子含非有限值")
    stats = {
        "images_with_descriptors": len(per_image),
        "total_available_descriptors": total_available,
        "sampled_descriptors": int(data.shape[0]),
        "max_per_image": config.max_per_image,
        "max_total_descriptors": config.max_total_descriptors,
        "numpy_seed": config.seed,
    }
    return data, stats


def train_vocabulary(
    descriptor_arrays: list[np.ndarray], config: VocabularyConfig
) -> Vocabulary:
    data, stats = sample_training_descriptors(descriptor_arrays, config)
    k = config.size
    if data.shape[0] < k:
        raise ModelBuildError(
            "聚类样本数小于词典规模 K，构建失败",
            {"samples": int(data.shape[0]), "K": k},
        )
    cv2.setRNGSeed(config.seed)  # 固定并记录 OpenCV RNG seed
    criteria = (
        cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_MAX_ITER,
        config.max_iter,
        float(config.epsilon),
    )
    compactness, labels, centers = cv2.kmeans(
        data,
        k,
        None,
        criteria,
        config.attempts,
        cv2.KMEANS_PP_CENTERS,  # OpenCV k-means++ 初始化，非 sklearn greedy 变体
    )
    centers = np.ascontiguousarray(centers, dtype=np.float32)
    if centers.shape != (k, data.shape[1]):
        raise ModelBuildError("词典中心形状异常", {"shape": list(centers.shape)})
    if not np.isfinite(compactness) or not np.all(np.isfinite(centers)):
        raise ModelBuildError("KMeans 结果含非有限值")
    if labels is None:
        raise ModelBuildError("KMeans 未返回簇标签，无法检查空簇")
    counts = np.bincount(labels.ravel(), minlength=k)
    empty = np.flatnonzero(counts == 0)
    if empty.size:
        raise ModelBuildError(
            "KMeans 产生空簇，不发布残缺词典", {"empty_clusters": empty.tolist()}
        )
    params = {
        **stats,
        "algorithm": "cv2.kmeans",
        "init": "KMEANS_PP_CENTERS",
        "K": k,
        "max_iter": config.max_iter,
        "epsilon": float(config.epsilon),
        "attempts": config.attempts,
        "opencv_rng_seed": config.seed,
        "compactness": float(compactness),
        "min_cluster_size": int(counts.min()),
        "descriptor_dtype": str(data.dtype),
    }
    return Vocabulary(centers=centers, params=params)


def assign_words(descriptors: np.ndarray, centers: np.ndarray) -> np.ndarray:
    """最近词典中心硬分配（欧氏距离平方，批量计算避免 Python 循环）。"""
    if descriptors.size == 0:
        return np.zeros((0,), dtype=np.int32)
    desc = np.asarray(descriptors, dtype=np.float32)
    # ||x-c||² = ||x||² + ||c||² - 2 x·c
    d2 = (
        np.sum(desc * desc, axis=1, keepdims=True)
        + np.sum(centers * centers, axis=1)[None, :]
        - 2.0 * (desc @ centers.T)
    )
    return np.argmin(d2, axis=1).astype(np.int32)