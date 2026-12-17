# -*- coding: utf-8 -*-
"""settings 配置包装单元测试：属性访问 / 布尔解析 / 运行时覆盖"""
import os

import pytest

from just_go._internal.settings import ConfigWrapper
from just_go.config import config


class TestParserRobustness:
    """配置文件的常见写法不能让进程起不来（% 与留空/行内注释）"""

    def _load(self, tmp_path, text):
        from just_go._internal import settings

        (tmp_path / "config.ini").write_text(text, encoding="utf-8")
        settings.reload_config_for_project(str(tmp_path))
        return settings

    def test_percent_in_value_does_not_break_parsing(self, tmp_path):
        r"""browser_path = %LOCALAPPDATA%\... 与 report_name = 覆盖率 90% 都含 %

        默认 ConfigParser 带插值器，会把 % 当语法在**读文件时**抛
        InterpolationSyntaxError，连 just-go -h 都起不来。
        """
        configured = r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"
        text = (
            "[framework]"
            "\n" + f"browser_path = {configured}"
            "\n" "report_name = 覆盖率 90%"
            "\n"
        )
        settings = self._load(tmp_path, text)
        try:
            assert settings.config.framework.browser_path == configured
            assert settings.config.framework.report_name == "覆盖率 90%"
        finally:
            settings.reload_config_for_project(os.getcwd())

    def test_empty_numeric_value_falls_back_to_zero(self, tmp_path):
        """parallel = （留空）表示没配，不能 ValueError 把整个进程打掉"""
        settings = self._load(tmp_path, "[run]" "\n" "parallel =" "\n")
        try:
            assert settings.config.run.parallel == 0
        finally:
            settings.reload_config_for_project(os.getcwd())

    def test_inline_comment_is_stripped(self, tmp_path):
        """parallel = 6 ; 并行数 —— 行内注释不能让数字解析失败"""
        text = "[run]" "\n" "parallel = 6 ; 并行数" "\n" "parallel_dist = load  # 分配方式" "\n"
        settings = self._load(tmp_path, text)
        try:
            assert settings.config.run.parallel == 6
            assert settings.config.run.parallel_dist == "load"
        finally:
            settings.reload_config_for_project(os.getcwd())

    def test_semicolon_inside_value_is_not_a_comment(self, tmp_path):
        """a;b 这种没有前置空白的写法不受行内注释影响"""
        settings = self._load(tmp_path, "[framework]" "\n" "report_name = a;b#c" "\n")
        try:
            assert settings.config.framework.report_name == "a;b#c"
        finally:
            settings.reload_config_for_project(os.getcwd())

    def test_stale_custom_section_is_dropped_on_reload(self, tmp_path):
        """从含 [custom] 的目录切到别的项目时，旧自定义节不能残留"""
        from just_go._internal import settings

        (tmp_path / "config.ini").write_text("[custom]" "\n" "key = from-A" "\n", encoding="utf-8")
        settings.reload_config_for_project(str(tmp_path))
        assert settings.config.has_section("custom")

        other = tmp_path / "other"
        other.mkdir()
        try:
            settings.reload_config_for_project(str(other))
            assert not settings.config.has_section("custom")
        finally:
            settings.reload_config_for_project(os.getcwd())


def make_config(text: str):
    from configparser import ConfigParser

    parser = ConfigParser()
    parser.read_string(text)
    return ConfigWrapper(parser)


class TestSectionWrapper:
    def test_boolean_parsing(self):
        cfg = make_config("[run]\nshow_browser = True\nslow_time = 500\n")
        assert cfg.run.show_browser is True
        # run.slow_time 已在 CONFIG_SPEC 登记为 int，按声明类型转换
        assert cfg.run.slow_time == 500

    def test_unregistered_option_keeps_raw_string(self):
        """未在 CONFIG_SPEC 登记的项（用户自定义节）保持原字符串，不做猜测性转换"""
        cfg = make_config("[custom]\nport = 8080\n")
        assert cfg.custom.port == "8080"

    def test_false_parsing(self):
        cfg = make_config("[run]\nshow_browser = false\n")
        assert cfg.run.show_browser is False

    def test_runtime_override(self):
        cfg = make_config("[run]\nslow_time = 500\n")
        cfg.run.slow_time = 1000
        assert cfg.run.slow_time == 1000

    def test_missing_option_raises(self):
        cfg = make_config("[run]\nshow_browser = True\n")
        with pytest.raises(AttributeError):
            _ = cfg.run.not_exist_option


class TestConfigWrapper:
    def test_get_section_exists(self):
        cfg = make_config("[run]\na = 1\n")
        assert cfg.get_section("run") is not None
        assert cfg.get_section("run")._section["a"] == "1"

    def test_get_section_missing(self):
        cfg = make_config("[run]\na = 1\n")
        assert cfg.get_section("missing") is None

    def test_missing_section_raises(self):
        cfg = make_config("[run]\na = 1\n")
        with pytest.raises(AttributeError):
            _ = cfg.no_such_section


class TestRealConfig:
    """框架实际配置（config.ini）的基本可用性"""

    def test_framework_section_present(self):
        assert config.framework.browser_path is not None
        assert config.framework.log_path == "logs"

    def test_run_section_has_new_options(self):
        # 本次新增：browser_type / storage_state 应存在于运行配置
        assert config.run.browser_type in ("chromium", "firefox", "webkit")
        # storage_state 默认为空（未启用）
        assert config.run.storage_state == ""


class TestApplyEnv:
    """setup_env / apply_env：--env 必须在 conftest 导入时与 pytest_configure 后都生效"""

    @staticmethod
    def _reset(monkeypatch):
        from just_go import config as config_module

        monkeypatch.setattr(config_module, "_env_base_urls", None)
        monkeypatch.setattr(config_module, "_env_case_base_url", "")
        monkeypatch.setattr(config_module, "_managed_env", {})
        for name in (
            "JUSTGO_ENV",
            "JUSTGO_TEST_BASE_URL",
            "JUSTGO_TEST_CASE_BASE_URL",
        ):
            monkeypatch.delenv(name, raising=False)
        return config_module

    def test_setup_env_uses_argv_env(self, monkeypatch):
        """conftest 导入时 pytest 还没解析 --env，要能从命令行文本里取到"""
        module = self._reset(monkeypatch)
        monkeypatch.setattr(module.sys, "argv", ["pytest", "--env", "prod"])
        module.setup_env({"dev": "http://dev", "prod": "http://prod"})
        assert module.os.environ["JUSTGO_TEST_BASE_URL"] == "http://prod"

    def test_setup_env_supports_equals_form(self, monkeypatch):
        module = self._reset(monkeypatch)
        monkeypatch.setattr(module.sys, "argv", ["pytest", "--env=test"])
        module.setup_env({"dev": "http://dev", "test": "http://test"})
        assert module.os.environ["JUSTGO_TEST_BASE_URL"] == "http://test"

    def test_apply_env_overrides_conftest_time_value(self, monkeypatch):
        """pytest_configure 用解析后的 --env 再刷新一次，覆盖 conftest 时的默认 dev"""
        module = self._reset(monkeypatch)
        module.setup_env({"dev": "http://dev", "prod": "http://prod"})
        assert module.os.environ["JUSTGO_TEST_BASE_URL"] == "http://dev"
        module.apply_env("prod")
        assert module.os.environ["JUSTGO_ENV"] == "prod"
        assert module.os.environ["JUSTGO_TEST_BASE_URL"] == "http://prod"

    def test_user_exported_base_url_wins(self, monkeypatch):
        """用户自己 export 的 JUSTGO_TEST_BASE_URL 不能被 --env 覆盖"""
        module = self._reset(monkeypatch)
        monkeypatch.setenv("JUSTGO_TEST_BASE_URL", "http://manual")
        module.setup_env({"dev": "http://dev", "prod": "http://prod"})
        assert module.os.environ["JUSTGO_TEST_BASE_URL"] == "http://manual"
        module.apply_env("prod")
        assert module.os.environ["JUSTGO_TEST_BASE_URL"] == "http://manual"

    def test_apply_env_without_setup_env(self, monkeypatch):
        """没调用 setup_env 时只更新 JUSTGO_ENV，不碰地址"""
        module = self._reset(monkeypatch)
        module.apply_env("prod")
        assert module.os.environ["JUSTGO_ENV"] == "prod"
        assert "JUSTGO_TEST_BASE_URL" not in module.os.environ

    def test_unknown_env_falls_back_to_dev(self, monkeypatch):
        module = self._reset(monkeypatch)
        module.setup_env({"dev": "http://dev"})
        module.apply_env("staging")
        assert module.os.environ["JUSTGO_TEST_BASE_URL"] == "http://dev"


class TestReloadConfigForProject:
    """reload_config_for_project：从任意目录运行 just-go run 时也要读到项目 config.ini

    背景（0.4.5 修复）：settings 在 import 时按「当前工作目录」把配置读死，
    而 just-go run 允许在任意目录执行、按注册表解析项目，导致项目里的
    run.parallel 等设置被静默忽略（表现为配了并行却串行）。
    """

    def _make_project(self, tmp_path, content):
        (tmp_path / "config.ini").write_text(content, encoding="utf-8")
        return str(tmp_path)

    def test_reads_project_config(self, tmp_path):
        from just_go._internal import settings

        root = self._make_project(tmp_path, "[run]\nparallel = 6\nparallel_dist = loadfile\n")
        loaded = settings.reload_config_for_project(root)
        try:
            assert loaded == str(tmp_path / "config.ini")
            assert settings.config.run.parallel == 6
            assert settings.config.run.parallel_dist == "loadfile"
        finally:
            settings.reload_config_for_project(os.getcwd())

    def test_missing_project_config_falls_back_to_framework_default(self, tmp_path):
        from just_go._internal import settings

        empty = tmp_path / "empty"
        empty.mkdir()
        loaded = settings.reload_config_for_project(str(empty))
        try:
            assert loaded == ""
            # 框架默认
            assert settings.config.run.parallel == 0
        finally:
            settings.reload_config_for_project(os.getcwd())

    def test_keeps_same_object_so_imported_references_see_new_values(self, tmp_path):
        """各模块都是 from ... import config，换新对象会让它们看不到更新"""
        from just_go import cli
        from just_go._internal import settings

        obj_before = settings.config
        root = self._make_project(tmp_path, "[run]\nparallel = 4\n")
        settings.reload_config_for_project(root)
        try:
            assert settings.config is obj_before
            assert cli.config is obj_before
            assert cli.config.run.parallel == 4
        finally:
            settings.reload_config_for_project(os.getcwd())

    def test_programmatic_assignment_wins_over_file(self, tmp_path):
        """conftest 里赋过值的项不应被重载冲掉"""
        from just_go._internal import settings

        section = settings.config.run
        section.parallel = 9
        try:
            root = self._make_project(tmp_path, "[run]\nparallel = 2\n")
            settings.reload_config_for_project(root)
            assert settings.config.run.parallel == 9
        finally:
            # 撤销代码赋值，回落到文件值，避免污染后续测试
            del settings.config.run.parallel
            settings.reload_config_for_project(os.getcwd())

    def test_assignment_can_be_undone_after_reload(self, tmp_path):
        """重载后仍能通过 del 撤销代码赋值，回到文件值"""
        from just_go._internal import settings

        root = self._make_project(tmp_path, "[run]\nparallel = 3\n")
        settings.reload_config_for_project(root)
        try:
            settings.config.run.parallel = 7
            assert settings.config.run.parallel == 7
            del settings.config.run.parallel
            assert settings.config.run.parallel == 3
        finally:
            settings.reload_config_for_project(os.getcwd())
