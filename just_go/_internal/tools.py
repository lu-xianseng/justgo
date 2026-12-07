#!/usr/bin/env python3
# coding=utf-8
# @Time     :2025/6/25 17:02
# @Author   :luye
import os
import platform
import re
import subprocess
import tempfile
import time
from importlib.metadata import version
from typing import Optional

import allure
import pytest

from just_go._internal.errors import RecordError, SoftwareNotInstallError
from just_go._internal.logger import logger
from just_go._internal.settings import (
    ALLURE_PATH,
    FFMPEG_PATH,
    PROJECT_NAME,
    REPORT_PATH,
    TMP_REPORT_PATH,
    config,
)


def _safe_version(package: str) -> str:
    """读取已安装包版本；未安装时返回 unknown。

    报告环境信息缺一个版本不该中断收尾流程：旧实现直接 version("requests")，
    干净环境（未装 requests）会在 sessionfinish 抛 PackageNotFoundError，
    用例全过也会以异常收尾。
    """
    try:
        return version(package)
    except Exception:
        return "unknown"


class GenerateReport:
    LEVEL_MAP = {
        "L1": allure.severity_level.BLOCKER,
        "L2": allure.severity_level.CRITICAL,
        "L3": allure.severity_level.NORMAL,
        "L4": allure.severity_level.MINOR,
        "L5": allure.severity_level.TRIVIAL,
    }
    _registered_markers = set()  # 跨用例去重，避免重复注册 marker 警告

    def __init__(self):
        self.__report_path = None
        self.__cmd = None
        self.single_file = True

    @staticmethod
    def _allure_version() -> tuple:
        """解析 allure CLI 版本号（allure --version 输出如 2.30.0 -> (2, 30, 0)）"""
        try:
            r = subprocess.run(
                [ALLURE_PATH, "--version"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            m = re.search(r"(\d+)\.(\d+)\.(\d+)", r.stdout or r.stderr or "")
            if m:
                return tuple(int(x) for x in m.groups())
        except (OSError, subprocess.TimeoutExpired):
            pass
        return (0, 0, 0)

    @property
    def report_name(self) -> str:
        """报告标题：config.ini [framework] report_name 优先，缺省用被测项目名"""
        return (
            (config.framework.report_name or "").strip()
            or PROJECT_NAME
        )

    @property
    def report_language(self) -> str:
        """报告语言：config.ini [framework] report_language（默认 zh 中文）"""
        return (config.framework.report_language or "zh").strip() or "zh"

    def _build_cmd(self) -> list:
        """组装 allure generate 命令（按版本自动启用新选项）

        - --single-file：单文件 HTML 报告（allure >= 2.24 支持，实测 2.24.1 可用）
        - --name / --lang：报告标题与语言（allure 2.24-2.29 曾移除，2.30 恢复；
          老版本不传，避免被误当成结果目录参数）
        """
        cmd = [
            ALLURE_PATH,
            "generate",
            TMP_REPORT_PATH,
            "-c",
            "-o",
            self.__report_path,
        ]
        ver = self._allure_version()
        if self.single_file and ver >= (2, 24, 0):
            cmd.append("--single-file")
        if ver >= (2, 30, 0):
            cmd += ["--name", self.report_name, "--lang", self.report_language]
        return cmd

    @staticmethod
    def set_report_env():
        allure_env = {
            "PythonVersion": platform.python_version(),
            "Platform": platform.platform(),
            "PytestVersion": pytest.__version__,
            "PlaywrightVersion": _safe_version("playwright"),
            "RequestsVersion": _safe_version("requests"),
        }
        # 被测系统地址属于测试项目，由测试项目通过环境变量注入，未配置时省略
        test_base_url = os.environ.get("JUSTGO_TEST_BASE_URL")
        if test_base_url:
            allure_env["OperatingEnvironment"] = test_base_url
        if not os.path.exists(TMP_REPORT_PATH):
            os.makedirs(TMP_REPORT_PATH, exist_ok=True)
        allure_env_file = os.path.join(TMP_REPORT_PATH, "environment.properties")
        with open(allure_env_file, "w", encoding="utf-8") as f:
            for _k, _v in allure_env.items():
                f.write(f"{_k}={_v}\n")
        return allure_env

    def run(self):
        self.set_report_env()
        if not ALLURE_PATH:
            # allure 工具未安装（外部工具，与框架解耦）：降级为只保留 allure 原始结果
            print("\n[just-go] 未找到 allure 工具，跳过 HTML 报告生成。")
            print(f"[just-go] allure 原始结果已保留：{TMP_REPORT_PATH}")
            print("[just-go] 运行 `just-go install allure` 安装报告工具后，重新执行测试即可生成 HTML 报告。")
            return
        self.__report_path = os.path.join(
            REPORT_PATH, time.strftime("%Y-%m-%d-%H-%M-%S", time.localtime())
        )
        if not os.path.exists(self.__report_path):
            os.makedirs(self.__report_path)
        self.__cmd = self._build_cmd()
        res = subprocess.Popen(
            self.__cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        out_bytes, err_bytes = res.communicate()
        out_bytes = out_bytes if res.returncode == 0 else err_bytes
        try:
            out = out_bytes.decode("utf-8")
        except UnicodeDecodeError:
            # Windows 中文系统下 allure 输出为系统代码页（GBK），utf-8 解码失败时回退
            out = out_bytes.decode("gbk", errors="replace")
        print(f"\n\n{out}")

    #: 允许注册成 pytest marker 的列：只放枚举型、值得用 `-m` 精确筛选的列。
    #: 其余列（用例名称/步骤/预期/场景描述等自由文本）注册成 marker 只会往
    #: pytest 配置里塞中文长句，既无法用于 -m 筛选，也会污染报告的标签。
    MARKER_COLUMNS = ("用例级别",)

    def add_mark(self, item, item_config, tags):
        level = tags.get("用例级别", "").upper()
        # 用例级别缺失/非法时降级为 NORMAL，避免收集阶段 KeyError 崩溃
        item.add_marker(
            allure.severity(self.LEVEL_MAP.get(level, allure.severity_level.NORMAL))
        )
        # 禅道用例地址属于测试项目，由测试项目通过环境变量注入，未配置时跳过用例链接
        test_case_base_url = os.environ.get("JUSTGO_TEST_CASE_BASE_URL")
        if test_case_base_url:
            item.add_marker(
                allure.testcase(
                    f"{test_case_base_url}/index.php?m=testcase&f=view&caseID={tags.get('用例ID')}"
                )
            )
        # 行为树标签：仅当 CSV 提供对应列且值非空时添加；
        # 传空值会生成无 value 的 epic/feature/story label，报告 Behaviors 里表现为空分组
        for label_fn, column in (
            (allure.epic, "测试分类"),
            (allure.feature, "场景分类"),
            (allure.story, "场景描述"),
        ):
            value = tags.get(column)
            if value:
                item.add_marker(label_fn(value))
        for attr in self.MARKER_COLUMNS:
            value = tags.get(attr)
            if not value:
                continue
            if value not in self._registered_markers:
                self._registered_markers.add(value)
                item_config.addinivalue_line("markers", f"{value}: {value}")
            item.add_marker(getattr(pytest.mark, value))


generate_report = GenerateReport()


# 录屏输出编码参数：mp4/webm 两套只在这里描述一次，命令由 _build_cmd 单次拼装
_OUTPUT_PROFILES = {
    "mp4": {
        "vcodec": ["libx264", "-crf", "23", "-b:v", "200k"],
        "acodec": ["aac", "-b:a", "128k"],
        # 把 moov 前置到文件头，allure 报告内嵌播放时无需下完整个文件
        "extra": ["-movflags", "+faststart"],
    },
    "webm": {
        "vcodec": ["libvpx", "-crf", "23", "-b:v", "200k"],
        "acodec": ["libvorbis"],
        "extra": [],
    },
}


class Record:
    """
    录屏管理器：调用 ffmpeg 抓取桌面，产出 mp4/webm。
    - Windows：gdigrab 抓取整个桌面
    - Linux：x11grab 抓取 X11 显示服务器（默认 :0，可用 DISPLAY 环境变量覆盖）
    """

    def __init__(self, framerate=None, source="desktop", out_type=None):
        self.__exe = None
        framerate = config.record.framerate if framerate is None else framerate
        out_type = config.record.out_type if out_type is None else out_type
        if out_type not in ["webm", "mp4"]:
            raise ValueError("out_type must be webm or mp4")
        self.__out_type = out_type
        self.__framerate = framerate
        self.__source = source
        self.__cmd: list = []
        self.__process: Optional[subprocess.Popen] = None
        self.__out_file = None
        self.__recording = False
        self.__stderr_file = None

    @property
    def attachment_type(self):
        """allure 附件类型：ffmpeg 产出 mp4/webm"""
        return allure.attachment_type.MP4 if self.__out_type == "mp4" else allure.attachment_type.WEBM

    def _capture_args(self):
        """按平台选择抓屏后端参数：Windows gdigrab 抓整桌面，Linux x11grab 抓 X11 显示"""
        if os.name == "nt":
            return [
                "-f", "gdigrab",
                "-framerate", f"{self.__framerate}",
                "-i", f"{self.__source}",
            ]
        display = os.environ.get("DISPLAY") or ":0"
        return ["-f", "x11grab", "-framerate", f"{self.__framerate}", "-i", display]

    def _build_cmd(self, out_file):
        """拼装完整 ffmpeg 命令；-y 用于覆盖同名文件（缺它时会停在覆盖确认并占用 stdin）"""
        profile = _OUTPUT_PROFILES[self.__out_type]
        return [
            self.__exe,
            "-loglevel", "error",
            "-y",
            *self._capture_args(),
            "-vf", "format=yuv420p",
            "-c:v", *profile["vcodec"],
            "-c:a", *profile["acodec"],
            *profile["extra"],
            out_file,
        ]

    def _ensure_ffmpeg(self):
        """确认 ffmpeg 可用（配置 → PATH → ~/.just-go/ffmpeg 共享目录）"""
        if self.__exe:
            return
        if not FFMPEG_PATH:
            raise SoftwareNotInstallError("ffmpeg", "运行 `just-go install ffmpeg` 安装")
        self.__exe = FFMPEG_PATH

    @property
    def __generate_name(self):
        return f"{time.time()}.{self.__out_type}"

    def start(self, path):
        """启动录屏（ffmpeg：Windows gdigrab / Linux x11grab 抓取桌面）"""
        if not self.__recording:
            self._ensure_ffmpeg()
            # 先清掉上一次可能残留的 stderr 临时文件，避免读串到上一条用例的报错
            self._close_stderr_file()
            self.__out_file = os.path.join(path, self.__generate_name)
            self.__cmd = self._build_cmd(self.__out_file)
            # stderr 交给临时文件（进程退出后仍可读），stdout 丢弃：ffmpeg 抓屏不写 stdout
            self.__stderr_file = tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace")
            self.__process = subprocess.Popen(
                self.__cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=self.__stderr_file,
                text=True,
            )
            time.sleep(0.1)
            if self.__process.poll() is not None:
                # 启动即失败：先取走进程与输出路径再清状态，否则后续 teardown 会读到
                # 已退出的进程与不存在的输出路径，把问题二次放大
                tail = self._stderr_tail()
                proc = self.__process
                self.__process = None
                self.__out_file = None
                self._close_stream(proc.stdin)
                self._close_stderr_file()
                raise RecordError(f"录屏启动失败: {tail or 'ffmpeg 无输出'}")
            self.__recording = True

    def _close_stream(self, stream) -> None:
        """关闭管道流；进程已退出时 Windows 上关闭可能抛 OSError，忽略即可"""
        try:
            stream.close()
        except (AttributeError, OSError):
            pass

    def _stderr_tail(self) -> str:
        """ffmpeg stderr 的最后一条非空行；读不到时返回空串"""
        if self.__stderr_file is None:
            return ""
        try:
            self.__stderr_file.seek(0)
            lines = [ln.strip() for ln in self.__stderr_file.read().splitlines() if ln.strip()]
            return lines[-1] if lines else ""
        except (OSError, ValueError):
            return ""

    def _close_stderr_file(self) -> None:
        if self.__stderr_file is not None:
            try:
                self.__stderr_file.close()
            except OSError:
                pass
            self.__stderr_file = None

    def stop(self):
        """停止录屏（未开始录制时静默，避免 teardown 因启动失败被二次报错）

        ffmpeg 已自行退出时（被系统/其他进程结束、抓屏源失效等）不再写 stdin：
        往已退出的子进程写管道在 Windows 上是 Errno 22，且写什么都不会有反应。
        此时把 stderr 里的真实原因打到日志，比一句 "Invalid argument" 有用得多。
        """
        if not self.__recording:
            return
        proc = self.__process
        try:
            if proc is not None:
                rc = proc.poll()
                if rc is not None:
                    reason = self._stderr_tail()
                    logger.warning(
                        f"ffmpeg 在录制期间已自行退出（退出码 {rc}），本次录屏可能不完整"
                        + (f"：{reason}" if reason else "，ffmpeg 未输出错误信息")
                    )
                else:
                    try:
                        proc.stdin.write("q\n")
                        proc.stdin.flush()
                    except (BrokenPipeError, OSError):
                        # 进程恰在写入瞬间退出：按“已退出”处理，继续等回收
                        pass
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        # 不给 ffmpeg 收尾时间就会留下不封口的文件；"q" 在抓屏阻塞时
                        # 可能读不到，这时 terminate 才是真正生效的手段
                        proc.terminate()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            try:
                                proc.wait(timeout=2)
                            except subprocess.TimeoutExpired:
                                logger.warning("录屏进程无法结束，请手动检查 ffmpeg 进程")
        except Exception as exc:  # noqa: BLE001  停止失败不应把用例变成 error
            logger.warning(f"停止录屏时出错：{exc}")
        finally:
            self.__recording = False
            if proc is not None:
                for stream in (proc.stdin, proc.stdout):
                    self._close_stream(stream)
            self.__process = None
            self._close_stderr_file()

    def restart(self, path):
        """重启录屏"""
        self.stop()
        temp = self.__out_file
        if temp and os.path.exists(temp):
            try:
                os.remove(temp)
            except OSError as exc:
                # 文件仍被占用时删不掉，不应让 restart 整体失败
                logger.warning(f"旧录屏文件未能删除：{exc}")
        self.start(path)

    @property
    def record_file(self):
        """获取录屏文件"""
        if not self.__out_file:
            return None
        if os.path.exists(self.__out_file):
            return self.__out_file
        return None

    def take_record_file(self):
        """取出本次录屏文件并清空引用（attach 之后调用）。

        Windows 上视频文件常因句柄未释放而删不掉；若只读不取走，下一条用例的
        teardown 会读到同一个路径，把上一条的视频重复 attach 进报告。
        """
        path = self.record_file
        self.__out_file = None
        return path


record = Record()
