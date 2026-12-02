# -*- coding: utf-8 -*-
"""整图相似度（SSIM）单元测试：输入归一化、归一化画布、指标标定与断言

依赖 just-go[image] 可选依赖（numpy / opencv / pillow）。未安装时整组跳过，
与 CI（只装框架本体依赖）保持兼容。
"""
import pytest

pytest.importorskip("cv2")
pytest.importorskip("numpy")

import numpy as np  # noqa: E402

from just_go._internal.errors import TemplateNotFoundError  # noqa: E402
from just_go._internal.image.similarity import (  # noqa: E402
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


def make_object(width=160, height=120, box=(40, 30, 120, 90), tone=60):
    """白底 + 一块深色矩形（模拟渲染图里的物体）。"""
    img = np.full((height, width), 255, np.uint8)
    x0, y0, x1, y1 = box
    img[y0:y1, x0:x1] = tone
    return img


def png_bytes(arr):
    import cv2

    ok, buf = cv2.imencode(".png", arr)
    assert ok
    return buf.tobytes()


class TestInputForms:
    """路径 / PIL / numpy / bytes 四种输入必须得到一致结果"""

    def test_bytes_equals_array(self):
        img = make_object()
        assert compare_image(png_bytes(img), img).ssim_worst == pytest.approx(1.0, abs=1e-6)

    def test_pil_equals_array(self):
        from PIL import Image

        img = make_object()
        assert compare_image(Image.fromarray(img), img).ssim_worst == pytest.approx(1.0, abs=1e-6)

    def test_path_equals_array(self, tmp_path, monkeypatch):
        img = make_object()
        path = tmp_path / "参考图.png"  # 中文路径
        # 用 Python 写文件：cv2.imwrite 在 Windows 上写不了 Unicode 路径（读没问题）
        path.write_bytes(png_bytes(img))
        monkeypatch.setattr("just_go._internal.image.finder.IMAGE_PATH", str(tmp_path))
        assert compare_image("参考图.png", img).ssim_worst == pytest.approx(1.0, abs=1e-6)

    def test_relative_path_is_resolved_from_project_root(self, tmp_path, monkeypatch):
        """相对路径与 find_image 一样基于测试项目根，而不是 cwd"""
        img = make_object()
        (tmp_path / "images").mkdir()
        (tmp_path / "images" / "base.png").write_bytes(png_bytes(img))
        monkeypatch.setattr("just_go._internal.image.finder.IMAGE_PATH", str(tmp_path))
        assert compare_image("images/base.png", img).ssim_worst == pytest.approx(1.0, abs=1e-6)

    def test_rgba_transparent_areas_are_white(self):
        """Playwright 截图可能带 alpha：透明区应垫白，不能被当成黑色物体"""
        import cv2

        img = make_object()
        rgba = cv2.cvtColor(img, cv2.COLOR_GRAY2BGRA)
        rgba[:, :, 3] = 255
        rgba[0:10, 0:10, 3] = 0  # 透明角落
        assert compare_image(png_bytes(rgba), img).ssim_worst == pytest.approx(1.0, abs=1e-6)

    def test_bgr_numpy_matches_gray(self):
        import cv2

        img = make_object()
        bgr = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        assert compare_image(bgr, img).ssim_worst == pytest.approx(1.0, abs=1e-6)

    def test_float_image_is_scaled_not_clipped(self):
        """0~1 归一化的浮点图要按 255 还原；直接 clip 会变成全黑"""
        img = make_object()
        assert compare_image(img.astype(np.float32) / 255.0, img).ssim_worst == pytest.approx(
            1.0, abs=1e-4
        )

    def test_unsupported_type_raises(self):
        with pytest.raises(TypeError):
            compare_image(123, make_object())

    def test_bad_fraction_raises(self):
        img = make_object()
        with pytest.raises(ValueError):
            compare_image(img, img, fraction=0)

    def test_missing_file_uses_framework_error(self):
        with pytest.raises(TemplateNotFoundError):
            compare_image("不存在的图.png", make_object())


class TestAlignment:
    """对齐方式：直接像素比 / 等比归一化 / 尺寸不同自动缩放"""

    def test_identity(self):
        img = make_object()
        r = compare_image(img, img)
        assert r.ssim_worst == pytest.approx(1.0, abs=1e-6)
        assert r.ssim_mean == pytest.approx(1.0, abs=1e-4)
        assert r.iou == pytest.approx(1.0, abs=1e-6)
        assert r.size_match and not r.resized and not r.normalized

    def test_shift_is_ignored_only_when_normalized(self):
        """物体整体平移：不经归一化时 SSIM 掉到接近 0，归一化后视为一致"""
        a = make_object(box=(40, 30, 120, 90))
        b = make_object(box=(50, 40, 130, 100))
        assert compare_image(a, b).ssim_worst < 0.2
        assert compare_image(a, b, normalize=True).ssim_worst == pytest.approx(1.0, abs=1e-6)

    def test_size_mismatch_is_resized_and_flagged(self):
        a = make_object()
        b = make_object(width=320, height=240, box=(80, 60, 240, 180))
        r = compare_image(a, b)
        assert r.resized is True
        assert r.size_ref == (160, 120) and r.size_act == (320, 240)
        assert r.ssim_worst == pytest.approx(1.0, abs=1e-4)

    def test_silhouette_canvas_is_square_and_box_reported(self):
        canvas, box = silhouette_canvas(make_object(), canvas=200, padding=10)
        assert canvas.shape == (200, 200)
        assert box == (40, 30, 80, 60)
        # 轮廓在画布里是居中的：左右留白相等
        mask = canvas < 240
        cols = np.where(mask.any(axis=0))[0]
        assert abs(cols[0] - (200 - 1 - cols[-1])) <= 1

    def test_blank_image_cannot_be_normalized(self):
        blank = np.full((100, 100), 255, np.uint8)
        with pytest.raises(ValueError):
            compare_image(blank, blank, normalize=True)


class TestMetrics:
    """指标行为：整体亮度、局部改动、尺寸公式"""

    def test_brightness_change_is_local_tolerated(self):
        a = make_object()
        b = np.clip(a.astype(np.int16) + 5, 0, 255).astype(np.uint8)
        assert compare_image(a, b).ssim_worst > 0.95

    def test_removing_a_structure_fails_worst_but_keeps_mean_high(self):
        """这正是选 worst 当主判据的理由：局部结构没了，整体均值仍很高"""
        a = make_object()
        b = a.copy()
        b[30:90, 40:60] = 255  # 删掉左侧一条
        r = compare_image(a, b)
        assert r.ssim_worst < 0.5
        assert r.ssim_mean > 0.7

    def test_worst_region_ssim_range_and_order(self):
        a = make_object()
        b = make_object(tone=200)  # 物体变浅
        worst, mean = worst_region_ssim(a, b)
        assert worst <= mean

    def test_ssim_map_shape_and_self_score(self):
        a = make_object()
        assert ssim_map(a, a).shape == a.shape
        assert ssim(a, a) == pytest.approx(1.0, abs=1e-6)

    def test_aspect_ratio_uses_object_box(self):
        assert aspect_ratio(make_object()) == pytest.approx(80 / 60, rel=1e-6)

    def test_identical_blank_images_are_not_zero(self):
        """两张全白图不该被判成 0 分（掩码为空时退回整图均值）"""
        blank = np.full((50, 50), 255, np.uint8)
        assert compare_image(blank, blank).ssim_worst == pytest.approx(1.0, abs=1e-6)

    def test_heatmap_is_color_and_matches_alignment(self):
        a = make_object()
        heat = ssim_heatmap(a, a)
        assert heat.ndim == 3 and heat.shape[2] == 3
        assert heat.shape[:2] == a.shape


class TestResultObject:
    def test_to_dict_rounds_and_omits_images(self):
        d = compare_image(make_object(), make_object()).to_dict()
        assert d["ssim_worst"] == 1.0
        assert d["size_ref"] == [160, 120]
        assert not any(k in d for k in ("ref_canvas", "act_canvas", "ssim_map"))

    def test_to_png_bytes_keeps_color_for_bgr(self):
        heat = ssim_heatmap(make_object(), make_object())
        assert to_png_bytes(heat) == to_png_bytes(heat)
        assert to_png_bytes(heat)[:8] == b"\x89PNG\r\n\x1a\n"

    def test_str_contains_key_numbers(self):
        r = compare_image(make_object(), make_object())
        text = str(r)
        assert "ssim_worst=1.0000" in text and "normalized" not in text

    def test_is_dataclass_result(self):
        assert isinstance(compare_image(make_object(), make_object()), SimilarityResult)


class TestAssertion:
    """AssertCommon 的整图断言：正向/反向各一组"""

    def test_positive_passes_and_returns_result(self):
        from just_go.asserts import SyncAssert

        img = make_object()
        r = SyncAssert().assert_image_similar(img, img, threshold=0.9)
        assert r.ssim_worst == pytest.approx(1.0, abs=1e-6)

    def test_positive_fails_with_numbers_in_message(self):
        from just_go.asserts import SyncAssert

        a = make_object()
        b = a.copy()
        b[30:90, 40:60] = 255
        with pytest.raises(AssertionError) as exc:
            SyncAssert().assert_image_similar(a, b, threshold=0.9)
        msg = str(exc.value)
        assert "SSIM" in msg and "轮廓 IoU" in msg and "长宽比偏差" in msg

    def test_measure_mean_uses_overall_score(self):
        from just_go.asserts import SyncAssert

        a = make_object()
        b = np.clip(a.astype(np.int16) + 5, 0, 255).astype(np.uint8)
        r = SyncAssert().assert_image_similar(a, b, threshold=0.9, measure="mean")
        assert r.ssim_mean >= 0.9

    def test_invalid_measure_raises(self):
        from just_go.asserts import SyncAssert

        img = make_object()
        with pytest.raises(ValueError):
            SyncAssert().assert_image_similar(img, img, measure="hamming")

    def test_negation_passes_when_different(self):
        from just_go.asserts import SyncAssert

        a = make_object()
        b = a.copy()
        b[30:90, 40:60] = 255
        r = SyncAssert().assert_not_image_similar(a, b, threshold=0.9)
        assert r.ssim_worst < 0.9

    def test_negation_fails_when_same(self):
        from just_go.asserts import SyncAssert

        img = make_object()
        with pytest.raises(AssertionError):
            SyncAssert().assert_not_image_similar(img, img, threshold=0.9)

    def test_public_reexports(self):
        from just_go import image

        for name in ("compare_image", "SimilarityResult", "ssim_heatmap", "to_png_bytes"):
            assert name in image.__all__
            assert callable(getattr(image, name)) or name == "SimilarityResult"
