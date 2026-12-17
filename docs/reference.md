# 参考手册

面向「已经能跑起来，想查清楚某个细节」的读者：命令与参数、配置项全表、目录结构、
并行与录屏的边界、常见问题排错。第一次上手请看 [README](../README.md)，
版本变化见 [CHANGELOG](../CHANGELOG.md)。

> 本文所有配置项名、命令参数与方法名都与当前实现一致；`CONFIG_SPEC` 与
> `just_go/configs/config.ini` 由单元测试保证一一对应，新增项漏登记会直接失败。

---

## 目录

- [命令一览](#命令一览)
- [并行执行](#并行执行pytest-xdist)
- [录屏](#录屏)
- [配置系统](#配置系统)
- [配置项全表](#配置项全表)
- [环境变量与 conftest](#环境变量与-conftest)
- [生成的目录结构](#生成的目录结构)
- [内置断言清单](#内置断言清单)
- [环境要求与依赖分工](#环境要求与依赖分工)
- [常见问题](#常见问题)

---

## 命令一览

| 命令 | 作用 |
| --- | --- |
| `just-go install [playwright\|allure\|record\|all]` | 安装系统级工具（默认 `all`，依次装 playwright / allure / record）。录屏依赖只有 `record` 一个入口 |
| `just-go init <目录[类型]>` | 新建测试项目骨架，类型 `gui` / `api` / `all`（默认 `gui`），如 `just-go init "demo[all]"` |
| `just-go add <名称> <路径>` | 注册测试项目（目录须已存在） |
| `just-go list` | 列出已注册项目，路径失效会标 `!!` |
| `just-go remove <名称>` | 取消注册（不删目录） |
| `just-go run <名称\|路径> [pytest参数]` | 执行测试项目，其余参数原样透传 pytest |
| `just-go shell <名称\|路径>` | 进入项目虚拟环境；无虚拟环境时自动创建并安装依赖 |
| `just-go version` / `just-go --version` | 显示版本号 |
| `just-go config [节]` | 查看配置项：类型、阶段、当前值、说明；项目自定义项标 `custom` |

注册表存在 `~/.just-go/projects.json`，写入采用「临时文件 + 原子替换」，写一半崩溃不会留下坏 JSON。

### `just-go install`

| 组件 | 做什么 | 装到哪 |
| --- | --- | --- |
| `playwright` | `playwright install chromium` + `playwright install ffmpeg`（后者是 page 模式录屏的编码器，失败只影响录屏，不影响浏览器） | Playwright 默认位置（`%LOCALAPPDATA%\ms-playwright` 或 `~/.cache/ms-playwright`） |
| `allure` | 下载指定版本（默认 `2.30.0`）；缺 Java 时尝试自动安装（Windows 用 winget 装 Temurin JDK，Linux 用 apt 装 OpenJDK 17） | `~/.just-go/allure/<版本>/` |
| `record` | 一次装齐**两种录屏**的依赖：`playwright install ffmpeg`（page 模式）+ 桌面 ffmpeg（`imageio-ffmpeg`，desktop 模式）。幂等，已就绪的跳过 | 前者在 Playwright 默认位置，后者在 `~/.just-go/ffmpeg/` |

`just-go install allure 2.29.0` 可指定 allure 版本；`record <版本>` 可指定 `imageio-ffmpeg`
版本。`all` 依次装 playwright / allure / record。

> **录屏只有一条命令：`just-go install record`。**
> `page` 模式和 `desktop` 模式的 ffmpeg **不是同一份**——`page` 由 Playwright 自己调用它
> 自带的编码器（`ms-playwright/ffmpeg-<revision>/`），`desktop` 用 `~/.just-go/ffmpeg`。
> 早先它们分成两个组件，只装其中一个时对应的录屏模式依然不可用，很难察觉；现在合并成
> `record`，一次装齐。
>
> 这个编码器由**跑测试的那个解释器**的 Playwright 版本决定 revision。在项目目录下执行
> `just-go install record` 时，`page` 那份会自动用项目虚拟环境的解释器安装；也可以手动
> `pipenv run python -m playwright install ffmpeg`。桌面 ffmpeg 是用户级共享目录，与解释器无关。

### `just-go run`

| 参数 | 说明 |
| --- | --- |
| `--output <目录>` | 产物输出根，按 `输出根/项目名` 分子目录；默认在项目根下 |
| `-n <N>` / `--parallel <N>` | 并行 worker 数，`0` = 不并行；不传时用 `config.run.parallel` |
| `--dist <load\|loadfile>` | 并行分配方式；不传时用 `config.run.parallel_dist` |
| `--env <名称>` | 运行环境，配合 `setup_env()` 切换被测地址 |
| `--tag <表达式>` | 按 tag 表达式筛选，支持 `and` / `or` / 括号 |
| `--record=yes\|no` | 录屏开关；不传时用 `config.record.enabled` |
| `--record-attach=failure\|always` | 录屏附件时机；不传时用 `config.record.attach_on` |
| `--report-single-mode=yes\|no` | `yes` 单文件 HTML（默认）/ `no` 目录模式；不传时用 `config.report.single_mode` |
| `--reruns=<n>` / `--reruns-delay=<s>` | 失败重试次数与间隔 |
| `--collect-only` | 只收集不执行 |

`-n` 与 `--parallel` 等价，`-n4`（无空格）也支持。`--parallel` 是 `run` 自己的选项，
`-n` / `--numprocesses` / `--dist` 也可直接写在透传参数里，两种写法都能用。
`-n` 属于 `run`；写进 `just-go shell <项目> -n 6` 会得到用法提示。

**0.4.5 起**，`just-go run <项目>` 在任意目录执行都会正确读取**该项目的** `config.ini`
（`run.parallel`、`window_size`、`viewport`、`record.*` 等全部项目级配置）。此前配置在
导入时按当前工作目录固化，从别的目录运行时项目 config.ini 会被静默忽略，
表现为「明明配了 `parallel` 却一直串行」。

执行环境解析顺序：项目根有 `Pipfile` 且 `pipenv --venv` 可用 → 用项目独立虚拟环境
（`pipenv run python -m pytest`）；否则用当前解释器。设 `JUSTGO_SKIP_PROJECT_VENV=1` 强制用当前环境。
探测时固定带 `PIPENV_IGNORE_VIRTUALENVS=1`：当前 shell 激活了**别的项目**的虚拟环境时，
pipenv 会直接把那个环境报成「本项目已有环境」，于是用错解释器、报 `No module named pytest`。
并行前的 xdist 检查用的是**实际执行 pytest 的解释器**，因此 CLI 与项目环境不同也不会误报。

**0.4.8 起** `run.parallel` 与 `--tag` 可以一起用：并行时每个 worker 自己加载 tag 数据并在
收集阶段筛选，`--tag <用例ID>` 只会执行命中的用例（此前会跑全部）。

显式要求并行但项目没装 `pytest-xdist` 时，CLI 会直接提示安装命令，而不是让 pytest 报
`unrecognized arguments: -n`。

---

## 并行执行（pytest-xdist）

```bash
just-go run myproj -n 4                    # 4 个 worker
just-go run myproj --record=yes -n 4       # 并行 + 录屏
just-go run myproj -n 4 --dist loadfile    # 按文件分配
```

或写进项目 `config.ini`（命令行优先）：

```ini
[run]
parallel = 4
parallel_dist = load
```

### 框架做了什么

并行时同一份产物目录会被多个进程同时读写，框架已按 worker 隔离，项目侧不需要写任何代码：

| 资源 | 处理方式 |
| --- | --- |
| allure 原始结果 | 每个 worker 写 `cache/report/gwN/`；worker 退出时把文件并回 `cache/report/`，**报告只由主进程生成一份**（xdist 下 worker 全部先退出、主进程最后收尾，此时结果已齐全） |
| 日志文件 | 文件名带 worker 标识：`<时间>-gw0.log`，串行时为 `<时间>.log` |
| 页面录制 | 每个 worker 输出到 `cache/temp/video/gwN/`，互不干扰 |
| tag 数据加载 | **每个 worker 各自加载**（xdist 的收集与 tag 筛选都在 worker 进程里执行，只给主进程加载会让并行时 `--tag` 与 `跳过原因` 全部失效） |

> 为什么不是「谁最后收尾谁生成报告」：各 worker 退出时刻只差几毫秒，跨进程判定要么拖到超时、
> 要么产出两份（一份残缺、一份完整）。实测 4 worker 时主进程最后收尾是稳定行为。

### 分配方式怎么选

| `--dist` | 含义 | 适用 |
| --- | --- | --- |
| `load`（默认） | 按用例分发，谁闲谁领下一条 | 用例耗时差异大，追求整体最快 |
| `loadfile` | 同一文件的用例分给同一 worker | 用例之间有共享前置（同文件共用一个登录/初始化） |

`load` 会把同一文件里的用例拆到不同 worker；如果它们依赖同一个 session 级 fixture，改用 `loadfile`。

### 与录屏的关系

- `page` 模式（默认）：并行安全，每个 worker 各录各的，报告里按用例挂多段视频。
- `desktop` 模式：抓整屏 + 单进程，并行会互相覆盖，按 `config.record.on_desktop_parallel` 处理。

### 项目侧仍需自己处理的情况

框架只管产物与录屏，**业务层面的共享资源**要项目自己隔离，最常见的是登录态：

```python
# conftest.py（模块级执行，任何 fixture 之前生效）
import os
from just_go.config import config

_worker = os.environ.get("PYTEST_XDIST_WORKER")
if _worker:
    config.run.storage_state = f"cache/state/state-{_worker}.json"
```

多个 worker 共用一份 `storage_state` 时，任一方刷新 token 都会让其他人手上那份失效；
让每个 worker 各自登录一次（各拿一份独立会话）最稳。同理，项目里自建的临时文件、
固定命名的下载目录也要按 worker 加后缀。

---

## 录屏

### 两种模式

| `config.record.mode` | 录制方式 | 内容范围 | 并行 | 依赖 |
| --- | --- | --- | --- | --- |
| `page`（默认） | Playwright 在 `new_context` 上开 `record_video_dir` | 页面内容 | ✅ 安全 | Playwright 自带 ffmpeg 编码器（`just-go install record`） |
| `desktop` | ffmpeg 抓整个桌面 | 整屏（含浏览器边框、系统弹窗） | ❌ 仅单进程 | 桌面 ffmpeg（`just-go install record`） |

两种依赖互不通用，`just-go install record` 一次装齐。
`page` 模式的编码器缺失时会在**开跑前**直接报错（`SoftwareNotInstallError`），不会让用例
逐条挂在 setup 阶段。

`page` 模式下**每个标签页 / 每个弹窗各录一段**：`target=_blank` 链接、`window.open`、
`context.new_page()` 都覆盖。多段视频在报告里分别命名为 `Test Record`、`Test Record (page 2)`…

### 相关配置

| 配置项 | 默认 | 说明 |
| --- | --- | --- |
| `record.enabled` | `false` | 开关；`pytest.ini` 的 `--record=yes` 优先（模板默认开启） |
| `record.mode` | `page` | `page` / `desktop` |
| `record.video_size` | `1280x720` | 仅 page 模式：录制分辨率，留空按窗口实际大小 |
| `record.framerate` | `10` | 仅 desktop 模式：抓屏帧率 |
| `record.out_type` | `mp4` | 仅 desktop 模式：输出格式 `mp4` / `webm` |
| `record.attach_on` | `failure` | 附件时机，见下 |
| `record.on_desktop_parallel` | `warn` | desktop + 并行时的策略，见下 |

### 附件时机：`failure` 到底是什么

`failure` 指**非通过就附加**，而不是只看断言失败：

| 用例结果 | `failure`（默认） | `always` |
| --- | --- | --- |
| 通过 | 不附加（文件仍会删除，不占磁盘） | 附加 |
| 断言失败（call） | 附加 | 附加 |
| setup 报错（fixture / 登录失败） | 附加（用例拿到过 page 才有录制） | 附加 |
| teardown 报错 | 附加 | 附加 |

命令行覆盖：`just-go run demo --record-attach=always`。

> 为什么需要汇总三个阶段：pytest 的 teardown 报告里 `passed` 只代表「teardown 这段没抛异常」，
> 用例本身失败时它依然是 `True`，只看它会漏掉所有断言失败的用例。

### desktop 模式遇到并行

| `record.on_desktop_parallel` | 行为 |
| --- | --- |
| `warn`（默认） | 照常录，日志告警「多个 worker 会同时抓同一块屏」 |
| `off` | 自动关闭录屏，日志说明原因 |
| `error` | 关闭录屏并打出原因与三条改法，**用例继续执行**（不会让整轮以崩溃收场） |

> `error` 不是「中止整套用例」。在 `pytest_configure` 里直接抛异常会被 xdist 包成
> `INTERNALERROR: KeyError: <WorkerController>`，用户看不到真正原因；在 worker 里
> `pytest.exit` 又会让 worker 崩溃（`worker 'gw0' crashed`）。所以框架记录下这条错误，
> 在收集完成时关闭录屏、用 `logger.error` 打出完整原因，然后照常跑用例。

---

## 配置系统

### 两个阶段

| 阶段 | 含义 | 在哪里改 | 何时生效 |
| --- | --- | --- | --- |
| **startup** | 导入时被算成模块级常量或决定进程级状态 | 必须写 `<项目根>/config.ini` | 改完**重启进程** |
| **runtime** | 每次使用现读 `config.<节>.<项>` | `config.ini` 或 `conftest.py` / 用例赋值 | **下一次调用** |

典型 startup 项：产物目录（`log_path`/`report_path`/`cache_path`）、工具路径
（`browser_path`/`allure_path`/`ffmpeg_path`）、`log.*`（sink 在导入时建好）、
`record.enabled`、`report.single_mode`、`run.parallel`。

在 conftest 里给 startup 项赋值**只改缓存、常量不重算**，框架会在会话开始打一条警告
（带项名与当前值），提示改写 `config.ini`。

`config.run.*` 是 runtime 项，但只在**用例启动浏览器时**读取，所以等价于「下一个用例起生效」，
已经打开的浏览器不会中途重建。

### 三层来源与优先级

```
显式函数参数  >  conftest.py / 用例里的赋值  >  <项目根>/config.ini  >  框架默认 config.ini
```

（"代码内缺省值"只在前三层都没有时兜底，`CONFIG_SPEC` 里登记的就是它。）

### 项目级 `config.ini`

`just-go init` **不生成**这个文件——多数项目用不上。需要时自建，只写要改的项：

```ini
[framework]
browser_path = C:\Program Files\Google\Chrome\Application\chrome.exe

[run]
parallel = 4
window_size = 1920x1080
viewport = 1920x1080

[record]
mode = page
attach_on = failure

[image]
threshold = 0.90
```

路径里可以用 `%VAR%` / `$VAR` 展开（如 `%LOCALAPPDATA%\Google\Chrome\...`），两种写法在
Windows 与 Linux 都能用；写成字面量的 `%`（如「覆盖率 90%」）也不会报错。数字项留空等价于 0，
行内注释（前置空白的 `#` / `;`）会被剥离。

里面的路径都是机器相关的，团队各不相同，适合每台机器放一份并加进 `.gitignore`。

### 自定义业务配置

项目自己的配置可以写进同一个文件，框架会把未登记的节/项标成 `custom` 并原样返回字符串：

```ini
[project]
default_user = admin
order_timeout = 30
```

```python
from just_go.config import config

config.project.default_user       # "admin"
int(config.project.order_timeout) # 30（自定义项不做类型转换）
```

### 查看当前值

```bash
just-go config            # 全部
just-go config image      # 只看某一节
```

输出会标明：测试项目根、本次加载了哪个项目的 `config.ini`、每项的 `(类型, 阶段)` 与说明。

---

## 配置项全表

清单来源是 `just_go._internal.settings.CONFIG_SPEC`，与 `just_go/configs/config.ini` 一一对应。

### `[framework]`

| 项 | 类型 | 阶段 | 说明 |
| --- | --- | --- | --- |
| `browser_path` | str | startup | 浏览器可执行文件路径（留空用 Playwright 自带）。配了却不存在时开跑前直接退出，并列出本机探测到的浏览器路径 |
| `log_path` / `report_path` / `cache_path` | str | startup | 产物目录名（默认 `logs` / `reports` / `cache`） |
| `allure_path` | str | startup | 留空自动查找：PATH → `~/.just-go/allure/*/bin`（多版本取最新） |
| `ffmpeg_path` | str | startup | 留空自动查找：PATH → `~/.just-go/ffmpeg` |
| `allure_install_version` | str | startup | `just-go install allure` 未指定版本时安装的版本（默认 `2.30.0`） |
| `report_name` | str | runtime | 报告标题（缺省=被测项目名） |
| `report_language` | str | runtime | 报告语言（默认 `zh`，allure ≥ 2.30 生效） |

路径项填相对路径时基于**框架包目录**解析（兼容旧版内置二进制），填绝对路径直接用。

### `[run]`

| 项 | 类型 | 阶段 | 说明 |
| --- | --- | --- | --- |
| `slow_time` | int | runtime | 操作慢速等待毫秒数（默认 500） |
| `show_browser` | bool | runtime | `True` 显示窗口 / `False` 无头 |
| `browser_type` | str | runtime | `chromium` / `firefox` / `webkit` |
| `window_size` | str | runtime | 固定窗口 `宽x高`（如 `1920x1080`）；留空=最大化窗口 |
| `viewport` | str | runtime | 固定视口 `宽x高`；留空=视口跟随窗口（`no_viewport`） |
| `storage_state` | str | runtime | 登录态文件路径，留空不启用 |
| `parallel` | int | startup | 并行 worker 数，`0` = 不并行（`-n` 优先） |
| `parallel_dist` | str | startup | `load`（按用例）/ `loadfile`（按文件） |

`window_size` 与 `viewport` 解析规则：`1920x1080` 或 `1920 * 1080`；写成 `1920,1080`、
`1920`、`big` 会抛 `ConfigError`（在**用例启动浏览器时**校验，收集阶段不报错）。
两者都填且尺寸不同时，窗口按 `window_size`、渲染按 `viewport`，可能出滚动条，框架会告警。

### `[log]`

| 项 | 类型 | 阶段 | 说明 |
| --- | --- | --- | --- |
| `format` | str | startup | loguru 格式串，`{extra[case]}` 为用例标识 |
| `console_level` / `file_level` | str | startup | 控制台 / 文件级别 |
| `rotation` / `retention` | str | startup | loguru 语法，如 `10 MB` / `7 days` |
| `max_value_len` | int | runtime | 写进日志的单个值最大长度，超出截断 |

### `[image]`

| 项 | 类型 | 说明 |
| --- | --- | --- |
| `similarity` | float | `find_image` 默认相似度门槛（1.0） |
| `retries` / `retry_interval` | int | `find_image` 重试次数与间隔（毫秒） |
| `timeout` / `interval` | float | `wait_image` 最长等待与轮询间隔（秒） |
| `assert_timeout` | float | `assert_image` 默认等待秒数 |
| `grayscale` / `method` | bool / str | 是否转灰度 / 匹配算法（`ccoeff` / `corr` / `sqdiff`） |
| `background` / `canvas` / `padding` | int | 整图比对：轮廓阈值 / 归一化画布边长 / 留白 |
| `fraction` | float | SSIM 最差区域比例（默认 0.05） |
| `threshold` | float | 整图相似度断言门槛（默认 0.50） |

### `[api]` / `[http]` / `[web]`

| 节 | 项 | 说明 |
| --- | --- | --- |
| `api` | `timeout` / `retry_times` | 页面级 `page.api` 的默认超时（秒）与重试次数 |
| `http` | `timeout` / `retry_times` / `retry_delay` | 独立 `Request` 的超时、重试次数与间隔（秒） |
| `web` | `wait_text_timeout` | `wait_for_text` 默认等待毫秒数 |

### `[record]`（详见[录屏](#录屏)）

| 项 | 类型 | 阶段 | 说明 |
| --- | --- | --- | --- |
| `enabled` | bool | startup | 是否录屏（`--record` 优先） |
| `mode` | str | runtime | `page` / `desktop` |
| `on_desktop_parallel` | str | runtime | `warn` / `off` / `error` |
| `framerate` / `out_type` | int / str | runtime | desktop 模式帧率与格式 |
| `video_size` | str | runtime | page 模式分辨率 |
| `attach_on` | str | runtime | `failure`（非通过即附加）/ `always` |

### `[report]`

| 项 | 类型 | 阶段 | 说明 |
| --- | --- | --- | --- |
| `single_mode` | bool | startup | 单文件 HTML（allure ≥ 2.24）；`yes` 单文件，`no` 目录模式 |

> 单文件报告在 allure 2.24–2.29 曾移除 `--single-file`/`--name`/`--lang`，2.30 恢复。
> 框架按实测到的 `allure --version` 决定追加哪些参数，低版本不会报未知选项。

---

## 环境变量与 conftest

| 配置 | 位置 | 说明 |
| --- | --- | --- |
| `setup_env({...})` | 项目 `conftest.py` | 多环境地址映射（**必须改**），写入 `JUSTGO_TEST_BASE_URL` |
| `setup_env(..., case_base_url=...)` | 项目 `conftest.py` | 用例管理平台链接前缀（可选） |
| `config.run.*` | 项目 `conftest.py` | 运行时覆盖，只对本次运行生效 |
| `--env <名称>` | 命令行 | 选择 `setup_env()` 里的环境，默认 `dev` |
| `JUSTGO_ENV` | 环境变量 | 当前环境标识，`--env` 会写入它 |
| `JUSTGO_TEST_BASE_URL` | 环境变量 | 被测地址；**你自己 export 的值优先**，不会被 `--env` 覆盖 |
| `JUSTGO_TEST_CASE_BASE_URL` | 环境变量 | 用例链接前缀，等同 `case_base_url` |
| `JUSTGO_PROJECT_ROOT` / `JUSTGO_PROJECT_NAME` | 环境变量 | 由 `just-go run` 注入，产物与模板图以此为基准 |
| `JUSTGO_OUTPUT_ROOT` | 环境变量 | 等同 `--output` |
| `JUSTGO_SKIP_PROJECT_VENV` | 环境变量 | 非空则跳过项目虚拟环境 |
| `PYTEST_XDIST_WORKER` | 环境变量 | xdist 注入（`gw0`…）；框架据此隔离产物，项目也可据此隔离自己的资源 |

`setup_env()` 在 conftest 导入时执行，那时 pytest 还没解析参数，所以它会先从 `sys.argv`
原样取一次 `--env`；插件随后在 `pytest_configure` 用解析后的值再刷新一次——两条路径都能切对地址。

---

## 生成的目录结构

### GUI（`just-go init demo`）

```
demo/
├─ conftest.py              # 声明框架插件 + 被测地址 + page fixture 包装
├─ pytest.ini               # 收集规则 / 录屏 / 重试 / 报告模式
├─ Pipfile                  # 项目依赖（just-go、pytest、pytest-xdist 等）
├─ .gitignore
├─ README.md                # 本项目说明
├─ cases/
│  ├─ case_base.py          # 用例基类（metaclass=CaseControl 开启命名校验）
│  └─ login/
│     ├─ test_login_1.py
│     └─ test_login_2.py
├─ pages/
│  ├─ __init__.py           # PageExport：页面 + 断言统一出口
│  ├─ base_page.py          # BasePage / AsyncBasePage
│  ├─ asserts/asserts.py    # 断言集合（内置 + 自定义）
│  └─ login_page/
│     ├─ login_page_ele.py  # 只写元素
│     └─ login_page.py      # 只写业务动作
├─ images/                  # 屏幕找图模板图（也可放别处，路径按项目根解析）
└─ tag/login.csv            # 用例登记（可选，删掉则不做筛选）
```

### API（`just-go init "demo[api]"`）

```
demo/
├─ conftest.py / pytest.ini / Pipfile / .gitignore / README.md
├─ apis/
│  ├─ __init__.py           # 统一导出
│  ├─ base.py               # BaseApi，继承框架 Request
│  └─ user_manager_api.py   # 按模块封装接口
├─ cases/
│  ├─ case_base.py
│  └─ api/test_login_1.py
└─ tag/api.csv
```

`[all]` 同时生成两套（`apis/` + `pages/` + 两个 `tag/*.csv`）。生成后会尝试创建项目级 pipenv
虚拟环境并安装依赖；机器上没有 pipenv 时只提示跳过，不影响目录创建。

---

## 内置断言清单

`SyncAssert` / `AsyncAssert` 各 52 个方法（28 个正向 + 24 个反向），两套名字与语义完全一致。
`page.assert_xxx(...)` 由 `PageExport.__getattr__` 转发，`locator` 参数可传 `Element` 或 selector 字符串。
传 selector 字符串依赖断言对象绑定了 page——模板里 `Asserts(self.page)` 已绑定；
自己新建 `Asserts()` 不传 page 时只能传 `Element` / 原生 `Locator`。

| 类别 | 正向方法 |
| --- | --- |
| 数据 | `assert_equal` / `assert_in` / `assert_true` / `assert_false` / `assert_re_check_equal` |
| 可见性 | `assert_visible` / `assert_hidden` / `assert_attached` / `assert_empty` / `assert_count` |
| 文本 | `assert_text` / `assert_text_contains` / `assert_value` / `assert_values` |
| 状态 | `assert_checked` / `assert_enabled` / `assert_disabled` / `assert_editable` / `assert_focused` |
| 属性 | `assert_attribute` / `assert_id` / `assert_class` / `assert_class_contains` |
| 页面 | `assert_url` / `assert_title` |
| 图像 | `assert_image` / `assert_image_similar` |

除 `assert_true` / `assert_false` / `assert_re_check_equal` / `assert_re_check_not_equal` 这 4 个
（它们本身就是或已经包含取反语义）外，其余正向断言都有对应的 `assert_not_xxx` 反向方法。
反向断言同样是 `SyncAssert` / `AsyncAssert` 上的**真实方法定义**，IDE 有补全、跳转与参数提示。

`assert_hidden` 的语义是「不存在**或**不可见」；只想断言「存在但不可见」用 `assert_not_visible`；
想断言「从 DOM 彻底消失」用 `assert_not_attached`。

数据断言不会等待；UI 断言全部走 Playwright 的自动等待重试——**不要自己取文本再比较**。

---

## 环境要求与依赖分工

- **Python** 3.10+
- **平台** Windows / Linux（desktop 录屏在 Linux 需 X11）
- **浏览器 / Allure / ffmpeg** 由 `just-go install` 管到用户目录（`~/.just-go`），
  与虚拟环境解耦，所有项目共用。注意 page 模式录屏的 Playwright 编码器装在各机器的
  `ms-playwright/ffmpeg-<revision>/`（不进项目依赖），**换一台机器要重新 `just-go install record`**
- **Allure 报告**需要 Java；`just-go install allure` 会尝试自动装 JDK
  （Windows 走 winget 装 Temurin JDK，Linux 走 apt 装 OpenJDK 17），失败时给出手动指引
- **图像识别**为可选依赖：`pipenv install "just-go[image]"`
  （numpy / opencv-python-headless / pillow / mss）

### 三方分工

| 层 | 内容 | 谁安装 |
| --- | --- | --- |
| 框架本体 | `just-go` 及其运行依赖：playwright、pytest、loguru、allure-python-commons、requests、faker、pipenv | `pip install just-go` |
| 测试项目 | 项目自己的第三方包 + `pytest-xdist` 等 | 项目 `Pipfile`，由 `just-go init` 生成并安装 |
| 系统工具 | Chromium、allure、桌面录屏 ffmpeg、Playwright 录屏编码器 | `just-go install`；前三个装到 `~/.just-go`，最后一项装到 `ms-playwright/` |

### 找图与整图比对

| 能力 | 入口 | 位置敏感 | 适用 |
| --- | --- | --- | --- |
| 模板匹配找图 | `find_image` / `wait_image` / `assert_image` | 是（在画面里平移搜索） | 点按钮、查状态栏、验证图标出现 |
| 整图相似度 | `compare_image` / `assert_image_similar` | 否（逐像素比结构） | 渲染结果、截图基线、整页回归 |

`compare_image(reference, actual=None, normalize=False, fraction=0.05, background=240, canvas=900, padding=20)`：

- 主判据是 `ssim_worst`：SSIM 图里最差 `fraction`（默认 5%）区域的均值。整体 SSIM 会被
  大面积一致稀释——实测删掉一处结构后整体仍有 0.97，最差区域已降到 0.47。
- `normalize=True` 先裁物体轮廓、等比缩放进 `canvas` 画布并居中，适合画布大小/位置不同的
  白底渲染图；`False` 时尺寸不同会把 `actual` 缩放到 `reference` 尺寸并标 `resized=True`。
- 输入支持路径 / `PIL.Image` / numpy 图像 / PNG·JPEG 字节（`locator.screenshot()`
  的返回值可直接传）；省略 `actual` 时截当前全屏。
- 断言版：`page.assert_image_similar(expected, actual=None, threshold=0.50, measure="worst")`，
  失败文案带 worst/mean SSIM、IoU、长宽比偏差与两边尺寸；差异区域可用 `ssim_heatmap(...)`
  出热力图（JET 配色，蓝=差异大）。
- 默认门槛 0.50 是粗比对；光照可控的截图基线建议 0.90+。

---

## 常见问题

**用例名报 `CaseError`？**
框架校验的是「方法名必须包含所在文件名」：`test_login_2346.py` 里只能是 `test_login_2346`。
一个文件放一条用例，多写请复制新文件。

这个校验由 `CaseBase` 的 `metaclass=CaseControl` 在**类定义时**执行，只对继承 `CaseBase`
的用例类生效；不继承基类的普通函数式用例不受约束。`cases/case_base.py`（基类文件）本身不校验。
校验失败会在**收集阶段**直接报错中断，不会等到运行时。

**用例收集数量为 0？**
确认用例函数以 `test_` 开头、位于 `testpaths`（模板为 `cases`）下；如果启用了 tag，
未在 CSV 登记的用例会被跳过并告警。

**用例被自动跳过？**
两种原因：`tag/<模块>.csv` 的 `跳过原因` 有内容；或已启用 tag 但该用例没有登记记录。

**`--tag` 筛选不生效？**
`tag/` 下的 CSV 路径要和用例目录对应：`cases/login_manage/` → `tag/login_manage.csv`
（平铺，不是 `tag/login_manage/xxx.csv`）。`just-go run` 的工作目录是项目根，
`ROOTDIR` 以它为准，路径对不上时框架会警告「未配置 tag 数据，将执行全部用例」。

**`--tag` 表达式写错会怎样？**
畸形表达式（括号不配对、`L1 and and L2`、缺操作数）会被判为不匹配并跳过全部用例，
不会挂住进程——求值前先做结构校验。

**并行时页面按窄屏布局渲染、用例随机失败？**
Windows 并行跑会把多个浏览器窗口级联摆放，最大化窗口的实际像素宽度会缩水。
用 `config.run.window_size` / `config.run.viewport` 固定尺寸（如都填 `1920x1080`），
让每次运行的渲染结果一致。

**并行时录屏／报告串了？**
`page` 模式录屏并行安全；若看到两份报告或缺失结果，先确认用的是 0.4.1 及以上版本
（早期版本每个进程各生成一份报告）。日志文件带 `-gwN` 后缀属正常。

**只看到失败用例的视频，通过的没有？**
默认 `config.record.attach_on = failure`：**非通过就附加**——断言失败、setup 报错、
teardown 报错都会附，只有真正 passed 的跳过。改 `always` 后每条用例都附，可用
`--record-attach=always` 临时覆盖。

**录屏没有产出？**
先确认 `config.record.mode`：
- `page`：不需要系统 ffmpeg，需要 Playwright 自带编码器。0.4.2 起缺失时会在开跑前直接报
  `SoftwareNotInstallError` 并给出安装命令；修复走 `just-go install record`。
  旧版本没有预检，会在每条用例的 `new_page()` 报 `Video rendering requires ffmpeg binary`。
- `desktop`：`just-go install record`（桌面 ffmpeg 装到 `~/.just-go/ffmpeg` 后立即识别，无需重开终端）。

**换机器后出现 `Video rendering requires ffmpeg binary`？**
page 模式的编码器是按机器装的（在 `ms-playwright/ffmpeg-<revision>/` 下），不进项目依赖，
新机器上不会自动就有。补装：

```bash
just-go install record                                    # 推荐
# 或只装 page 模式需要的那一份（必须用跑测试的解释器）
pipenv run python -m playwright install ffmpeg
```

只临时看结果、不要录屏，可以加 `--record=no` 或去掉 `pytest.ini` 里的 `--record=yes`。

**日志出现「ffmpeg 在录制期间已自行退出」？**
ffmpeg 还没等到 `stop()` 就先退出了（被系统结束、抓屏设备被占用等），该条用例录屏不完整；
日志会带上 ffmpeg stderr 的最后一行。旧版本残留的未封口 mp4 用 `ffprobe` 会报
`moov atom not found`，可直接删除。

**Allure 报告没生成？**
`just-go install allure`（需要 Java）。即使没装，allure 原始结果仍保留在 `cache/report/`，
装好后可手动生成。

**浏览器起不来 / Playwright 报错？**
`just-go install playwright`；配了 `framework.browser_path` 时确认该路径存在。
**0.4.4 起**，`browser_path` 会在开跑前预检：配了却不存在时直接以退出码 4 终止，
并列出本机探测到的 Chrome/Edge 路径，不再等到每条用例 setup 时才报
`executable doesn't exist`（一条用例一次、整批跑完才停）。留空表示用 Playwright 自带浏览器。
预检与真正 launch 使用同一套 `~` / `%VAR%` 展开（0.4.8 起），
不会出现「预检通过、用例里仍报路径不存在」。
报 `Playwright Sync API inside the asyncio loop` 说明有插件或 `sitecustomize` 提前起了事件循环，
框架会在日志里打印检测到的 loop 与活动任务。**0.4.2 起**，浏览器启动阶段自身失败（launch /
new_context / new_page 抛异常）也会被彻底收尾，不再把 driver 的事件循环留给下一条用例——
所以现在整批用例会稳定报同一个真实原因，而不是第一条报根因、后面全变成 asyncio loop 错误。

**`--env prod` 报「被测地址为空」？**
`setup_env()` 里该环境的值是空字符串，填上地址或只用已配置的环境。

**`just-go run` 用的哪个 Python？**
项目根有 `Pipfile` 且环境已创建时用项目虚拟环境（`pipenv run python -m pytest`），
否则用当前解释器。想看实际用的环境：`just-go shell demo` 进入后执行 `which python`。

**想直接用 pytest 而不是 `just-go run`？**
可以。项目 `conftest.py` 已声明 `pytest_plugins = ["just_go._internal.plugin"]`，
在项目根直接 `pytest` 效果相同（显式传 `-p just_go._internal.plugin` 也不冲突）。
