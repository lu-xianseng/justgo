#!/usr/bin/env python3
"""测试项目根 conftest：让 just-go 框架插件生效，并向框架注入本项目配置。

按你的项目填写 setup_env() 的多环境地址即可，
运行时用 `--env prod` 切换环境，框架自动设置被测地址。
"""
import pytest
from just_go.config import setup_env

# 多环境被测地址（按需增删）：运行 `just-go run <名称> --env prod` 切换，默认 dev
setup_env({
    "dev": "http://192.168.1.10:8080",   # TODO: 填写实际地址
    "test": "http://test.example.com",   # TODO
    "prod": "https://www.example.com",   # TODO
}, case_base_url="")  # TODO: 可选，如 https://zentao.example.com/case-view-{id}.html

# 示例：慢速操作等待毫秒数 / 无头模式 / 浏览器类型 / 登录态复用
# 这些项在用到时才读取，写在这里即时生效（优先级高于框架默认配置）。
# 需要先 `from just_go.config import config` 再打开下面任意一行
# config.run.slow_time = 1000
# config.run.show_browser = False
# config.run.browser_type = "chromium"   # chromium / firefox / webkit
# config.run.storage_state = "state.json"  # 复用登录态

# 运行时项同理可以在这里改，下一次调用立即生效（无需重启）：
# from just_go.config import config
# config.api.timeout = 60                  # 页面级接口超时（秒）
# config.image.threshold = 0.90            # 整图相似度断言门槛
# config.web.wait_text_timeout = 15000     # wait_for_text 默认等待毫秒数

# 注意：浏览器/工具路径、产物目录名、日志级别/轮转、录屏开关、报告模式这些
# 「运行前（startup）」项在框架导入时就被算成常量，写这里不生效（插件会打警告）。
# 需要改时在项目根自建 config.ini（只写要改的项）：
#   [framework]
#   browser_path = C:\Program Files\Google\Chrome\Application\chrome.exe
#   log_path = logs
#   [log]
#   console_level = INFO
# 用 `just-go config` 或 `just-go config image` 可查看全部配置项及其阶段。
#
# 并行执行（pytest-xdist）：
#   just-go run <项目> -n 4           # 临时指定 worker 数（也可传 pytest 原生 -n）
#   或 config.ini 里写 [run] parallel = 4
#   框架已自动隔离各 worker 的 allure 结果目录 / 日志文件 / 录屏输出，
#   主进程统一合并并生成一份报告，项目侧不需要额外处理。
#   录屏默认 page 模式（Playwright 按页面录制），并行安全；若改用 desktop 桌面录制，
#   并行时会按 config.ini [record] on_desktop_parallel 告警 / 关闭 / 报错。

pytest_plugins = ["just_go._internal.plugin"]

# 将底层 Playwright Page 包装成 PageExport（页面对象 + 断言统一出口）
# 用例里 def test_xxx(page) 直接调 page.xxx()，不需要手动 import 页面对象
try:
    from pages import PageExport

    @pytest.fixture
    def page(_pw_page):
        return PageExport(_pw_page)
except ImportError:
    # API-only 项目没有 pages/ 目录时，page fixture 保持默认（裸 Playwright Page）
    pass
