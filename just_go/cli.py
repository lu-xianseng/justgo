#!/usr/bin/env python3
# coding=utf-8
# @Time     :2026/10/16
# @Author   :luye
"""
just-go 命令行入口。

用法：
    just-go add <名称> <测试项目路径>    注册一个测试项目
    just-go init <项目目录[类型]>        初始化测试项目骨架（类型可选 api/gui/all，默认 gui，如 "shop-test[all]"）
    just-go list                         列出已注册项目
    just-go remove <名称>                取消注册
    just-go run <名称|路径> [pytest参数] 执行指定测试项目的自动化测试
    just-go install [组件]               安装系统级工具（playwright/allure/record）
    just-go config [节]                  查看配置项及阶段（startup/runtime）

"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

from just_go._internal.settings import (
    FFMPEG_PATH,
    config,
    playwright_ffmpeg_path,
    reload_config_for_project,
)
from just_go._internal.settings import FRAMEWORK_ROOT as PACKAGE_ROOT

# settings.FRAMEWORK_ROOT 是 just_go 包目录（框架自带 configs/ 就在它下面）；
# cli 还需要两类路径：
#   PACKAGE_ROOT  包目录 —— 模板在 <包目录>/templates
#   FRAMEWORK_ROOT 仓库根 —— 开发态才有 pyproject.toml（发布安装后不存在）
FRAMEWORK_ROOT = os.path.dirname(PACKAGE_ROOT)

REGISTRY_DIR = os.path.join(os.path.expanduser("~"), ".just-go")
REGISTRY_FILE = os.path.join(REGISTRY_DIR, "projects.json")


def load_registry() -> dict:
    """读取项目注册表

    文件损坏时给出明确提示再返回空表：旧实现静默返回 {}，用户会看到
    “暂无已注册项目”，以为注册记录凭空消失了。
    """
    if os.path.exists(REGISTRY_FILE):
        try:
            with open(REGISTRY_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
            print(f"警告：注册表格式异常（不是 JSON 对象），已忽略：{REGISTRY_FILE}")
        except (json.JSONDecodeError, OSError) as exc:
            print(f"警告：注册表读取失败（{exc}），已忽略：{REGISTRY_FILE}")
    return {}


def save_registry(data: dict) -> None:
    """写回项目注册表（先写临时文件再原子替换，避免写一半崩溃留下坏 JSON）"""
    os.makedirs(REGISTRY_DIR, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(
        prefix="projects-", suffix=".json", dir=REGISTRY_DIR
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, REGISTRY_FILE)
    except OSError:
        # 替换失败时清掉临时文件，不把半成品留在 ~/.just-go
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def normalize_path(path: str) -> str:
    """规范化路径并校验存在"""
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isdir(path):
        raise SystemExit(f"错误：路径不存在或不是目录：{path}")
    return path


def cmd_add(args) -> int:
    if not args.name:
        raise SystemExit("错误：请提供项目名称，例如：just-go add office D:\\path\\web_auto_test")
    path = normalize_path(args.path)
    registry = load_registry()
    if args.name in registry:
        print(f"项目 '{args.name}' 已存在，路径将覆盖为：{path}")
    registry[args.name] = path
    save_registry(registry)
    print(f"已注册项目：{args.name} -> {path}")
    return 0


def cmd_list(_args) -> int:
    registry = load_registry()
    if not registry:
        print("暂无已注册项目。使用 just-go add <名称> <路径> 注册。")
        return 0
    print(f"已注册项目（{len(registry)} 个）：")
    for name, path in registry.items():
        mark = "OK " if os.path.isdir(path) else "!! "
        print(f"  {mark}{name}: {path}")
    return 0


def cmd_remove(args) -> int:
    registry = load_registry()
    if args.name not in registry:
        print(f"项目 '{args.name}' 未注册。")
        return 1
    del registry[args.name]
    save_registry(registry)
    print(f"已取消注册项目：{args.name}")
    return 0


def _extract_parallel(argv: list) -> tuple:
    """从 run 参数里取出并行选项，返回 (worker 数, 分配方式, 剩余参数)。

    支持 `-n 4` / `-n4` / `--numprocesses=4` / `--parallel 4`；
    与 pytest 原生写法一致，最终仍会透传给 pytest（由 xdist 执行）。
    """
    workers = None
    dist = None
    rest = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-n", "--numprocesses", "--parallel"):
            if i + 1 >= len(argv):
                raise SystemExit(f"错误：{arg} 缺少并行数")
            workers = argv[i + 1]
            i += 2
            continue
        if arg.startswith("--numprocesses=") or arg.startswith("--parallel="):
            workers = arg.split("=", 1)[1]
            i += 1
            continue
        if arg.startswith("-n") and arg[2:].isdigit():
            workers = arg[2:]
            i += 1
            continue
        if arg == "--dist":
            if i + 1 >= len(argv):
                raise SystemExit("错误：--dist 缺少取值（load / loadfile）")
            dist = argv[i + 1]
            rest += [arg, argv[i + 1]]
            i += 2
            continue
        if arg.startswith("--dist="):
            dist = arg.split("=", 1)[1]
        rest.append(arg)
        i += 1
    return workers, dist, rest


def _parse_worker_count(workers) -> int | None:
    """把并行数解析成 int；``auto`` / ``logical`` 是 xdist 原生写法，返回 None 表示原样透传。

    返回 None 时不能自己算成具体数字：``-n auto`` 被改写成 ``-n 8`` 会与机器实际
    核数脱节，交给 xdist 自己决定。

    负数直接拒绝：xdist 遇到负数会静默按串行跑，用户以为并行配置生效了。
    """
    text = str(workers or "").strip().lower()
    if not text:
        return 0
    if text in ("auto", "logical"):
        return None
    try:
        count = int(float(text))
    except (ValueError, OverflowError):
        # inf / nan / 1e400 这类文本 float() 能过，int() 抛 OverflowError（不能只捕获 ValueError）
        raise SystemExit(f"错误：并行数必须是整数或 auto，当前值：{workers!r}") from None
    if count < 0:
        raise SystemExit(f"错误：并行数不能为负数（0 表示不并行），当前值：{workers!r}")
    # 1 与 0 等价于串行，统一成 0 免得到处判两个值
    return count if count > 1 else 0


def _warn_if_xdist_missing(interpreter: list, project_root: str = None, env: dict = None) -> None:
    """并行执行依赖 pytest-xdist：**实际跑 pytest 的那个解释器**里没有时给出提示。

    两个前提缺一不可：
    1. 用将要执行 pytest 的解释器（项目虚拟环境），不能在当前 CLI 进程里 import——
       CLI 常见用全局 Python 启动，xdist 装在项目 venv 里，用本进程判断会误报。
    2. 在**项目根**下执行。解释器是 `pipenv run python` 时，pipenv 按当前工作目录
       找 Pipfile：在别处执行会找不到项目的 Pipfile，转而新建一个空环境
       （还会在用户目录留下垃圾 Pipfile），于是又误报缺少 xdist。
    """
    kwargs = {"capture_output": True, "text": True}
    if project_root:
        kwargs["cwd"] = project_root
    if env:
        kwargs["env"] = env
    try:
        rc = subprocess.run(
            interpreter + ["-c", "import xdist"],
            **kwargs,
        ).returncode
    except OSError:
        return  # 解释器都跑不起来时交给正式运行去报错，这里不越权阻拦
    if rc == 0:
        return
    print(
        "未安装 pytest-xdist，无法并行执行。安装后重试：\n"
        "    just-go shell <项目名>   # 进入项目虚拟环境\n"
        "    pipenv install pytest-xdist"
    )
    raise SystemExit(2)


def cmd_run(args) -> int:
    # 1. 解析目标：已注册名称优先，否则视为路径
    registry = load_registry()
    if args.target in registry:
        project_root = registry[args.target]
        project_name = args.target
    else:
        project_root = args.target
        project_name = os.path.basename(os.path.abspath(args.target))
    project_root = normalize_path(project_root)

    # 2. 配置：本模块 import 时就按「当前工作目录」把配置读死了，而 just-go run
    #    允许在任意目录执行、按注册表解析项目。这里按真正的项目根重读一次，
    #    否则项目 config.ini 里的 run.parallel 等设置会被静默忽略（表现为配了并行却串行）。
    reload_config_for_project(project_root)

    # 3. 并行参数：命令行 --parallel/-n 优先（argparse 已解析），其次 config.ini [run] parallel；
    #    透传参数里的 -n/xdist 写法同样识别（两种写法都能用）
    pytest_args = list(args.pytest_args)
    cli_workers, cli_dist, pytest_args = _extract_parallel(pytest_args)
    if cli_workers is None and args.parallel is not None:
        cli_workers = args.parallel
    workers = cli_workers if cli_workers is not None else config.run.parallel
    dist = cli_dist or (config.run.parallel_dist or "load")
    parallel_args = []
    worker_count = _parse_worker_count(workers)
    if worker_count is None:
        # -n auto / -n logical：原样透传，由 xdist 按机器核数决定
        parallel_args = ["-n", str(workers).strip().lower(), "--dist", str(dist)]
    elif worker_count and worker_count != 1:
        parallel_args = ["-n", str(worker_count), "--dist", str(dist)]

    # 3. 环境：优先使用被测项目的独立 pipenv 虚拟环境（每项目一套依赖，
    #    由项目 Pipfile 决定）；无 venv 时用当前 Python 环境直接执行
    env = os.environ.copy()
    env["JUSTGO_PROJECT_ROOT"] = project_root
    env["JUSTGO_PROJECT_NAME"] = project_name
    if args.output:
        env["JUSTGO_OUTPUT_ROOT"] = os.path.abspath(os.path.expanduser(args.output))
        print(f"运行产物输出目录：{env['JUSTGO_OUTPUT_ROOT']}")

    venv = _project_venv_path(project_root)
    if venv and not os.environ.get("JUSTGO_SKIP_PROJECT_VENV"):
        env["PIPENV_IGNORE_VIRTUALENVS"] = "1"
        # 用 pipenv 解析出的解释器跑 pytest
        interpreter = shutil.which("pipenv") and [shutil.which("pipenv"), "run", "python"]
        cmd = interpreter + [
            "-m",
            "pytest",
            "-p",
            "just_go._internal.plugin",
            "-p",
            "no:playwright",
        ] + parallel_args + pytest_args
        print(f"使用项目虚拟环境：{os.path.basename(venv)}")
    else:
        interpreter = [sys.executable]
        cmd = interpreter + [
            "-m",
            "pytest",
            "-p",
            "just_go._internal.plugin",
            "-p",
            "no:playwright",
        ] + parallel_args + pytest_args

    if parallel_args:
        # 只有显式要求并行时才检查，避免普通运行被无谓拦下；
        # 必须用上面确定的解释器、传同一份 env、并在项目根下执行
        # （pipenv 按 cwd 找 Pipfile，在别处会新建空环境从而误报缺 xdist）
        _warn_if_xdist_missing(interpreter, project_root, env)
        workers_label = "auto" if worker_count is None else worker_count
        print(f"并行执行：{workers_label} 个 worker（分配方式 {dist}）")

    print(f"执行测试项目：{project_root}")
    result = subprocess.run(cmd, cwd=project_root, env=env)
    return result.returncode


def _project_venv_path(project_root: str) -> str | None:
    """查询被测项目的 pipenv 虚拟环境路径（项目根需有 Pipfile；未创建返回 None）

    必须显式带 ``PIPENV_IGNORE_VIRTUALENVS=1``：当前 shell 若激活了别的项目的
    虚拟环境，pipenv 会把它当成「本项目的环境」直接返回——于是 A 项目的环境被
    当成 B 项目的，`pipenv run` 又因 IGNORE 标志新建一个空环境，测试报
    ``No module named pytest``。探测本身要问「这个项目自己的环境建了没」。
    """
    pipenv = shutil.which("pipenv")
    if not pipenv:
        return None
    if not os.path.exists(os.path.join(project_root, "Pipfile")):
        return None
    env = os.environ.copy()
    env["PIPENV_IGNORE_VIRTUALENVS"] = "1"
    r = subprocess.run(
        [pipenv, "--venv"], cwd=project_root, capture_output=True, text=True, env=env
    )
    if r.returncode != 0:
        return None
    p = r.stdout.strip()
    return p if p and os.path.isdir(p) else None


def cmd_shell(args) -> int:
    """进入被测项目的 pipenv 虚拟环境（无环境时自动创建并安装依赖）"""
    registry = load_registry()
    if args.target in registry:
        project_root = normalize_path(registry[args.target])
    else:
        project_root = normalize_path(args.target)
    if not os.path.isdir(project_root):
        raise SystemExit(f"错误：项目目录不存在：{project_root}")
    pipenv = shutil.which("pipenv")
    if not pipenv:
        # 没有 pipenv 时后面 subprocess 会拿到 None 直接 TypeError；
        # 先给出可执行的修复命令，不要在用户目录里留下半成品环境
        raise SystemExit(
            "错误：未检测到 pipenv，无法创建/进入项目虚拟环境。\n"
            "  安装：python -m pip install pipenv\n"
            "  或用环境变量 JUSTGO_SKIP_PROJECT_VENV=1 让 run 直接使用当前解释器"
        )
    pipfile_path = os.path.join(project_root, "Pipfile")
    if not os.path.exists(pipfile_path):
        # 旧项目无 Pipfile：自动生成项目级依赖清单（just-go 包含全部运行依赖）
        with open(pipfile_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(_load_template(os.path.join("common", "Pipfile")))
        print(f"已为项目生成 Pipfile：{pipfile_path}")
    if not _project_venv_path(project_root):
        print("正在为项目创建 pipenv 虚拟环境并安装依赖...")
        rc = subprocess.call(
            [pipenv, "install", "--skip-lock"], cwd=project_root
        )
        if rc != 0:
            raise SystemExit("pipenv 安装失败，请检查网络或手动执行：pipenv install")
        print("虚拟环境创建完成。")
    print(f"进入项目虚拟环境：{project_root}（输入 exit 退出）")
    return subprocess.call([pipenv, "shell"], cwd=project_root)


# ---------------------------------------------------------------------------
# just-go install：系统级工具安装（浏览器 / 报告工具 / 录屏编码器）
# Python 依赖由项目 Pipfile 自动安装，本命令不处理。
# ---------------------------------------------------------------------------

def _install_playwright_record() -> int:
    """安装 Playwright 自带的 ffmpeg（page 模式录屏的编码器）

    必须用**跑测试的那个解释器**执行：Playwright 按自身版本装对应 revision 的目录
    （如 ffmpeg-1013），用别的解释器装出来的测试进程依然找不到。
    `_install_record` 在项目目录下会改用项目虚拟环境的解释器，这里拿到的是已切换后的解释器。
    """
    cmd = [sys.executable, "-m", "playwright", "install", "ffmpeg"]
    print(f"    {' '.join(cmd)}")
    rc = subprocess.call(cmd)
    if rc != 0:
        print(f"    [失败] Playwright 录屏编码器安装未完成（退出码 {rc}），page 模式录屏将不可用")
        return rc
    path = playwright_ffmpeg_path()
    print(f"    [OK] 录屏编码器：{path or '（未找到，请检查 PLAYWRIGHT_BROWSERS_PATH）'}")
    return 0


def _install_playwright() -> int:
    """安装 Playwright 浏览器（Chromium）与录制用的 ffmpeg 二进制"""
    print("==> 安装 Playwright 浏览器（Chromium）")
    cmd = [sys.executable, "-m", "playwright", "install", "chromium"]
    print(f"    {' '.join(cmd)}")
    rc = subprocess.call(cmd)
    if rc != 0:
        print(f"    [失败] Chromium 安装未完成（退出码 {rc}），可稍后重试本命令")
        return rc
    # page 模式录屏由 Playwright 自己编码，用它的专用 ffmpeg（不是系统 ffmpeg）
    print("==> 安装 Playwright 录屏编码器（ffmpeg）")
    rc = _install_playwright_record()
    if rc != 0:
        # 浏览器能用，只是 page 模式录屏不可用；桌面模式用的是系统 ffmpeg，不受影响
        return rc
    print(
        "    已安装到 "
        + ("%LOCALAPPDATA%\\ms-playwright" if os.name == "nt" else "~/.cache/ms-playwright")
        + "；版本与框架 playwright 库自动匹配"
    )
    return 0


def _install_record(version: str = None) -> int:
    """安装**两种**录屏方式各自的依赖（幂等：已就绪的不重复下载）

    - page（默认，Playwright 按页面录制）→ Playwright 自带 ffmpeg；
    - desktop（ffmpeg 录整屏）→ 系统 ffmpeg 或 ~/.just-go/ffmpeg。

    两者是**不同**的二进制，缺少任何一个，对应的录屏模式都不可用；只装一半最容易
    造成「以为装好了其实没录上」，所以这里合并成一个组件一次装齐。
    桌面 ffmpeg 的下载源版本可由 `version` 指定（imageio-ffmpeg 版本）。
    """
    project_root = os.getcwd()
    venv = _project_venv_path(project_root)
    pipenv = shutil.which("pipenv")
    routed = bool(venv and pipenv) and not os.environ.get("JUSTGO_SKIP_PROJECT_VENV")

    print("==> page 模式录屏：Playwright 自带 ffmpeg")
    existing = playwright_ffmpeg_path()
    if existing:
        print(f"    [OK] 已就绪：{existing}")
    elif not routed:
        rc = _install_playwright_record()
        if rc != 0:
            return rc
    else:
        # revision 由解释器里那套 Playwright 的版本决定（1.66 → ffmpeg-1013），
        # 用框架自己的解释器装出来的目录，测试进程依然找不到
        print(f"    在项目虚拟环境中安装：{os.path.basename(venv)}")
        cmd = [pipenv, "run", "python", "-m", "playwright", "install", "ffmpeg"]
        print(f"    {' '.join(cmd)}")
        rc = subprocess.call(cmd, cwd=project_root)
        if rc != 0:
            print(
                "    [失败] Playwright 录屏编码器安装未完成（退出码 "
                f"{rc}），page 模式录屏将不可用"
            )
            return rc

    print("==> desktop 模式录屏：系统 ffmpeg")
    # 与 settings 的解析顺序一致：PATH 上的优先，其次 ~/.just-go/ffmpeg
    rc = _install_ffmpeg(version)
    if not FFMPEG_PATH and not os.path.exists(_ffmpeg_target()):
        return rc
    return 0


# 默认锁定的 allure 版本（已验证可用：generate 支持 --single-file，且 2.30+ 恢复
# --name/--lang 报告标题与语言选项）；版本与框架解耦，用户可随时升级/降级。
# 缺省值来自 config.ini 的 framework.allure_install_version（运行前配置项）。
DEFAULT_ALLURE_VERSION = config.framework.allure_install_version


def _install_allure(version: str = None) -> int:
    """下载安装 allure 报告工具到用户目录 ~/.just-go/allure（版本与框架解耦）

    安装位置会被 settings 的自动查找逻辑识别（config.ini allure_path 留空即可）。
    需要 Java（allure 为 Java 工具）；可指定版本：just-go install allure 2.30.0
    """
    ver = version or DEFAULT_ALLURE_VERSION
    print(f"==> 安装 allure 报告工具，版本 {ver}")
    # Java 仅在生成 HTML 报告时需要（allure CLI 为 Java 工具）；原始结果产出不需要
    java = shutil.which("java")
    if not java:
        print("  [缺失] Java 运行时")
        winget = shutil.which("winget")
        if winget:
            cmd = [
                "winget", "install", "--id", "EclipseAdoptium.Temurin.17.JDK", "-e",
                "--accept-source-agreements", "--accept-package-agreements",
            ]
            print("  尝试自动安装 JDK：")
            print(f"    {' '.join(cmd)}")
            rc = subprocess.call(cmd)
            if rc != 0:
                print(f"  安装未完成（退出码 {rc}），可稍后重试或手动安装")
                print("    手动下载 https://adoptium.net/ 并确保 java 在 PATH")
                return 1
            java = shutil.which("java")
            if not java:
                print("  安装完成但当前终端尚未刷新 PATH，请新开终端后重新运行 just-go install allure")
                return 1
        else:
            # Linux 默认包管理工具为 apt：自动安装 OpenJDK 17（headless 运行时即可）
            if sys.platform.startswith("linux") and shutil.which("apt-get"):
                cmd = ["apt-get", "install", "-y", "openjdk-17-jre-headless"]
                print("  尝试自动安装 OpenJDK 17：")
                print(f"    {' '.join(cmd)}（无权限时请手动加 sudo 执行）")
                rc = subprocess.call(cmd)
                if rc == 0:
                    java = shutil.which("java")
                    if java:
                        print(f"  [OK] Java：{java}")
                    else:
                        print("  安装完成但当前终端尚未刷新 PATH，请新开终端后重新运行 just-go install allure")
                        return 1
                else:
                    print("  apt 安装未完成（可能缺少权限），请手动执行：")
                    print("    sudo apt-get install -y openjdk-17-jre-headless")
                    return 1
            else:
                print("  系统无 winget/apt，请手动安装：")
                print("    下载 https://adoptium.net/ 并确保 java 在 PATH")
                return 1
    print(f"  [OK] Java：{java}")

    install_dir = os.path.join(os.path.expanduser("~"), ".just-go", "allure")
    exe_name = "allure.bat" if os.name == "nt" else "allure"
    allure_exe = os.path.join(install_dir, f"allure-{ver}", "bin", exe_name)
    if os.path.exists(allure_exe):
        print(f"  [OK] allure {ver} 已安装：{allure_exe}")
        return 0

    url = f"https://github.com/allure-framework/allure2/releases/download/{ver}/allure-{ver}.zip"
    print(f"  下载 {url}")
    os.makedirs(install_dir, exist_ok=True)
    zip_path = os.path.join(install_dir, f"allure-{ver}.zip")
    try:
        import urllib.request

        req = urllib.request.Request(url, headers={"User-Agent": "just-go-installer"})
        with urllib.request.urlopen(req, timeout=120) as resp, open(zip_path, "wb") as f:
            shutil.copyfileobj(resp, f)
    except Exception as e:
        print(f"  [失败] 下载失败：{e}")
        print(f"    可手动下载该 zip 并解压到：{install_dir}")
        print(f"    要求解压后目录为 allure-{ver}，内含 bin/{exe_name}")
        return 1

    try:
        import zipfile

        with zipfile.ZipFile(zip_path) as zf:
            zf.extractall(install_dir)
    except Exception as e:
        print(f"  [失败] 解压失败：{e}")
        return 1
    finally:
        if os.path.exists(zip_path):
            os.remove(zip_path)

    if not os.path.exists(allure_exe):
        print(f"  [失败] 解压后未找到 {allure_exe}，请检查下载完整性")
        return 1
    print(f"  [OK] allure {ver} 已安装：{allure_exe}")
    print("      框架自动发现：config.ini 的 allure_path 留空即可")
    return 0


# ffmpeg 共享安装位置：一次下载，所有测试项目与虚拟环境复用同一份二进制
FFMPEG_INSTALL_DIR = os.path.join(os.path.expanduser("~"), ".just-go", "ffmpeg")


def _ffmpeg_target() -> str:
    """共享目录中的 ffmpeg 可执行文件路径"""
    exe_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
    return os.path.join(FFMPEG_INSTALL_DIR, exe_name)


def _install_ffmpeg(version: str = None) -> int:
    """安装桌面录屏用的 ffmpeg 到用户目录 ~/.just-go/ffmpeg（不依赖 winget/apt）

    二进制来源为 PyPI 的 imageio-ffmpeg wheel（内含已锁定版本的 ffmpeg），
    取出的可执行文件落在共享目录，由 settings 的 ffmpeg_path 自动发现；
    任何项目虚拟环境都不需要安装额外 Python 包，也不受 PATH 刷新影响。
    """
    print("==> 检查录屏编码器（ffmpeg）")
    target = _ffmpeg_target()
    if os.path.exists(target):
        print(f"  [OK] ffmpeg：{target}")
        return 0

    system = shutil.which("ffmpeg")
    if system:
        print(f"  [OK] 系统 ffmpeg：{system}")
        return 0

    pkg = f"imageio-ffmpeg=={version}" if version else "imageio-ffmpeg"
    print(f"  安装 ffmpeg（{pkg}，约 100 MB）")
    tmp = tempfile.mkdtemp(prefix="justgo_ffmpeg_")
    try:
        cmd = [
            sys.executable, "-m", "pip", "download", pkg,
            "--no-deps", "--only-binary=:all:", "-d", tmp,
        ]
        rc = subprocess.call(cmd)
        if rc != 0:
            print(f"  [失败] 下载未完成（退出码 {rc}），可手动下载 ffmpeg 解压到：")
            print(f"    {FFMPEG_INSTALL_DIR}")
            print("    要求可执行文件位于 ~/.just-go/ffmpeg/ffmpeg(.exe)")
            return 1

        wheels = glob.glob(os.path.join(tmp, "imageio_ffmpeg-*.whl"))
        if not wheels:
            print("  [失败] 未找到下载的 wheel")
            return 1
        with zipfile.ZipFile(wheels[0]) as zf:
            members = [
                n
                for n in zf.namelist()
                if "/binaries/ffmpeg-" in n and not n.endswith((".sha256", ".txt", ".md"))
            ]
            if not members:
                print("  [失败] wheel 内未找到 ffmpeg 二进制")
                return 1
            # 单个 wheel 只包含本平台二进制，取体积最大的那一项
            member = max(members, key=lambda n: zf.getinfo(n).file_size)
            os.makedirs(FFMPEG_INSTALL_DIR, exist_ok=True)
            with zf.open(member) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if not os.path.exists(target):
        print("  [失败] 二进制未写入目标路径")
        return 1
    if os.name != "nt":
        os.chmod(target, 0o755)

    r = subprocess.run([target, "-version"], capture_output=True, text=True)
    if r.returncode != 0:
        print(f"  [失败] 二进制无法执行：{r.stderr.strip()}")
        return 1
    print(f"  [OK] ffmpeg：{target}")
    return 0


def _get_version() -> str:
    """框架版本号：源码树优先读 pyproject.toml，安装态读已安装包元数据

    顺序必须是“先 pyproject”：源码目录里执行 `just-go version` 时，若先查
    已安装元数据，本地改了版本号却装过旧 wheel，会显示成旧版本，
    让人误以为改动没生效（排查安装来源时特别容易踩）。
    """
    pyproject = os.path.join(FRAMEWORK_ROOT, "pyproject.toml")
    if os.path.exists(pyproject):
        try:
            with open(pyproject, encoding="utf-8") as f:
                m = re.search(r'^version\s*=\s*"([^"]+)"', f.read(), re.MULTILINE)
            if m:
                return m.group(1)
        except OSError:
            pass
    try:
        from importlib.metadata import PackageNotFoundError
        from importlib.metadata import version as _pkg_version

        return _pkg_version("just-go")
    except PackageNotFoundError:
        return "unknown"


def cmd_version(_args) -> int:
    """打印 just-go 框架版本号"""
    print(f"just-go {_get_version()}")
    return 0


def cmd_config(args) -> int:
    """查看全部配置项：类型、阶段（startup/runtime）、当前值、说明"""
    section = getattr(args, "section", None)
    if section and not config.has_section(section):
        print(f"没有配置节 [{section}]")
        return 1

    text = config.describe(section)
    if not text:
        print(f"没有配置节 [{section}]")
        return 1

    # 用模块属性访问：PROJECT_CONFIG_PATH 可能被 reload_config_for_project 更新，
    # from ... import 拿到的是旧绑定
    from just_go._internal import settings as _settings

    print(f"测试项目根：{_settings.ROOTDIR}")
    print(
        "配置来源：框架默认 just_go/configs/config.ini"
        + (f" + {_settings.PROJECT_CONFIG_PATH}" if _settings.PROJECT_CONFIG_PATH else "")
    )
    if not _settings.PROJECT_CONFIG_PATH:
        print("（项目根没有 config.ini；需要覆盖默认值或自定义配置节时自建，只写要改的项）")
    print("阶段说明：startup=运行前（改 config.ini 后重启）；runtime=运行时（conftest 里改即时生效）")
    print()
    print(text)
    return 0


def cmd_install(args) -> int:
    """安装系统级工具：浏览器、报告工具、录屏编码器。

    Python 依赖（pytest/playwright 库/requests 等）由项目 Pipfile 自动安装，
    不需要本命令处理。
    """
    comp = args.component or "all"
    version = getattr(args, "version", None)
    steps = {
        "all": [
            ("playwright", _install_playwright),
            ("allure", lambda: _install_allure(version)),
            # 录屏两种依赖合并成一个组件：分开装正是「装错了却以为装好了」的根源
            ("record", lambda: _install_record(version)),
        ],
        "playwright": [("playwright", _install_playwright)],
        "allure": [("allure", lambda: _install_allure(version))],
        "record": [("record", lambda: _install_record(version))],
    }
    failed = []
    for name, fn in steps[comp]:
        print(f"\n---------- 组件：{name} ----------")
        # 任一组件失败都要体现在退出码上：旧实现无条件返回 0，脚本/CI 里
        # 「install 成功」和「三步全失败」看起来一模一样
        if fn() != 0:
            failed.append(name)
    if failed:
        print(f"\n安装未完成：{', '.join(failed)}（详见上面的输出）")
        return 1
    print("\n安装检查完成。浏览器安装后即可运行：just-go run <项目>")
    return 0

# ---------------------------------------------------------------------------
# just-go init：初始化测试项目骨架
# 支持类型后缀 [api|gui|all]（默认 gui）：
#   gui -> cases(页面用例) / pages(页面对象) / tag
#   api -> cases(接口用例) / apis(接口封装) / tag
#   all -> 以上全部
# 模板文件位于 just_go/templates/（随包打包，发布版零依赖可用），与代码分离。
# ---------------------------------------------------------------------------
TEMPLATE_DIR = os.path.join(PACKAGE_ROOT, "templates")


def _load_template(rel_path: str) -> str:
    """读取模板文件内容（utf-8）"""
    with open(os.path.join(TEMPLATE_DIR, rel_path), encoding="utf-8") as f:
        return f.read()


def _build_templates(mode: str) -> tuple:
    """按类型加载骨架模板：返回 (模板 dict[相对路径->内容], README 段落)"""
    templates = {
        "conftest.py": _load_template(os.path.join("common", "conftest.py")),
        "pytest.ini": _load_template(os.path.join("common", "pytest.ini")),
        "cases/case_base.py": _load_template(
            os.path.join("common", "cases", "case_base.py")
        ),
        ".gitignore": _load_template(os.path.join("common", ".gitignore")),
        "README.md": _load_template(os.path.join("common", "README.md")),
        "Pipfile": _load_template(os.path.join("common", "Pipfile")),
    }
    sections = ""
    if mode in ("gui", "all"):
        templates.update(
            {
                "cases/login/test_login_1.py": _load_template(
                    os.path.join("gui", "cases", "login", "test_login_1.py")
                ),
                "cases/login/test_login_2.py": _load_template(
                    os.path.join("gui", "cases", "login", "test_login_2.py")
                ),
                "pages/__init__.py": _load_template(
                    os.path.join("gui", "pages", "__init__.py")
                ),
                "pages/base_page.py": _load_template(
                    os.path.join("gui", "pages", "base_page.py")
                ),
                "pages/asserts/asserts.py": _load_template(
                    os.path.join("gui", "pages", "asserts", "asserts.py")
                ),
                "pages/login_page/login_page_ele.py": _load_template(
                    os.path.join("gui", "pages", "login_page", "login_page_ele.py")
                ),
                "pages/login_page/login_page.py": _load_template(
                    os.path.join("gui", "pages", "login_page", "login_page.py")
                ),
                "tag/login.csv": _load_template(
                    os.path.join("gui", "tag", "login.csv")
                ),
            }
        )
        sections += _load_template(os.path.join("gui", "README_section.md"))
    if mode in ("api", "all"):
        templates.update(
            {
                "apis/__init__.py": _load_template(
                    os.path.join("api", "apis", "__init__.py")
                ),
                "apis/base.py": _load_template(
                    os.path.join("api", "apis", "base.py")
                ),
                "apis/user_manager_api.py": _load_template(
                    os.path.join("api", "apis", "user_manager_api.py")
                ),
                "cases/api/test_login_1.py": _load_template(
                    os.path.join("api", "cases", "api", "test_login_1.py")
                ),
                "tag/api.csv": _load_template(os.path.join("api", "tag", "api.csv")),
            }
        )
        sections += _load_template(os.path.join("api", "README_section.md"))
    return templates, sections


def cmd_init(args) -> int:
    """初始化测试项目骨架：目标目录不存在则创建（区别于 add 要求目录已存在）

    支持类型后缀 [api|gui|all]，如 just-go init "shop-test[all]"，默认 gui：
    - gui：生成页面对象 + 页面用例（pages/、cases/module/、tag/module.csv）
    - api：生成接口封装 + 接口用例（apis/、cases/api/、tag/api.csv）
    - all：两套都生成
    """
    m = re.match(r"^(?P<name>.+)\[(?P<mode>api|gui|all)\]$", args.target)
    if m:
        name_part, mode = m.group("name"), m.group("mode")
    else:
        name_part, mode = args.target, "gui"
    target = os.path.abspath(os.path.expanduser(name_part))
    if os.path.exists(target) and os.listdir(target):
        raise SystemExit(f"错误：目录已存在且非空，请选择新目录：{target}")
    os.makedirs(target, exist_ok=True)

    templates, sections = _build_templates(mode)

    base_name = os.path.basename(target)
    mode_label = {"gui": "GUI", "api": "API", "all": "GUI + API"}[mode]

    for rel, content in templates.items():
        path = os.path.join(target, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # 注意替换顺序：先替换 {sections}（其内部还含 {name} 占位），
        # 再替换 {name}/{mode_label}，确保 README 目录树中的项目名也生效。
        content = (
            content.replace("{sections}", sections)
            .replace("{name}", base_name)
            .replace("{mode_label}", mode_label)
        )
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)

    # 图像识别模板图目录：IMAGE_PATH 就是项目根，图片按“项目根 + 相对路径”解析。
    # 预建 images/ 给用户一个明确的放图位置（框架不预设目录名，只是先建好）
    os.makedirs(os.path.join(target, "images"), exist_ok=True)

    print(f"已在 {target} 创建测试项目骨架（类型：{mode}）：")
    for rel in templates:
        print(f"  {os.path.join(target, rel)}")
    print(f"  {os.path.join(target, 'images')}")

    print("\n---------- 创建项目虚拟环境 ----------")
    pipenv = shutil.which("pipenv")
    if not pipenv:
        print("未找到 pipenv，跳过虚拟环境创建（安装 pipenv 后可手动执行 pipenv install）。")
    else:
        rc = subprocess.call([pipenv, "install", "--skip-lock"], cwd=target)
        if rc != 0:
            print(f"虚拟环境创建失败（退出码 {rc}），可稍后手动执行：")
            print(f"  cd {target}; pipenv install")
        else:
            print("虚拟环境创建完成。")

    print("\n下一步：")
    print(f"  1. 编辑 {os.path.join(target, 'conftest.py')} 里的 setup_env() 地址为被测系统实际地址")
    print(f"  2. 注册并运行：just-go add <名称> {target}")
    print("     just-go run <名称>")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="just-go",
        description="just-go Web 自动化测试框架：以命令方式指定测试项目执行自动化测试。",
    )
    parser.add_argument(
        "--version", action="version", version=f"just-go {_get_version()}"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_version = sub.add_parser("version", help="显示框架版本号")
    p_version.set_defaults(func=cmd_version)

    p_config = sub.add_parser("config", help="查看全部配置项及所属阶段（startup/runtime）")
    p_config.add_argument("section", nargs="?", help="只看某个配置节，如 image / run")
    p_config.set_defaults(func=cmd_config)

    p_add = sub.add_parser("add", help="注册测试项目")
    p_add.add_argument("name", help="项目名称（如 office_automation）")
    p_add.add_argument("path", help="测试项目根目录路径")
    p_add.set_defaults(func=cmd_add)

    p_list = sub.add_parser("list", help="列出已注册项目")
    p_list.set_defaults(func=cmd_list)

    p_remove = sub.add_parser("remove", help="取消注册项目")
    p_remove.add_argument("name", help="项目名称")
    p_remove.set_defaults(func=cmd_remove)

    p_run = sub.add_parser("run", help="运行项目测试")
    p_run.add_argument("target", help="已注册的项目名称")
    p_run.add_argument(
        "--output",
        metavar="目录",
        help="运行产物（logs/reports/cache）输出根目录，默认输出到测试项目根下；指定时按 输出根/项目名 分子目录",
    )
    p_run.add_argument(
        "-n",
        "--parallel",
        dest="parallel",
        type=int,
        default=None,
        metavar="N",
        help="并行 worker 数（pytest-xdist），不传时用 config.run.parallel；0 表示不并行",
    )
    p_run.add_argument(
        "pytest_args",
        nargs=argparse.REMAINDER,
        help="透传给 pytest 的参数，如 --record=yes(录屏) --tag \"smoke and L1\" --collect-only --……",
    )
    p_run.set_defaults(func=cmd_run)

    p_shell = sub.add_parser(
        "shell", help="进入项目虚拟环境"
    )
    p_shell.add_argument("target", help="已注册的项目名称")
    p_shell.set_defaults(func=cmd_shell)

    p_init = sub.add_parser(
        "init", help="初始化测试项目（默认 gui；支持 [api|gui|all] 类型后缀），默认在当前目录创建项目目录"
    )
    p_init.add_argument(
        "target",
        help="项目目录名或路径，可带类型后缀 [api|gui|all]（默认 gui），如："
        'just-go init "shop-test[all]"（gui=页面对象用例，api=接口封装用例，all=两者都有）',
    )
    p_init.set_defaults(func=cmd_init)

    p_install = sub.add_parser("install", help="安装工具（浏览器驱动/报告/录屏）")
    p_install.add_argument(
        "component",
        nargs="?",
        choices=["playwright", "allure", "record", "all"],
        default="all",
        help="安装组件：playwright(浏览器)/allure(报告工具)/"
        "record(两种录屏依赖：Playwright 编码器 + 桌面 ffmpeg)/all(全部，默认)",
    )
    p_install.add_argument(
        "version",
        nargs="?",
        default=None,
        help="仅用于 allure / record：allure 指定安装版本（如 2.30.0）；"
        "record 指定桌面 ffmpeg 的 imageio-ffmpeg 版本；默认都装锁定版本",
    )
    p_install.set_defaults(func=cmd_install)

    return parser


def _extract_output(argv: list) -> tuple:
    """从 run 命令参数流中提取 --output（支持 --output X / --output=X），
    避免被透传的 REMAINDER 参数吞掉。返回 (output 值, 剩余参数)"""
    output = None
    rest = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--output":
            if i + 1 >= len(argv):
                raise SystemExit("错误：--output 缺少目录参数")
            output = argv[i + 1]
            i += 2
            continue
        if arg.startswith("--output="):
            output = arg.split("=", 1)[1]
            i += 1
            continue
        rest.append(arg)
        i += 1
    return output, rest


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    pre_output = None
    if argv and argv[0] == "run":
        # 先提取 --output（run 专属选项），避免与透传参数混在一起
        pre_output, argv = _extract_output(argv)
    if len(argv) >= 2 and argv[0] == "install" and argv[1] == "ffmpeg":
        # 0.4.2 起 ffmpeg 组件并入 record（两种录屏依赖一起装）。旧脚本/笔记里还写着
        # `install ffmpeg`，argparse 只会甩一句 invalid choice，看不出该改什么。
        raise SystemExit(
            "错误：`install ffmpeg` 已合并到 `install record`（一次装齐 page 与 desktop "
            "两种录屏依赖）。请改用：just-go install record"
        )
    if len(argv) >= 2 and argv[0] == "shell" and any(
        a in ("-n", "--parallel", "--numprocesses") or a.startswith(("-n", "--parallel="))
        for a in argv[2:]
    ):
        # shell 只负责「进入项目虚拟环境」，并行数是 run 的选项；
        # 直接写 `just-go shell 项目 -n 6` 只会得到 unrecognized arguments。
        raise SystemExit(
            "错误：`shell` 不支持并行参数（它只负责进入项目虚拟环境）。\n"
            f"请改用：just-go run {argv[1]} -n <N>"
        )
    parser = build_parser()
    args = parser.parse_args(argv)
    if pre_output is not None:
        args.output = pre_output
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
