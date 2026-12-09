# 参考手册

配置项、命令行参数、目录结构、环境要求与常见问题。面向用法与排错，快速上手先看
[README](../README.md)。

---

## 命令一览

| 命令 | 作用 |
| --- | --- |
| `just-go install [playwright\|allure\|ffmpeg\|all]` | 安装 / 检查运行工具（默认 all） |
| `just-go init <目录[类型]>` | 初始化测试项目骨架，类型 `gui` / `api` / `all`（默认 gui），如 `just-go init "demo[all]"` |
| `just-go add <名称> <路径>` | 注册测试项目 |
| `just-go list` | 列出已注册项目（含路径有效性标记） |
| `just-go remove <名称>` | 取消注册 |
| `just-go run <名称\|路径> [pytest参数]` | 执行测试项目，其余参数透传 pytest |
| `just-go shell <名称\|路径>` | 进入被测项目的 pipenv 虚拟环境（无则自动创建） |
| `just-go version` / `just-go --version` | 显示框架版本号 |
| `just-go config [节]` | 查看全部配置项：类型、阶段（startup/runtime）、当前值、说明 |

### `just-go run`

| 参数 | 说明 |
| --- | --- |
| `--output <目录>` | 产物输出根目录，按 `输出根/项目名` 分子目录；默认输出在项目根 |
| `--env <名称>` | 运行环境（dev/test/prod），配合 `setup_env()` 切换被测地址 |
| `--tag <表达式>` | 按 tag 表达式筛选，支持 `and` / `or` / 括号 |
| `--record=yes\|no` | 录屏开关（也可写在项目 `pytest.ini`）；都不传时用 `config.record.enabled` |
| `--record-attach=failure\|always` | 录屏附件时机：`failure` 仅非通过用例（默认），`always` 全部；不传时用 `config.record.attach_on` |
| `--report-single-mode=yes\|no` | `yes` 单文件 HTML（默认）/ `no` 目录模式；不传时用 `config.report.single_mode` |
| `--reruns=<n>` / `--reruns-delay=<s>` | 失败重试次数与间隔 |
| `-n <N>` / `--parallel <N>` | 并行执行（pytest-xdist）的 worker 数，`0` 表示不并行；不传时用 `config.run.parallel` |
| `--dist <load\|loadfile>` | 并行分配方式：按用例 / 按文件（也可用 `config.run.parallel_dist`） |
| `--collect-only` | 只收集不执行 |

`run` 会用被测项目的独立 pipenv 虚拟环境执行（项目根有 `Pipfile` 且环境已创建时），
否则回退到当前 Python 环境。设置 `JUSTGO_SKIP_PROJECT_VENV=1` 可强制用当前环境。

### 并行执行（pytest-xdist）

```bash
just-go run myproj -n 4                     # 临时 4 个 worker
just-go run myproj --record=yes -n 4        # 并行 + 录屏
```

或写进项目 `config.ini`（命令行优先）：

```ini
[run]
parallel = 4
parallel_dist = load
```

框架已自动处理并行下的三处共享资源，项目侧不需要写任何隔离代码：

| 资源 | 处理方式 |
| --- | --- |
| allure 原始结果 | 每个 worker 写自己的 `cache/report/gwN/`，退出时并回主目录；只由最后收尾的 worker 生成**一份**报告 |
| 日志文件 | 文件名带 worker 标识（`<时间>-gw0.log`），不会互相覆盖 |
| 页面录制 | 每个 worker 输出到 `cache/temp/video/gwN/`，互不干扰 |

派发顺序依赖 `load`（按用例）时，同一文件里的用例可能分到不同 worker；需要
「同文件同 worker」时用 `--dist loadfile`。

**录屏与并行**：默认的 `page` 模式（Playwright 按页面录制）并行安全——每个标签页、
每个弹窗各录一段，报告里表现为该用例下的多个视频附件。
`desktop` 模式（ffmpeg 录整个桌面）是全局资源，并行会互相覆盖，按
`config.record.on_desktop_parallel` 处理：`warn` 照常告警、`off` 自动关闭录屏、
`error` 关闭录屏并打出原因。

### `just-go install`

| 组件 | 安装内容 | 失败时的处理 |
| --- | --- | --- |
| `playwright` | Chromium | 打印退出码，可稍后重试 |
| `allure` | allure 2.30.0 到 `~/.just-go/allure/<版本>/` | 缺 Java 时 Windows 用 winget 装 Temurin JDK、Linux 用 apt 装 OpenJDK 17；装不了给出手动指引 |
| `ffmpeg` | 从 PyPI 的 imageio-ffmpeg wheel 取出二进制到 `~/.just-go/ffmpeg/` | 打印手动下载地址与目标路径 |

`just-go install allure 2.29.0` 可指定 allure 版本；`ffmpeg` 同理可指定 imageio-ffmpeg 版本。

---

## 配置项

所有可调项统一在 `config.ini`，分为两类**阶段**（`just-go config` 可查看全部项及阶段）：

| 阶段 | 在哪里改 | 何时生效 |
| --- | --- | --- |
| **运行前（startup）** | `<项目根>/config.ini` | 导入框架时固定，改完**重启进程**才生效 |
| **运行时（runtime）** | `config.ini` 或 `conftest.py` / 用例里赋值 | 每次调用现读，**下一次调用立即生效** |

运行前项在 conftest 里赋值不会生效（常量已算完），插件会在会话开始时打警告提示；
运行时项下一节列举。`config.run.*` 虽为运行时项，但只在**用例启动浏览器/录屏时**读取，
已打开的浏览器不会中途重建——等价于「下一个用例起生效」。

### 项目级 `config.ini`（`<项目根>/config.ini`，可选）

`just-go init` **不会**生成这个文件——绝大多数项目用不上它。需要改时再自建，
只写要改的项，没写的沿用框架默认：

```ini
[framework]
;机器相关的绝对路径（默认用 Playwright 自带浏览器 / 自动查找 allure、ffmpeg）
;browser_path =
;allure_path =
;ffmpeg_path =
;产物目录名（默认 logs / reports / cache）
;log_path = logs
;report_path = reports
;cache_path = cache

[log]
;控制台/文件日志级别、轮转（运行前项，重启生效）
;console_level = INFO

[image]
;屏幕找图与整图相似度的默认参数（运行时项）
;threshold = 0.50
;similarity = 1.0

[api]
;页面级接口客户端默认超时/重试（运行时项）
;timeout = 60
```

**为什么这些项不能写在 conftest.py 里**：`log_path` / `report_path` / `cache_path` /
`allure_path` / `ffmpeg_path` / `log.*` / `record.enabled` / `report.single_mode` 属于运行前项，
在 `just_go._internal.settings` **导入时**就被拼成模块级常量（`LOG_PATH`、`REPORT_PATH`、
`ALLURE_PATH` 等）或决定 sink 状态，而项目 `conftest.py` 顶部导入框架时这些常量已经算完；
之后在 conftest 里赋值 `config.framework.report_path = ...` 只改缓存，常量不会重算。

`config.ini` 里的路径都是**机器相关**的，团队里各不相同，因此这个文件适合不提交：
自建后可加进 `.gitignore`，每台机器放一份自己的。

### 框架默认（`just_go/configs/config.ini`，装包后不用改）

配置项清单在代码里是 `just_go._internal.settings.CONFIG_SPEC`（每项含类型、缺省值、
阶段、说明），`CONFIG_SPEC` 与 `config.ini` 由测试保证一一对应。

| 节 | 配置项 | 阶段 | 说明 |
| --- | --- | --- | --- |
| `framework` | `browser_path` | startup | 浏览器可执行文件路径（默认 Playwright 自带） |
| | `allure_path` | startup | allure 路径；留空自动查找 PATH → `~/.just-go/allure/*/bin` |
| | `ffmpeg_path` | startup | ffmpeg 路径；留空自动查找 PATH → `~/.just-go/ffmpeg` |
| | `log_path` / `report_path` / `cache_path` | startup | 产物目录名（默认 `logs` / `reports` / `cache`） |
| | `allure_install_version` | startup | `just-go install allure` 的缺省版本 |
| | `report_name` / `report_language` | runtime | 报告标题（缺省=被测项目名）/ 语言（缺省 `zh`） |
| `run` | `slow_time` | runtime | 操作慢速等待毫秒数（默认 500） |
| | `show_browser` | runtime | `True` 显示窗口 / `False` 无头 |
| | `browser_type` | runtime | `chromium` / `firefox` / `webkit` |
| | `storage_state` | runtime | 登录态文件路径，留空不启用 |
| | `window_size` | runtime | 固定浏览器窗口 `宽x高`（如 `1920x1080`）；留空=最大化窗口 |
| | `viewport` | runtime | 固定页面视口 `宽x高`；留空=视口跟随窗口 |
| | `parallel` | startup | 并行 worker 数，`0` = 不并行（`-n` 优先） |
| | `parallel_dist` | startup | 用例分配方式：`load`（按用例）/ `loadfile`（按文件） |
| `log` | `format` / `console_level` / `file_level` / `rotation` / `retention` | startup | 日志格式、级别、轮转（sink 在导入时建好） |
| | `max_value_len` | runtime | 写进日志的单个值最大长度，超出截断 |
| `image` | `similarity` / `retries` / `retry_interval` | runtime | `find_image` 默认相似度门槛、重试次数与间隔 |
| | `timeout` / `interval` | runtime | `wait_image` 默认最长等待与轮询间隔 |
| | `assert_timeout` | runtime | `assert_image` 默认等待秒数 |
| | `grayscale` / `method` | runtime | 是否转灰度 / 匹配算法 |
| | `background` / `canvas` / `padding` / `fraction` | runtime | 整图比对的轮廓阈值、归一化画布与留白、SSIM 最差区域比例 |
| | `threshold` | runtime | 整图相似度断言门槛（SSIM worst） |
| `api` | `timeout` / `retry_times` | runtime | 页面级接口客户端默认超时（秒）/ 重试次数 |
| `http` | `timeout` / `retry_times` / `retry_delay` | runtime | 独立 HTTP 封装默认超时、重试次数与间隔（秒） |
| `web` | `wait_text_timeout` | runtime | `wait_for_text` 默认等待毫秒数 |
| `record` | `enabled` | startup | 是否录屏（`pytest.ini` 的 `--record` 优先） |
| | `mode` | runtime | `page` Playwright 按页面录制（默认，并行安全）/ `desktop` ffmpeg 录桌面 |
| | `on_desktop_parallel` | runtime | desktop 模式遇并行：`warn` / `off`（自动关闭）/ `error`（跳过录屏并报错） |
| | `framerate` / `out_type` | runtime | desktop 模式的抓屏帧率 / 输出格式（`mp4` / `webm`） |
| | `video_size` | runtime | page 模式录制分辨率（`1280x720`），留空按窗口实际大小 |
| | `attach_on` | runtime | 录屏附件写入报告时机：`failure`（默认，非通过才附加）/ `always`（全部） |
| `report` | `single_mode` | startup | 单文件报告模式（`--report-single-mode` 优先） |

改 `config.ini` 后需重启进程才生效；运行时项也可以在 `conftest.py` 里直接赋值：

```python
from just_go.config import config

config.api.timeout = 60           # 下一次请求生效
config.image.threshold = 0.90     # 下一次图像比对生效
config.run.show_browser = False   # 下一个用例启动浏览器时生效
```

### 在测试项目里怎么用

**1. 覆盖框架默认值**：项目根自建 `config.ini`，只写要改的项，其余沿用框架默认。
运行前项改这里才生效，运行时项改这里或 conftest 都行：

```ini
# <项目根>/config.ini
[framework]
browser_path = C:\Program Files\Google\Chrome\Application\chrome.exe

[image]
threshold = 0.90

[api]
timeout = 60
```

**2. 运行时临时改**：写在 `conftest.py` 顶部（对所有用例生效），或用例里改（只对之后的调用生效）：

```python
# conftest.py
from just_go.config import config

config.api.timeout = 60
config.image.threshold = 0.90
```

```python
# 某个用例里只影响自己
def test_xxx(page):
    config.web.wait_text_timeout = 30_000
    page.wait_for_text("加载完成")     # 用 30s
```

**3. 自定义配置节**：项目自己的业务配置也可以写进同一个 `config.ini`，
`config.<节>.<项>` 直接读（自定义项不做类型转换，读到的是字符串，需要时自己 int/float）：

```ini
# <项目根>/config.ini
[project]
default_user = admin
order_timeout = 30
```

```python
from just_go.config import config

config.project.default_user              # "admin"
int(config.project.order_timeout)        # 30
```

**4. 确认当前值**：`just-go config`（全部）、`just-go config image`（单节，含项目自定义节）。
输出会标出每项的类型与阶段，以及本次加载了哪个项目的 `config.ini`。

**5. 优先级**：显式函数参数 > `conftest.py` / 用例里的赋值 > `<项目根>/config.ini` >
框架默认 `just_go/configs/config.ini` > 代码内缺省值。

### 项目 `conftest.py` 与命令行

| 配置 | 位置 | 说明 |
| --- | --- | --- |
| `setup_env({...})` | 项目 `conftest.py` | 多环境地址映射（**必改**），写入 `JUSTGO_TEST_BASE_URL` 与报告环境信息 |
| `setup_env(..., case_base_url=...)` | 项目 `conftest.py` | 测试管理平台用例链接前缀（可选） |
| `config.run.*` | 项目 `conftest.py` | 运行时覆盖配置，只对本次运行生效 |
| `--env <名称>` | 命令行 | 选择 `setup_env()` 中的环境 |
| `JUSTGO_TEST_BASE_URL` | 环境变量 | 被测地址；显式设置时优先级高于 `--env` |
| `JUSTGO_TEST_CASE_BASE_URL` | 环境变量 | 用例链接前缀，等同 `case_base_url` 参数 |
| `JUSTGO_PROJECT_ROOT` / `JUSTGO_PROJECT_NAME` | 环境变量 | 由 `just-go run` 自动注入，产物与模板图以此为基准 |
| `JUSTGO_OUTPUT_ROOT` | 环境变量 | 等同 `--output` |
| `JUSTGO_SKIP_PROJECT_VENV` | 环境变量 | 设为任意非空值则跳过项目虚拟环境 |

---

## 生成的目录结构

### GUI 骨架（`just-go init demo`）

```
demo/
├─ conftest.py              # 声明框架插件 + 注入被测地址 + page fixture 包装
├─ pytest.ini               # 收集规则 / 录屏 / 重试 / 报告模式
├─ Pipfile                  # 项目依赖（just-go、pytest 等）
├─ cases/                   # 用例，按模块分子目录
│  ├─ case_base.py          # 用例基类（开启命名校验）
│  └─ login/
│     ├─ test_login_1.py
│     └─ test_login_2.py
├─ pages/                   # 页面对象
│  ├─ __init__.py           # PageExport：页面 + 断言统一出口
│  ├─ base_page.py          # BasePage / AsyncBasePage
│  ├─ asserts/asserts.py    # 断言集合（内置 + 自定义）
│  └─ login_page/
│     ├─ login_page_ele.py  # 只写元素
│     └─ login_page.py      # 只写业务动作
├─ images/                  # 屏幕找图的模板图（IMAGE_PATH 就是项目根）
└─ tag/login.csv            # 用例登记（可选）
```

### API 骨架（`just-go init "demo[api]"`）

```
demo/
├─ conftest.py
├─ pytest.ini / Pipfile
├─ apis/
│  ├─ __init__.py           # 统一导出
│  ├─ base.py               # BaseApi，继承框架 Request
│  └─ user_manager_api.py   # 按模块封装接口
├─ cases/
│  ├─ case_base.py
│  └─ api/test_login_1.py
└─ tag/api.csv
```

`[all]` 同时生成两套。

---

## 环境要求

- **Python** 3.10+
- **平台** Windows / Linux（Linux 桌面录屏需 X11 环境）
- **浏览器** `just-go install playwright` 自动装 Chromium，也可在 `config.framework.browser_path` 指向本机 Chrome / Edge
- **Allure 报告** 需要 Java：`just-go install allure` 会自动尝试安装 JDK
- **ffmpeg** `desktop` 桌面录屏需要：`just-go install ffmpeg` 一次安装，所有项目共用。
  默认的 `page` 页面录制不需要它，用的是 `just-go install playwright` 顺带安装的
  Playwright 专用 ffmpeg 二进制
- **图像识别** 可选依赖：`pipenv install "just-go[image]"`（numpy / opencv-python-headless / pillow / mss）

### 图像能力分工（`just_go.image`）

| 能力 | 入口 | 位置敏感 | 适用 |
| --- | --- | --- | --- |
| 模板匹配找图 | `find_image` / `wait_image` / `assert_image` | 是（在画面里平移搜索） | 点按钮、查状态栏、验证图标出现 |
| 整图相似度 | `compare_image` / `assert_image_similar` | 否（逐像素比结构） | 渲染结果、截图基线、整页回归 |

`compare_image(reference, actual=None, normalize=False, fraction=0.05, background=240, canvas=900, padding=20)`：

- `reference` / `actual` 支持文件路径、`PIL.Image`、numpy 图像（灰度或 BGR/BGRA）、PNG·JPEG 字节
  （`locator.screenshot()` 的返回值可直接传）；省略 `actual` 时截当前全屏。
- 返回值 `SimilarityResult`：`ssim_worst`（**主判据**：SSIM 图里最差 `fraction` 区域均值）、
  `ssim_mean`（物体区整体 SSIM）、`iou`（轮廓 IoU）、`aspect_ref` / `aspect_act` / `aspect_err`、
  `size_ref` / `size_act` / `size_match` / `resized` / `normalized`。
- `normalize=True`：先裁物体轮廓、等比缩放进 `canvas` 画布并居中——画布大小、物体位置不同的
  白底渲染图可比；`False`（默认）直接按像素比，尺寸不同时把 `actual` 缩放到 `reference` 尺寸并
  在结果里标 `resized=True`。
- 为什么用 SSIM 而不是 `find_image` 分数：模板匹配会平移去找最像的位置，整幅图当模板时
  大面积一致会稀释局部差异（实测删掉整条引脚仍有 0.91）；SSIM 取最差 5% 区域后能降到
  0.47。整体 SSIM 同样会被稀释（删引脚后整体仍有 0.97）。
- 有关卡阈值时用断言版：`page.assert_image_similar(expected, actual=None, threshold=0.50, measure="worst")`，
  反向 `page.assert_not_image_similar(...)`；失败文案带 worst/mean SSIM、IoU、长宽比偏差、两边尺寸。
  默认 0.50 是粗比对门槛，光照可控的截图基线建议 0.90+。
- 出图：`ssim_heatmap(...)` 返回 JET 配色的 BGR 热力图（蓝=差异大），`to_png_bytes(...)` 转 PNG
  字节，可直接 `allure.attach`。

### 依赖分工

- 框架本体（`just-go`）声明了 playwright / pytest 生态之外的运行依赖：loguru、allure-python-commons、requests、faker
- 测试项目依赖由项目 `Pipfile` 决定：`just-go init` 自动生成并安装
- 系统级工具（浏览器、allure、ffmpeg）由 `just-go install` 管理，与虚拟环境解耦

---

## 常见问题

**录屏没有产出 / 提示 ffmpeg 未安装？**
先确认 `config.record.mode`：
- `page`（默认）：不需要系统 ffmpeg，需要 Playwright 自带的编码器——`just-go install playwright`
  （会顺带执行 `playwright install ffmpeg`）。报 `Video rendering requires ffmpeg binary`
  就是这个缺了。
- `desktop`：`just-go install ffmpeg`。装到 `~/.just-go/ffmpeg` 后立即被识别，无需重开终端。

**并行（`-n`）下录屏呢？**
`page` 模式可并行，每个标签页/弹窗各一段视频；`desktop` 模式不行，按
`config.record.on_desktop_parallel`（`warn` / `off` / `error`）处理，详见「并行执行」一节。

**只看到失败用例的视频，通过的没有？**
默认 `config.record.attach_on = failure`：**非通过就附加**——断言失败、setup 报错、teardown 报错都会附，
只有真正 passed 的用例跳过。改成 `always` 后每条用例都附视频（报告会变大），
也可用 `--record-attach=always` 临时覆盖。

**并行时页面按窄屏布局渲染、用例随机失败？**
Windows 并行跑会把多个浏览器窗口级联摆放，最大化窗口的实际像素宽度会缩水。
用 `config.run.window_size` / `config.run.viewport` 固定尺寸（如都填 `1920x1080`），
让每次运行的渲染结果一致。

**日志出现「ffmpeg 在录制期间已自行退出」？**
ffmpeg 进程还没等到 `stop()` 就先退出了（被系统/其他程序结束、抓屏设备被占用等），该条用例的录屏不完整。
日志后面会带上 ffmpeg stderr 的最后一行，那才是真实原因；修复后正常情况不会再出现
`停止录屏时出错: [Errno 22] Invalid argument`。
`cache/temp/` 下遗留的 mp4 若 `ffprobe` 报 `moov atom not found`，说明是未封口的旧文件（旧版本残留），可直接删除。

**Allure 报告没生成？**
`just-go install allure`（需要 Java）。即使未装，Allure 原始结果仍保留在 `cache/report/`，装好后可手动生成。

**浏览器起不来 / Playwright 报错？**
`just-go install playwright`；若配了 `framework.browser_path`，确认该路径存在。
报 `Playwright Sync API inside the asyncio loop` 时，检查是否有插件或 `sitecustomize` 提前起了事件循环，
框架会在日志里打印检测到的 loop 与活动任务。

**用例收集数量为 0？**
`just-go init` 生成的是空白骨架，填充前 0 条属正常。确认用例函数以 `test_` 开头、位于 `cases/` 下。

**用例被自动跳过？**
两个原因：`tag/<模块>.csv` 的 `跳过原因` 列填了内容；或已启用 tag 但该用例没有登记记录（日志会告警）。

**`--tag` 筛选不生效？**
确认 `tag/` 目录存在且 CSV 路径与用例目录对应（`cases/login_manage/` → `tag/login_manage.csv`），
用例ID 与函数名中数字一致。表达式支持 `and` / `or` / 括号，不区分大小写。

**`--env prod` 报"被测地址为空"？**
`setup_env()` 里该环境的值为空字符串。填上地址，或只使用已配置的环境。

**`--tag` 表达式写错会怎样？**
畸形表达式（括号不配对、`L1 and and L2`）会被判为不匹配并跳过全部用例，不会挂住进程。

**用例名报 `CaseError`？**
框架要求方法名包含用例文件名（`test_login_2346.py` 里只能有 `test_login_2346`）。
一个文件放一条用例，多写就复制新文件。

**想直接用 pytest 而不是 `just-go run`？**
可以。项目根 `conftest.py` 已声明 `pytest_plugins = ["just_go._internal.plugin"]`，直接 `pytest` 效果相同。

**导入 just_go 报 `SoftwareNotInstallError`？**
项目虚拟环境未创建或依赖不全：在项目目录执行 `pipenv install`，或重新 `just-go init`。

**能同时跑 GUI 和 API 用例吗？**
可以。`init "demo[all]"` 生成同一项目下的两套；API 用例不请求 `page` fixture，不会启动浏览器。
