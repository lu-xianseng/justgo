#!/usr/bin/env python3
# coding=utf-8
# @Time     :2025/8/21 17:30
# @Author   :luye
"""配置中心：所有可调项统一在 config.ini，并区分「运行前」与「运行时」。

## 两类配置（阶段）

- **运行前（startup）**：导入框架时就被读成模块级常量 / 决定进程级状态，
  例如产物目录、日志 sink、浏览器可执行文件路径、allure/ffmpeg 工具路径。
  这类项在 conftest.py 里赋值**不生效**，必须改 `<项目根>/config.ini`
  （或环境变量），且改完要重启进程。

- **运行时（runtime）**：每次使用都现读 `config.<节>.<项>`，因此可以在
  conftest.py 顶部或用例里直接赋值，下一次调用立即生效：
      from just_go.config import config
      config.api.timeout = 60
      config.image.threshold = 0.8

  例外：`config.run.*` 虽然也是现读，但只在**用例启动浏览器/录屏时**读取，
  已经打开的浏览器不会因中途改值而重建——等价于「下一个用例起生效」。

`CONFIG_SPEC` 是唯一的配置清单：每项声明所属节、类型、阶段与说明。
新增配置项时先加到这里，`CONFIG_SPEC` 也是文档（docs/reference.md 与
`config.describe()`）的来源。
"""

import os
import re
import shutil
import sys
from configparser import ConfigParser, SectionProxy
from typing import Any, Dict, Optional, Tuple

from just_go._internal.errors import ConfigError

# 阶段常量
STARTUP = "startup"
RUNTIME = "runtime"

#: 配置项清单：(节, 项) -> (类型, 缺省值, 阶段, 说明)
#: 类型用 "str" / "bool" / "int" / "float"；缺省值与 config.ini 保持一致。
CONFIG_SPEC: Dict[Tuple[str, str], Tuple[str, Any, str, str]] = {
    # ---- [framework] ----
    ("framework", "browser_path"): (
        "str", "", STARTUP,
        "浏览器可执行文件路径（留空用 Playwright 自带浏览器）；配了却不存在时开跑前直接退出",
    ),
    ("framework", "log_path"): ("str", "logs", STARTUP, "日志目录名（相对测试项目根）"),
    ("framework", "report_path"): ("str", "reports", STARTUP, "报告目录名（相对测试项目根）"),
    ("framework", "cache_path"): ("str", "cache", STARTUP, "缓存目录名（相对测试项目根）"),
    ("framework", "allure_path"): (
        "str", "", STARTUP, "allure 路径（留空自动查找 PATH → ~/.just-go/allure/*/bin）"
    ),
    ("framework", "ffmpeg_path"): (
        "str", "", STARTUP, "ffmpeg 路径（留空自动查找 PATH → ~/.just-go/ffmpeg）"
    ),
    ("framework", "report_name"): ("str", "", RUNTIME, "报告标题（缺省=被测项目名）"),
    ("framework", "report_language"): ("str", "zh", RUNTIME, "报告语言（allure >= 2.30）"),
    ("framework", "allure_install_version"): (
        "str", "2.30.0", STARTUP, "just-go install allure 未指定版本时安装的版本"
    ),
    # ---- [run] ----
    ("run", "slow_time"): (
        "int", 500, RUNTIME, "操作慢速等待毫秒数（启动浏览器时读取，下个用例起生效）"
    ),
    ("run", "show_browser"): (
        "bool", True, RUNTIME, "True 显示窗口 / False 无头（启动浏览器时读取）"
    ),
    ("run", "window_size"): (
        "str", "", RUNTIME,
        "浏览器窗口大小 宽x高（如 1920x1080），留空=最大化窗口",
    ),
    ("run", "browser_type"): ("str", "chromium", RUNTIME, "chromium / firefox / webkit"),
    ("run", "storage_state"): (
        "str", "", RUNTIME, "登录态文件路径，留空不启用（启动浏览器时读取）"
    ),
    ("run", "viewport"): (
        "str", "", RUNTIME,
        "固定视口 宽x高（如 1920x1080）；留空=视口跟随窗口大小",
    ),
    ("run", "parallel"): (
        "int", 0, STARTUP, "并行 worker 数，0=不并行（just-go run 启动 pytest 前读取）"
    ),
    ("run", "parallel_dist"): (
        "str", "load", STARTUP, "xdist 用例分配方式：load（按用例）/ loadfile（按文件）"
    ),
    # ---- [log] ----
    ("log", "format"): (
        "str",
        "{time:YYYY-MM-DD HH:mm:ss} | {level: <8} | {extra[case]}- {message}",
        STARTUP,
        "日志格式（loguru 占位符）",
    ),
    ("log", "console_level"): ("str", "DEBUG", STARTUP, "控制台日志级别"),
    ("log", "file_level"): ("str", "INFO", STARTUP, "文件日志级别"),
    ("log", "rotation"): ("str", "10 MB", STARTUP, "单文件大小上限（loguru rotation）"),
    ("log", "retention"): ("str", "7 days", STARTUP, "日志保留时长（loguru retention）"),
    ("log", "max_value_len"): (
        "int", 60, RUNTIME, "写进日志的单个值最大长度，超出截断"
    ),
    # ---- [image] ----
    ("image", "similarity"): ("float", 1.0, RUNTIME, "find_image 默认相似度门槛"),
    ("image", "retries"): ("int", 0, RUNTIME, "find_image 默认重试次数"),
    ("image", "retry_interval"): ("int", 1000, RUNTIME, "find_image 默认重试间隔（毫秒）"),
    ("image", "timeout"): ("float", 10, RUNTIME, "wait_image 默认最长等待秒数"),
    ("image", "interval"): ("float", 0.5, RUNTIME, "wait_image 默认轮询间隔秒数"),
    ("image", "assert_timeout"): ("float", 3, RUNTIME, "assert_image 默认等待秒数"),
    ("image", "grayscale"): ("bool", True, RUNTIME, "是否转灰度匹配"),
    ("image", "method"): ("str", "ccoeff", RUNTIME, "匹配算法 ccoeff / corr / sqdiff"),
    ("image", "background"): ("int", 240, RUNTIME, "轮廓/掩码灰度阈值（白底 240）"),
    ("image", "canvas"): ("int", 900, RUNTIME, "归一化画布边长"),
    ("image", "padding"): ("int", 20, RUNTIME, "归一化画布留白"),
    ("image", "fraction"): ("float", 0.05, RUNTIME, "SSIM 最差区域比例"),
    ("image", "threshold"): ("float", 0.50, RUNTIME, "整图相似度断言门槛（SSIM worst）"),
    # ---- [api] ----
    ("api", "timeout"): ("float", 30, RUNTIME, "页面级接口客户端默认超时（秒）"),
    ("api", "retry_times"): ("int", 0, RUNTIME, "页面级接口网络错误重试次数"),
    # ---- [http] ----
    ("http", "timeout"): ("float", 30, RUNTIME, "独立 HTTP 封装默认超时（秒）"),
    ("http", "retry_times"): ("int", 0, RUNTIME, "独立 HTTP 封装默认重试次数"),
    ("http", "retry_delay"): ("float", 1.0, RUNTIME, "独立 HTTP 封装重试间隔（秒）"),
    # ---- [web] ----
    ("web", "wait_text_timeout"): ("int", 10000, RUNTIME, "wait_for_text 默认等待毫秒数"),
    # ---- [record] ----
    ("record", "enabled"): (
        "bool", False, STARTUP, "是否录屏（pytest.ini 的 --record 优先）"
    ),
    ("record", "mode"): (
        "str", "page", RUNTIME,
        "录屏方式：page=Playwright 按页面录制（并行安全，默认）/ desktop=ffmpeg 录整个桌面",
    ),
    ("record", "on_desktop_parallel"): (
        "str", "warn", RUNTIME,
        "desktop 模式遇到并行时：warn=照常录但告警 / off=自动关闭录屏 / error=关闭录屏并说明原因",
    ),
    ("record", "framerate"): ("int", 10, RUNTIME, "desktop 模式 ffmpeg 抓屏帧率"),
    ("record", "out_type"): ("str", "mp4", RUNTIME, "desktop 模式输出格式 mp4 / webm"),
    ("record", "video_size"): (
        "str", "1280x720", RUNTIME,
        "page 模式录制分辨率（宽x高），留空=按窗口实际大小",
    ),
    ("record", "attach_on"): (
        "str", "failure", RUNTIME,
        "录屏附件写入报告的时机：failure=仅失败用例（默认）/ always=每条用例",
    ),
    # ---- [report] ----
    ("report", "single_mode"): (
        "bool", True, STARTUP, "报告单文件模式（pytest.ini 的 --report-single-mode 优先）"
    ),
}


def option_phase(section: str, option: str) -> Optional[str]:
    """查询配置项属于哪个阶段；未登记返回 None（视为运行时，按“现读”处理）。"""
    entry = CONFIG_SPEC.get((section, option))
    return entry[2] if entry else None


def _convert(value: Any, kind: str) -> Any:
    """按 CONFIG_SPEC 声明的类型转换缓存值。

    数字项留空（``parallel =``）表示「没配」，回落成框架默认值——这是配置文件里
    很自然的写法（其它项文档就写着「留空」），不能让它在 import 阶段抛
    ``ValueError``，那会让整个进程连 ``just-go -h`` 都起不来。
    """
    if kind == "bool":
        if isinstance(value, bool):
            return value
        return str(value).strip().lower() in ("true", "1", "yes", "on")
    if kind in ("int", "float"):
        text = str(value).strip()
        if not text:
            # 留空 = 没配：退回 0 / 0.0（等价于关闭该项），不要炸掉整个进程
            return 0 if kind == "int" else 0.0
        try:
            return int(float(text)) if kind == "int" else float(text)
        except ValueError:
            raise ConfigError(
                f"配置项需要{'整数' if kind == 'int' else '数字'}，当前值：{value!r}"
            ) from None
    return value


class SectionWrapper:
    """封装配置文件中的单个节，提供属性式访问与运行时覆盖

    支持用户编程式设置：config.run.slow_time = 1000（写入缓存，运行时生效，
    优先于 config.ini 文件值）。可在测试项目 conftest.py 顶部导入赋值。

    阶段约束由 :class:`ConfigWrapper` 在赋值时统一校验。
    """

    def __init__(self, section: SectionProxy, section_name: str = ""):
        """初始化节包装器并转换布尔值配置项"""
        self._section = section
        self._name = section_name or section.name
        self._cache: Dict[str, Any] = {}
        # 被代码（conftest / 用例）赋值过的项，用于提示「启动前项改这里不生效」
        self._assigned: set = set()

        # 预解析所有配置项
        for option in section:
            self._parse_and_cache(option)

    def __setattr__(self, name: str, value: Any) -> None:
        """支持用户覆盖配置：写入缓存（_section/_cache 等内部属性走默认逻辑）"""
        if name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        # 已解析过的项按声明类型转换，避免 config.image.threshold = "0.8" 之后比较出错
        spec = CONFIG_SPEC.get((self._name, name))
        self._cache[name] = _convert(value, spec[0]) if spec else value
        self._assigned.add(name)

    def __delattr__(self, name: str) -> None:
        """撤销代码赋值，回落到 config.ini 里的值（便于测试恢复现场）"""
        if name.startswith("_"):
            object.__delattr__(self, name)
            return
        _cache = object.__getattribute__(self, "_cache")
        if name not in _cache:
            raise AttributeError(f"配置节 '{self._name}' 中没有配置项 '{name}'")
        if (self._name, name) in CONFIG_SPEC:
            # 重新按文件值解析，而不是留下被覆盖后的缓存
            self._parse_and_cache(name)
        else:
            _cache.pop(name, None)
        self._assigned.discard(name)

    def _parse_and_cache(self, option: str) -> None:
        """解析配置值并缓存结果（按 CONFIG_SPEC 声明类型转换）"""
        spec = CONFIG_SPEC.get((self._name, option))
        if not spec:
            self._cache[option] = self._section[option]
            return
        try:
            self._cache[option] = _convert(self._section[option], spec[0])
        except ConfigError as exc:
            # 补上节/项名：只说「需要整数」定位不到是哪一行配错了
            raise ConfigError(f"[{self._name}] {option}：{exc}") from None

    def __getattr__(self, name: str) -> Any:
        """获取配置值，支持属性式访问"""
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            cache = object.__getattribute__(self, "_cache")
        except AttributeError:  # 构造过程中访问，交给普通异常
            raise AttributeError(name) from None
        if name in cache:
            return cache[name]

        section = object.__getattribute__(self, "_section")
        if name in section:
            self._parse_and_cache(name)
            return cache[name]

        # 配置项不存在时给出明确错误，而不是把 SectionProxy 的方法名（如 get）暴露出去
        raise AttributeError(f"配置节 '{self._name}' 中没有配置项 '{name}'")


class ConfigWrapper:
    """封装ConfigParser，为每个节创建SectionWrapper"""

    def __init__(self, config: ConfigParser):
        """初始化配置包装器，为每个节创建包装器"""
        self._config = config
        self._sections: Dict[str, SectionWrapper] = {}

        # 为每个节创建SectionWrapper
        for section in config.sections():
            self._sections[section] = SectionWrapper(config[section], section)

    def __getattr__(self, name: str) -> SectionWrapper:
        """获取配置节，支持属性式访问"""
        sections = self.__dict__.get("_sections", {})
        if name in sections:
            return sections[name]

        # 配置节不存在时给出明确错误（不再回落到 ConfigParser 的同名属性/方法）
        raise AttributeError(f"配置中没有节 '{name}'")

    def get_section(self, section_name: str) -> Optional[SectionWrapper]:
        """获取指定名称的配置节，不存在时返回None"""
        return self._sections.get(section_name)

    def describe(self, section: Optional[str] = None) -> str:
        """按节输出配置项的类型 / 阶段 / 当前值 / 说明。

        - 框架已登记的项（CONFIG_SPEC）带类型与阶段；
        - 测试项目在 config.ini 里自定义的节/项也会列出，标为 custom（不做类型转换）；
        - 传 section 时只看该节，节不存在返回空串。
        """
        lines = []
        for (sec, option), (kind, default, phase, desc) in sorted(CONFIG_SPEC.items()):
            if section and sec != section:
                continue
            wrapper = self._sections.get(sec)
            try:
                value = getattr(wrapper, option) if wrapper else default
            except AttributeError:
                value = default
            lines.append(
                f"[{sec}] {option} = {value!r}  ({kind}, {phase})  # {desc}"
            )

        # 自定义节/项：只出现在项目的 config.ini 里，没有登记类型与阶段
        for sec, wrapper in sorted(self._sections.items()):
            if section and sec != section:
                continue
            for option in sorted(wrapper._section):
                if (sec, option) in CONFIG_SPEC:
                    continue
                lines.append(
                    f"[{sec}] {option} = {getattr(wrapper, option)!r}  (custom)  # 项目自定义项"
                )
        return "\n".join(lines)

    def has_section(self, section_name: str) -> bool:
        """该配置节是否已加载（框架默认或项目 config.ini 里定义了任意一项）"""
        return section_name in self._sections


# just_go 包目录：框架自带 configs/、templates/ 都在它下面，
# 工具类配置的相对路径（allure_path / ffmpeg_path）也基于此解析
FRAMEWORK_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 测试项目根目录：运行时通过 CLI 指定（环境变量 JUSTGO_PROJECT_ROOT 优先，否则取当前工作目录）
ROOTDIR = os.environ.get("JUSTGO_PROJECT_ROOT") or os.getcwd()


def _new_parser() -> ConfigParser:
    """构造读取 config.ini 用的解析器。

    两处非默认行为，都为了避免「配置文件里一句正常的话让整个进程起不来」：

    - ``interpolation=None``：默认插值器把每个 ``%`` 都当成语法（``%(name)s``），
      于是 ``browser_path = %LOCALAPPDATA%\\...``、``report_name = 覆盖率 90%``
      在读文件时就抛 InterpolationSyntaxError——`just-go -h` 都跑不起来。
      框架没有任何配置项用到插值语法，关掉它才能让 ``%VAR%`` 路径写进配置。
      ``%VAR%`` 的展开由 plugin._expand_env 负责，与解析器无关。
    - ``inline_comment_prefixes``：``parallel = 6 ; 并行数`` 这类行内注释若不剥离，
      值会变成 ``"6 ; 并行数"``，数字项解析失败。ConfigParser 只在前缀前面有
      空白时才剥离，``a;b``、URL 里的 ``#frag`` 不会被误伤。
    """
    return ConfigParser(interpolation=None, inline_comment_prefixes=("#", ";"))


config_parser = _new_parser()
config_path = os.path.join(FRAMEWORK_ROOT, "configs", "config.ini")
# 先读框架默认配置，再用测试项目根下的 config.ini 叠加（后读的覆盖同名项）。
# 用户装的是 site-packages 里的框架，改不了也不该改框架自带配置，
# 项目差异一律写到 <项目根>/config.ini，只写要改的项，其余沿用框架默认。
config_parser.read(filenames=config_path, encoding="utf-8")
project_config_path = os.path.join(ROOTDIR, "config.ini")
PROJECT_CONFIG_PATH = project_config_path if os.path.isfile(project_config_path) else ""
if PROJECT_CONFIG_PATH:
    config_parser.read(filenames=PROJECT_CONFIG_PATH, encoding="utf-8")
config = ConfigWrapper(config_parser)


def reload_config_for_project(project_root: str) -> str:
    """按指定项目根重载配置，返回实际读到的项目 config.ini 路径（没有则为空串）。

    为什么需要它：`just-go run <项目>` 可以在**任意目录**下执行，项目按注册表
    解析；但本模块的 ROOTDIR / 全部配置都在 import 时按「当前工作目录」定下来了，
    CLI 进程解析出真正的项目根时已经太晚——于是 `config.run.parallel` 等项读的是
    框架默认值，项目 config.ini 里的设置被静默忽略（表现为「配了并行却串行」）。

    这里只重建**配置对象内容**，不动 ROOTDIR / LOG_PATH 等模块级常量：
    CLI 进程不使用产物路径（pytest 子进程会用 JUSTGO_PROJECT_ROOT 重新初始化），
    改动那些常量反而会让 CLI 与本进程的实际用途脱节。

    就地更新而不是换新对象：各模块都是用 `from ... import config` 绑定的，替换
    模块级变量对已导入的引用无效，只有改同一个对象才能让所有使用方看到新值。
    代码里已赋值（conftest）的项保留，不被文件覆盖。

    旧项目独有的节/项会被移除：否则从 A 目录（有 ``[custom]``）切到 B 项目时，
    A 的自定义配置会残留，表现为「B 项目读到了不属于它的配置」。
    """
    global PROJECT_CONFIG_PATH

    parser = _new_parser()
    parser.read(filenames=config_path, encoding="utf-8")
    target = os.path.join(project_root, "config.ini")
    loaded = target if os.path.isfile(target) else ""
    if loaded:
        parser.read(filenames=loaded, encoding="utf-8")

    fresh = ConfigWrapper(parser)
    # 换掉的节从配置对象里删掉，避免旧项目的自定义节残留
    for sec_name in list(config._sections):
        if sec_name not in fresh._sections:
            del config._sections[sec_name]
    for sec_name, fresh_section in fresh._sections.items():
        old_section = config._sections.get(sec_name)
        if old_section is None:
            config._sections[sec_name] = fresh_section
            continue
        # 先记下代码侧赋值（重载后要盖过文件值），再换数据源与缓存
        overrides = {
            option: old_section._cache[option]
            for option in old_section._assigned
            if option in old_section._cache
        }
        old_section._section = fresh_section._section
        old_section._cache = fresh_section._cache
        # 代码里赋过值的项优先于 config.ini
        old_section._cache.update(overrides)

    PROJECT_CONFIG_PATH = loaded
    return loaded


def option_was_set_outside_project(section: str, option: str) -> bool:
    """该配置项是否被代码（conftest / 用例）赋值过，而不是只来自 config.ini。

    启动前项被这样改动不会生效，插件据此给出「改这里没用，请写 config.ini」的提示。
    """
    wrapper = config.get_section(section)
    if wrapper is None:
        return False
    return option in wrapper._assigned


def warn_if_startup_overridden() -> list:
    """检查被代码改过的启动前配置项，返回 [(节, 项, 当前值), ...] 供插件打警告。

    运行前项在 import 时已被读成常量（产物目录、日志、工具路径），conftest 里
    再赋值只改缓存、常量不重算；静默不生效比报错更难排查，所以在会话开始时提示。
    """
    overridden = []
    for section in config._sections.values():
        for option in section._assigned:
            if option_phase(section._name, option) == STARTUP:
                overridden.append(
                    (section._name, option, getattr(section, option, None))
                )
    return overridden


# 产物输出根目录：默认跟随测试项目根；发布/CI 场景可通过 JUSTGO_OUTPUT_ROOT 重定向，
# 指定时按项目名分子目录输出（logs/reports/cache），多个项目互不串扰
OUTPUT_ROOT = os.environ.get("JUSTGO_OUTPUT_ROOT") or ROOTDIR

# 项目标识名：用于 OUTPUT_ROOT 下的产物子目录（JUSTGO_PROJECT_NAME 优先，否则取项目根目录名）
PROJECT_NAME = os.environ.get("JUSTGO_PROJECT_NAME") or os.path.basename(ROOTDIR)

# 产物基准目录：未指定输出根时直接位于项目根（保持拆分前行为），指定时位于 输出根/项目名
OUTPUT_BASE = (
    os.path.join(OUTPUT_ROOT, PROJECT_NAME) if OUTPUT_ROOT != ROOTDIR else ROOTDIR
)

# 运行产物（日志/报告/缓存）——【运行前】配置项，导入时即固定
TEMP_PATH = os.path.join(OUTPUT_BASE, config.framework.cache_path, "temp")
LOG_PATH = os.path.join(OUTPUT_BASE, config.framework.log_path)
TMP_REPORT_PATH = os.path.join(OUTPUT_BASE, config.framework.cache_path, "report")
REPORT_PATH = os.path.join(OUTPUT_BASE, config.framework.report_path)


# allure 工具解析优先级：
# 1) config.framework.allure_path 为绝对路径 → 直接使用；
# 2) 为相对路径 → 基于框架根解析（兼容旧版随框架内置的配置）；
# 3) 留空 → 自动查找：PATH 上的 allure 命令，其次用户目录 ~/.just-go/allure/*/bin
#    （just-go install allure 的安装位置）。都找不到时返回空串，报告生成降级跳过。
def _resolve_allure_path() -> str:
    import glob

    _configured = (config.framework.allure_path or "").strip()
    if _configured:
        candidate = (
            _configured
            if os.path.isabs(_configured)
            else os.path.join(FRAMEWORK_ROOT, _configured)
        )
        if os.path.exists(candidate):
            return candidate

    # 自动查找：PATH 上的 allure 命令
    found = shutil.which("allure")
    if found:
        return found

    # 用户目录安装（just-go install allure 的安装位置），多版本并存时取最新
    user_allure_dir = os.path.join(os.path.expanduser("~"), ".just-go", "allure")
    exe_name = "allure.bat" if os.name == "nt" else "allure"
    hits = sorted(
        glob.glob(os.path.join(user_allure_dir, "*", "bin", exe_name)),
        key=_version_key,
    )
    if hits:
        return hits[-1]
    return ""


def _version_key(path: str) -> tuple:
    """按 (主, 次, 修订) 数值排序版本目录（避免 2.9.0 排在 2.10.0 之后的字典序问题）"""
    dir_name = os.path.basename(os.path.dirname(os.path.dirname(path)))
    nums = re.findall(r"\d+", dir_name)
    return tuple(int(n) for n in nums[:3]) or (0, 0, 0)


ALLURE_PATH = _resolve_allure_path()


# ffmpeg 工具解析优先级（桌面录屏）：
# 1) config.framework.ffmpeg_path 为绝对路径 → 直接使用；
# 2) 为相对路径 → 基于框架根解析；
# 3) 留空 → 自动查找：PATH 上的 ffmpeg 命令，其次用户目录 ~/.just-go/ffmpeg
#    （just-go install record 的共享安装位置，一次安装供所有项目与虚拟环境复用）。
#    都找不到时返回空串，录屏启动时抛出带安装指引的异常。
def _resolve_ffmpeg_path() -> str:
    _configured = (getattr(config.framework, "ffmpeg_path", "") or "").strip()
    if _configured:
        candidate = (
            _configured
            if os.path.isabs(_configured)
            else os.path.join(FRAMEWORK_ROOT, _configured)
        )
        if os.path.exists(candidate):
            return candidate

    # 自动查找：PATH 上的 ffmpeg（系统已安装时直接复用，不额外下载）
    found = shutil.which("ffmpeg")
    if found:
        return found

    # 共享安装位置：just-go install record 下载的二进制，所有项目通用
    user_ffmpeg_dir = os.path.join(os.path.expanduser("~"), ".just-go", "ffmpeg")
    exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    candidate = os.path.join(user_ffmpeg_dir, exe_name)
    if os.path.exists(candidate):
        return candidate
    return ""


FFMPEG_PATH = _resolve_ffmpeg_path()


# Playwright 自带的 ffmpeg：与系统 ffmpeg / ~/.just-go/ffmpeg 完全是两份东西。
# page 模式录屏由 Playwright 自己调用它编码，框架不直接执行，因此只能按
# Playwright 的目录规则去探测，不能复用 FFMPEG_PATH。
#
# 放在本模块而不是 tools.py：tools 会 import pytest / allure（测试与报告依赖），
# 而 `just-go` CLI 的安装命令也要探测这个路径；放 tools 里会让只装了框架依赖、
# 没装 pytest 的干净环境连 `just-go -h` 都起不来。settings 只依赖标准库。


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

    目录形如 ``<browsers>/ffmpeg-<revision>``，文件名与平台相关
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


# 图像识别模板图的解析根：就是测试项目根目录。
# 模板图放哪、用什么目录名由用户自己拼（如 "images/btn"、"assets/img/btn"），框架不预设目录。
IMAGE_PATH = ROOTDIR


def worker_id() -> str:
    """当前 xdist worker 标识（"gw0" / "gw1" …）；主进程 / 串行运行返回空串。

    xdist 通过环境变量把 worker 标识传给子进程，因此在模块导入阶段（conftest
    顶部）就能拿到，不必等 pytest 参数解析——这是各 worker 隔离产物目录的前提。
    """
    return os.environ.get("PYTEST_XDIST_WORKER") or ""


def is_parallel() -> bool:
    """是否正在并行执行：worker 进程，或主进程以 -n / --numprocesses 启动了多个 worker。

    只看环境变量不够——主进程没有 PYTEST_XDIST_WORKER，但它的命令行里带着 -n，
    录屏冲突、报告收敛这类判断都发生在主进程的 pytest_configure 里。

    取值可以是 ``auto`` / ``logical``（xdist 原生写法），按「并行」处理。
    """
    if worker_id():
        return True

    for index, arg in enumerate(sys.argv):
        if arg in ("-n", "--numprocesses"):
            if index + 1 >= len(sys.argv):
                return False
            return _worker_arg_is_parallel(sys.argv[index + 1])
        if arg.startswith(("-n", "--numprocesses=")):
            value = arg.split("=", 1)[1] if "=" in arg else arg[2:]
            return _worker_arg_is_parallel(value)
    return False


def _worker_arg_is_parallel(value: str) -> bool:
    """-n 的取值是否意味着「真的并行」（0 / 1 不并行）"""
    text = str(value or "").strip().lower()
    if text in ("auto", "logical"):
        return True
    return text.isdigit() and int(text) not in (0, 1)


def worker_temp_dir(base: str) -> str:
    """把产物目录按 worker 分隔：并行时返回 <base>/gwN，串行时原样返回 base。

    多个 worker 共用一个目录会互相删文件（allure 原始结果、录屏、失败截图都
    写在这里），因此并行时每个 worker 必须有独立子目录，由主进程收尾合并。
    """
    wid = worker_id()
    return os.path.join(base, wid) if wid else base
