# -*- coding: utf-8 -*-
"""plugin._page_setup：浏览器类型与登录态参数构造（不启动浏览器）"""
import os

import pytest

from just_go._internal.errors import ConfigError
from just_go._internal.plugin import _page_setup, config


def _restore():
    config.run.browser_type = "chromium"
    config.run.storage_state = ""
    config.run.window_size = ""
    config.run.viewport = ""


def test_default_browser_type():
    try:
        _restore()
        setup = _page_setup()
        assert setup["browser_type"] == "chromium"
        assert "storage_state" not in setup["context"]
    finally:
        _restore()


def test_switch_browser_type():
    try:
        _restore()
        config.run.browser_type = "firefox"
        setup = _page_setup()
        assert setup["browser_type"] == "firefox"
    finally:
        _restore()


def test_invalid_browser_type_raises():
    try:
        _restore()
        config.run.browser_type = "safari"
        with pytest.raises(ConfigError, match="浏览器类型"):
            _page_setup()
    finally:
        _restore()


def test_storage_state_absolute_path():
    try:
        _restore()
        state = os.path.abspath(__file__)  # 用存在的文件模拟 state
        config.run.storage_state = state
        setup = _page_setup()
        assert setup["context"]["storage_state"] == state
    finally:
        _restore()


def test_storage_state_relative_resolves_against_rootdir():
    try:
        _restore()
        from just_go._internal.settings import ROOTDIR

        config.run.storage_state = os.path.relpath(__file__, ROOTDIR)
        setup = _page_setup()
        assert os.path.isabs(setup["context"]["storage_state"])
        assert os.path.exists(setup["context"]["storage_state"])
    finally:
        _restore()


def test_storage_state_missing_file_skipped():
    """首次运行还没有登录态文件：跳过加载，不中断整个套件"""
    try:
        _restore()
        config.run.storage_state = "_no_such_state_xxx.json"
        setup = _page_setup()
        assert "storage_state" not in setup["context"]
    finally:
        _restore()


def test_parse_slow_mo_accepts_decimal_value():
    """配置写成 0.5（本意是秒）时按毫秒取整，而不是直接 ValueError"""
    from just_go._internal.plugin import _parse_slow_mo

    assert _parse_slow_mo("0.5") == 0
    assert _parse_slow_mo("500") == 500
    assert _parse_slow_mo(1000) == 1000


def test_parse_slow_mo_invalid_value_raises_config_error():
    from just_go._internal.plugin import _parse_slow_mo

    with pytest.raises(ConfigError, match="slow_time"):
        _parse_slow_mo("fast")


def test_case_title_tolerates_item_without_obj():
    """非 Function item（doctest 等）没有 obj，取标题不能抛 AttributeError"""
    from just_go._internal.plugin import _case_title

    class FakeItem:
        obj = None
        name = "test_x"

    assert _case_title(FakeItem()) == "未命名用例"


def test_pytest_configure_applies_parsed_env(monkeypatch, tmp_path):
    """--env 在 pytest_configure 才解析完成，要在那里再刷新一次被测地址。

    测试项目 conftest 顶部的 setup_env() 早于参数解析，只靠它会让 --env 永远落到 dev。
    """
    from just_go._internal import plugin

    monkeypatch.setattr(plugin, "TMP_REPORT_PATH", str(tmp_path / "report"))
    calls = []
    monkeypatch.setattr(plugin, "apply_env", lambda env=None: calls.append(env))

    class FakeConfig:
        option = type("Opt", (), {})()

        def getoption(self, name, default=None):
            return {"--env": "prod", "--record": "no", "numprocesses": None}.get(
                name, default
            )

    plugin.pytest_configure(FakeConfig())
    assert calls == ["prod"]


# ---------------------------------------------------------------------------
# pytest-xdist 并行支持：worker 隔离 / 结果合并 / 报告只在主进程生成
# ---------------------------------------------------------------------------

class _FakePytestConfig:
    """pytest_configure 只用到 getoption('--env' / '--record' / '--report-single-mode')"""

    def __init__(self, record="no", numprocesses=None):
        self.option = type("Opt", (), {})()
        self._opts = {"--env": None, "--record": record, "numprocesses": numprocesses}

    def getoption(self, name, default=None):
        return self._opts.get(name, default)


def test_apply_worker_isolation_in_worker(monkeypatch, tmp_path):
    """worker 把 allure 结果目录切到 gwN 子目录，tools 里的常量同步更新"""
    from just_go._internal import plugin, tools

    base = str(tmp_path / "report")
    monkeypatch.setattr(plugin, "TMP_REPORT_PATH", base)
    monkeypatch.setattr(tools, "TMP_REPORT_PATH", base)
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw1")

    report_dir = plugin._apply_worker_isolation()

    assert report_dir == os.path.join(base, "gw1")
    assert plugin.TMP_REPORT_PATH == report_dir
    assert tools.TMP_REPORT_PATH == report_dir


def test_apply_worker_isolation_main_process_keeps_dir(monkeypatch, tmp_path):
    from just_go._internal import plugin

    base = str(tmp_path / "report")
    monkeypatch.setattr(plugin, "TMP_REPORT_PATH", base)
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)

    assert plugin._apply_worker_isolation() == base


def test_merge_worker_reports_worker_moves_back(monkeypatch, tmp_path):
    """xdist 下 worker 退出时把自己的结果并回主目录，并删掉私有子目录"""
    from just_go._internal import plugin

    base = tmp_path / "report"
    worker_dir = base / "gw1"
    worker_dir.mkdir(parents=True)
    (worker_dir / "a-result.json").write_text("{}", encoding="utf-8")
    (worker_dir / "b-attachment.webm").write_text("x", encoding="utf-8")
    (base / "environment.properties").write_text("a=1", encoding="utf-8")

    monkeypatch.setattr(plugin, "TMP_REPORT_PATH", str(worker_dir))
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw1")
    plugin._merge_worker_reports()

    assert sorted(p.name for p in base.iterdir()) == [
        "a-result.json",
        "b-attachment.webm",
        "environment.properties",
    ]
    assert not worker_dir.exists()


def test_merge_worker_reports_main_process_noop(monkeypatch, tmp_path):
    """串行/主进程没有私有子目录，合并不做任何事"""
    from just_go._internal import plugin

    base = tmp_path / "report"
    base.mkdir()
    (base / "a-result.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(plugin, "TMP_REPORT_PATH", str(base))
    monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)

    plugin._merge_worker_reports()

    assert (base / "a-result.json").exists()


def test_merge_worker_reports_name_collision_kept(monkeypatch, tmp_path):
    """两个 worker 的 UUID 撞名时保留两份，不静默覆盖"""
    from just_go._internal import plugin

    base = tmp_path / "report"
    worker_dir = base / "gw2"
    worker_dir.mkdir(parents=True)
    (base / "dup-result.json").write_text("main", encoding="utf-8")
    (worker_dir / "dup-result.json").write_text("worker", encoding="utf-8")

    monkeypatch.setattr(plugin, "TMP_REPORT_PATH", str(worker_dir))
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw2")
    plugin._merge_worker_reports()

    assert sorted(p.name for p in base.iterdir()) == [
        "dup-result.json",
        "dup-result.json.gw2",
    ]


def test_merge_worker_reports_ignores_other_worker_dirs(monkeypatch, tmp_path):
    """只搬自己 gwN 里的文件，别人的目录原样保留（别边跑边把同伴结果搬走）"""
    from just_go._internal import plugin

    base = tmp_path / "report"
    other = base / "gw0"
    other.mkdir(parents=True)
    (other / "x-result.json").write_text("{}", encoding="utf-8")
    mine = base / "gw1"
    mine.mkdir()
    (mine / "y-result.json").write_text("{}", encoding="utf-8")

    monkeypatch.setattr(plugin, "TMP_REPORT_PATH", str(mine))
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw1")
    plugin._merge_worker_reports()

    assert (other / "x-result.json").exists()          # 同伴的目录没被动
    assert (base / "y-result.json").exists()           # 自己的搬回主目录
    assert not mine.exists()


def test_generate_report_waits_for_other_workers(monkeypatch):
    """还有别的 worker 没收尾时不生成报告（否则会产出残缺 HTML）"""
    from just_go._internal import tools

    calls = []
    monkeypatch.setattr(tools.GenerateReport, "set_report_env", staticmethod(lambda: calls.append(1)))
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
    monkeypatch.setattr(tools.GenerateReport, "_last_worker_alive", lambda self: False)
    tools.GenerateReport().run()
    assert calls == []


def test_generate_report_runs_for_last_worker(monkeypatch):
    """最后一个 worker（或串行）负责生成报告"""
    from just_go._internal import tools

    calls = []
    monkeypatch.setattr(tools.GenerateReport, "set_report_env", staticmethod(lambda: calls.append(1)))
    monkeypatch.setattr(tools.GenerateReport, "_build_cmd", lambda self: ["true"])
    monkeypatch.setattr(tools, "ALLURE_PATH", "")  # 未装 allure：打印降级提示后返回
    monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw1")
    monkeypatch.setattr(tools.GenerateReport, "_last_worker_alive", lambda self: True)
    tools.GenerateReport().run()
    assert calls == [1]


# ---------------------------------------------------------------------------
# 录屏模式：page 默认 / desktop 与并行的冲突策略
# ---------------------------------------------------------------------------

class TestRecordMode:
    @staticmethod
    def _prepare(monkeypatch, mode, policy="warn", parallel=False):
        from just_go._internal import plugin

        monkeypatch.setattr(plugin, "enable_record", True)
        monkeypatch.setattr(plugin, "record_mode", "page")
        monkeypatch.setattr(plugin.settings_config.record, "mode", mode, raising=False)
        monkeypatch.setattr(
            plugin.settings_config.record, "on_desktop_parallel", policy, raising=False
        )
        monkeypatch.setattr(plugin, "is_parallel", lambda: parallel)
        return plugin

    def test_default_page_mode(self, monkeypatch):
        plugin = self._prepare(monkeypatch, "page")
        plugin._resolve_record_mode()
        assert plugin.record_mode == "page"
        assert plugin.enable_record is True

    def test_invalid_mode_raises(self, monkeypatch):
        plugin = self._prepare(monkeypatch, "screen")
        with pytest.raises(ConfigError, match="record.mode"):
            plugin._resolve_record_mode()

    def test_desktop_serial_is_allowed(self, monkeypatch):
        plugin = self._prepare(monkeypatch, "desktop", parallel=False)
        plugin._resolve_record_mode()
        assert plugin.record_mode == "desktop"
        assert plugin.enable_record is True

    def test_desktop_parallel_warn_keeps_recording(self, monkeypatch):
        plugin = self._prepare(monkeypatch, "desktop", "warn", parallel=True)
        plugin._resolve_record_mode()
        assert plugin.desktop_record_on_parallel == "warn"
        assert plugin.enable_record is True

    def test_desktop_parallel_off_disables_recording(self, monkeypatch):
        plugin = self._prepare(monkeypatch, "desktop", "off", parallel=True)
        plugin._resolve_record_mode()
        assert plugin.enable_record is False

    def test_desktop_parallel_error_marks_pending_error(self, monkeypatch):
        """error 策略不在 configure 里抛（xdist 会包成 INTERNALERROR），留到收集阶段"""
        plugin = self._prepare(monkeypatch, "desktop", "error", parallel=True)
        monkeypatch.setattr(plugin, "_desktop_parallel_error", "")
        plugin._resolve_record_mode()
        assert "desktop" in plugin._desktop_parallel_error
        assert plugin.enable_record is True


def test_record_disabled_skips_mode_resolution(monkeypatch):
    from just_go._internal import plugin

    monkeypatch.setattr(plugin, "enable_record", False)
    monkeypatch.setattr(plugin.settings_config.record, "mode", "not-a-mode", raising=False)
    plugin._resolve_record_mode()  # 不录屏时不校验，避免无关配置挡住整套用例


# ---------------------------------------------------------------------------
# CLI：并行参数解析
# ---------------------------------------------------------------------------

class TestCliParallel:
    def test_extract_short_flag(self):
        from just_go import cli

        workers, dist, rest = cli._extract_parallel(["-n", "4", "--tag", "L1"])
        assert (workers, dist, rest) == ("4", None, ["--tag", "L1"])

    def test_extract_attached_and_long_forms(self):
        from just_go import cli

        assert cli._extract_parallel(["-n4"])[:2] == ("4", None)
        assert cli._extract_parallel(["--numprocesses=3"])[:2] == ("3", None)
        assert cli._extract_parallel(["--parallel", "2"])[:2] == ("2", None)

    def test_extract_dist_kept_in_rest(self):
        from just_go import cli

        workers, dist, rest = cli._extract_parallel(["-n", "2", "--dist", "loadfile"])
        assert workers == "2"
        assert dist == "loadfile"
        assert rest == ["--dist", "loadfile"]

    def test_extract_missing_value_raises(self):
        from just_go import cli

        with pytest.raises(SystemExit):
            cli._extract_parallel(["-n"])

    def test_no_parallel_args(self):
        from just_go import cli

        assert cli._extract_parallel(["--tag", "L1"]) == (None, None, ["--tag", "L1"])


# ---------------------------------------------------------------------------
# 并行报告生成：多进程到齐后才生成唯一一份
# ---------------------------------------------------------------------------

class TestParallelReportGate:
    """并行时只由主进程生成报告：xdist 保证 worker 先退出、主进程最后收尾"""

    def test_worker_never_generates(self, monkeypatch):
        from just_go._internal import tools

        calls = []
        monkeypatch.setattr(tools.GenerateReport, "set_report_env", staticmethod(lambda: calls.append(1)))
        monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
        tools.GenerateReport().run()
        assert calls == []

    def test_main_process_generates(self, monkeypatch):
        from just_go._internal import tools

        calls = []
        monkeypatch.setattr(tools.GenerateReport, "set_report_env", staticmethod(lambda: calls.append(1)))
        monkeypatch.setattr(tools, "ALLURE_PATH", "")   # 未装 allure：降级提示后返回
        monkeypatch.delenv("PYTEST_XDIST_WORKER", raising=False)
        tools.GenerateReport().run()
        assert calls == [1]


# ---------------------------------------------------------------------------
# 窗口 / 视口固定：并行时窗口级联会让渲染变窄，需要能锁定尺寸
# ---------------------------------------------------------------------------

class TestWindowAndViewport:
    @staticmethod
    def _setup(width, height):
        from just_go._internal.settings import CONFIG_SPEC  # noqa: F401

        config.run.window_size = f"{width}x{height}" if width else ""

    def test_default_uses_maximized_and_no_viewport(self):
        try:
            _restore()
            setup = _page_setup()
            assert setup["launch"]["args"] == ["--start-maximized"]
            assert setup["context"]["no_viewport"] is True
            assert "viewport" not in setup["context"]
        finally:
            _restore()

    def test_window_size_replaces_maximized(self):
        """固定窗口时去掉 --start-maximized，否则窗口尺寸仍跟着屏幕走"""
        try:
            _restore()
            config.run.window_size = "1920x1080"
            setup = _page_setup()
            assert setup["launch"]["args"] == ["--window-size=1920,1080"]
            assert "--start-maximized" not in setup["launch"]["args"]
        finally:
            _restore()

    def test_viewport_sets_context_and_drops_no_viewport(self):
        """给了 viewport 就不能留 no_viewport，否则视口配置不生效"""
        try:
            _restore()
            config.run.viewport = "1920 * 1080"
            setup = _page_setup()
            assert setup["context"]["viewport"] == {"width": 1920, "height": 1080}
            assert "no_viewport" not in setup["context"]
        finally:
            _restore()

    def test_window_and_viewport_together(self):
        try:
            _restore()
            config.run.window_size = "1600x900"
            config.run.viewport = "1600x900"
            setup = _page_setup()
            assert setup["launch"]["args"] == ["--window-size=1600,900"]
            assert setup["context"]["viewport"] == {"width": 1600, "height": 900}
        finally:
            _restore()

    @pytest.mark.parametrize("bad", ["1920", "1920,1080", "big", "1920x"])
    def test_invalid_window_size_raises(self, bad):
        try:
            _restore()
            config.run.window_size = bad
            with pytest.raises(ConfigError, match="window_size"):
                _page_setup()
        finally:
            _restore()

    def test_invalid_viewport_raises(self):
        try:
            _restore()
            config.run.viewport = "full"
            with pytest.raises(ConfigError, match="viewport"):
                _page_setup()
        finally:
            _restore()


# ---------------------------------------------------------------------------
# 录屏附件时机：failure = 非通过就附加（含 setup/teardown 报错），always = 全部
# ---------------------------------------------------------------------------

class _FakeReport:
    def __init__(self, when, passed):
        self.when = when
        self.passed = passed
        self.failed = not passed


class _FakeItem:
    def __init__(self):
        self.name = "test_x"
        self._justgo_videos = []
        # 插件在 call/setup/teardown 阶段写入，默认代表“还没跑到 call”
        self._justgo_failed = None
        self._justgo_stages = {"setup": False, "call": False, "teardown": False}

    def as_passed(self):
        """模拟 call 阶段通过的用例"""
        self._justgo_failed = False
        return self

    def as_failed(self):
        """模拟 call 阶段失败的用例"""
        self._justgo_failed = True
        self._justgo_stages["call"] = True
        return self

    def as_setup_error(self):
        """模拟 setup 阶段报错的用例（call 未执行，_justgo_failed 保持 None）"""
        self._justgo_stages["setup"] = True
        return self


def _attach_recorder(monkeypatch):
    """拦截 allure.attach.file，返回收集到的 (name, type)"""
    from just_go._internal import plugin

    attached = []

    class _Attach:
        @staticmethod
        def file(path, name, attachment_type):
            attached.append(name)

    class _Allure:
        attachment_type = type("T", (), {"WEBM": "video/webm"})()

    monkeypatch.setattr(plugin, "allure", type("A", (), {"attach": _Attach, "attachment_type": _Allure.attachment_type}))
    return plugin, attached


class TestRecordAttachOn:
    def _prepare(self, monkeypatch, tmp_path, failure_only):
        from just_go._internal import plugin

        plugin_obj, attached = _attach_recorder(monkeypatch)
        monkeypatch.setattr(plugin, "record_attach_on_failure_only", failure_only)
        video = tmp_path / "v.webm"
        video.write_bytes(b"x")
        item = _FakeItem().as_passed()
        item._justgo_videos = [str(video)]
        return plugin_obj, attached, item, video

    def test_failure_mode_skips_passed_case(self, monkeypatch, tmp_path):
        plugin, attached, item, video = self._prepare(monkeypatch, tmp_path, True)
        plugin._attach_test_record(item, _FakeReport("teardown", passed=True))
        assert attached == []
        assert not video.exists()          # 文件仍要清理，不能一直堆在 cache 里

    def test_failure_mode_attaches_failed_case(self, monkeypatch, tmp_path):
        """teardown 的 report.passed 用例失败时仍是 True，必须看 call 阶段"""
        plugin, attached, item, video = self._prepare(monkeypatch, tmp_path, True)
        plugin._attach_test_record(item.as_failed(), _FakeReport("teardown", passed=True))
        assert attached == ["Test Record"]
        assert not video.exists()

    def test_failure_mode_attaches_setup_error(self, monkeypatch, tmp_path):
        """setup 报错（call 没跑）也算非通过，必须附加"""
        plugin, attached, item, _ = self._prepare(monkeypatch, tmp_path, True)
        plugin._attach_test_record(item.as_setup_error(), _FakeReport("teardown", passed=True))
        assert attached == ["Test Record"]

    def test_failure_mode_attaches_teardown_error(self, monkeypatch, tmp_path):
        """teardown 自己报错同样附加"""
        plugin, attached, item, _ = self._prepare(monkeypatch, tmp_path, True)
        plugin._attach_test_record(item, _FakeReport("teardown", passed=False))
        assert attached == ["Test Record"]

    def test_always_mode_attaches_passed_case(self, monkeypatch, tmp_path):
        plugin, attached, item, _ = self._prepare(monkeypatch, tmp_path, False)
        plugin._attach_test_record(item, _FakeReport("teardown", passed=True))
        assert attached == ["Test Record"]

    def test_multiple_pages_named_individually(self, monkeypatch, tmp_path):
        plugin, attached, item, _ = self._prepare(monkeypatch, tmp_path, True)
        second = tmp_path / "v2.webm"
        second.write_bytes(b"y")
        item._justgo_videos.append(str(second))
        plugin._attach_test_record(item.as_failed(), _FakeReport("teardown", passed=True))
        assert attached == ["Test Record (page 1)", "Test Record (page 2)"]

    def test_no_videos_is_noop(self, monkeypatch, tmp_path):
        plugin, attached, item, _ = self._prepare(monkeypatch, tmp_path, False)
        item._justgo_videos = []
        plugin._attach_test_record(item, _FakeReport("teardown", passed=True))
        assert attached == []


class TestParseAttachOn:
    @pytest.mark.parametrize("value", ["failure", "fail", "FAILED", "only-failure", "only_failure"])
    def test_failure_variants_mean_failure_only(self, value):
        from just_go._internal.plugin import _parse_attach_on

        assert _parse_attach_on(value) is True

    @pytest.mark.parametrize("value", ["always", "all", "yes", "true", "1"])
    def test_always_variants_mean_attach_all(self, value):
        from just_go._internal.plugin import _parse_attach_on

        assert _parse_attach_on(value) is False

    def test_invalid_raises(self):
        from just_go._internal.plugin import _parse_attach_on

        with pytest.raises(ConfigError, match="attach_on"):
            _parse_attach_on("sometimes")

    def test_none_defaults_to_failure(self):
        from just_go._internal.plugin import _parse_attach_on

        assert _parse_attach_on(None) is True


class TestPlaywrightFFmpegPrecheck:
    """page 模式录屏的编码器预检：缺失时必须在注入 record_video_dir 之前拦下"""

    def _enable(self, monkeypatch):
        import just_go._internal.plugin as plugin

        monkeypatch.setattr(plugin, "enable_record", True)
        monkeypatch.setattr(plugin, "record_mode", "page")

    def test_missing_encoder_raises_with_install_command(self, monkeypatch, tmp_path):
        import just_go._internal.plugin as plugin
        from just_go._internal.errors import SoftwareNotInstallError

        self._enable(monkeypatch)
        monkeypatch.setattr(plugin, "playwright_ffmpeg_path", lambda: "")
        monkeypatch.setattr(plugin, "playwright_record_install_hint", lambda: "`X -m playwright install ffmpeg`")
        monkeypatch.setattr(plugin, "TEMP_PATH", str(tmp_path))
        setup = {"context": {}}

        with pytest.raises(SoftwareNotInstallError, match="playwright install ffmpeg"):
            plugin._start_page_record(setup)
        # 关键：参数没被注入，Playwright 不会在每条用例的 new_page() 时才报错
        assert "record_video_dir" not in setup["context"]

    def test_encoder_present_injects_record_params(self, monkeypatch, tmp_path):
        import just_go._internal.plugin as plugin

        self._enable(monkeypatch)
        monkeypatch.setattr(plugin, "playwright_ffmpeg_path", lambda: "/fake/ffmpeg")
        monkeypatch.setattr(plugin, "TEMP_PATH", str(tmp_path))
        monkeypatch.setattr(plugin, "worker_temp_dir", lambda p: str(tmp_path))
        setup = {"context": {}}

        recorder = plugin._start_page_record(setup)
        assert recorder is not None
        assert "record_video_dir" in setup["context"]

    def test_record_disabled_skips_precheck(self, monkeypatch):
        import just_go._internal.plugin as plugin

        monkeypatch.setattr(plugin, "enable_record", False)
        monkeypatch.setattr(plugin, "playwright_ffmpeg_path", lambda: "")
        setup = {"context": {}}
        assert plugin._start_page_record(setup) is None
        assert setup["context"] == {}

    def test_desktop_mode_skips_precheck(self, monkeypatch):
        """desktop 模式用的是系统 ffmpeg，不该被 Playwright 编码器拦下"""
        import just_go._internal.plugin as plugin

        monkeypatch.setattr(plugin, "enable_record", True)
        monkeypatch.setattr(plugin, "record_mode", "desktop")
        monkeypatch.setattr(plugin, "playwright_ffmpeg_path", lambda: "")
        setup = {"context": {}}
        assert plugin._start_page_record(setup) is None


class TestSessionCleanup:
    """启动阶段失败也必须停掉 driver，否则后续用例集体误报 asyncio loop"""

    def test_sync_startup_failure_stops_driver(self, monkeypatch):
        import just_go._internal.plugin as plugin

        calls = []

        class FakeDriver:
            def stop(self):
                calls.append("driver.stop")

        class FakeBrowser:
            def close(self):
                calls.append("browser.close")

        plugin._close_sync_session(FakeDriver(), FakeBrowser(), None, False, None, None)
        assert "browser.close" in calls
        assert calls[-1] == "driver.stop"

    def test_sync_cleanup_tolerates_close_errors(self):
        import just_go._internal.plugin as plugin

        class Boom:
            def close(self):
                raise RuntimeError("already closed")

            def stop(self):
                raise RuntimeError("already stopped")

        # 收尾里的异常不能盖掉原始失败（否则 --reruns 时真实原因又被替换）
        plugin._close_sync_session(Boom(), Boom(), Boom(), False, None, None)

    def test_async_startup_failure_stops_driver_and_closes_loop(self):
        import asyncio

        import just_go._internal.plugin as plugin

        calls = []

        class FakeDriver:
            def stop(self):
                calls.append("driver.stop")

        loop = asyncio.new_event_loop()
        plugin._close_async_session(loop, FakeDriver(), None, None, False, None, None)
        assert calls == ["driver.stop"]
        assert loop.is_closed()


class TestRequireBrowserPath:
    """浏览器路径预检：配了却不存在要开跑前退出，留空则放行"""

    @pytest.fixture(autouse=True)
    def _restore_browser_path(self):
        """赋值会写进 _assigned 并影响后续 reload，测完必须撤销"""
        from just_go._internal.plugin import config

        try:
            yield
        finally:
            del config.framework.browser_path

    def _set(self, value):
        from just_go._internal.plugin import config

        config.framework.browser_path = value

    def test_empty_means_playwright_builtin(self):
        """留空是合法配置：用 Playwright 自带浏览器，不该报错"""
        from just_go._internal.plugin import _require_browser_path

        self._set("")
        _require_browser_path()  # 不抛异常即为通过

    def test_existing_path_passes(self):
        from just_go._internal.plugin import _require_browser_path

        self._set(os.path.abspath(__file__))
        _require_browser_path()

    def test_missing_path_raises_config_error(self):
        from just_go._internal.errors import ConfigError
        from just_go._internal.plugin import _require_browser_path

        self._set(r"C:\definitely-not-here\chrome.exe")
        with pytest.raises(ConfigError, match="浏览器不存在"):
            _require_browser_path()

    def test_error_message_lists_candidates(self, monkeypatch):
        """报错要给出本机探测到的浏览器，方便用户直接抄路径"""
        import just_go._internal.plugin as plugin
        from just_go._internal.errors import ConfigError

        self._set(r"C:\definitely-not-here\chrome.exe")
        monkeypatch.setattr(
            plugin, "_find_browser_candidates", lambda: [r"D:\somewhere\chrome.exe"]
        )
        with pytest.raises(ConfigError) as exc:
            plugin._require_browser_path()
        assert r"D:\somewhere\chrome.exe" in str(exc.value)

    def test_expands_percent_variables(self, monkeypatch, tmp_path):
        """%VAR% 写法要能展开——os.path.expandvars 在 Linux 上不认 %VAR%，
        而配置文件要在各平台通用，所以框架自己补了这次展开"""
        from just_go._internal.plugin import _require_browser_path

        exe = tmp_path / "chrome.exe"
        exe.write_text("x", encoding="utf-8")
        monkeypatch.setenv("MY_TEST_BROWSER_DIR", str(tmp_path))
        # 用 os.sep 拼接，避免 Windows 风格的 \ 在 Linux 上拼不出有效路径
        self._set("%MY_TEST_BROWSER_DIR%" + os.sep + "chrome.exe")
        _require_browser_path()

    def test_expands_dollar_variables(self, monkeypatch, tmp_path):
        """$VAR 写法在两种平台都要能展开"""
        from just_go._internal.plugin import _require_browser_path

        exe = tmp_path / "chrome.exe"
        exe.write_text("x", encoding="utf-8")
        monkeypatch.setenv("MY_TEST_BROWSER_DIR2", str(tmp_path))
        self._set("$MY_TEST_BROWSER_DIR2" + os.sep + "chrome.exe")
        _require_browser_path()

    def test_unknown_variable_left_as_is(self, monkeypatch):
        """变量不存在时保持原样，不要展开成空串拼出乱七八糟的路径"""
        import just_go._internal.plugin as plugin

        monkeypatch.delenv("NO_SUCH_VAR_XYZ", raising=False)
        assert plugin._expand_env("%NO_SUCH_VAR_XYZ%/chrome.exe") == "%NO_SUCH_VAR_XYZ%/chrome.exe"

    def test_find_candidates_returns_existing_only(self, monkeypatch, tmp_path):
        import just_go._internal.plugin as plugin

        real = tmp_path / "chrome.exe"
        real.write_text("x", encoding="utf-8")
        monkeypatch.setattr(plugin, "_CHROME_CANDIDATES", (str(real), r"C:\nope\chrome.exe"))
        found = plugin._find_browser_candidates()
        assert found == [str(real)]


class TestBrowserPathConsistency:
    """预检与实际 launch 必须用同一套展开逻辑（0.4.7 的遗留问题）"""

    @pytest.fixture(autouse=True)
    def _restore_browser_path(self):
        from just_go._internal.plugin import config

        try:
            yield
        finally:
            del config.framework.browser_path

    def _set(self, value):
        from just_go._internal.plugin import config

        config.framework.browser_path = value

    def test_env_var_reaches_launch_executable_path(self, monkeypatch, tmp_path):
        """预检能过，launch 时也必须拿到展开后的路径

        旧实现预检展开 %VAR%，launch 却把原文塞进 executable_path，
        于是预检通过、每条用例 setup 各报一次 executable doesn't exist。
        """
        import just_go._internal.plugin as plugin

        exe = tmp_path / "chrome.exe"
        exe.write_text("x", encoding="utf-8")
        monkeypatch.setenv("JUSTGO_BROWSER_FOR_TEST", str(tmp_path))
        self._set("%JUSTGO_BROWSER_FOR_TEST%" + os.sep + "chrome.exe")
        try:
            plugin._require_browser_path()
            setup = plugin._page_setup()
            assert setup["launch"]["executable_path"] == str(exe)
        finally:
            self._set("")

    def test_tilde_is_expanded_for_launch(self, monkeypatch, tmp_path):
        import just_go._internal.plugin as plugin

        exe = tmp_path / "chrome.exe"
        exe.write_text("x", encoding="utf-8")
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        self._set("~" + os.sep + "chrome.exe")
        try:
            plugin._require_browser_path()
            assert plugin._page_setup()["launch"]["executable_path"] == str(exe)
        finally:
            self._set("")

    def test_empty_config_keeps_playwright_browser(self):
        import just_go._internal.plugin as plugin

        self._set("")
        setup = plugin._page_setup()
        assert "executable_path" not in setup["launch"]


class TestTagDataLoadedInWorkers:
    """tag 数据必须在 worker 里也加载，否则并行时「跳过原因」与 --tag 筛选全失效"""

    def test_sessionstart_loads_tags_for_worker(self, monkeypatch):
        import just_go._internal.plugin as plugin

        loaded = []
        monkeypatch.setenv("PYTEST_XDIST_WORKER", "gw0")
        monkeypatch.setattr(plugin, "_require_browser_path", lambda: None)
        monkeypatch.setattr(
            plugin.parse_tag, "load_all_test_tags", lambda session: loaded.append(session)
        )
        plugin.pytest_sessionstart(object())
        assert loaded, "worker 进程也必须加载 tag CSV（收集在 worker 侧执行）"


class TestAllureMarkersWithoutPlugin:
    """没装 allure-pytest 时，tag 标签不能把收集阶段打成 INTERNALERROR"""

    def test_add_mark_skips_non_marker_results(self, monkeypatch):
        """allure.severity() 在缺 allure-pytest 时返回普通函数，add_marker 会 ValueError"""
        import just_go._internal.tools as tools

        added = []

        class Item:
            def add_marker(self, marker):
                if not hasattr(marker, "name") and not isinstance(marker, str):
                    raise ValueError("is not a string or pytest.mark.* Marker")
                added.append(marker)

        class Config:
            def addinivalue_line(self, *a):
                pass

        import warnings

        reports = tools.GenerateReport()
        tags = {"用例级别": "L1", "测试分类": "登录", "用例ID": "1"}
        with warnings.catch_warnings():
            # 用例级别会注册成 pytest.mark.L1，该测试没走真实 config，忽略未知标记告警
            warnings.simplefilter("ignore")
            reports.add_mark(Item(), Config(), tags)  # 不抛异常即可

    def test_marker_decorator_is_kept(self):
        """装了 allure-pytest 时 severity()/epic() 返回 MarkDecorator，不能因为
        只认 Mark 就把它丢掉（那会让报告里的等级与分类标签全消失）"""
        from _pytest.mark.structures import MarkDecorator

        import just_go._internal.tools as tools

        added = []

        class Item:
            def add_marker(self, marker):
                from _pytest.mark.structures import Mark
                from _pytest.mark.structures import MarkDecorator as MD

                assert isinstance(marker, (Mark, MD, str))
                added.append(marker)

        class Config:
            def addinivalue_line(self, *a):
                pass

        reports = tools.GenerateReport()
        reports.add_mark(Item(), Config(), {"用例级别": "L1", "测试分类": "登录"})
        assert added, "allure 标记不能被过滤掉"
        assert any(isinstance(m, MarkDecorator) for m in added)
