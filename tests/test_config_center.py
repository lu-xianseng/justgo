# -*- coding: utf-8 -*-
"""配置中心：CONFIG_SPEC 一致性、阶段标注、类型转换、启动前覆盖告警"""
import pytest

from just_go._internal import settings
from just_go._internal.settings import (
    CONFIG_SPEC,
    RUNTIME,
    STARTUP,
    _convert,
    option_phase,
)


def make_config(text: str):
    from configparser import ConfigParser

    from just_go._internal.settings import ConfigWrapper

    parser = ConfigParser()
    parser.read_string(text)
    return ConfigWrapper(parser)


class TestSpecConsistency:
    """CONFIG_SPEC 与 config.ini 必须一一对应，否则「配置项都在哪」又会失真"""

    @staticmethod
    def _ini_entries():
        parser = settings.config_parser
        return {
            (section, option)
            for section in parser.sections()
            for option in parser.options(section)
        }

    def test_every_spec_option_exists_in_ini(self):
        ini = self._ini_entries()
        missing = [f"[{s}] {o}" for (s, o) in CONFIG_SPEC if (s, o) not in ini]
        assert not missing, f"CONFIG_SPEC 声明了 config.ini 里没有的项：{missing}"

    def test_every_ini_option_is_declared(self):
        missing = [f"[{s}] {o}" for (s, o) in self._ini_entries() if (s, o) not in CONFIG_SPEC]
        assert not missing, f"config.ini 里有未在 CONFIG_SPEC 声明的项：{missing}"

    def test_phase_is_known(self):
        for key, entry in CONFIG_SPEC.items():
            assert entry[2] in (STARTUP, RUNTIME), f"{key} 阶段非法：{entry[2]}"

    def test_kind_is_known(self):
        for key, entry in CONFIG_SPEC.items():
            assert entry[0] in ("str", "bool", "int", "float"), f"{key} 类型非法：{entry[0]}"

    def test_description_not_empty(self):
        for key, entry in CONFIG_SPEC.items():
            assert entry[3], f"{key} 缺少说明"


class TestPhaseLookup:
    def test_startup_option(self):
        assert option_phase("framework", "log_path") == STARTUP
        assert option_phase("log", "file_level") == STARTUP

    def test_runtime_option(self):
        assert option_phase("image", "threshold") == RUNTIME
        assert option_phase("api", "timeout") == RUNTIME
        assert option_phase("run", "browser_type") == RUNTIME

    def test_unknown_option_is_none(self):
        assert option_phase("framework", "no_such") is None


class TestTypeConversion:
    @pytest.mark.parametrize(
        "value,kind,expected",
        [
            ("true", "bool", True),
            ("False", "bool", False),
            ("1", "bool", True),
            ("0", "bool", False),
            ("500", "int", 500),
            ("0.8", "int", 0),
            ("0.05", "float", 0.05),
            ("abc", "str", "abc"),
        ],
    )
    def test_convert(self, value, kind, expected):
        assert _convert(value, kind) == expected

    def test_spec_typed_value_is_converted_on_read(self):
        cfg = make_config("[image]\nthreshold = 0.8\ncanvas = 640\n")
        assert cfg.image.threshold == 0.8
        assert cfg.image.canvas == 640

    def test_assignment_is_converted_by_declared_type(self):
        """config.image.threshold = "0.8" 之后比较不能出错：赋值时就转成 float"""
        cfg = make_config("[image]\nthreshold = 0.5\n")
        cfg.image.threshold = "0.8"
        assert cfg.image.threshold == 0.8

    def test_assignment_of_unregistered_option_is_kept(self):
        cfg = make_config("[custom]\na = 1\n")
        cfg.custom.b = True
        assert cfg.custom.b is True


class TestStartupOverrideWarning:
    def test_startup_assignment_is_reported(self, monkeypatch):
        monkeypatch.setattr(settings, "config", make_config("[framework]\nlog_path = logs\n"))
        settings.config.framework.log_path = "mylogs"
        assert settings.warn_if_startup_overridden() == [
            ("framework", "log_path", "mylogs")
        ]

    def test_runtime_assignment_is_not_reported(self, monkeypatch):
        monkeypatch.setattr(settings, "config", make_config("[image]\nthreshold = 0.5\n"))
        settings.config.image.threshold = 0.9
        assert settings.warn_if_startup_overridden() == []

    def test_describe_lists_all_options(self):
        text = settings.config.describe()
        for (section, option) in CONFIG_SPEC:
            assert f"[{section}] {option} =" in text

    def test_describe_lists_custom_project_options(self):
        """项目在 config.ini 里自定义的节/项也要能查到，标为 custom"""
        cfg = make_config("[image]\nthreshold = 0.8\n[project]\nbase_url = http://x\n")
        text = cfg.describe()
        assert "[project] base_url = 'http://x'  (custom)" in text
        assert "0.8  (float, runtime)" in text

    def test_describe_filter_by_section(self):
        cfg = make_config("[image]\nthreshold = 0.8\n[project]\nbase_url = http://x\n")
        text = cfg.describe("project")
        assert "[project] base_url" in text
        assert "[image]" not in text

    def test_has_section(self):
        cfg = make_config("[project]\nbase_url = http://x\n")
        assert cfg.has_section("project")
        assert not cfg.has_section("missing")


class TestConfigAccessErrors:
    def test_missing_section_raises(self):
        cfg = make_config("[run]\na = 1\n")
        with pytest.raises(AttributeError, match="没有节"):
            _ = cfg.no_such_section

    def test_missing_option_raises(self):
        cfg = make_config("[run]\na = 1\n")
        with pytest.raises(AttributeError, match="没有配置项"):
            _ = cfg.run.no_such_option


class TestRuntimeReads:
    """运行时项改成现读：改配置后下一次调用立即生效"""

    def test_api_timeout_from_config(self):
        from just_go._internal.api import APIRequest

        class FakeContext:
            def on(self, *args, **kwargs):
                pass

        old = settings.config.api.timeout
        try:
            settings.config.api.timeout = 60
            assert APIRequest(FakeContext()).timeout == 60
        finally:
            settings.config.api.timeout = old

    def test_api_explicit_value_wins(self):
        from just_go._internal.api import APIRequest

        class FakeContext:
            def on(self, *args, **kwargs):
                pass

        assert APIRequest(FakeContext(), timeout=7).timeout == 7

    def test_http_defaults_from_config(self):
        from just_go._internal.http import Request

        old = (settings.config.http.timeout, settings.config.http.retry_times)
        try:
            settings.config.http.timeout = 12
            settings.config.http.retry_times = 2
            req = Request()
            assert req.timeout == 12
            assert req.retry_times == 2
        finally:
            settings.config.http.timeout, settings.config.http.retry_times = old
