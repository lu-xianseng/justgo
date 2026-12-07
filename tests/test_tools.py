# -*- coding: utf-8 -*-
"""GenerateReport：allure 版本探测与命令组装（单文件 / 中文 / 项目名）"""
import pytest

import just_go._internal.tools as tools
from just_go._internal.tools import GenerateReport


class FakeResult:
    def __init__(self, out):
        self.stdout = out
        self.stderr = ""


def test_allure_version_parse_normal(monkeypatch):
    """--version 输出标准版本号时正确解析为元组"""
    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **k: FakeResult("2.30.0\n"))
    assert GenerateReport._allure_version() == (2, 30, 0)


def test_allure_version_parse_unexpected(monkeypatch):
    """输出异常/缺失时降级为 (0,0,0)，不抛异常"""
    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **k: FakeResult(""))
    assert GenerateReport._allure_version() == (0, 0, 0)


def test_build_cmd_2_30_has_single_name_lang(monkeypatch):
    """allure>=2.30：单文件 + 报告名 + 中文语言"""
    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **k: FakeResult("2.30.0\n"))
    monkeypatch.setattr(tools, "ALLURE_PATH", "allure")
    monkeypatch.setattr(tools, "TMP_REPORT_PATH", "cache/report")
    monkeypatch.setattr(tools, "PROJECT_NAME", "AutoLib")
    g = GenerateReport()
    g._GenerateReport__report_path = "reports/x"
    cmd = g._build_cmd()
    assert cmd[:5] == ["allure", "generate", "cache/report", "-c", "-o"]
    assert cmd[5:] == ["reports/x", "--single-file", "--name", "AutoLib", "--lang", "zh"]


def test_build_cmd_2_24_only_single(monkeypatch):
    """allure 2.24-2.29：只加单文件，不加 --name/--lang（避免被当结果目录）"""
    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **k: FakeResult("2.24.1\n"))
    monkeypatch.setattr(tools, "ALLURE_PATH", "allure")
    monkeypatch.setattr(tools, "TMP_REPORT_PATH", "cache/report")
    g = GenerateReport()
    g._GenerateReport__report_path = "reports/x"
    cmd = g._build_cmd()
    assert cmd == ["allure", "generate", "cache/report", "-c", "-o", "reports/x", "--single-file"]


def test_build_cmd_old_version_no_extra(monkeypatch):
    """allure<2.24：不加任何新选项，兼容老版本"""
    monkeypatch.setattr(tools.subprocess, "run", lambda *a, **k: FakeResult("2.23.0\n"))
    monkeypatch.setattr(tools, "ALLURE_PATH", "allure")
    monkeypatch.setattr(tools, "TMP_REPORT_PATH", "cache/report")
    g = GenerateReport()
    g._GenerateReport__report_path = "reports/x"
    cmd = g._build_cmd()
    assert cmd == ["allure", "generate", "cache/report", "-c", "-o", "reports/x"]


def test_report_name_fallback_to_project(monkeypatch):
    """config 未配 report_name 时回退到被测项目名"""
    monkeypatch.setattr(tools, "PROJECT_NAME", "AutoLib")
    g = GenerateReport()
    assert g.report_name == "AutoLib"
    assert g.report_language == "zh"


def test_safe_version_returns_unknown(monkeypatch):
    """包未安装时报告环境信息降级为 unknown，不抛异常中断收尾"""

    def boom(_name):
        raise RuntimeError("not installed")

    monkeypatch.setattr(tools, "version", boom)
    assert tools._safe_version("requests") == "unknown"


class _MarkItem:
    def __init__(self):
        self.markers = []

    def add_marker(self, marker):
        self.markers.append(marker)


class _MarkConfig:
    def __init__(self):
        self.marker_lines = []

    def addinivalue_line(self, name, line):
        self.marker_lines.append(line)


@pytest.mark.filterwarnings("ignore::pytest.PytestUnknownMarkWarning")
def test_add_mark_only_registers_level_column():
    """只有枚举型列（用例级别）注册成 pytest marker，自由文本列不注册"""
    GenerateReport._registered_markers.clear()
    item, cfg = _MarkItem(), _MarkConfig()
    tags = {
        "用例ID": "1001",
        "用例级别": "L1",
        "场景": "登录接口",
        "步骤": "1. 打开页面",
    }
    GenerateReport().add_mark(item, cfg, tags)
    assert cfg.marker_lines == ["L1: L1"]


def test_take_record_file_clears_reference(tmp_path):
    """录屏文件取出后不再返回，避免删不掉时被下一条用例重复 attach"""
    out = tmp_path / "case.mp4"
    out.write_bytes(b"x")
    rec = tools.Record()
    rec._Record__out_file = str(out)
    assert rec.record_file == str(out)
    assert rec.take_record_file() == str(out)
    assert rec.record_file is None


class _FakeProc:
    """最小子进程替身：记录 stdin 写入、支持 poll/wait，模拟 ffmpeg 已退出/仍存活"""

    def __init__(self, finished_rc=None, stderr_on_write=None):
        self.pid = 4321
        self.returncode = finished_rc
        self.terminated = False
        self.killed = False
        self.stdin_writes = []
        self.stdin = self
        self.stdout = self
        self._stderr_on_write = stderr_on_write

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode or 0

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def kill(self):
        self.killed = True
        self.returncode = -9

    def write(self, data):
        self.stdin_writes.append(data)
        if self._stderr_on_write is not None:
            raise self._stderr_on_write

    def flush(self):
        pass

    def close(self):
        pass


def _make_recording(rec, proc, stderr_text=""):
    """把 Record 置为“正在录制”状态，并挂上假进程与 stderr 临时文件"""
    stderr_file = tools.tempfile.TemporaryFile(mode="w+", encoding="utf-8")
    stderr_file.write(stderr_text)
    stderr_file.flush()
    rec._Record__process = proc
    rec._Record__stderr_file = stderr_file
    rec._Record__recording = True
    return stderr_file


def test_stop_skips_stdin_when_ffmpeg_already_exited():
    """ffmpeg 已退出时不再写 stdin（Windows 上会 Errno 22），并记录真实原因"""
    rec = tools.Record()
    proc = _FakeProc(finished_rc=1)
    _make_recording(rec, proc, "gdigrab: Capture failed\n")
    messages = []
    sink_id = tools.logger.add(lambda m: messages.append(m.record["message"]))

    try:
        rec.stop()
    finally:
        tools.logger.remove(sink_id)

    assert proc.stdin_writes == []
    assert rec._Record__recording is False
    assert rec._Record__process is None
    assert rec._Record__stderr_file is None
    assert any("gdigrab: Capture failed" in m for m in messages)


def test_stop_swallows_write_error_when_process_dies_mid_write():
    """进程在写 stdin 的瞬间退出（OSError 22）也不应让 teardown 报错"""
    rec = tools.Record()
    proc = _FakeProc(finished_rc=None, stderr_on_write=OSError(22, "Invalid argument"))
    _make_recording(rec, proc)

    rec.stop()

    assert proc.stdin_writes == ["q\n"]
    assert rec._Record__recording is False
    assert rec._Record__process is None


def test_stop_terminates_when_quit_key_ignored():
    """ffmpeg 不响应 'q' 时兜底 terminate，避免残留进程与未封口文件"""
    rec = tools.Record()
    proc = _FakeProc(finished_rc=None)
    calls = []

    def always_timeout(timeout=None):
        calls.append(timeout)
        raise tools.subprocess.TimeoutExpired(cmd="ffmpeg", timeout=timeout or 0)

    proc.wait = always_timeout
    _make_recording(rec, proc)

    rec.stop()

    assert proc.stdin_writes == ["q\n"]
    assert proc.terminated is True
    # kill 也等不到退出（进程不可回收）时同样不该抛异常
    assert proc.killed is True
    assert rec._Record__process is None


def test_start_writes_stderr_to_file_not_pipe(tmp_path, monkeypatch):
    """启动参数把 stderr 重定向到临时文件：管道无人读会把 ffmpeg 写满卡死"""
    rec = tools.Record()
    captured = {}

    def fake_popen(cmd, **kwargs):
        captured.update(kwargs)
        return _FakeProc(finished_rc=None)

    monkeypatch.setattr(tools.Record, "_ensure_ffmpeg", lambda self: None)
    monkeypatch.setattr(tools.subprocess, "Popen", fake_popen)

    rec.start(str(tmp_path))

    assert captured["stderr"] is not tools.subprocess.PIPE
    assert captured["stdout"] is tools.subprocess.DEVNULL
    assert hasattr(captured["stderr"], "read")
    rec.stop()


def test_start_failure_reports_ffmpeg_stderr(tmp_path, monkeypatch):
    """启动即失败时，异常信息带上 ffmpeg stderr 的最后一行"""
    rec = tools.Record()

    class _DeadProc(_FakeProc):
        def poll(self):
            return 1

    def fake_popen(cmd, stderr=None, **kwargs):
        if stderr is not None:
            stderr.write("Error: Cannot find a device\n")
            stderr.flush()
        return _DeadProc(finished_rc=1)

    monkeypatch.setattr(tools.Record, "_ensure_ffmpeg", lambda self: None)
    monkeypatch.setattr(tools.subprocess, "Popen", fake_popen)

    with pytest.raises(tools.RecordError) as excinfo:
        rec.start(str(tmp_path))

    assert "Cannot find a device" in str(excinfo.value)
    assert rec._Record__process is None
    assert rec._Record__stderr_file is None
