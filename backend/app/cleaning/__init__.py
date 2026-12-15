"""清洗几何模块：把「给定四角 → 透视校正 → 正方形成品 + 质检指标」做成纯内存能力。"""

from .quad import CleaningError, CleanResult, clean_tile, clean_tile_normalized, normalize_quad

__all__ = [
    "CleanResult",
    "CleaningError",
    "clean_tile",
    "clean_tile_normalized",
    "normalize_quad",
]