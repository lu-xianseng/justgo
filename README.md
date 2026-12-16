# just-go

**框架与测试代码彻底分离**的 Web 自动化测试框架，基于 pytest + Playwright。
用例写在独立的测试项目里，框架装在虚拟环境中单独升级——换机器、接 CI、升级框架，
都不用改一行已写好的用例。

[![PyPI Version](https://img.shields.io/pypi/v/just-go)](https://pypi.org/project/just-go/)
[![Python Versions](https://img.shields.io/pypi/pyversions/just-go)](https://pypi.org/project/just-go/)
[![License](https://img.shields.io/pypi/l/just-go)](LICENSE)
[![CI](https://github.com/lu-xianseng/justgo/actions/workflows/test.yml/badge.svg)](https://github.com/lu-xianseng/justgo/actions/workflows/test.yml)

---

## 它解决什么问题

写 Web 自动化时，真正耗时间的往往不是写用例，而是这些事：

| 你现在可能这么做 | just-go 的做法 |
| --- | --- |
| 框架代码和用例在一个仓库，升级靠手动复制粘贴 | 框架以 `pip` 包安装，测试项目里只有 `cases/` `pages/` `tag/`；升级只改依赖版本 |
| 登录、录屏、报告、重试、多环境，每个项目重写一遍 | 全部内置，项目侧只需要一份 `conftest.py` 填环境地址 |
| 元素定位散落在用例里，出问题找不到是哪一步 | 元素声明带中文名，28 个动作自动记日志、自动进 Allure 步骤 |
| 失败原因变成"元素找不到"，还得翻日志、要现场录像 | 失败截图 + 日志 + 录屏自动挂进报告，一条用例一个视频 |
| 用例一多，只能全量跑或手工标注 | `--tag "L1 and smoke"` 表达式筛选，`-n` 多进程并行 |

---

## 30 秒看懂

```mermaid
flowchart LR
    CLI["just-go CLI<br/>init / add / run"] --> PLUGIN["pytest 插件<br/>fixture · tag · 录屏 · 重试 · 并行"]
    PLUGIN --> CASES["测试项目<br/>cases/ · pages/ · tag/"]
    CASES --> OUT["logs / reports / cache"]
```

用例就是「声明元素 → 调动作 → 加断言」，日志自动生成：

```python
class TestLogin(CaseBase):
    """登录模块用例"""

    def test_login_2346(self, page: PageExport):
        """输入正确账号密码，登录系统"""
        page.login_page.account.fill("admin")        # 动作自动记日志
        page.login_page.password.fill("admin123")    # 密码自动脱敏
        page.login_page.login_btn.click()
        page.assert_visible(page.sidebar_page.start_page)

        r = page.api.get("/admin-api/task/page", params={"pageNo": 1})   # 复用登录态调接口
        r.assert_status(200)
```

跑出来是这样（日志每行带用例 ID，报告里同步出现）：

```
INFO | [2346] - 用例标题：输入正确账号密码，登录系统
INFO | [2346] - [登录页面] 账号输入框(account) 输入 "admin"
INFO | [2346] - [登录页面] 密码输入框(password) 输入 ***
INFO | [2346] - [登录页面] 登录按钮(login_btn) 点击
INFO | [2346] - 接口 GET /admin-api/task/page -> 200 (71ms)
```

---

## 快速开始

```bash
pip install just-go
just-go install                 # 装 Chromium + Allure + 两种录屏依赖（缺 Java 时会尝试自动装）
just-go init "demo"             # 生成项目骨架，并自动创建独立虚拟环境
```

编辑 `demo/conftest.py`，把被测地址填进去：

```python
from just_go.config import setup_env

setup_env({
    "dev":  "http://192.168.1.10:8080",   # 必改
    "test": "http://test.example.com",
    "prod": "https://www.example.com",
})
```

```bash
just-go add demo D:\ProjectCode\demo    # 注册（只需一次）
just-go run demo                        # 跑全部用例
```

跑完打开 `demo/reports/<时间戳>/index.html`。串行、并行、按标签挑、切环境都一样：

```bash
just-go run demo -n 4                      # 4 个 worker 并行
just-go run demo --tag "smoke and L1"      # 按标签筛选
just-go run demo --env prod                # 切环境
just-go run demo --record=no               # 临时关录屏
```

> 不想用 CLI 也行：项目的 `pytest.ini` 已声明框架插件，直接 `pytest` 效果相同。

---

## 核心能力

### 一、工程分离，升级不碰用例

| 能力 | 说明 |
| --- | --- |
| 框架与用例分离 | 测试项目不含框架源码；`pip install -U just-go` 就是升级 |
| 一键脚手架 | `just-go init "demo[gui\|api\|all]"` 生成页面对象 / 接口封装 / 两者皆有的三套骨架，自动建独立虚拟环境 |
| 配置集中 | 所有可调项在 `config.ini`，区分「运行前」与「运行时」两类阶段，`just-go config` 查看清单 |

### 二、写用例

| 能力 | 说明 |
| --- | --- |
| 元素声明 | `element(selector, "中文名")` 一行；覆盖 28 个常用动作（click / fill / drag_to / set_input_files …），自动记日志 + Allure 步骤 |
| IDE 补全 | `Element` 在类型检查期以原生 `Locator` 为基类，链式调用后仍有补全和返回类型 |
| 页面对象分层 | 元素文件只写定位，业务文件只写动作组合；断言独立成类，`assert_` 前缀直接转发 |
| 断言齐全 | `SyncAssert` / `AsyncAssert` 各 52 个方法，正反成对（`assert_visible` / `assert_not_visible`），真实方法定义，IDE 可跳转 |
| 同步 / 异步混用 | `def` 与 `async def` 同一项目任意混用，框架自动路由，不依赖 pytest-asyncio |
| 同会话调接口 | `page.api` 复用浏览器 cookie 与鉴权头，用例里直接造数据 / 取数据 |
| 接口封装 | `BaseApi` 继承框架 `Request`，自带重试、上传下载、代理、Cookie、令牌注入 |

### 三、跑用例

| 能力 | 说明 |
| --- | --- |
| 并行执行 | `-n 4`（pytest-xdist）。allure 结果按 worker 隔离、由主进程合并成一份报告；日志按 worker 分文件 |
| tag 筛选 | `--tag "L1 and smoke"`、`(L1 or L2) and 登录`；`跳过原因` 列可让用例自动跳过 |
| 多环境切换 | `--env dev/test/prod`，一处配置命令行切换 |
| 登录态复用 | 登录一次保存 `storage_state`，后续用例免重复登录；并行时每个 worker 各自隔离 |
| 失败重试 | 默认重试 1 次；`@pytest.mark.flaky(reruns=3)` 单用例覆盖 |
| 多浏览器 | `config.run.browser_type` 切换 chromium / firefox / webkit，不改用例 |
| 窗口与视口固定 | `config.run.window_size` / `viewport` 锁定尺寸，避免并行时窗口级联导致页面切窄屏布局 |

### 四、看结果

| 能力 | 说明 |
| --- | --- |
| 录屏（默认页面级） | Playwright 按页面录制，**每个标签页 / 弹窗各录一段**；失败用例自动附进报告，并行安全 |
| 桌面录屏（可选） | ffmpeg 抓整屏，能看到浏览器边框与系统弹窗；仅单进程下可用 |
| Allure 报告 | 默认单文件 HTML + 中文界面，含失败截图、录屏、日志、用例链接 |
| 日志 | 每行前缀 `[用例ID]`，多进程交错输出也能分清来源 |
| 产物归置 | `logs/` `reports/` `cache/`；CI 用 `--output` 重定向 |
| 屏幕找图 | OpenCV 模板匹配（可选依赖 `just-go[image]`），覆盖 Playwright 够不到的像素场景 |
| 整图比对 | SSIM 比较两张渲染图是否一致，适合截图基线与渲染回归 |

---

## 用例怎么写

`page` 是框架 fixture。模板项目会把它包装成 `PageExport`（页面对象 + 断言统一出口）：

```python
# cases/login_manage/test_login_2346.py
from cases.case_base import CaseBase
from pages import PageExport


class TestLogin(CaseBase):
    """登录模块用例"""

    def test_login_2346(self, page: PageExport):
        """输入正确账号密码，登录系统"""
        page.login_page.account.fill("admin")
        page.login_page.password.fill("admin123")
        page.login_page.login_btn.click()
        page.assert_visible(page.sidebar_page.start_page)
```

用例方法名必须**包含所在文件名**（`test_login_2346.py` ↔ `def test_login_2346()`），
由 `CaseControl` 元类在导入时校验，写错直接报 `CaseError`，不会"悄悄不执行"。
与 `tag/` 配合时，方法名末尾的数字（`2346`）就是用例ID。

### 元素声明：一行一个，动作自动记日志

```python
# pages/login_page/login_page_ele.py
from just_go.web import element

class LoginPageEle:
    """登录页面"""

    account = element("[name='username']", "账号输入框")
    password = element("[name='password']", "密码输入框", sensitive=True)
    login_btn = element("button:has-text('登录')", "登录按钮")
```

- 28 个动作自动记日志：`click` `dblclick` `fill` `type` `press` `check` `select_option` `hover`
  `drag_to` `set_input_files` `wait_for` `screenshot` 等
- 只取值的方法（`inner_text` `count` `get_attribute` `is_visible`）直通原生 Locator，不记日志
- 链式定位 `first` `last` `nth` `filter` `locator` `get_by_*` 返回包装后的 Element，日志能力不丢
- iframe：`el.frame_locator("iframe")` 返回 `FrameElement`，可继续 `locator` / `get_by_*`
- `sensitive=True` 显示 `***`；属性名含 `password` / `token` / `密码` / `验证码` 等也会自动脱敏

### 页面对象：元素与业务分离

```python
# pages/login_page/login_page.py
from just_go.log import log
from .login_page_ele import LoginPageEle

@log
class LoginPage(LoginPageEle):
    """登录页面对象"""

    def __init__(self, page):
        self.page = page

    def login(self, account, password):
        """登录：输入 {{account}} 后提交"""
        self.account.fill(account)
        self.password.fill(password)
        self.login_btn.click()
```

`@log` 把方法 docstring 记成业务级日志（`{{参数}}` 替换为实参，密码类打码），元素动作再各记一条：

```
[登录页面对象] 登录：输入 admin 后提交
[登录页面对象] 账号输入框(account) 输入 "admin"
```

`@log` 要求类及父类公共方法都写 docstring，缺了直接抛 `TypeError`——每个操作都有日志可查。

### 内置断言

`page.assert_xxx(...)` 直接可用，断言可直接传 `Element` 或 selector 字符串。

| 类别 | 常用方法 |
| --- | --- |
| 数据 | `assert_equal` / `assert_not_equal` / `assert_in` / `assert_true` / `assert_re_check_equal` |
| 可见性 | `assert_visible` / `assert_hidden` / `assert_not_visible` / `assert_attached` |
| 文本 | `assert_text` / `assert_text_contains` / `assert_value` / `assert_values` / `assert_empty` |
| 状态 | `assert_checked` / `assert_enabled` / `assert_disabled` / `assert_editable` / `assert_focused` |
| 属性 | `assert_attribute` / `assert_id` / `assert_class` / `assert_class_contains` |
| 页面 | `assert_url` / `assert_title` / `assert_count` |
| 图像 | `assert_image` / `assert_not_image` / `assert_image_similar` |

每个 UI 断言都有配套反向断言（`assert_not_text_contains` / `assert_not_attribute` …），
走 Playwright 自动等待重试——不要自己取文本再比较。自定义断言：往 `Asserts` 里加 `assert_xxx` 方法即可。

### 同会话调接口

```python
r = page.api.get("/admin-api/task/page", params={"pageNo": 1})
r.assert_status(200)
rows = r.json()["data"]["list"]

page.api.post("/admin-api/upload", files={"file": ("a.txt", b"...", "text/plain")})
```

复用当前浏览器会话的 cookie 与 `Authorization` / `X-Access-Token` 等鉴权头；相对路径按
`JUSTGO_TEST_BASE_URL` 解析，缺基址会抛 `ConfigError`。

> 边界：走 context 级请求，不支持流式下载与请求级代理/证书。大文件用 `Request.download()`；
> 纯接口套件用 `apis/` 下的 `BaseApi`（不拉起浏览器）。

### 接口项目

```python
# apis/user_manager_api.py
from .base import BaseApi

class UserManagerApi(BaseApi):
    """用户管理接口封装"""

    def login(self, username, password):
        """登录：POST /api/login"""
        return self.post(self._url("/api/login"), json={"username": username, "password": password}).json()
```

```python
from apis import user_manager_api

def test_login_1():
    """正确账号密码登录"""
    assert user_manager_api.login("admin", "123456")["code"] == 0
```

`Request` 自带：session 复用、默认 30s 超时、失败重试、`upload_file` / `download`、
`set_token` / `set_cookie` / `set_proxy`，异常统一转 `RequestError`。

---

## 并行执行

```bash
just-go run demo -n 4                    # 4 个 worker
just-go run demo -n 4 --record=yes       # 并行 + 录屏
```

也可以写进项目 `config.ini`（命令行优先）：

```ini
[run]
parallel = 4
parallel_dist = load      ; load=按用例 / loadfile=按文件
```

框架已处理并行下的共享资源，项目侧不需要写隔离代码：

| 资源 | 处理方式 |
| --- | --- |
| allure 原始结果 | 每个 worker 写自己的子目录，退出时并回主目录，主进程统一生成**一份**报告 |
| 日志文件 | 文件名带 worker 标识（`<时间>-gw0.log`），不互相覆盖 |
| 页面录制 | 每个 worker 独立输出目录，互不干扰 |

**并行时注意窗口尺寸**：Windows 会把多个浏览器窗口级联摆放，最大化窗口的实际宽度会缩水，
页面可能切到窄屏布局（例如表格把「操作」列挪进固定列），导致用例随机失败。固定尺寸即可：

```ini
[run]
window_size = 1920x1080
viewport = 1920x1080
```

---

## 录屏

默认使用 **Playwright 页面录制**（`config.record.mode = page`）：

- 每个标签页、每个弹窗**各录一段**（`target=_blank`、`window.open`、`context.new_page()` 都覆盖）
- 失败用例的多段视频以 `Test Record` / `Test Record (page 2)` 分别附进报告
- 不依赖系统 ffmpeg，并行安全
- 依赖 **Playwright 自带的 ffmpeg**，缺失时会在开跑前直接报错并给出安装命令，
  不会让每条用例都在 setup 阶段挂掉
- 录的是页面内容，不含浏览器边框与系统级弹窗

需要看整个桌面（浏览器边框、系统弹窗）时切到桌面模式，仅限单进程：

```ini
[record]
mode = desktop       ; ffmpeg 抓整屏，需 just-go install record
```

**录屏依赖一条命令装齐**（`page` 与 `desktop` 用的是两份不同的 ffmpeg，分开装最容易
「以为装好了其实没录上」，所以合并成一个组件；幂等，已就绪的不重复下载）：

```bash
just-go install record
```

在项目目录下执行时，`page` 那份会用项目虚拟环境的解释器安装，保证 revision 与
跑测试的 Playwright 版本一致。`just-go install`（装全部）也会包含这一步。

附件时机（两种模式通用）：

| `config.record.attach_on` | 行为 |
| --- | --- |
| `failure`（默认） | **非通过就附加**：断言失败、setup 报错、teardown 报错都会附，只有真正 passed 的用例跳过 |
| `always` | 每条用例都附加（报告会变大） |

命令行可临时覆盖：`just-go run demo --record-attach=always`。

---

## tag 用例筛选

不建 `tag/` 目录就全部执行；需要筛选时：

```csv
# tag/login_manage.csv
用例ID,用例级别,场景,跳过原因
2346,L1,登录,
2347,L2,下单,接口未就绪
```

```bash
just-go run demo --tag "L1"
just-go run demo --tag "L1 and smoke"
just-go run demo --tag "(L1 or L2) and 登录"
```

- CSV 路径对应用例目录：`cases/login_manage/` → `tag/login_manage.csv`（平铺，不是嵌套）
- `ASCII` 标签按完整匹配，`L1` 不会命中 `L10`；中文按包含匹配
- `跳过原因` 填了内容，该用例自动跳过
- 用了 tag 数据后，未登记的用例会跳过并告警

---

## 配置

所有可调项在 `config.ini`，分两类**阶段**（`just-go config` 可看全部项与阶段）：

| 阶段 | 在哪里改 | 何时生效 |
| --- | --- | --- |
| 运行前 startup | `<项目根>/config.ini` | 导入时固定，改完**重启**生效 |
| 运行时 runtime | `config.ini` 或 `conftest.py` / 用例赋值 | 每次现读，**下一次调用立即生效** |

```ini
# <项目根>/config.ini：只写要改的项，其余沿用框架默认
[framework]
browser_path = C:\Program Files\Google\Chrome\Application\chrome.exe
[image]
threshold = 0.90
```

```python
# 运行时项：conftest.py 或用例里直接赋值
from just_go.config import config

config.api.timeout = 60
config.image.threshold = 0.90
```

项目自己的业务配置也能写进同一个文件，用 `config.<节>.<项>` 读取。

优先级：显式函数参数 > conftest / 用例赋值 > 项目 `config.ini` > 框架默认。

---

## 登录态复用

```python
config.run.storage_state = "state.json"    # 相对路径基于项目根
```

```python
# 登录成功后保存一次
page.page.context.storage_state(path=config.run.storage_state)
```

之后每个用例启动浏览器都会自动加载。文件不存在时跳过加载（首次运行不卡住），
登录态过期就删掉重新登录。

---

## 可选：图像找图与整图比对

```bash
pipenv install "just-go[image]"
```

**找图**（位置敏感，用于点在屏幕上、验证图标出现）：

```python
from just_go.image import find_image, wait_image

r = find_image("images/login_btn", similarity=0.9)
if r:
    print(r.match.center, r.match.score)

r = wait_image("success_tip", timeout=10)
```

**比图**（位置不敏感，用于渲染结果 / 截图基线）：

```python
from just_go.image import compare_image

s = compare_image("baselines/home.png", actual=png_bytes)   # 省略 actual = 截当前全屏
print(s.ssim_worst, s.ssim_mean, s.iou)

page.assert_image_similar("baselines/home.png", actual=png_bytes, threshold=0.90)
```

主判据是 **SSIM 最差 5% 区域**的均值——整体 SSIM 会被大面积一致稀释（删掉一处结构后整体仍有
0.97，最差区域已降到 0.47）。写成断言版可获得自动等待与统一日志。

---

## 数据驱动

```python
import pytest
from just_go.data import load_json_cases

@pytest.mark.parametrize("case", load_json_cases("data/login_cases.json"))
def test_login_1001(self, page, case):
    """参数化登录：{{case}}"""
    page.login_page.account.fill(case["username"])
```

`just_go.data.mock` 是基于 faker 的造数实例：`mock.fake.name()` / `mock.fake.phone_number()`。

---

## 运行产物

```
demo/
├─ logs/        # loguru 日志，每次一个时间戳文件，10MB 滚动、保留 7 天
├─ reports/     # Allure HTML 报告，每次一个时间戳目录，不覆盖历史
└─ cache/       # Allure 原始结果 + 临时录屏 / 截图
```

CI 或只读目录用 `--output` 重定向（按 `输出根/项目名` 分子目录，多项目互不干扰）：

```bash
just-go run demo --output D:\ci-artifacts
```

---

## 环境要求

- Python 3.10+
- Windows / Linux（桌面模式录屏在 Linux 下需 X11）
- 浏览器、Allure、ffmpeg 都由 `just-go install` 管理，装到用户目录，所有项目共用

---

## 参考

| 文档 | 内容 |
| --- | --- |
| [docs/reference.md](docs/reference.md) | 命令与参数全表、配置项全表（含类型与阶段）、并行/录屏的边界与取舍、目录结构、断言清单、环境变量、常见问题排错 |
| [CHANGELOG.md](CHANGELOG.md) | 每个版本的变更与修复 |

本 README 讲「怎么用」，参考手册讲「某个细节到底是什么」——两者都跟随当前实现更新。

---

## 贡献与许可

- 问题与建议：[GitHub Issues](https://github.com/lu-xianseng/justgo/issues)
- 发版：打 `v*` tag 触发 GitHub Actions，通过 Trusted Publishing 自动发布到 PyPI
- License：[MIT](LICENSE)
