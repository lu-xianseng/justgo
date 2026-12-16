# -*- coding: utf-8 -*-
"""GenerateReport：allure 版本探测与命令组装（单文件 / 中文 / 项目名）"""
import pytest

import just_go._internal.settings as settings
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


# ---------------------------------------------------------------------------
# PageRecorder：Playwright 按页面录制（并行安全的默认录屏方式）
# ---------------------------------------------------------------------------

class _FakeVideo:
    def __init__(self, path):
        self._path = path
        self.calls = 0

    def path(self):
        self.calls += 1
        return self._path


class _FakePage:
    def __init__(self, video):
        self.video = video


class _FakeContext:
    def __init__(self, pages=None):
        self.pages = list(pages or [])
        self._handlers = []

    def on(self, event, handler):
        assert event == "page"
        self._handlers.append(handler)

    def emit_page(self, page):
        self.pages.append(page)
        for h in self._handlers:
            h(page)


def test_parse_size_variants():
    assert tools.PageRecorder.parse_size("1280x720") == {"width": 1280, "height": 720}
    assert tools.PageRecorder.parse_size("1024 * 768") == {"width": 1024, "height": 768}
    assert tools.PageRecorder.parse_size("") is None
    assert tools.PageRecorder.parse_size(None) is None
    with pytest.raises(ValueError, match="video_size"):
        tools.PageRecorder.parse_size("big")


def test_context_kwargs_only_include_record_dir(tmp_path):
    rec = tools.PageRecorder(str(tmp_path), None)
    assert rec.context_kwargs() == {"record_video_dir": str(tmp_path)}
    rec = tools.PageRecorder(str(tmp_path), {"width": 800, "height": 600})
    assert rec.context_kwargs()["record_video_size"] == {"width": 800, "height": 600}


def test_watch_tracks_popped_up_pages(tmp_path):
    """弹窗页会被用例关掉，之后从 ctx.pages 查不到，所以出现时就要存 Video 句柄"""
    main = _FakePage(_FakeVideo(str(tmp_path / "main.webm")))
    ctx = _FakeContext([main])
    rec = tools.PageRecorder(str(tmp_path))
    rec.watch(ctx)

    popup = _FakePage(_FakeVideo(str(tmp_path / "popup.webm")))
    ctx.emit_page(popup)
    ctx.pages.remove(popup)  # 模拟弹窗被关闭

    assert [p for p, _ in rec._PageRecorder__videos] == [main, popup]
    assert rec._PageRecorder__main_page is main


class _FakeAttach:
    """替换 allure.attach：记录 attach.file 的调用"""

    def __init__(self, sink):
        self.file = self._file
        self._sink = sink

    def _file(self, path, name, attachment_type):
        self._sink.append(name)


class _FakeAttachType:
    WEBM = "webm"


def _fake_allure(sink):
    class _Allure:
        attachment_type = _FakeAttachType()
        attach = _FakeAttach(sink)

    return _Allure


def test_attach_failure_only_skips_attaching_but_returns_paths(tmp_path, monkeypatch):
    main_video = tmp_path / "main.webm"
    popup_video = tmp_path / "popup.webm"
    main_video.write_bytes(b"1")
    popup_video.write_bytes(b"2")

    attached = []
    monkeypatch.setattr(tools, "allure", _fake_allure(attached))
    main = _FakePage(_FakeVideo(str(main_video)))
    popup = _FakePage(_FakeVideo(str(popup_video)))
    ctx = _FakeContext([main])
    rec = tools.PageRecorder(str(tmp_path))
    rec.watch(ctx)
    ctx.emit_page(popup)

    paths = rec.attach(on_failure_only=True, failed=False)
    assert sorted(paths) == sorted([str(main_video), str(popup_video)])
    assert attached == []

    paths = rec.attach(on_failure_only=True, failed=True)
    assert len(paths) == 2
    assert attached == ["Test Record", "Test Record (page 2)"]


def test_attach_always_attaches_and_uses_resolver(tmp_path, monkeypatch):
    video_path = tmp_path / "v.webm"
    video_path.write_bytes(b"x")
    names = []
    monkeypatch.setattr(tools, "allure", _fake_allure(names))

    video = _FakeVideo(str(video_path))
    ctx = _FakeContext([_FakePage(video)])
    rec = tools.PageRecorder(str(tmp_path))
    rec.watch(ctx)

    resolved = []
    paths = rec.attach(on_failure_only=False, failed=False,
                       resolve=lambda v: resolved.append(v) or str(video_path))
    assert paths == [str(video_path)]
    assert names == ["Test Record"]
    assert resolved == [video]          # 异步 API 走 resolve，而不是直接调 video.path()
    assert video.calls == 0


def test_attach_skips_unwritten_video(tmp_path, monkeypatch):
    """页面没关/文件未落盘时 video.path() 抛异常，不应让 teardown 失败"""
    attached = []
    monkeypatch.setattr(tools, "allure", _fake_allure(attached))

    class _BrokenVideo:
        def path(self):
            raise RuntimeError("not saved yet")

    rec = tools.PageRecorder(str(tmp_path))
    rec.watch(_FakeContext([_FakePage(_BrokenVideo())]))
    assert rec.attach(on_failure_only=False, failed=True) == []
    assert attached == []


class TestPlaywrightFFmpegPath:
    """Playwright 自带 ffmpeg 的探测：按目录前缀找，不写死 revision"""

    def _mk(self, root, folder, exe, content="x"):
        d = root / folder
        d.mkdir(parents=True)
        (d / exe).write_text(content, encoding="utf-8")
        return d / exe

    def test_finds_windows_layout(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        exe = self._mk(tmp_path, "ffmpeg-1013", "ffmpeg-win64.exe")
        assert settings.playwright_ffmpeg_path() == str(exe)

    def test_finds_linux_layout(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        exe = self._mk(tmp_path, "ffmpeg-1009", "ffmpeg-linux")
        assert settings.playwright_ffmpeg_path() == str(exe)

    def test_picks_highest_revision(self, monkeypatch, tmp_path):
        """多个 revision 并存时取最新的那个（Playwright 同样按新→旧探测）"""
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        self._mk(tmp_path, "ffmpeg-1009", "ffmpeg-win64.exe")
        new = self._mk(tmp_path, "ffmpeg-1013", "ffmpeg-win64.exe")
        assert settings.playwright_ffmpeg_path() == str(new)

    def test_missing_dir_returns_empty(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path / "nope"))
        assert settings.playwright_ffmpeg_path() == ""

    def test_dir_without_ffmpeg_returns_empty(self, monkeypatch, tmp_path):
        """只有浏览器、没有编码器时不能被误判为已安装"""
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(tmp_path))
        self._mk(tmp_path, "chromium-1259", "chrome.exe")
        assert settings.playwright_ffmpeg_path() == ""

    def test_install_hint_uses_current_interpreter(self):
        """提示里的命令必须用当前解释器，否则装到别的 revision 目录仍找不到"""
        import sys

        hint = settings.playwright_record_install_hint()
        assert sys.executable in hint
        assert "playwright install ffmpeg" in hint
