"""图像识别（屏幕找图）：模板匹配 + 取图 + 整图相似度比对。
"""

from just_go._internal.settings import IMAGE_PATH

from .actions import find_image, wait_image
from .capture import grab, screen_size
from .similarity import (
    SimilarityResult,
    aspect_ratio,
    compare_image,
    silhouette_canvas,
    ssim,
    ssim_heatmap,
    ssim_map,
    to_png_bytes,
    worst_region_ssim,
)

__all__ = [
    "find_image",
    "wait_image",
    "grab",
    "screen_size",
    "compare_image",
    "SimilarityResult",
    "ssim",
    "ssim_map",
    "worst_region_ssim",
    "silhouette_canvas",
    "aspect_ratio",
    "ssim_heatmap",
    "to_png_bytes",
    "IMAGE_PATH",
]
