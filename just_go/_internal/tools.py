#!/usr/bin/env python3
# coding=utf-8
# @Time     :2025/6/25 17:02
# @Author   :luye
import os
import platform
import re
import subprocess
import sys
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

    def _last_worker_alive(self) -> bool:
        """并行收尾用：只由主进程生成报告。

        xdist 的时序是：所有 worker 先各自跑完 sessionfinish 并退出，**主进程
        最后才**执行 sessionfinish——实测 4 worker 时主进程看到全部结果时
        worker 早已退出。因此让主进程（没有 PYTEST_XDIST_WORKER）生成报告，
        既不会缺少结果，也不需要跨进程登记/锁/等待（那套会拖到 120 秒超时）。
        """
        if os.environ.get("PYTEST_XDIST_WORKER"):
            return False  # worker 只负责把自己的结果并回主目录
        return True

    def run(self):
        # worker 不生成报告；主进程在所有人都退出后生成唯一一份完整报告。
        if not self._last_worker_alive():
            return
        self._generate()

    def _generate(self):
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
    桌面录屏管理器（`config.record.mode = desktop` 时使用）：调用 ffmpeg 抓取桌面，产出 mp4/webm。
    - Windows：gdigrab 抓取整个桌面
    - Linux：x11grab 抓取 X11 显示服务器（默认 :0，可用 DISPLAY 环境变量覆盖）

    桌面录制是「整个屏幕 + 单个 ffmpeg 进程」的全局资源，不支持 pytest-xdist 并行；
    默认的页面录制见 :class:`PageRecorder`。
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
            raise SoftwareNotInstallError("ffmpeg", "运行 `just-go install record` 安装")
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


# Playwright 录制的原始文件是 webm（vp8），附件类型固定
_VIDEO_ATTACHMENT_TYPE = allure.attachment_type.WEBM

# Playwright 自带的 ffmpeg：与系统 ffmpeg / ~/.just-go/ffmpeg 完全是两份东西。
# page 模式录屏由 Playwright 自己调用它编码，框架不直接执行，因此只能按
# Playwright 的目录规则去探测，不能复用 FFMPEG_PATH。


def _playwright_browsers_dir() -> str:
    """Playwright 浏览器安装根目录。

    与 Playwright 自身的解析规则保持一致：``PLAYWRIGHT_BROWSERS_PATH`` 非空且不为
    "0" 时以它为准，否则用各平台默认位置。纯路径计算，不 import playwright。
    """
    override = (os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or "").strip()
    if override and override != "0":
        return override
    if os.name == "nt":
        return os.path.join(os.environ.get("LOCALAPPDATA", ""), "ms-playwright")
    if sys.platform == "darwin":
        return os.path.join(os.path.expanduser("~"), "Library", "Caches", "ms-playwright")
    return os.path.join(os.path.expanduser("~"), ".cache", "ms-playwright")


def playwright_ffmpeg_path() -> str:
    """Playwright 自带的 ffmpeg 可执行文件路径（缺失返回空串）。

    目录形如 ``<browsers>/ffmpeg-<revision><<platform>``，文件名与平台相关
    （Windows ``ffmpeg-win64.exe``、Linux x64 ``ffmpeg-linux`` …）。不同
    Playwright 版本的 revision 会变，所以按前缀匹配而不是写死目录名。
    """
    root = _playwright_browsers_dir()
    try:
        entries = os.listdir(root)
    except OSError:
        return ""
    candidates = []
    for entry in entries:
        if not entry.startswith("ffmpeg-") or not os.path.isdir(os.path.join(root, entry)):
            continue
        folder = os.path.join(root, entry)
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            if name == "ffmpeg" or name.startswith("ffmpeg-"):
                path = os.path.join(folder, name)
                if os.path.isfile(path):
                    candidates.append(path)
    if not candidates:
        return ""
    # 多个版本并存时取 revision 最大的那个（Playwright 同样按版本新→旧探测）
    def _revision(path: str) -> int:
        m = re.search(r"ffmpeg-(\d+)", os.path.basename(os.path.dirname(path)))
        return int(m.group(1)) if m else 0

    return max(candidates, key=_revision)


def playwright_record_install_hint() -> str:
    """page 模式缺编码器时的提示语：给出与「当前解释器」匹配的安装命令

    必须用跑测试的那个解释器执行，否则装到别的 Playwright 版本对应的 revision
    目录，测试进程仍然找不到。
    """
    return f"`{sys.executable} -m playwright install ffmpeg`"


class PageRecorder:
    """Playwright 按页面录制：每条用例的 context 打开 `record_video_dir`。

    与「ffmpeg 录整个桌面」的关键差异：
    - 由浏览器自己抓页面，**每个 Page 各录一段**（新标签 / window.open 弹窗
      都有独立文件），因此并行 worker 互不抢屏，天然可配合 pytest-xdist；
    - 录的是页面内容，不含浏览器边框与系统级弹窗；
    - 不依赖 ffmpeg 可执行文件，依赖 Playwright 自带的 ffmpeg（`playwright install ffmpeg`）。

    Playwright 的视频**在页面关闭时才落盘**，所以这里只负责：
    1. 解析录制参数（目录 / 分辨率）；
    2. 收集 `Video` 句柄；
    3. 页面关闭后把已落盘的文件转成附件。
    """

    def __init__(self, out_dir: str, video_size=None):
        self.__out_dir = out_dir
        self.__video_size = video_size
        self.__videos = []  # [(page, Video)]
        self.__main_page = None

    @property
    def out_dir(self) -> str:
        """本次录制的输出目录（清理空目录时用）"""
        return self.__out_dir

    @staticmethod
    def parse_size(value) -> Optional[dict]:
        """把 "1280x720" 解析成 Playwright 的 record_video_size；留空返回 None"""
        text = str(value or "").strip().lower()
        if not text:
            return None
        m = re.match(r"^(\d+)\s*[x*]\s*(\d+)$", text)
        if not m:
            raise ValueError(f"config.record.video_size 需为 宽x高，如 1280x720，当前值：{value!r}")
        return {"width": int(m.group(1)), "height": int(m.group(2))}

    def context_kwargs(self) -> dict:
        """返回要合并进 new_context() 的录制参数"""
        kwargs = {"record_video_dir": self.__out_dir}
        if self.__video_size:
            kwargs["record_video_size"] = self.__video_size
        return kwargs

    def watch(self, context) -> None:
        """收集 context 内已存在的页面，并持续跟踪之后新出现的页面（弹窗/新标签）。

        `context.pages` 只反映「当前还活着」的页面；弹窗被用例关闭后就查不到了，
        所以出现时就要把 Video 句柄存下来。
        """
        for page in context.pages:
            self._add(page)
        if self.__main_page is None and context.pages:
            self.__main_page = context.pages[0]
        context.on("page", self._add)

    def _add(self, page) -> None:
        if page is None:
            return
        if self.__main_page is None:
            self.__main_page = page
        if all(p is not page for p, _ in self.__videos):
            self.__videos.append((page, page.video))

    def collect(self, resolve=None) -> list:
        """收集已落盘的录制文件，返回 [(页面序号, 路径), ...] —— 不做 attach。

        是否把视频写进报告由调用方在 teardown 阶段按「非通过才附加」决定：
        用例可能在 setup/teardown 阶段出错，fixture 收尾时还拿不到最终结果。

        `resolve` 用于异步 API：`video.path()` 在 async 模式下返回协程，
        由调用方传入 `lambda video: loop.run_until_complete(video.path())`。
        """
        found = []
        for index, (page, video) in enumerate(self.__videos):
            if video is None:
                continue
            try:
                path = resolve(video) if resolve else video.path()
            except Exception as exc:  # noqa: BLE001  页面未关闭/文件未落盘
                logger.debug(f"录屏文件尚不可用（第 {index + 1} 个页面）：{exc}")
                continue
            if not path or not os.path.exists(path):
                continue
            found.append((index + 1, path))
        return found

    def attach(self, on_failure_only: bool, failed: bool, resolve=None) -> list:
        """把已落盘的录制文件挂到 allure，返回所有可用的文件路径。

        注意：只会看 `failed` 这一路信号，无法覆盖 setup/teardown 阶段报错；
        插件里已改用 :meth:`collect` + teardown 汇总结果判断，这里保留供外部调用。
        """
        found = []
        for index, path in self.collect(resolve=resolve):
            found.append(path)
            if on_failure_only and not failed:
                continue
            name = "Test Record" if index == 1 else f"Test Record (page {index})"
            try:
                allure.attach.file(path, name=name, attachment_type=_VIDEO_ATTACHMENT_TYPE)
            except Exception as exc:  # noqa: BLE001  附件失败不应改变用例结果
                logger.warning(f"录屏文件未能写入报告：{path}（{exc}）")
        return found

    def clear(self) -> None:
        """清空引用，避免下一条用例重复 attach 上一条的视频"""
        self.__videos = []

