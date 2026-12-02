"""图像相似度：SSIM（结构相似度）+ 轮廓指标。

与 ``find_image`` 的分工：

- ``find_image``：在一张大图里**找**小图的位置（模板匹配，位置敏感）；
- ``compare_image``：比较两张**整图**的内容是否一致（位置不敏感，看形状/明暗/遮挡）。

为什么不用 ``find_image`` 的分数当整体相似度：模板匹配会在搜索图里平移找最像的
位置，整幅图当模板时大面积一致会稀释局部差异——实测把一条引脚整条删掉，
``find_image`` 仍给 0.91。SSIM 逐像素比较局部结构，再取「最差的一小块区域」的
均值，才能稳定抓到局部改版（删引脚后最差区域只有 0.47）。

输入形式统一（reference / actual 都支持）：

- 文件路径（``str`` / ``Path``，支持中文路径；相对路径基于测试项目根，与 ``find_image`` 一致）
- ``PIL.Image``
- ``numpy`` 图像（二维灰度，或三通道 BGR——与 :func:`just_go.image.grab` 一致）
- PNG / JPEG 字节（``bytes``）——Playwright 的 ``locator.screenshot()`` 返回值可直接传

``normalize`` 的两种模式：

- ``True``：先裁到物体的轮廓外接框，再等比缩放并居中到同一画布。适用于白底
  渲染图（画布大小、物体位置不同，但内容相同）。
- ``False``（默认）：直接按像素比。尺寸不同时把 actual 缩放到 reference 尺寸，
  并在结果里标记 ``resized=True``——尺寸本身不一致也值得关注，所以不隐藏。

各项默认值（相似度门槛、fraction、background、canvas、padding）来自 config.ini
的 [image] 节，函数入参传 None 表示使用配置值。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import cv2
import numpy as np
from PIL import Image as PILImage

from just_go._internal.logger import logger
from just_go._internal.settings import config

from .finder import _load_image_bgr, _resolve_image_path

__all__ = [
    "SimilarityResult",
    "compare_image",
    "ssim",
    "ssim_map",
    "worst_region_ssim",
    "silhouette_canvas",
    "aspect_ratio",
    "ssim_heatmap",
    "to_png_bytes",
]

#: SSIM 的高斯窗尺寸与标准差（Wang et al. 2004 的标准取法，算法常量，不开放配置）
_SSIM_WINDOW = 11
_SSIM_SIGMA = 1.5


# 以下默认值来自 config.ini 的 [image] 节（运行时读取，可在 conftest 里改）。
# 函数签名里用 None 表示「不传就用配置值」，这样配置改了立即生效。
def _conf(name: str):
    return getattr(config.image, name)


# ---------------------------------------------------------------- 输入归一化


def _pil_to_gray(img: PILImage.Image) -> np.ndarray:
    """PIL 图转灰度；带透明通道的先垫白底，避免透明区被当成黑色物体。"""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = PILImage.new("RGBA", rgba.size, (255, 255, 255, 255))
        img = PILImage.alpha_composite(background, rgba)
    return np.ascontiguousarray(np.asarray(img.convert("L")))


def _array_to_gray(arr: np.ndarray) -> np.ndarray:
    """numpy 图统一成灰度；4 通道（BGRA）按白底合成，与 PIL 行为一致。"""
    if arr.ndim == 2:
        return np.ascontiguousarray(arr)
    if arr.ndim != 3:
        raise ValueError(f"无法识别的图像形状：{arr.shape}")
    channels = arr.shape[2]
    if channels == 2:  # 灰度 + alpha
        arr = arr[:, :, 0]
        return np.ascontiguousarray(arr)
    if channels == 1:
        return np.ascontiguousarray(arr[:, :, 0])
    if channels == 4:  # BGRA：按 alpha 垫白，透明区不算物体
        color = arr[:, :, :3].astype(np.float32)
        alpha = (arr[:, :, 3].astype(np.float32) / 255.0)[:, :, None]
        white = 255.0 * (1.0 - alpha)
        merged = np.clip(color * alpha + white, 0, 255).astype(np.uint8)
        return cv2.cvtColor(merged, cv2.COLOR_BGR2GRAY)
    return cv2.cvtColor(arr, cv2.COLOR_BGR2GRAY)


def _load_gray(image: Any) -> np.ndarray:
    """把各种输入统一成 uint8 二维灰度数组。"""
    if isinstance(image, np.ndarray):
        arr = image
        if arr.size == 0:
            raise ValueError("图像数组为空")
        if arr.dtype != np.uint8:
            if not np.issubdtype(arr.dtype, np.number):
                raise TypeError(f"图像数组的 dtype 必须是数值类型，收到：{arr.dtype}")
            if np.issubdtype(arr.dtype, np.floating) and float(arr.max(initial=0)) <= 1.0:
                # 0~1 归一化的浮点图（PIL / matplotlib 常见）按 255 还原，否则整幅接近全黑
                arr = arr * 255.0
            arr = np.clip(arr, 0, 255).astype(np.uint8)
        return _array_to_gray(arr)
    if isinstance(image, (bytes, bytearray, memoryview)):
        buf = np.frombuffer(bytes(image), dtype=np.uint8)
        if buf.size == 0:
            raise ValueError("图片字节为空")
        # UNCHANGED 保留 alpha，走 _array_to_gray 的白底合成
        arr = cv2.imdecode(buf, cv2.IMREAD_UNCHANGED)
        if arr is None:
            raise ValueError("无法解码图片字节（不是有效的 PNG / JPEG 数据）")
        return _load_gray(arr)
    if isinstance(image, PILImage.Image):
        return _pil_to_gray(image)
    if isinstance(image, (str, os.PathLike)):
        # 走 finder 的路径解析：相对路径基于测试项目根（与 find_image 一致）,
        # 并用 np.fromfile + imdecode 读取以兼容 Windows 中文路径
        path = _resolve_image_path(image)
        return cv2.cvtColor(_load_image_bgr(Path(path)), cv2.COLOR_BGR2GRAY)
    raise TypeError(
        f"不支持的图像类型：{type(image)!r}（支持路径 / PIL.Image / numpy 图像 / bytes）"
    )


def to_png_bytes(image: Any) -> bytes:
    """把图片编码成 PNG 字节，便于附加到 allure 报告。

    路径 / PIL.Image / bytes 输入按灰度编码；三通道 numpy 数组（BGR）原样编码，
    这样 :func:`ssim_heatmap` 之类的彩色结果不会在附加时变成灰度。
    """
    if isinstance(image, np.ndarray) and image.ndim == 3:
        arr = image
        if arr.dtype != np.uint8:
            arr = np.clip(arr, 0, 255).astype(np.uint8)
    else:
        arr = _load_gray(image)
    ok, buf = cv2.imencode(".png", arr)
    if not ok:
        raise ValueError("PNG 编码失败")
    return buf.tobytes()


# ---------------------------------------------------------------- 轮廓归一化


def _aspect_of(gray: np.ndarray, background: int) -> float:
    """轮廓外接框的宽高比；没有轮廓时退回整图宽高比。"""
    mask = (gray < background).astype(np.uint8)
    _, _, w, h = cv2.boundingRect(mask)
    if w and h:
        return w / h
    height = gray.shape[0]
    return gray.shape[1] / height if height else 0.0


def aspect_ratio(image: Any, background: Optional[int] = None) -> float:
    """物体的轮廓外接框宽高比（用于补充 SSIM 对整体比例不敏感的短板）。"""
    return _aspect_of(_load_gray(image), _conf("background") if background is None else background)


def _silhouette_canvas_gray(
    gray: np.ndarray,
    canvas: Optional[int] = None,
    padding: Optional[int] = None,
    background: Optional[int] = None,
) -> Tuple[np.ndarray, Tuple[int, int, int, int]]:
    canvas = _conf("canvas") if canvas is None else int(canvas)
    padding = _conf("padding") if padding is None else int(padding)
    background = _conf("background") if background is None else int(background)
    if canvas <= 2 * padding:
        raise ValueError(f"canvas({canvas}) 必须大于 2 * padding({2 * padding})")
    mask = (gray < background).astype(np.uint8)
    x, y, w, h = cv2.boundingRect(mask)
    if not w or not h:
        raise ValueError("图片里没有非背景像素，无法提取轮廓（normalize=True 需要白底物体图）")
    scale = min((canvas - 2 * padding) / w, (canvas - 2 * padding) / h)
    size = (max(1, int(round(w * scale))), max(1, int(round(h * scale))))
    resized = cv2.resize(gray[y:y + h, x:x + w], size, interpolation=cv2.INTER_LANCZOS4)
    out = np.full((canvas, canvas), 255, np.uint8)
    ox, oy = (canvas - size[0]) // 2, (canvas - size[1]) // 2
    out[oy:oy + size[1], ox:ox + size[0]] = resized
    return out, (x, y, w, h)


def silhouette_canvas(
    image: Any,
    *,
    canvas: Optional[int] = None,
    padding: Optional[int] = None,
    background: Optional[int] = None,
) -> Tuple[np.ndarray, Tuple[int, int, int, int]]:
    """裁到轮廓外接框，等比缩放并居中到 canvas 画布。

    :return: (灰度画布 ndarray, 原图轮廓外接框 (x, y, w, h))
    """
    return _silhouette_canvas_gray(_load_gray(image), canvas, padding, background)


# ---------------------------------------------------------------- SSIM


@lru_cache(maxsize=1)
def _gauss_window() -> np.ndarray:
    kernel = cv2.getGaussianKernel(_SSIM_WINDOW, _SSIM_SIGMA)
    return np.outer(kernel, kernel)


def _ssim_map_f(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """标准 SSIM 图（11×11 高斯窗，σ=1.5，C1/C2 取标准值），输入须是 float 灰度图。"""
    if a.shape != b.shape:
        raise ValueError(f"两张图尺寸必须一致：{a.shape} vs {b.shape}")
    a = a.astype(np.float64, copy=False)
    b = b.astype(np.float64, copy=False)
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    window = _gauss_window()

    def filt(x: np.ndarray) -> np.ndarray:
        return cv2.filter2D(x, -1, window, borderType=cv2.BORDER_REFLECT)

    mu1, mu2 = filt(a), filt(b)
    sigma1 = filt(a * a) - mu1 * mu1
    sigma2 = filt(b * b) - mu2 * mu2
    sigma12 = filt(a * b) - mu1 * mu2
    return ((2 * mu1 * mu2 + c1) * (2 * sigma12 + c2)) / (
        (mu1 * mu1 + mu2 * mu2 + c1) * (sigma1 + sigma2 + c2)
    )


def ssim_map(a: Any, b: Any) -> np.ndarray:
    """逐像素 SSIM 图（float64，取值约 -1 ~ 1，1 表示局部完全一致）。"""
    return _ssim_map_f(
        _load_gray(a).astype(np.float64), _load_gray(b).astype(np.float64)
    )


def ssim(a: Any, b: Any) -> float:
    """整图平均 SSIM（0~1）。大面积一致会稀释局部差异，判断局部改版用 worst_region_ssim。"""
    return float(ssim_map(a, b).mean())


def _worst_from_map(
    scores: np.ndarray, mask: np.ndarray, fraction: float
) -> Tuple[float, float]:
    if not mask.any():
        # 两张图都没有物体（全白）：退回整图 SSIM，避免「两张空白图」被判成 0
        mean = float(scores.mean())
        return mean, mean
    values = np.sort(scores[mask])
    take = max(1, int(len(values) * fraction))
    return float(values[:take].mean()), float(values.mean())


def worst_region_ssim(
    a: Any,
    b: Any,
    fraction: Optional[float] = None,
    background: Optional[int] = None,
) -> Tuple[float, float]:
    """返回 (最差区域的 SSIM 均值, 物体区整体 SSIM 均值)。

    最差区域 = 物体遮罩内 SSIM 最低的 ``fraction`` 比例像素。实测：同一图 1.0000；
    整体亮度 +20 约 0.90；引脚区亮度 +20 约 0.56；删一根引脚约 0.47。
    """
    fraction = _conf("fraction") if fraction is None else fraction
    background = _conf("background") if background is None else background
    if not 0 < fraction <= 1:
        raise ValueError(f"fraction 必须在 (0, 1] 区间，收到：{fraction!r}")
    gray_a, gray_b = _load_gray(a), _load_gray(b)
    scores = _ssim_map_f(gray_a.astype(np.float64), gray_b.astype(np.float64))
    mask = (gray_a < background) | (gray_b < background)
    return _worst_from_map(scores, mask, fraction)


# ---------------------------------------------------------------- 综合比对


@dataclass(eq=False)
class SimilarityResult:
    """两张图的比对结果。

    ``ssim_worst`` 是主判据（局部差异），``ssim_mean`` 是物体区整体均值（参考信息）；
    ``iou`` 与 ``aspect_err`` 同样只作参考——它们对物体内部的明暗/遮挡差异不敏感。
    ``ref_canvas`` / ``act_canvas`` / ``ssim_map`` 是比对时实际使用的对齐图像与得分图，
    用于附加报告或排查，``to_dict()`` 不会包含它们。
    """

    ssim_worst: float
    ssim_mean: float
    iou: float
    aspect_ref: float
    aspect_act: float
    aspect_err: float
    size_ref: Tuple[int, int]
    size_act: Tuple[int, int]
    resized: bool = False
    normalized: bool = False
    ref_canvas: Optional[np.ndarray] = field(default=None, repr=False, compare=False)
    act_canvas: Optional[np.ndarray] = field(default=None, repr=False, compare=False)
    ssim_map: Optional[np.ndarray] = field(default=None, repr=False, compare=False)

    @property
    def size_match(self) -> bool:
        """两张原图尺寸是否一致。"""
        return self.size_ref == self.size_act

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ssim_worst": round(self.ssim_worst, 4),
            "ssim_mean": round(self.ssim_mean, 4),
            "iou": round(self.iou, 4),
            "aspect_ref": round(self.aspect_ref, 4),
            "aspect_act": round(self.aspect_act, 4),
            "aspect_err": round(self.aspect_err, 4),
            "size_ref": list(self.size_ref),
            "size_act": list(self.size_act),
            "size_match": self.size_match,
            "resized": self.resized,
            "normalized": self.normalized,
        }

    def __str__(self) -> str:
        return (
            f"<SimilarityResult ssim_worst={self.ssim_worst:.4f} "
            f"ssim_mean={self.ssim_mean:.4f} iou={self.iou:.4f} "
            f"aspect_err={self.aspect_err:.4f} "
            f"size={self.size_ref}->{self.size_act}"
            f"{' resized' if self.resized else ''}"
            f"{' normalized' if self.normalized else ''}>"
        )


def _resize_to(gray: np.ndarray, size: Tuple[int, int]) -> np.ndarray:
    """把 gray 缩放到 (宽, 高)：整体缩小用 INTER_AREA（抗锯齿），放大用 INTER_CUBIC。"""
    width, height = size
    shrinking = width * height < gray.shape[0] * gray.shape[1]
    interp = cv2.INTER_AREA if shrinking else cv2.INTER_CUBIC
    return cv2.resize(gray, (width, height), interpolation=interp)


def _align_gray(
    ref_gray: np.ndarray,
    act_gray: np.ndarray,
    *,
    normalize: bool,
    canvas: Optional[int],
    padding: Optional[int],
    background: Optional[int],
) -> Tuple[np.ndarray, np.ndarray, bool]:
    """把两张灰度图对齐到同一尺寸，返回 (参考画布, 实际画布, 是否缩放)。"""
    if normalize:
        try:
            ref_canvas, _ = _silhouette_canvas_gray(ref_gray, canvas, padding, background)
        except ValueError as exc:
            raise ValueError(f"参考图无法提取轮廓（normalize=True 需要白底物体图）：{exc}") from exc
        try:
            act_canvas, _ = _silhouette_canvas_gray(act_gray, canvas, padding, background)
        except ValueError as exc:
            raise ValueError(f"实际图无法提取轮廓（normalize=True 需要白底物体图）：{exc}") from exc
        return ref_canvas, act_canvas, False
    if ref_gray.shape != act_gray.shape:
        size = (ref_gray.shape[1], ref_gray.shape[0])
        return ref_gray, _resize_to(act_gray, size), True
    return ref_gray, act_gray, False


def compare_image(
    reference: Any,
    actual: Any = None,
    *,
    normalize: bool = False,
    fraction: Optional[float] = None,
    background: Optional[int] = None,
    canvas: Optional[int] = None,
    padding: Optional[int] = None,
) -> SimilarityResult:
    """比较两张整图的相似度，返回 SSIM（worst / mean）、轮廓 IoU 与长宽比偏差。

    参数（除 normalize 外，None 表示用 config.ini 的 [image] 节默认值）：
        reference  参考图（路径 / PIL.Image / numpy 图像 / bytes）
        actual     实际图，同上；**省略时截取当前全屏**（与 find_image 的 source=None 一致）
        normalize  True = 先裁轮廓并等比归一化到同一画布（白底渲染图）；
                   False = 直接按像素比，尺寸不同时把 actual 缩放到 reference 尺寸
        fraction   worst 判据取最低的这块比例像素（默认 image.fraction = 0.05）
        background 轮廓/掩码的灰度阈值（默认 image.background = 240）
        canvas/padding  normalize=True 时的画布边长与留白（默认 image.canvas / padding）
    """
    fraction = _conf("fraction") if fraction is None else fraction
    background = _conf("background") if background is None else int(background)
    if not 0 < fraction <= 1:
        raise ValueError(f"fraction 必须在 (0, 1] 区间，收到：{fraction!r}")
    if actual is None:
        from . import capture

        actual = capture.grab()
    ref_gray, act_gray = _load_gray(reference), _load_gray(actual)
    size_ref = (ref_gray.shape[1], ref_gray.shape[0])
    size_act = (act_gray.shape[1], act_gray.shape[0])
    aspect_ref, aspect_act = (
        _aspect_of(ref_gray, background),
        _aspect_of(act_gray, background),
    )

    ref_canvas, act_canvas, resized = _align_gray(
        ref_gray,
        act_gray,
        normalize=normalize,
        canvas=canvas,
        padding=padding,
        background=background,
    )
    scores = _ssim_map_f(ref_canvas.astype(np.float64), act_canvas.astype(np.float64))
    mask = (ref_canvas < background) | (act_canvas < background)
    ssim_worst, ssim_mean = _worst_from_map(scores, mask, fraction)

    ref_mask, act_mask = ref_canvas < background, act_canvas < background
    union = int((ref_mask | act_mask).sum())
    iou = float((ref_mask & act_mask).sum() / union) if union else 0.0
    aspect_err = abs(aspect_ref - aspect_act) / aspect_ref if aspect_ref else 1.0

    result = SimilarityResult(
        ssim_worst=ssim_worst,
        ssim_mean=ssim_mean,
        iou=iou,
        aspect_ref=aspect_ref,
        aspect_act=aspect_act,
        aspect_err=aspect_err,
        size_ref=size_ref,
        size_act=size_act,
        resized=resized,
        normalized=normalize,
        ref_canvas=ref_canvas,
        act_canvas=act_canvas,
        ssim_map=scores,
    )
    logger.trace("图像比对：{}", result)
    return result


def ssim_heatmap(
    reference: Any,
    actual: Any,
    *,
    normalize: bool = False,
    background: Optional[int] = None,
    canvas: Optional[int] = None,
    padding: Optional[int] = None,
) -> np.ndarray:
    """SSIM 热力图（BGR，用 JET 配色）：蓝色 = 差异大，红色 = 一致。

    对齐方式与 :func:`compare_image` 完全一致，可直接作为报告附件。
    """
    ref_gray, act_gray = _load_gray(reference), _load_gray(actual)
    ref_canvas, act_canvas, _ = _align_gray(
        ref_gray,
        act_gray,
        normalize=normalize,
        canvas=canvas,
        padding=padding,
        background=background,
    )
    scores = _ssim_map_f(ref_canvas.astype(np.float64), act_canvas.astype(np.float64))
    lut = np.clip(scores * 255.0, 0, 255).astype(np.uint8)
    return cv2.applyColorMap(lut, cv2.COLORMAP_JET)
