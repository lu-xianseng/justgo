#!/usr/bin/env python3
# coding=utf-8
# @Time     :2025/2/26 17:20
# @Author   :luye
"""
just-go 框架插件入口
"""
import asyncio
import inspect
import os
import re
import shutil
import time
from typing import Optional

import allure
import pytest
from _pytest.python import Function

from just_go._internal.errors import ConfigError, SoftwareNotInstallError
from just_go._internal.logger import custom_logger, logger, set_case_label
from just_go._internal.parse_tag import ParseTag  # 显式导入，确保使用 tag/ 目录限定的新版 ParseTag
from just_go._internal.settings import (
    ROOTDIR,
    TEMP_PATH,
    TMP_REPORT_PATH,
    config,
    is_parallel,
    playwright_ffmpeg_path,
    playwright_record_install_hint,
    warn_if_startup_overridden,
    worker_id,
    worker_temp_dir,
)
from just_go._internal.settings import config as settings_config
from just_go._internal.tools import (
    PageRecorder,
    generate_report,
    record,
)
from just_go.config import apply_env

parse_tag = ParseTag()
enable_record = False
# 录屏方式（page / desktop）与 desktop 模式的并行处置策略，在 pytest_configure 里解析
record_mode = "page"
desktop_record_on_parallel = "warn"
#: 录屏附件时机：True = 仅失败用例附加（默认），False = 全部用例附加
record_attach_on_failure_only = True
# storage_state 缺失只在首次提示一次，避免每个用例启动浏览器都刷一遍警告
_storage_state_missing_warned = False
# desktop 录屏 + 并行 + on_desktop_parallel=error 时的报错信息，收集阶段再终止
_desktop_parallel_error = ""


def pytest_runtest_logstart(nodeid, location):
    print("\n")


def _case_title(item) -> str:
    """用例标题：docstring 首行；非 Function item（doctest 等）没有 obj 时退回占位。

    旧实现直接 item.obj.__doc__，项目里一旦有非 Function 的 item 就会
    AttributeError 把整个运行打断。
    """
    obj = getattr(item, "obj", None)
    doc = (getattr(obj, "__doc__", None) or "").strip() if obj is not None else ""
    return doc.splitlines()[0].strip() if doc else "未命名用例"


def _parse_slow_mo(value) -> int:
    """解析 slow_time（毫秒）。

    配置写成 0.5（本意是秒）或带单位时 int() 直接 ValueError，报错却看不出
    是哪一项；这里补一条带原始值的明确错误。
    """
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        raise ConfigError(
            f"config.run.slow_time 必须是数字（单位毫秒），当前值：{value!r}"
        )


def pytest_runtest_setup(item):
    """用例 setup（含 fixture 启动）前写入用例标识并打印用例标题

    日志每行前缀为用例ID（非 tag 模式的用例退回方法名），标题单独打印一行，
    这样从日志开头就能看出当前跑的是哪条用例，步骤日志也不必重复长标题。
    """
    test_id = parse_tag.get_test_case_id(item)
    set_case_label(test_id or item.name)
    logger.info(f"用例标题：{_case_title(item)}")


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_teardown(item, nextitem):
    """fixture 清理（含关闭浏览器、停录屏）也带本用例标识，清理完再清除"""
    try:
        yield
    finally:
        # teardown 自身抛异常时也要清标签，否则残留到下一个用例
        set_case_label("")


def pytest_sessionstart(session):
    """在测试会话开始时加载所有标记数据。

    浏览器预检也在这里做：这是 conftest 已导入（browser_path 可能在其中被赋值）
    而用例尚未开始的唯一位置。配错路径时直接退出，不要每条用例各抛一次。

    tag 数据**每个进程都要加载**（包含 xdist worker）。xdist 下收集与
    pytest_collection_modifyitems 都在 worker 里执行，主进程根本不进那个 hook：
    旧实现在 worker 里提前 return，导致 worker 的 TEST_TAGS_CACHE 恒为空，
    「跳过原因」与 --tag 筛选在并行时整体失效（配了并行就跑了全部用例）。
    CSV 体积很小，每个 worker 读一遍的代价远低于筛错用例的代价。
    """
    try:
        _require_browser_path()
    except ConfigError as exc:
        # 直接抛会被 pytest 包成 INTERNALERROR，堆栈盖住真正的提示。
        # 这里用日志给出完整提示，再以非零码干净退出（pytest.exit 若带 message
        # 会在结束时再打印一次异常摘要，所以消息只走日志）。
        logger.error(str(exc))
        pytest.exit("浏览器配置不可用，已终止本次运行", returncode=pytest.ExitCode.USAGE_ERROR)
    logger.info("开始加载测试用例标记数据...")
    parse_tag.load_all_test_tags(session)


def pytest_collection_modifyitems(session, config, items):
    """pytest收集用例后修改用例列表"""
    deselected = []
    skipped = []
    missing_tag = []

    tag_expression = config.getoption("--tag")
    # tag 模式为可选项：项目根存在 tag/*.csv 数据（pytest_sessionstart 已加载进缓存）时启用；
    # 未配置 tag 数据的项目不校验、不筛选，用例直接执行——不强制任何测试项目的组织方式
    tag_mode = bool(parse_tag.TEST_TAGS_CACHE)
    if tag_expression:
        if tag_mode:
            logger.info(f"应用标签筛选表达式: {tag_expression}")
        else:
            logger.warning(
                "项目未配置 tag 数据（未发现 tag/*.csv），--tag 筛选不可用，将执行全部用例"
            )

    for item in items:
        if not isinstance(item, Function):
            continue
        if not tag_mode:
            # 未采用 tag 管理模式：用例直接执行，不要求用例名含 ID、不校验 tag
            continue

        test_id = parse_tag.get_test_case_id(item)
        if not test_id:
            logger.debug(f"无法从测试名提取ID: {item.name}")
            deselected.append(item)
            continue

        csv_path = parse_tag.get_module_csv_path(item)
        if not csv_path:
            logger.warning(f"用例[{item.name}] 没有对应的 tag CSV 文件，已跳过执行")
            missing_tag.append(item)
            continue

        tags = parse_tag.TEST_TAGS_CACHE.get(csv_path) or {}
        if test_id not in tags:
            logger.warning(
                f"用例[{item.name}]（ID {test_id}）在 tag CSV 中没有记录，已跳过执行"
            )
            missing_tag.append(item)
            continue

        tag_info = tags[test_id]
        skip_reason = tag_info.get("跳过原因", "").strip()
        if skip_reason:
            item.add_marker(pytest.mark.skip(reason=f"{skip_reason}"))
            skipped.append(item)
            continue

        if tag_expression:
            matches = parse_tag.evaluate_expression(tag_expression, tag_info)
            if not matches:
                deselected.append(item)
                continue

        generate_report.add_mark(item, config, tag_info)

    # 缺 tag 的用例与表达式不匹配的用例同样处理：跳过执行，但不中断整个套件
    deselected.extend(missing_tag)

    for item in deselected:
        items.remove(item)

    if missing_tag:
        logger.warning(
            f"{len(missing_tag)} 条用例缺少 tag 记录，已跳过执行；"
            "请在对应 tag/*.csv 中补齐用例ID（旧版本会在此中断整个套件）"
        )

    if deselected:
        config.hook.pytest_deselected(items=deselected)
        logger.info(f"已过滤 {len(deselected)} 个测试用例")
        custom_logger.logs.clear()


def pytest_addoption(parser):
    group = parser.getgroup("tag-filtering")
    group.addoption("--tag", action="store", help="按标签表达式筛选，支持and/or逻辑")
    parser.addoption(
        "--record",
        action="store",
        default=None,
        choices=["yes", "no"],
        help="启用录屏功能 (yes/no)；不传时用 config.record.enabled",
    )
    parser.addoption(
        "--record-attach",
        action="store",
        default=None,
        choices=["failure", "always"],
        help="录屏附件写入报告的时机：failure=仅失败用例（默认）/ always=全部用例；"
        "不传时用 config.record.attach_on",
    )
    parser.addoption(
        "--env",
        action="store",
        default=None,
        help="运行环境标识（如 dev/test/prod），写入 JUSTGO_ENV 供测试项目按环境加载配置",
    )
    parser.addoption(
        "--report-single-mode",
        action="store",
        default=None,
        choices=["yes", "no"],
        help="报告生成模式：yes=单文件 HTML，no=目录模式；不传时用 config.report.single_mode",
    )


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    if session.config.getoption("collectonly"):
        return
    if worker_id():
        # worker 退出时：把自己的结果并回主目录，再由最后退出的 worker 生成报告
        _merge_worker_reports()
    generate_report.run()


def _config_bool(value) -> bool:
    """把 --option 的 yes/no 或配置里的 True/False 统一成 bool"""
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("yes", "true", "1", "on")


def _parse_attach_on(value) -> bool:
    """把 config.record.attach_on / --record-attach 统一成「是否仅失败才附加」。

    接受 failure / fail / failed / only-failure（默认，仅失败用例）与
    always / all / yes / true（全部用例），大小写、连字符不敏感——写成
    "only_failure" 这类变体不该让整轮测试因为一个配置值而报错。
    """
    text = str(value if value is not None else "failure").strip().lower()
    text = text.replace("_", "-").replace(" ", "-")
    if text in ("always", "all", "yes", "true", "1", "on"):
        return False
    if text in ("failure", "fail", "failed", "only-failure", "failure-only", "no", "false", "0", "off"):
        return True
    raise ConfigError(
        f"config.record.attach_on 只能是 failure（仅失败用例）或 always（全部用例），"
        f"当前值：{value!r}"
    )


def _apply_worker_isolation() -> str:
    """并行时把 allure 原始结果目录切到 worker 私有子目录，返回该目录。

    必须在 pytest_configure 里改模块级常量：tools/plugin 均以
    `from ... import TMP_REPORT_PATH` 的形式绑定，晚于此时再改就来不及了
    （fixture 已经在用旧路径）。主进程在 sessionfinish 合并各 worker 目录。
    """
    global TMP_REPORT_PATH
    if not worker_id():
        return TMP_REPORT_PATH
    import just_go._internal.plugin as _self
    import just_go._internal.tools as _tools

    worker_dir = worker_temp_dir(TMP_REPORT_PATH)
    TMP_REPORT_PATH = worker_dir
    _self.TMP_REPORT_PATH = worker_dir
    _tools.TMP_REPORT_PATH = worker_dir
    return worker_dir


def _merge_worker_reports() -> None:
    """把 worker 的 allure 原始结果并回主目录。

    时序（实测）：xdist 各 worker 先各自跑完 sessionfinish 并退出，主进程
    **最后**才执行 sessionfinish——那时全部结果都已落盘。因此 worker 退出时
    只负责把自己的 gwN 目录搬回主目录，报告统一由主进程生成（见
    GenerateReport._last_worker_alive）。
    """
    wid = worker_id()
    if not wid or not os.path.isdir(TMP_REPORT_PATH):
        return
    merge_into = os.path.dirname(TMP_REPORT_PATH)  # 去掉末尾的 gwN
    os.makedirs(merge_into, exist_ok=True)
    for item in os.listdir(TMP_REPORT_PATH):
        src = os.path.join(TMP_REPORT_PATH, item)
        if not os.path.isfile(src):
            continue
        dst = os.path.join(merge_into, item)
        # worker 目录里的 UUID 文件名理论上不重名；真撞上时保留两份，别静默覆盖
        if os.path.exists(dst):
            dst = f"{dst}.{wid}"
        try:
            shutil.move(src, dst)
        except OSError as exc:
            logger.warning(f"worker 报告结果合并失败（{src}）：{exc}")
    shutil.rmtree(TMP_REPORT_PATH, ignore_errors=True)


def _resolve_record_mode() -> None:
    """解析录屏方式，并处理「桌面录屏 + 并行」的冲突。

    - page（默认）：Playwright 按页面录制，每个 worker 各录各的，并行安全；
    - desktop：ffmpeg 抓整屏，是全局单例，多个 worker 会互相覆盖视频，按
      config.record.on_desktop_parallel 决定 warn / off / error。
    """
    global record_mode, desktop_record_on_parallel, enable_record
    if not enable_record:
        return
    mode = (settings_config.record.mode or "page").strip().lower()
    if mode not in ("page", "desktop"):
        raise ConfigError(f"config.record.mode 只能是 page 或 desktop，当前值：{mode!r}")
    record_mode = mode
    if mode != "desktop" or not is_parallel():
        return

    policy = (settings_config.record.on_desktop_parallel or "warn").strip().lower()
    desktop_record_on_parallel = policy
    if policy == "off":
        enable_record = False
        logger.warning(
            "并行执行 + desktop 桌面录屏：按 config.record.on_desktop_parallel=off 已关闭录屏；"
            "需要并行录屏请改用 config.record.mode = page"
        )
    elif policy == "error":
        # 不在 pytest_configure 里直接抛：xdist 会把它包成 INTERNALERROR（WorkerController），
        # 用户看到的是一堆内部栈而不是这句提示。这里记下来，留给收集阶段用 pytest.exit 收场。
        global _desktop_parallel_error
        _desktop_parallel_error = (
            "并行执行不支持 desktop 桌面录屏（多个 worker 会同时抓同一块屏、互相覆盖视频）：\n"
            "  1) 改 config.ini [record] mode = page（推荐，按页面录制，并行安全）；\n"
            "  2) 或改 [record] on_desktop_parallel = warn / off；\n"
            "  3) 或去掉并行参数（config.ini [run] parallel = 0 / 不传 -n）"
        )
    else:
        logger.warning(
            "并行执行 + desktop 桌面录屏：多个 worker 会同时抓同一块屏、互相覆盖视频；"
            "需要并行录屏请改用 config.record.mode = page"
        )


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config):
    # 多环境：--env 在这里才解析完成。测试项目 conftest.py 顶部的 setup_env()
    # 执行得更早（conftest 导入时），那时只有 sys.argv 里的原始文本可用；
    # 这里用解析后的值再刷新一次，保证 JUSTGO_TEST_BASE_URL 与 --env 一致。
    apply_env(config.getoption("--env"))
    # 启动前配置项（产物目录/日志/工具路径）在 import 时已固定成常量，
    # conftest 里再赋值不会生效；这里给出明确提示，避免静默不生效难以排查。
    for section, option, value in warn_if_startup_overridden():
        logger.warning(
            f"config.{section}.{option} 是运行前配置项，当前进程内改动不生效"
            f"（当前值 {value!r}）；请写入 <项目根>/config.ini 后重启"
        )
    # 上一轮 allure 原始结果只在这里清空：这是唯一可靠的时机。
    # 旧实现放在 import just_go 里，导致 IDE 索引、just-go --help、以及
    # 另一个进程正在跑测试时都会误删该目录（目录只读时还会让 import 失败）。
    #
    # 并行时各 worker 只清自己的私有子目录（_apply_worker_isolation 已把常量
    # 切到 gwN），主进程清主目录；否则后启动的 worker 会把先跑完的结果删掉。
    report_dir = _apply_worker_isolation()
    if os.path.isdir(report_dir):
        shutil.rmtree(report_dir, ignore_errors=True)
    os.makedirs(report_dir, exist_ok=True)
    config.option.allure_report_dir = report_dir
    record_option = config.getoption("--record")
    if _config_bool(
        settings_config.record.enabled if record_option is None else record_option
    ):
        global enable_record
        enable_record = True
    _resolve_record_mode()
    global record_attach_on_failure_only
    attach_option = config.getoption("--record-attach")
    record_attach_on_failure_only = _parse_attach_on(
        attach_option if attach_option is not None else settings_config.record.attach_on
    )
    single_option = config.getoption("--report-single-mode")
    generate_report.single_file = _config_bool(
        settings_config.report.single_mode if single_option is None else single_option != "no"
    )


def pytest_collection_finish(session):
    """收集完成、开始跑用例前收场。

    desktop 录屏 + 并行 + on_desktop_parallel=error 时：xdist 下主进程不经过
    这里（收集由 worker 侧共享），且 worker 里 pytest.exit 会让 worker 崩溃
    （"worker 'gw0' crashed"），所以在这里把录屏直接关掉并给出可读提示，
    不让整轮测试以崩溃收场。
    """
    if not _desktop_parallel_error:
        return
    global enable_record, record_mode
    enable_record = False
    record_mode = "page"  # 不实际录桌面，避免多个 worker 抢屏
    logger.error(_desktop_parallel_error)
    logger.warning("本次已自动跳过录屏，用例继续执行")


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem):
    """支持 async def 测试用例：在绑定的事件循环中执行协程。

    异步用例的 page fixture 会在 request.node 上挂载 _justgo_loop（其浏览器
    driver 绑定该循环），此处复用同一循环执行用例；未请求 page 的纯异步用例
    则自建临时循环。返回 True 表示函数已由插件执行完毕。
    """
    if not inspect.iscoroutinefunction(pyfuncitem.obj):
        return None
    loop = getattr(pyfuncitem, "_justgo_loop", None)
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        pyfuncitem._justgo_loop = loop
        own_loop = True
    else:
        own_loop = False
    # 与 pytest 原生行为一致：只传用例声明的 fixture 参数（避免注入未声明的自动 fixture）
    testargs = {
        arg: pyfuncitem.funcargs[arg]
        for arg in pyfuncitem._fixtureinfo.argnames
    }
    try:
        loop.run_until_complete(pyfuncitem.obj(**testargs))
    finally:
        if own_loop:
            loop.close()
    return True


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    test_id = parse_tag.get_test_case_id(item)
    doc_string = _case_title(item)
    # 未采用 tag 模式（或用例名无 ID）时，标题直接用用例描述
    allure.dynamic.title(f"{test_id}-{doc_string}" if test_id else doc_string)
    report = outcome.get_result()
    # 记录各阶段是否失败：录屏附件要按「整条用例是否通过」决定，
    # 而 teardown 的 report.passed 只代表 teardown 自己没报错。
    stages = getattr(item, "_justgo_stages", None)
    if stages is None:
        stages = item._justgo_stages = {"setup": False, "call": False, "teardown": False}
    if report.failed:
        stages[report.when] = True
    custom_logger.attach_logs_to_allure(
        report.when if report.when != "call" else "case"
    )
    if report.when == "call":
        item._justgo_failed = report.failed
        if report.failed and "page" in item.funcargs:
            page = item.funcargs["page"]
            raw_page = getattr(page, "page", page)
            try:
                screenshot_path = f"{TEMP_PATH}/screenshot-{item.name}.png"
                target_page = raw_page.context.pages[-1]
                loop = getattr(item, "_justgo_loop", None)
                if loop is not None and not loop.is_closed():
                    loop.run_until_complete(target_page.screenshot(path=screenshot_path))
                else:
                    target_page.screenshot(path=screenshot_path)
                allure.attach.file(
                    screenshot_path,
                    name="Failure Screenshot",
                    attachment_type=allure.attachment_type.PNG,
                )
                os.remove(screenshot_path)
            except Exception as e:
                logger.error(f"无法添加附件: {e}")

    # 录屏附件：fixture 收尾时只把文件路径挂到 item 上，到这里才判断要不要附加。
    # `failure` 语义是「非通过就附加」——setup 报错、断言失败、teardown 报错都算，
    # 只有真正 passed 才跳过，所以必须等 teardown 汇总结果。
    if report.when == "teardown":
        _attach_test_record(item, report)


def _attach_desktop_record(item) -> None:
    """desktop 模式：fixture 收尾时只记下录屏路径，等 teardown 报告出来再决定是否附加。

    用 `take_record_file()` 取走而不是只读：Windows 上文件删不掉时，下一条用例
    的 teardown 不会把同一条视频重复 attach 进报告。
    """
    video_file = record.take_record_file()
    if video_file:
        item._justgo_videos = [video_file]


def _attach_test_record(item, report) -> None:
    """teardown 阶段根据整条用例的结果决定是否附加录屏。

    `failure` 语义是「**非通过**就附加」：断言失败（call）、fixture/登录等
    setup 报错、teardown 报错都算，只有真正 passed 的用例才跳过。

    注意不能直接用 teardown 的 `report.passed`：它只表示「teardown 这段没抛
    异常」，用例本身失败时它照样是 True。必须汇总三个阶段的结果。
    """
    videos = _take_videos(item)
    if not videos:
        return
    # teardown 的 report.passed 只代表「teardown 这段没抛异常」，用例本身失败时
    # 它照样是 True；因此汇总三个阶段：call 必须 passed，setup/teardown 都不能 failed。
    stages = getattr(item, "_justgo_stages", {})
    call_passed = getattr(item, "_justgo_failed", None) is False
    use_case_passed = call_passed and not stages.get("setup") and not report.failed
    attach = not (record_attach_on_failure_only and use_case_passed)
    if attach:
        multi = len(videos) > 1
        for index, path in enumerate(videos):
            # video.path() 返回的是 Path 对象，统一转字符串后再判断扩展名/attach
            path = str(path)
            name = f"Test Record (page {index + 1})" if multi else "Test Record"
            # page 模式是 webm，desktop 模式按配置出 mp4/webm
            attachment_type = (
                allure.attachment_type.WEBM
                if path.lower().endswith(".webm")
                else record.attachment_type
            )
            try:
                allure.attach.file(path, name=name, attachment_type=attachment_type)
            except Exception as exc:  # noqa: BLE001  附件失败不应改变用例结果
                logger.warning(f"录屏文件未能写入报告：{path}（{exc}）")
    _remove_videos(videos)


def _take_videos(item) -> list:
    """取出该用例收集到的录屏文件（page 模式可能多段，desktop 只有一段）"""
    videos = list(getattr(item, "_justgo_videos", []) or [])
    item._justgo_videos = []
    return videos


def _remove_videos(paths) -> None:
    """删除已处理的录屏文件；Windows 上句柄可能还没释放，重试一次"""
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            time.sleep(2)
            try:
                os.remove(path)
            except OSError:
                logger.warning(f"录屏文件未能删除，已保留：{path}")


def _parse_size(value, option: str) -> Optional[dict]:
    """把 "1920x1080" / "1920 * 1080" 解析成 {"width":..,"height":..}；留空返回 None。

    Playwright 的 `--window-size` 与 `viewport` 都要求具体像素，配置写成
    "1920,1080" 或写错单位时只会得到难以定位的浏览器报错，这里提前校验。
    """
    text = str(value or "").strip().lower()
    if not text:
        return None
    m = re.match(r"^(\d+)\s*[x*]\s*(\d+)$", text)
    if not m:
        raise ConfigError(
            f"config.{option} 需为 宽x高（如 1920x1080），当前值：{value!r}"
        )
    return {"width": int(m.group(1)), "height": int(m.group(2))}


def _page_setup() -> dict:
    """构造浏览器启动与上下文参数（同步/异步共用）

    - browser_type：config.run.browser_type 指定 chromium/firefox/webkit；
    - launch：浏览器进程参数（args / headless / slow_mo / 沙箱 / 可执行文件路径）；
    - context：上下文参数（视口 / CSP / 证书 / 登录态）。storage_state 只对
      new_context() 生效，launch_persistent_context() 不接受该参数。

    窗口与视口：
    - `run.window_size` 固定浏览器窗口（替换默认的 --start-maximized）；
    - `run.viewport` 固定页面视口，此时不再用 no_viewport。
    并行跑时 Windows 会把多个浏览器窗口级联摆放，最大化窗口的实际像素宽度会缩水，
    页面按窄屏布局渲染（例如表格把「操作」列挪进固定列），用例就会随机失败；
    固定这两个值可让每次运行的渲染结果一致。
    """

    browser_type = (config.run.browser_type or "chromium").strip().lower()
    if browser_type not in ("chromium", "firefox", "webkit"):
        raise ConfigError(
            f"不支持的浏览器类型: {browser_type}（仅支持 chromium/firefox/webkit）"
        )

    window_size = _parse_size(config.run.window_size, "run.window_size")
    viewport = _parse_size(config.run.viewport, "run.viewport")
    # 无头模式下 Playwright 会按 window-size 设置视口，与固定视口冲突时以 viewport 为准；
    # 两者都给且不一致时给出提示，避免“配了却没生效”的困惑
    if window_size and viewport and window_size != viewport:
        logger.warning(
            f"config.run.window_size={config.run.window_size} 与 "
            f"config.run.viewport={config.run.viewport} 不一致："
            "窗口按 window_size 设置，页面渲染按 viewport，可能出现滚动条"
        )

    launch_args = []
    if window_size:
        # 固定窗口时不能再最大化：--start-maximized 会让窗口尺寸跟着屏幕走
        launch_args.append(f"--window-size={window_size['width']},{window_size['height']}")
    else:
        launch_args.append("--start-maximized")

    launch_setup = {
        "args": launch_args,
        # Playwright 默认 chromiumSandbox=False 会自动追加 --no-sandbox，
        # 浏览器顶部会出现“不受支持的命令行标记”横幅；显式开启沙箱即可消除。
        "chromium_sandbox": True,
        "headless": not config.run.show_browser,
        "slow_mo": _parse_slow_mo(config.run.slow_time),
    }
    browser_exe = _browser_executable()
    if browser_exe:
        # 必须用与预检同一个函数解析出来的路径：直接把配置原文交给 Playwright，
        # 带 %VAR% / ~ 的写法预检能过、每条用例 launch 时却报 executable doesn't exist。
        launch_setup["executable_path"] = browser_exe

    context_setup = {
        "bypass_csp": True,
        "ignore_https_errors": True,
    }
    if viewport:
        # 显式给 viewport 时不能同时留 no_viewport（后者会让 viewport 失效）
        context_setup["viewport"] = viewport
    else:
        context_setup["no_viewport"] = True

    storage_state = (config.run.storage_state or "").strip()
    if storage_state:
        state_path = (
            storage_state
            if os.path.isabs(storage_state)
            else os.path.join(ROOTDIR, storage_state)
        )
        # 首次运行时登录态文件还没生成（要等登录用例保存后才存在），
        # 这里不能中断整个套件：跳过加载，保存后下次运行自动生效
        if os.path.isfile(state_path):
            context_setup["storage_state"] = state_path
        else:
            global _storage_state_missing_warned
            if not _storage_state_missing_warned:
                _storage_state_missing_warned = True
                logger.warning(
                    f"storage_state 文件不存在，已跳过登录态加载：{state_path}"
                )

    return {
        "browser_type": browser_type,
        "launch": launch_setup,
        "context": context_setup,
    }


def _dump_running_loop() -> None:
    """Sync API 不可用时的诊断：把运行中的事件循环和活动协程打到日志。

    Playwright 同步 API 要求当前线程没有运行中的事件循环。若 pytest 环境里有
    插件（或宿主的 sitecustomize/PYTHONPATH）提前起了 loop，报错只会指向
    playwright，看不出 loop 从哪来，这里补上 loop 里的活动任务和栈。
    正常环境调用无副作用，不产生任何日志。
    """
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    import sys
    import threading

    logger.error(
        f"检测到运行中的 asyncio 事件循环（线程 {threading.current_thread().name}）："
        f"{loop!r}"
    )
    logger.error(f"解释器：{sys.executable}")
    tasks = asyncio.all_tasks(loop)
    logger.error(f"活动协程任务数：{len(tasks)}")
    for task in list(tasks)[:10]:
        logger.error(f"  任务：{task!r}")
        try:
            frames = task.get_stack()
        except Exception:
            frames = []
        for frame in frames[-3:]:
            logger.error(
                f"    {frame.f_code.co_filename}:{frame.f_lineno}"
                f" in {frame.f_code.co_name}"
            )

    # 任务里出现 PlaywrightContextManager / PipeTransport，说明这个 loop 是
    # 上一次 sync_playwright().start() 失败后没清理干净留下的，不是外部插件起的。
    if any(
        "PlaywrightContextManager" in repr(task) or "PipeTransport" in repr(task)
        for task in tasks
    ):
        logger.error(
            "该事件循环由 Playwright 自身启动后残留：上一次 start() 失败未清理 loop。"
            "当前上报的是二次错误，首次失败的真实原因请加 --reruns=0 单独运行查看。"
        )


def _record_dir_for_worker() -> str:
    """页面录制的输出目录（按 worker 隔离，避免并行时互相删文件）"""
    return worker_temp_dir(os.path.join(TEMP_PATH, "video"))


def _cleanup_video_dir(recorder: PageRecorder | None) -> None:
    """删空的视频目录：否则每轮运行都在 cache/temp/video/gwN 下留一堆空壳目录"""
    if recorder is None:
        return
    for path in (recorder.out_dir, os.path.dirname(recorder.out_dir)):
        try:
            os.rmdir(path)  # 只在空目录时成功，有残留文件时保留
        except OSError:
            pass


def _start_page_record(page_setup: dict) -> PageRecorder | None:
    """按配置把 Playwright 页面录制参数注入 context，并返回录制器。

    page 模式只是往 new_context 里塞 record_video_dir（不需要 ffmpeg 进程）；
    desktop 模式返回 None，由调用方走 ffmpeg。

    编码器缺失必须在**注入参数之前**拦下：一旦把 record_video_dir 交给
    new_context，Playwright 会在每条用例 `context.new_page()` 时才报
    "Video rendering requires ffmpeg binary"，用例全挂在 setup 阶段；而首次失败
    又会连累后续用例报成 "Sync API inside the asyncio loop"，真实原因被彻底盖住。
    """
    if not enable_record or record_mode != "page":
        return None
    _require_playwright_ffmpeg()
    out_dir = _record_dir_for_worker()
    os.makedirs(out_dir, exist_ok=True)
    try:
        size = PageRecorder.parse_size(settings_config.record.video_size)
    except ValueError as exc:
        logger.warning(f"{exc}；本次按窗口实际大小录制")
        size = None
    recorder = PageRecorder(out_dir, size)
    page_setup["context"].update(recorder.context_kwargs())
    return recorder


def _require_playwright_ffmpeg() -> None:
    """page 模式录屏的编码器预检：缺失时直接报错，并给出可执行的修复命令"""
    if playwright_ffmpeg_path():
        return
    raise SoftwareNotInstallError(
        "playwright 录屏编码器（ffmpeg）",
        "page 模式录屏需要 Playwright 自带的 ffmpeg。安装："
        "`just-go install record`（两种录屏依赖一起装）；"
        "或只补这一份："
        f"{playwright_record_install_hint()}；"
        "只想先跑用例可加 `--record=no`",
    )


# 常见 Chrome 安装位置：配置的路径不存在时用来给出「是不是装在这儿了」的提示
_CHROME_CANDIDATES = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
)


def _expand_env(text: str) -> str:
    """展开路径里的环境变量，``%VAR%`` 与 ``$VAR`` 两种写法都支持。

    ``os.path.expandvars`` 是平台相关的：Windows 认 ``%VAR%``，Linux/macOS 只认
    ``$VAR``。配置文件要在各平台通用，所以这里补一次 ``%VAR%`` 的展开，
    让 Windows 风格写法在 Linux 上也能生效（反过来的 ``$VAR`` 本来就通用）。
    """
    expanded = os.path.expandvars(text)

    def _replace(match):
        return os.environ.get(match.group(1), match.group(0))

    return re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%", _replace, expanded)


def _find_browser_candidates() -> list:
    """探测本机常见的 Chrome/Edge 安装路径（只返回真实存在的）"""
    found = []
    for raw in _CHROME_CANDIDATES:
        path = _expand_env(raw)
        if os.path.isfile(path) and path not in found:
            found.append(path)
    return found


def _resolve_browser_path(configured: str) -> str:
    """把配置里的浏览器路径转成真实可用路径（``~`` 与 ``%VAR%`` / ``$VAR`` 都展开）。

    预检与真正 launch 必须共用它：两处各写一份展开逻辑时，预检通过而
    ``executable_path`` 仍是 ``%CHROME%`` / ``~\\chrome.exe`` 字面量，
    又回到「每条用例 setup 各报一次」的老问题。
    """
    return _expand_env(os.path.expanduser(str(configured).strip()))


def _browser_executable() -> str:
    """配置的浏览器可执行文件路径；未配置时返回空串（用 Playwright 自带浏览器）"""
    configured = (getattr(config.framework, "browser_path", "") or "").strip()
    return _resolve_browser_path(configured) if configured else ""


def _require_browser_path() -> None:
    """浏览器预检：config.framework.browser_path 配了却不存在时，开跑前就退出。

    留空是合法配置（用 Playwright 自带浏览器），不检查。

    为什么要预检：配错的路径只会在**每条用例**的 fixture setup 里由
    `browser_type.launch()` 抛 "executable doesn't exist"，一条用例一次、
    整批跑完才停，既浪费时间又刷屏，真正原因淹没在重复堆栈里。
    """
    configured = (getattr(config.framework, "browser_path", "") or "").strip()
    if not configured:
        return  # 用 Playwright 自带浏览器
    path = _resolve_browser_path(configured)
    if os.path.isfile(path):
        return

    hint = (
        f"配置的浏览器不存在：{configured}\n"
        "  1) 改 <项目根>/config.ini 的 [framework] browser_path 为实际路径；\n"
        "  2) 或留空，改用 Playwright 自带浏览器"
        "（pipenv run python -m playwright install chromium）"
    )
    candidates = _find_browser_candidates()
    if candidates:
        hint += "\n  本机检测到以下浏览器，可能是想配其中一个：\n" + "\n".join(
            f"    {c}" for c in candidates
        )
    raise ConfigError(hint)


def _page_record_done(recorder: PageRecorder | None, item, resolve=None) -> None:
    """用例结束：收集已落盘的页面录制文件，暂存到 item 上，等 teardown 报告出来再决定是否附加。

    必须在 context.close() **之后**调用（Playwright 关页面时才写盘），
    且要在失败截图之后（截图需要页面仍然打开）。`resolve` 是异步模式下
    `video.path()` 的协程解析入口；同步模式留空即可。
    """
    if recorder is None:
        return
    found = recorder.collect(resolve=resolve)
    recorder.clear()
    if item is not None and found:
        item._justgo_videos = [path for _, path in found]
    _cleanup_video_dir(recorder)


def _sync_page_lifecycle(page_setup: dict, request=None):
    """同步模式：playwright.sync_api 单进程驱动（原有方式）"""
    from playwright.sync_api import sync_playwright

    browser_type = page_setup["browser_type"]
    launch_kwargs = page_setup["launch"]
    context_kwargs = page_setup["context"]
    _dump_running_loop()
    driver = None
    browser = None
    context = None
    recording = False
    page_recorder = _start_page_record(page_setup)
    try:
        # rerun 会把首次失败的原因覆盖成随后的 loop 残留错误，这里先落一条完整栈，
        # 保证 --reruns>0 时日志里仍能看到真正的失败原因。
        driver = sync_playwright().start()
        browser = getattr(driver, browser_type).launch(**launch_kwargs)
        context = browser.new_context(**context_kwargs)
        _page = context.new_page()
        if page_recorder is not None:
            page_recorder.watch(context)
        os.makedirs(TEMP_PATH, exist_ok=True)
        if enable_record and record_mode == "desktop":
            try:
                record.start(TEMP_PATH)
                recording = True
            except Exception as exc:
                # 录屏是可选增强：缺 ffmpeg 不该让用例连 setup 都过不去
                logger.warning(f"录屏启动失败，本次跳过录屏：{exc}")
    except Exception:
        # 只覆盖“启动浏览器”这一段。旧实现的 except 包住了 yield，把用例自身的
        # 失败也记成“Playwright 同步浏览器会话异常”，日志与报告里全是误诊信息。
        logger.exception("Playwright 同步浏览器会话启动失败")
        # 启动失败也必须把已经建起来的 driver/browser 关掉：否则事件循环被留在
        # running 状态，后面每条用例都会改报 asyncio loop 错误，把真实原因盖掉。
        _close_sync_session(driver, browser, context, recording, page_recorder, None)
        raise
    try:
        yield _page
    finally:
        _close_sync_session(
            driver, browser, context, recording, page_recorder,
            request.node if request else None,
        )


def _async_page_lifecycle(request, page_setup: dict):
    """异步模式：playwright.async_api 协程驱动，事件循环挂载到 request.node。

    浏览器 driver 与用例执行共用同一事件循环（_justgo_loop），用例中 await
    page.xxx() 与 fixture 的启动/关闭在同一 loop 内完成。
    """
    from playwright.async_api import async_playwright

    browser_type = page_setup["browser_type"]
    launch_kwargs = page_setup["launch"]
    context_kwargs = page_setup["context"]
    loop = asyncio.new_event_loop()
    request.node._justgo_loop = loop
    driver = None
    browser = None
    context = None
    recording = False
    page_recorder = _start_page_record(page_setup)
    try:
        driver = loop.run_until_complete(async_playwright().start())
        browser = loop.run_until_complete(
            getattr(driver, browser_type).launch(**launch_kwargs)
        )
        context = loop.run_until_complete(browser.new_context(**context_kwargs))
        _page = loop.run_until_complete(context.new_page())
        if page_recorder is not None:
            page_recorder.watch(context)
        os.makedirs(TEMP_PATH, exist_ok=True)
        if enable_record and record_mode == "desktop":
            try:
                record.start(TEMP_PATH)
                recording = True
            except Exception as exc:
                # 录屏是可选增强：缺 ffmpeg 不该让用例连 setup 都过不去
                logger.warning(f"录屏启动失败，本次跳过录屏：{exc}")
    except Exception:
        # 同同步版：只覆盖启动阶段，用例自身失败不再被误记成 Playwright 会话异常
        logger.exception("Playwright 异步浏览器会话启动失败")
        # 同同步版：启动失败要把 driver/loop 收拾干净，避免污染后续用例
        _close_async_session(loop, driver, browser, context, recording, page_recorder, None)
        raise
    try:
        yield _page
    finally:
        _close_async_session(loop, driver, browser, context, recording, page_recorder, request.node)


def _close_sync_session(driver, browser, context, recording, page_recorder, item) -> None:
    """同步会话的统一收尾：停录屏 → 关上下文 → 取录制文件 → 关浏览器 → 停 driver。

    启动阶段失败（launch/new_context/new_page 抛异常）与用例结束都走这里，
    保证 driver 一定被 stop()。这一点很关键：driver 一旦泄漏，它建的事件循环
    会留在 running 状态，**后续每条用例**都会报
    "Playwright Sync API inside the asyncio loop"，把首次失败的真实原因彻底盖住。
    """
    if recording:
        try:
            record.stop()
        except Exception as exc:
            logger.warning(f"停止录屏失败：{exc}")
    if context is not None:
        try:
            context.close()
        except Exception:
            pass
    # 页面录制要在 context 关闭（文件落盘）之后、driver.stop() 之前取：
    # driver 一停，video.path() 会报 "Event loop is closed"
    _page_record_done(page_recorder, item)
    if browser is not None:
        try:
            browser.close()
        except Exception:
            pass
    if driver is not None:
        try:
            driver.stop()
        except Exception:
            pass
    if recording:
        _attach_desktop_record(item)


def _close_async_session(loop, driver, browser, context, recording, page_recorder, item) -> None:
    """异步会话的统一收尾（顺序与同步版一致，全部在 loop 内完成后再关 loop）"""
    if recording:
        try:
            record.stop()
        except Exception as exc:
            logger.warning(f"停止录屏失败：{exc}")
    if context is not None:
        try:
            loop.run_until_complete(context.close())
        except Exception:
            pass
    # 异步 API 的 video.path() 是协程，必须在 loop 关闭前、driver 停止前解析
    _page_record_done(
        page_recorder,
        item,
        resolve=lambda video: loop.run_until_complete(video.path()),
    )
    if browser is not None:
        try:
            loop.run_until_complete(browser.close())
        except Exception:
            pass
    if driver is not None:
        try:
            loop.run_until_complete(driver.stop())
        except Exception:
            pass
    if recording:
        _attach_desktop_record(item)
    try:
        loop.close()
    except Exception:
        pass


@pytest.fixture
def _pw_page(request):
    """底层 Playwright Page fixture（同步/异步自动路由）。

    用户一般不直接用，通过覆盖 `page` fixture 包装成自己的 PageExport。
    """
    page_setup = _page_setup()
    if inspect.iscoroutinefunction(request.node.obj):
        yield from _async_page_lifecycle(request, page_setup)
    else:
        yield from _sync_page_lifecycle(page_setup, request)


@pytest.fixture
def page(_pw_page):
    """页面 fixture：默认直接返回底层 Playwright Page。

    在 conftest.py 中覆盖此 fixture 可包装成 PageExport：
        @pytest.fixture
        def page(_pw_page):
            return PageExport(_pw_page)
    """
    return _pw_page
