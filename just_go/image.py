"""图像识别：屏幕找图、整图相似度比对与等待（可选依赖）。

安装：
    pipenv install "just-go[image]"

对外函数（完整参数说明见 help(find_image) / help(compare_image)）：
    find_image(*images, similarity=None, retries=None, retry_interval=None,
               grayscale=None, source=None, return_all=False, required=False,
               method=None, search_dirs=None) -> FindResult
    wait_image(*images, similarity=None, timeout=None, interval=None,
               grayscale=None, source=None, method=None,
               search_dirs=None) -> FindResult
    compare_image(reference, actual=None, normalize=False, fraction=None,
                  background=None, canvas=None, padding=None) -> SimilarityResult
    grab(region=None) -> numpy.ndarray          # 当前屏幕画面，BGR 三通道
    screen_size() -> (width, height)

用法：
    from just_go.image import find_image, wait_image, compare_image

    r = find_image("images/login_btn")          # 后缀可省略；相对路径基于项目根
    if r:                                       # FindResult 可直接当布尔用
        x, y = r.match.center                   # 真实屏幕坐标（已含多显示器偏移）
        print(r.match.score)                    # 相似度 0~1

    r = wait_image("success_tip", timeout=10)   # 轮询直到出现
    if not r:
        print(r.best_score, r.best_path)        # 最接近的一次，便于排查

    assert find_image("status_bar", required=True)   # 找不到时抛 MatchNotFoundError

    # 整图比对（找图 vs 比图的分工见下）
    s = compare_image("images/expected.png", actual="images/actual.png")
    print(s.ssim_worst, s.ssim_mean, s.iou, s.aspect_err)

返回对象（未命中同样有值，不会返回 None）：
    FindResult.found / match / matches / attempts / best_score / best_path / origin
    Match.x / y / center / width / height / score
    SimilarityResult.ssim_worst / ssim_mean / iou / aspect_ref / aspect_act /
        aspect_err / size_ref / size_act / size_match / resized / normalized

找图 vs 比图：
    find_image   在一张大图里**找**小图的位置，位置敏感，适合点按钮、查状态栏；
    compare_image  比较两张**整图**内容是否一致，位置不敏感，适合渲染结果、
                 截图基线（SSIM 主判据 + 轮廓 IoU / 长宽比作参考）。
    整幅图直接当模板传给 find_image 会因平移搜索导致分数虚高，别这么用。

关键参数：
    source  None=全屏；也可传 (x, y, w, h) 屏幕区域、截图文件路径、PIL.Image、
            numpy 图像、无参可调用对象。传图片或内存图像时命中坐标是图内坐标。
    method  ccoeff（默认，抗整体亮度偏移）/ corr（纯色块更敏感）/ sqdiff（差值平方）
    similarity  1.0 表示 100%，也接受百分数写法（90 表示 90%）
    actual  省略 compare_image 的 actual 时截取当前全屏，与 source=None 一致。
    normalize  True = 先裁物体轮廓再等比归一化到同一画布（白底渲染图/截图基线）。
            图片输入支持：文件路径（相对路径基于项目根）、PIL.Image、numpy 图像、
            PNG/JPEG 字节。
    None 默认值  上述参数传 None 时读取 config.ini 的 [image] 节（可用
            just-go config image 查看当前值，在 conftest 里改即时生效）。


未安装可选依赖时 import just_go.image 不会失败，
只有真正取用其中符号时才抛带安装指引的 SoftwareNotInstallError。
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from just_go._internal.errors import SoftwareNotInstallError
from just_go._internal.settings import IMAGE_PATH  # 不依赖 opencv，未装可选依赖时也能读

if TYPE_CHECKING:  # 仅用于 IDE 补全与静态检查
    from just_go._internal.image import (  # noqa: F401
        SimilarityResult,
        aspect_ratio,
        compare_image,
        find_image,
        grab,
        screen_size,
        silhouette_canvas,
        ssim,
        ssim_heatmap,
        ssim_map,
        to_png_bytes,
        wait_image,
        worst_region_ssim,
    )

__all__ = [
    "find_image",
    "wait_image",
    "compare_image",
    "SimilarityResult",
    "ssim",
    "ssim_map",
    "worst_region_ssim",
    "silhouette_canvas",
    "aspect_ratio",
    "ssim_heatmap",
    "to_png_bytes",
    "grab",
    "screen_size",
    "IMAGE_PATH",
]

_INSTALL_HINT = 'pipenv install "just-go[image]"'


def __getattr__(name: str) -> Any:
    """惰性取实现模块的符号，缺依赖时给出带安装命令的框架异常。"""
    if name not in __all__:
        raise AttributeError(f"module 'just_go.image' has no attribute {name!r}")
    try:
        from just_go._internal import image as _impl
    except ImportError as exc:
        raise SoftwareNotInstallError(
            "图像识别依赖（numpy / opencv-python-headless）", _INSTALL_HINT
        ) from exc
    return getattr(_impl, name)
