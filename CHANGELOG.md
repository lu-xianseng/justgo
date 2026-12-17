# 更新日志

本项目遵循 [Semantic Versioning](https://semver.org/lang/zh-CN/)。
版本号递增规则：修复 `x.y.patch+1`，新功能 `x.minor+1`，不兼容变更 `major+1`。

## [0.4.8] - 2026-12-17

### 修复
- **并行执行时 tag 机制整体失效（`--tag` 不生效、`跳过原因` 被忽略、报告缺等级/分类）**：
  `pytest_sessionstart` 在 worker 里直接 return，前提是「主进程已完成收集」。实际
  xdist 的收集与 `pytest_collection_modifyitems` 都在 **worker** 里执行，主进程不进
  该 hook，于是 worker 的 tag 缓存恒为空，并行时全部用例照跑。表现为「配了
  `parallel` 再 `--tag 用例ID`，本该只跑 1 条，实际跑全部」。现在每个进程都加载
  tag CSV（体积很小），并在每次会话开始时清空缓存。
- **`config.ini` 里写 `%VAR%` 会让整个 CLI 崩溃**：默认 `ConfigParser` 带插值器，
  `browser_path = %LOCALAPPDATA%\...`、`report_name = 覆盖率 90%` 都会在读文件时抛
  `InterpolationSyntaxError`，连 `just-go -h` 都起不来（0.4.6 的 `_expand_env` 根本
  走不到）。改为 `interpolation=None`，`%VAR%` 由框架自己展开。
- **数字配置项留空或带行内注释会让进程起不来**：`parallel =` / `parallel = 6 ; 并行数`
  原本直接 `ValueError`。现在数字项留空按 0 处理，并剥离行内注释（仅前置空白的
  `#` / `;`，`a;b` 与 URL 片段不受影响）；非法值报带节/项名的 `ConfigError`。
- **`browser_path` 预检通过、真正 launch 却仍失败**：预检展开 `%VAR%` / `~`，
  `_page_setup` 却把配置原文塞进 `executable_path`，于是「预检 OK → 每条用例
  setup 各报一次 executable doesn't exist」。两处改用同一个 `_resolve_browser_path()`。
- **当前 shell 激活了别的项目虚拟环境时，`just-go run` 用错解释器**：
  `pipenv --venv` 在 `VIRTUAL_ENV` 存在时会直接返回那个环境，而探测时没带
  `PIPENV_IGNORE_VIRTUALENVS`（`cmd_run` 是探测之后才设的）。结果是打印「使用项目
  虚拟环境：<别的项目>」并报 `No module named pytest`。探测统一带 IGNORE 标志。
- **切标签页后子页面对象仍操作旧标签页**：`switch_to_latest_tab()` 只改
  `PageExport.page`，`page.login_page.xxx` 仍绑在旧页上（元素动作静默落在旧标签页）。
  新增 `switch_to_page()` 统一切换并改绑子页面对象，模板的两个切换方法都走它。
- **`page.api` 的自定义配置在切标签时被冲掉 / `wait_auth` 永远等不到**：
  `ensure_api` 用 `_auth_context` 判断是否重建，而手工构造的 `APIRequest` 该字段恒为
  None，于是每次切标签都把自定义 `base_url`/headers 换掉；`refresh_api` 与懒创建
  调 `bind_auth` 时漏传 `page=`，`wait_auth` 只能 sleep（同步 Playwright 不派发
  事件），必然返回 False。改为记录本对象的绑定关系，并统一传 `page=`。
- **`intercept_response` 的监听泄漏**：注册在旧 page、`finally` 却从重新读取的
  `obj.page` 上移除；被测方法一旦切标签，旧标签页的 `response` 监听永久残留。
- **链式 Element 丢失定位条件**：`page.iframe.nth(1)` 的 `selector` 仍是
  `iframe.list`，`switch_to_frame()` 会进第一个 iframe。现在从原生 Locator 取完整
  表达式（`iframe.list >> nth=1`）。
- **断言传选择器字符串直接报 `Unsupported type: <class 'str'>`**：文档承诺
  `page.assert_visible("#login-btn")` 可用，但 `expect()` 没有字符串分支。现在
  `SyncAssert` / `AsyncAssert` 可绑定 page 并把字符串转成 Locator（模板 `Asserts`
  已改为传 page）。
- **`Request.set_proxy(https=...)` 会清空整个 proxies**：只传 https 时走 else 分支把
  代理清空，请求绕过代理直连；现在保留已有配置，两者都不传才表示清空。
- **`resp.headers` 大小写敏感**：Playwright 返回全小写键，
  `resp.headers["Content-Type"]` 会 KeyError；改为大小写不敏感映射。
- **`params` 传二元组序列时被静默丢弃**：Playwright 的 `params=` 只认 dict/str，
  `[("a","1"),("a","2")]` 这种 requests 写法一个参数都不发。改为框架自己拼查询串。
- **鉴权头按 `startswith` 判同源**：`base=http://10.1.1.1` 时 `http://10.1.1.10` 也会
  命中，别的服务的 token 被抓进本服务请求。改为比较 scheme+host+port。
- **`config.api.timeout` / `retry_times` 构造时读死**：运行时项在用例里改完不生效。
  未显式指定时每次请求现读配置。
- **极小的正超时被截成 0**：`timeout=0.0005` 经 `int()` 变 0，在 Playwright 里表示
  「不超时」，语义完全反了；现在向上取整到 1ms。
- **`just-go shell` 在没装 pipenv 时 `TypeError` 崩溃**：重构时删掉了检查，
  `subprocess.call([None, ...])` 直接抛错。现在给出安装命令后退出。
- **`just-go install` 永远返回 0**：组件全部失败也打印「安装检查完成」。现在任一
  组件失败即返回 1。
- **`-n auto` 不被支持**：`auto` / `logical` 是 xdist 原生写法，CLI 原本报「必须是
  整数」；`is_parallel()` 也识别不了。两处已支持。
- **未装 `allure-pytest` 时启用 tag 的项目收集阶段 `INTERNALERROR`**：
  `allure.severity()` 此时返回普通函数，`item.add_marker(函数)` 抛 `ValueError`。
  现在只添加真正的 pytest Marker，缺失时静默跳过。
- **重载配置时旧项目的自定义节残留**：从含 `[custom]` 的目录切到别的项目后，
  `config.has_section("custom")` 仍为 True。
- **`pathlib.Path` 上传路径未脱敏**：同一份文件传 `Path` 会在日志里打全路径，传
  `str` 只显示文件名。
- **`CaseControl` 基类豁免按整条模块路径做子串判断**：`cases/base_case/test_login_1.py`
  的命名校验被整个跳过。改为只看文件名。

### 测试
- 新增 36 项回归测试，覆盖上述每一条：并行下的 tag 加载与 `--tag` 筛选、`%VAR%` /
  留空 / 行内注释解析、预检与 launch 路径一致、venv 探测、切标签改绑与监听移除、
  链式 selector、断言字符串 locator、代理/响应头/params/同源/超时、`install`
  退出码、`CaseControl` 文件名判断等。

## [0.4.7] - 2026-12-17

### 修复
- **从非项目目录运行 `just-go run <项目> -n N` 仍误报「未安装 pytest-xdist」**：
  0.4.5 已把检测改用「实际跑 pytest 的解释器」，但漏了一个前提——解释器是
  `pipenv run python` 时，**pipenv 按当前工作目录找 Pipfile**。在项目目录外执行
  时它找不到项目的 Pipfile，会转而新建一个空的虚拟环境（并在用户目录留下
  垃圾 `Pipfile`），从那个空环境 `import xdist` 自然失败。
  表现为：`cd` 进项目目录能并行，在别处就报缺 xdist。
  现在探测时传入 `cwd=项目根` 与同一份环境变量；顺带清掉了 `cmd_run` 里一段
  编辑残留的死代码（重复的 `subprocess.run`）。

## [0.4.6] - 2026-12-17

### 修复
- **`browser_path` 的 `%VAR%` 展开在 Linux/macOS 上不生效**：`os.path.expandvars`
  是平台相关的——Windows 认 `%VAR%`，POSIX 只认 `$VAR`。0.4.4 起文档承诺支持
  `%VAR%`，但在 Linux 上写的 `%LOCALAPPDATA%\...` 会被当成字面量，预检直接报
  「配置的浏览器不存在」。现在框架自己补一次 `%VAR%` 展开，两种写法在两种平台
  都可用；变量不存在时保持原样，不会展开成空串拼出错误路径。
  同时修正了对应的单元测试：原用例用 Windows 反斜杠拼接路径，在 POSIX 上
  必然失败（CI 的 ubuntu 任务因此红），改用 `os.sep`。

## [0.4.5] - 2026-12-17

### 修复
- **在任意目录执行 `just-go run <项目>` 时读不到项目 config.ini**：配置在 import
  时就按「当前工作目录」固化（`ROOTDIR` / `CONFIG_SPEC` 全部值），而 `just-go run`
  支持在任意目录执行、按注册表解析项目根——解析出真正的项目根时配置早已定型，
  于是项目 `config.ini` 被静默忽略，`run.parallel` 用框架默认值 0，表现为
  **「配了并行却一直串行」**；同样受影响的还有 `run.window_size` / `run.viewport`、
  `record.*`、`report.single_mode` 等全部项目级配置。
  现在 `cmd_run` 解析出项目根后调用 `reload_config_for_project()` 重读配置。
  该函数**就地更新**现有配置对象（不换新实例），因为各模块都是
  `from ... import config` 绑定，换对象对已导入的引用无效；代码里赋过值的项
  （如 conftest 中设置）仍优先于文件值。
- **并行前的 xdist 检查用错了 Python 环境**：`_warn_if_xdist_missing` 原本在 CLI
  进程里 `import xdist`，但 `just-go` 常用全局 Python 启动，而 xdist 装在项目虚拟
  环境里，因此会误报「未安装 pytest-xdist」并直接 `SystemExit(2)`，把本可正常并行
  的运行拦下。现在改为用**实际执行 pytest 的解释器**探测。

### 变更
- `just-go shell <项目> -n 6` 这类写法给出明确提示（`-n` 是 `run` 的选项，
  `shell` 只负责进入虚拟环境），不再只报 `unrecognized arguments`。

### 测试
- 新增 14 项：配置重载（读取项目文件、缺文件回落默认、保持同一对象使已导入引用生效、
  代码赋值优先于文件、重载后仍可 `del` 撤销）、`cmd_run` 从非项目目录读取并行配置、
  命令行 `-n` 覆盖文件值、xdist 检查针对目标解释器而非当前进程、`shell` 并行参数提示。

## [0.4.4] - 2026-12-17

### 新增
- **浏览器路径预检**：`config.framework.browser_path` 配了却指向不存在的文件时，
  在用例开始前（`pytest_sessionstart`）直接以退出码 4 终止，并列出本机探测到的
  Chrome/Edge 路径供直接抄用。此前要等到**每条用例**的 fixture setup 里由
  `browser_type.launch()` 抛 `executable doesn't exist`，一条用例一次、整批跑完才停，
  真正原因淹没在重复堆栈里。留空仍表示用 Playwright 自带浏览器，不受影响。
  支持 `%VAR%` 与 `~` 展开；并行（xdist）下同样只退出一次，不会 worker crash。

## [0.4.3] - 2026-12-17

### 修复
- **全新环境里 `just-go -h` 直接崩溃**（`ModuleNotFoundError: No module named 'pytest'`）：
  0.4.2 为探测 Playwright 编码器而在 `cli.py` 里 import `tools.py`，而 `tools.py` 顶层
  `import pytest` / `import allure`——这两项是测试与报告依赖，不在框架的 `dependencies`
  里，全新环境只装框架依赖时连帮助都打不开。已把
  `playwright_ffmpeg_path` / `playwright_record_install_hint` 移到只依赖标准库的
  `settings.py`（它本就在负责工具路径解析），cli 与 plugin 改从那里导入。
  新增回归测试：屏蔽 pytest/allure 后导入 cli 并构建 parser。

> 0.4.2 已发布到 PyPI，但带有上述崩溃问题（`just-go -h` / `just-go install` 在只有框架
> 依赖的环境下无法启动）。请直接使用 0.4.3。

## [0.4.2] - 2026-12-16

### 新增
- **`just-go install record`**：录屏依赖现在只有这一个入口，一条命令装齐两种录屏方式的
  依赖——Playwright 自带的 ffmpeg（`page` 模式）与桌面 ffmpeg（`desktop` 模式）。
  幂等，已就绪的不重复下载。在项目目录下执行时，编码器会用**项目虚拟环境**的解释器安装，
  保证 revision 与跑测试的 Playwright 版本一致（用别的解释器装，测试进程依然找不到）。
- **page 模式录屏的编码器预检**：开跑前检查 Playwright 自带 ffmpeg 是否存在，
  缺失时立刻抛 `SoftwareNotInstallError`，并给出可直接复制的安装命令
  （`just-go install record`，或只补那一份 `<当前解释器> -m playwright install ffmpeg`）。

### 修复
- **「本机能跑、换台机器就报错」**：`page` 模式录屏依赖 Playwright 自带的 ffmpeg
  （`ms-playwright/ffmpeg-<revision>/`），它按机器安装、不进项目依赖，新机器上不会
  自动就有。此前没有预检，表现为每条用例在 `context.new_page()` 时才报
  `Video rendering requires ffmpeg binary`。现在提前拦下，报错直接指向修复命令。
- **启动阶段失败导致整批用例误诊**：`_sync_page_lifecycle` / `_async_page_lifecycle`
  只在 `yield` 之后的 `finally` 里 `driver.stop()`，`launch` / `new_context` /
  `new_page` 抛异常时走的是 `except` 分支，driver 没被关掉，它建的事件循环留在
  running 状态，于是**之后每条用例**都改报
  `Playwright Sync API inside the asyncio loop`，首次失败的真实原因被彻底盖住
  （配合 `--reruns` 更明显）。现在两条路径共用同一套收尾逻辑
  （`_close_sync_session` / `_close_async_session`），启动失败也会关干净 driver/loop。
  效果：整批用例稳定报同一个真实原因，不再出现「第一条报根因、后面全是 loop 错误」。

### 变更
- **`ffmpeg` 组件移除，录屏依赖只剩 `install record`**：原先 `ffmpeg`（只装桌面那份）与
  `record` 两个组件并存，只装其中一个时另一种录屏模式依然不可用，很容易「以为装好了
  其实没录上」。现在 `record` 一次装齐两种依赖，`install ffmpeg` 不再接受（会报参数错误，
  提示改用 `record`），`all` 依次装 playwright / allure / record。
- `_install_playwright` 与 `install record` 共用同一段编码器安装逻辑，避免两处漂移。

### 测试
- 新增 20 项：编码器探测（Windows/Linux 布局、多 revision 取最新、只有浏览器时不误判）、
  预检（缺失报错且**不注入** `record_video_dir`、已存在时正常注入、`--record=no` 与
  `desktop` 模式不触发预检）、启动失败收尾（同步/异步都 stop driver、收尾异常不掩盖原始失败）、
  `install record` 的幂等与项目虚拟环境路由、`all` 里录屏只执行一次、
  组件选择器（`ffmpeg` 已不被接受）。
- 端到端复现与验证：缺编码器的机器上，3 条用例全部报同一条 `SoftwareNotInstallError`
  （修复前是第 1 条报 ffmpeg、第 2/3 条报 asyncio loop）；`install record` 后录屏恢复，
  失败用例的视频重新出现在报告里。

## [0.4.1] - 2026-12-09

### 新增
- **固定浏览器窗口与视口**（`config.run.window_size` / `config.run.viewport`，如 `1920x1080`）：
  并行跑时 Windows 会把多个浏览器窗口级联摆放，最大化窗口的实际像素宽度会缩水，
  页面切到窄屏布局（例如表格把「操作」列挪进固定列），用例因此随机失败。
  配置后启动参数改用 `--window-size=W,H`（替掉 `--start-maximized`），
  并给 `new_context` 显式 `viewport`（不再用 `no_viewport`），渲染尺寸每次一致。
  两者都留空时保持原行为；都填且不一致时告警提示可能出滚动条。
- **录屏附件时机支持命令行覆盖**：`--record-attach=failure|always`，不传时用
  `config.record.attach_on`；取值对大小写、连字符宽容（`fail`、`only_failure` 等都能识别）。

### 修复
- **`attach_on = failure` 漏掉非断言失败**：此前只看 call 阶段的 `report.failed`，
  且 teardown 的 `report.passed` 只代表「teardown 自己没抛异常」——用例失败时它仍是 True，
  导致失败用例的录屏进不了报告。现在汇总 setup/call/teardown 三个阶段，
  **非通过就附加**（断言失败、setup 报错、teardown 报错都算），只有真正 passed 才跳过。
- **录屏附件静默丢失**：`video.path()` 返回的是 `Path` 对象，直接 `.lower()` 抛
  `AttributeError`，异常被兜底吞掉，视频既不进报告也看不出原因；统一转字符串后再判断类型。

### 变更
- 录屏附件改为在 teardown 汇总结果后统一处理（page 多段、desktop 单段同一路径），
  fixture 收尾时只记录文件路径。

### 测试
- 新增 28 项：固定窗口/视口的参数组合与非法值校验、attach 时机（通过/断言失败/setup 报错/
  teardown 报错/always）、`_parse_attach_on` 各种写法、多标签页附件命名。
- 端到端：`window_size=viewport=1600x900` 时 `page.viewport_size` 即为该尺寸；
  通过用例无录屏附件、失败用例有 `Test Record`；`always` 与 `--record-attach=failure` 均按预期。

## [0.4.0] - 2026-12-08

### 新增
- **pytest-xdist 并行执行支持**（框架原生，项目侧无需隔离代码）：
  - `just-go run <项目> -n 4`（也支持 `--parallel`、透传 pytest 原生 `-n` / `--numprocesses=4` / `--dist loadfile`）；
    不传时读 `config.ini [run] parallel`，`parallel_dist` 指定 `load`（默认）/ `loadfile`；
  - **allure 结果按 worker 隔离**：每个 worker 写 `cache/report/gwN/`，退出时并回主目录，
    报告只由主进程生成**一份**（实测 xdist 下 worker 全部先退出、主进程最后收尾，
    此刻结果已齐全）。此前每个进程各生成一份：实测 `-n 2` 出 3 份、`-n 3` 出 6 份，
    且后启动的 worker 会 `rmtree` 掉先跑完的结果；
  - **日志文件名带 worker 标识**（`<时间>-gw0.log`）：此前各 worker 在同一秒启动会写同一个文件，
    内容互相穿插；
  - **页面录制按 worker 隔离**输出目录；worker 不再重复加载 tag 数据。
  - 并行数只配 `parallel`、没装 `pytest-xdist` 时，CLI 直接给出安装提示（而不是 pytest 报 unknown option）。
- **录屏支持两种方式，默认改用 Playwright 页面录制**（`config.record.mode = page`）：
  - `page`（默认）：在 `new_context()` 上开 `record_video_dir`，由浏览器自己抓页面。
    **每个标签页 / 每个弹窗各录一段**（`target=_blank`、`window.open`、`context.new_page()` 都覆盖），
    失败用例下的多段视频以 `Test Record` / `Test Record (page 2)` 等名字挂进报告；
    不依赖系统 ffmpeg，并行安全；不含浏览器边框与系统级弹窗。
  - `desktop`：沿用原 ffmpeg 抓整屏（能看到桌面级操作），但只能在单进程下用。
  - 新增配置：`record.mode`、`record.video_size`（page 模式分辨率，默认 `1280x720`，留空按窗口实际）,
    `record.attach_on`（`failure` 默认 / `always`）、`record.on_desktop_parallel`
    （desktop 模式遇并行时 `warn` / `off` 自动关闭 / `error` 跳过录屏并说明原因）。
  - `just-go install playwright` 顺带安装 Playwright 的 ffmpeg 编码器（page 模式录屏依赖它）。

### 修复
- **页面录制取文件时序**：`video.path()` 必须在 `context.close()` 之后、`driver.stop()` 之前取，
  否则报 `Event loop is closed! Is Playwright already stopped?`，视频文件既不进报告也删不掉。
- **desktop 录制附件移到 fixture 收尾**：同步/异步 API 取文件方式不同，统一在 `finally` 里
  `stop()` 之后 attach，避免异步模式下拿不到文件。
- **`SectionWrapper` 支持 `del`**：`del config.record.mode` 会回落到 `config.ini` 的值
  （此前删除赋值过的项会抛 `AttributeError`）。

### 测试
- 新增 25 项：`PageRecorder` 参数解析/页面跟踪/附件时机/异步 resolver/未落盘视频容错、
  worker 报告目录隔离与合并（含 UUID 撞名保留两份）、worker 不生成报告而主进程生成、
  录屏模式解析（page 默认 / desktop 串行 / 并行三种策略）、CLI 并行参数解析
  （`-n 4` / `-n4` / `--numprocesses=3` / `--dist`）。
- 端到端验证：`-n 2`/`-n 3`/`-n 4` 连续多轮均为 1 份报告、结果完整、无 `gwN` 残留；
  `-n 4` 整轮 21~30 秒（相比最初的 140 秒，去掉了跨进程排队等待）；
  多标签页用例产出 2 个视频附件；失败用例视频归属正确；异步用例可录。

## [0.3.8] - 2026-12-07

### 修复
- **录屏偶发「停止录屏时出错: [Errno 22] Invalid argument」（第 2 条用例起报）**：`Record.start()` 用管道接 ffmpeg 的 `stderr` 却从不读取，`stop()` 在进程已自行退出时仍往 `stdin` 写 `q`。Windows 上往已退出的子进程管道写/读会抛 `OSError(22, 'Invalid argument')`，`stop()` 只捕获 `BrokenPipeError`，于是这句「Invalid argument」成了唯一的错误信息——ffmpeg 生成的 mp4 也停在半封口状态，却没有录下 ffmpeg 自己的报错。同时，`stderr` 管道无人读取，ffmpeg 输出一多就可能写满缓冲卡住。
  - `stderr` 改由 `tempfile.TemporaryFile` 承接（进程退出后仍可读），`stdout` 丢弃；不再有无人读取或退出后不可读的管道。
  - `stop()` 先 `poll()`：ffmpeg 已自行退出时不再写 `stdin`，改为把 stderr 里的真实原因写进日志（退出码 + 最后一行错误），不再只剩一句 `Invalid argument`。
  - 写 `stdin` 时进程恰好退出导致的 `OSError` 与 `BrokenPipeError` 同等处理，继续回收进程。
  - `q` 无效时 `terminate()`，仍不退出则追加 `kill()`；未能回收时记 warning，避免残留未封口文件。
  - 「停止录屏时出错」「旧录屏文件未能删除」改走 `logger.warning`：行为不变（只告警、不让 teardown 变成 error），但现在能在日志文件里查到（此前是 `print`，日志里查不到）。

### 测试
- 新增 5 项回归用例：ffmpeg 已退出时不写 stdin 且日志带真实原因、写入瞬间退出的 `OSError` 被吞掉、`q` 无效时兜底 `terminate`/`kill` 且不抛异常、启动参数把 `stderr` 重定向到文件而非管道、启动即失败时异常信息带 ffmpeg stderr 末行。

## [0.3.7] - 2026-12-02

### 新增
- **整图相似度比对 `just_go.image.compare_image`**：补齐「找图」之外的另一类图像能力。`find_image` 是在大图里**找**小图的位置（位置敏感），整幅图直接当模板会因平移搜索导致分数虚高（实测删掉一整条引脚仍有 0.91）；`compare_image` 逐像素比两张**整图**的内容，返回 `SimilarityResult`：
  - `ssim_worst`（**主判据**）：SSIM 图里最差 `fraction`（默认 5%）区域的平均值。整体 SSIM 会被大面积一致稀释——删掉一处结构后整体仍有 0.97，最差区域已降到 0.47；
  - `ssim_mean`（物体区整体 SSIM）、`iou`（轮廓 IoU）、`aspect_*`（轮廓长宽比及相对偏差）作为参考信息；
  - `size_ref` / `size_act` / `size_match` / `resized` / `normalized` 记录对齐方式，尺寸不同时把 actual 缩放到 reference 尺寸并标 `resized=True`，不隐式抹平尺寸差异。
- **`normalize=True` 轮廓归一化**：先裁物体轮廓、等比缩放进同一画布并居中，适用于白底渲染图（画布大小、物体位置不同但内容一致）。归一化必须等比+居中，直接拉伸成正方形会把「长宽比不同」这个真实差异抹掉。
- **公开工具函数**：`ssim` / `ssim_map` / `worst_region_ssim` / `silhouette_canvas` / `aspect_ratio` / `ssim_heatmap`（JET 配色的差异热力图，蓝=差异大）/ `to_png_bytes`（转 PNG 字节便于 `allure.attach`）。全部从 `just_go.image` 导出，未装 `just-go[image]` 时仍是惰性报错。
- **断言对 `assert_image_similar` / `assert_not_image_similar`**（写在 `AssertCommon`，同步/异步通用）：`threshold` 默认 0.50、`measure` 可选 `worst`（默认）/`mean`；失败文案带 worst/mean SSIM、轮廓 IoU、长宽比偏差与两边尺寸，并提示用 `ssim_heatmap` 定位差异。
- 输入形式统一支持：文件路径（含中文路径）、`PIL.Image`、numpy 图像（灰度 / BGR / BGRA / 灰度+alpha）、PNG·JPEG 字节（Playwright `locator.screenshot()` 的返回值可直接传）。带 alpha 的图（截图常见）先按白底合成，透明区不会被当成黑色物体；`actual` 省略时截当前全屏，与 `find_image(source=None)` 语义一致。
- **配置统一到 `config.ini`，并显式区分「运行前」与「运行时」两类阶段**：此前大量默认值散落在各模块（`image` 的相似度/超时、`api` 与 `http` 的超时重试、日志格式/级别/轮转、录屏帧率与格式、`wait_for_text` 超时、报告模式等），只能改代码。现在全部登记在 `just_go._internal.settings.CONFIG_SPEC`，每个配置项声明**类型、缺省值、阶段、中文说明**，并落在 `just_go/configs/config.ini`（新增 `[log]` / `[image]` / `[api]` / `[http]` / `[web]` / `[record]` / `[report]` 节）：
  - **运行前（startup）**：导入时即被读成模块级常量或决定进程级状态（产物目录、日志 sink、工具路径、录屏开关、报告模式）。这类项**必须写 `config.ini`**，conftest 里赋值不生效；
  - **运行时（runtime）**：每次使用现读，在 conftest 或用例里赋值后**下一次调用立即生效**（`config.api.timeout = 60`、`config.image.threshold = 0.8`）。
  - `config.run.*` 标为运行时（现读），但只在用例启动浏览器/录屏时读取，等价于「下一个用例起生效」。
- **`just-go config [节]` 命令**：输出全部配置项的类型、阶段、当前值与说明，避免再靠翻代码确认某项在哪、能不能运行时改。项目在 `config.ini` 里**自定义的节/项**同样会列出（标为 `custom`），并打印本次加载的项目根与 `config.ini` 路径。
- **阶段被误用时给出明确警告**：conftest 里改了运行前项时，`pytest_configure` 打一条 warning（带项名与当前值，提示改 `config.ini` 后重启），不再静默不生效。
- **配置项按声明类型转换**：`config.image.threshold` 读到的是 `float`、`api.timeout` 是 `float`、`retries` 是 `int`，`"0.8"` 这类字符串赋值也会在写入时转成声明类型；未登记的项（用户自定义节）保持原字符串，不做猜测性转换。

### 变更
- **函数签名默认值改为 `None` = 用配置值**：`find_image` / `wait_image` / `assert_image` / `assert_not_image` / `compare_image` / `ssim_heatmap` / `worst_region_ssim` / `silhouette_canvas` / `aspect_ratio` / `APIRequest` / `AsyncAPIRequest` / `Request` / `Record` / `wait_for_text` 的默认值不再写死，改为 `None` 时读取对应配置节。显式传参仍然优先，行为与原来一致。
- `--record` / `--report-single-mode` 的缺省值改由配置提供（命令行显式传值仍优先）。

### 测试
- 新增 `tests/test_image_similarity.py`（33 项）：四种输入形式结果一致、透明区垫白、BGR 与灰度等价、不支持的类型/越界参数/缺失文件分别抛 `TypeError` / `ValueError` / `TemplateNotFoundError`；对齐行为（平移在 `normalize=True` 时被消除、尺寸不同标 `resized`）、归一化画布居中且返回原轮廓框、空白图无法归一化；指标标定（亮度 +5 仍 >0.95、删一处结构 worst<0.5 而 mean>0.7）、全白图自比不为 0；断言正反向、`measure` 非法值报错。未装可选依赖时整组 `skip`，不影响 CI
- 新增 `tests/test_config_center.py`（30 项）：`CONFIG_SPEC` 与 `config.ini` **双向一一对应**（防止新增项漏登记、或登记了却不落文件）、阶段/类型取值合法、类型转换（含字符串赋值转换）、运行前项赋值告警、运行时项不告警、`describe()` 覆盖全部项与自定义节、缺失节/项报错，以及 `api.timeout` / `http.*` 从配置现读、显式传参优先。
- `tests/test_settings.py` 同步：`run.slow_time` 现在按声明类型转成 int，未登记项仍保持字符串。

## [0.3.6] - 2026-11-20

### 修复
- **反向断言在 IDE 里无法关联**：`assert_not_xxx` 此前由 `@with_negations` 在导入时 `setattr` 动态生成，PyCharm / mypy 只静态解析源码，因此 `page.assert_not_visible(...)` 没有补全、没有跳转、参数提示也缺失（`__signature__` 只对运行时 `inspect` 生效）。现在 `SyncAssert` / `AsyncAssert` 里的 20 个反向断言全部改写成正向断言下方的**真实方法定义**，IDE 可直接补全/跳转
- **反向断言的日志风格与正向不一致**：此前打印 `assert_not_visible 成立: <Locator frame=... selector=...>`（英文方法名 + 转换后的原生 `Locator`）。现在与正向对齐，打印 `元素不可见: <Element 元件库选中角标(...)>` —— 中文动作 + 用户传进来的对象原样输出，`Element` 描述、敏感词脱敏照常生效

### 变更
- 删除 `@with_negations` 类装饰器与 `_build_negation` / `prepare` 参数搬运逻辑：显式方法直接用普通 Python 调用 Playwright 的 `not_to_*`，不再经过「按签名绑定 → 挑参数 → 按位置/关键字分流」这一层，少一处出错点
- 删除 `@negates` 元数据标记：它此前只用于测试校验原生方法名，测试改为直接从正反方法体里解析 `to_xxx` / `not_to_xxx` 并交叉比对，同一份源码只留一处事实来源
- 反向断言新增一对 `assert_not_attached`，并与正向一一对应；`assert_not_image` 保持不变（数据断言，本来就在 `AssertCommon` 里手写）

### 测试
- `tests/test_assertion.py` 重写反向断言校验，改为不依赖硬编码方法名清单：从两个断言类里自动收集 `assert_` / `assert_not_` 方法，校验 ①正反成对出现 ②正反签名完全一致 ③**反向断言体里调用的 `not_to_xxx` 与正向体里的 `to_xxx` 同名、且没误用正向方法**（静态解析方法体，防止复制粘贴写错）④方法能取到自己的 `def` 源码行（`inspect.getsource` 首行必须是 `def assert_not_xxx`，动态生成的方法在此失败，即 IDE 跳转能力回归测试）⑤这些 `to_xxx` / `not_to_xxx` 在当前 Playwright 版本上真实存在 ⑥日志文案与正向同风格、传 `Element` 时打印其 `repr` 而非原生 `Locator`

## [0.3.5] - 2026-11-19

### 变更
- **`Element` / `AsyncElement` 的 IDE 补全覆盖全部原生 `Locator` 方法**：此前只有 28 个动作方法和 14 个链式方法有静态声明，`inner_text()` / `text_content()` / `get_attribute()` / `count()` / `is_visible()` / `bounding_box()` 这些取值方法靠 `__getattr__` 才能用，IDE 里链式调用（`el.first.`）之后没有任何提示。现在两个类在 `TYPE_CHECKING` 期以原生 `Locator` / `AsyncLocator` 为基类，所有成员及其签名、返回类型都由 Playwright 提供，不再手工维护一份容易和版本脱节的声明
- 运行时行为不变：仍不继承 `Locator`（`__mro__` 里只有 `object`），转发仍走 `__getattr__`，`.native` 照旧返回原生定位对象；动作白名单、日志、脱敏、allure 步骤全部不变
- 链式方法的静态返回类型仍收窄为 `Element` / `AsyncElement`（基类声明的是 `Locator`）
- **`visible` / `normalize` / `describe` 纳入包装**：此前它们走 `__getattr__` 直通原生 `Locator`，能跑但**静默丢日志与 allure 步骤**（不报错，只是报告里少一步）。现在返回 `Element` / `AsyncElement`，日志能力与其他链式定位一致。注意 `visible` 是属性不是方法（与 `is_visible()` 返回布尔不同），写成 `el.visible()` 会 `TypeError`
- **`frame_locator` / `content_frame` 改用新的 `FrameElement` / `AsyncFrameElement`**：原生返回 `FrameLocator`，此前被塞进 `Element`，导致 `iframe.click()` 这类调用报「当前 Playwright 版本不支持 Locator.click()」——版本明明支持，只是 `FrameLocator` 本身没有动作方法，排查方向被带偏。新包装只保留 `locator` / `get_by_*` / `first` / `last` / `nth` / `frame_locator`，子定位结果仍是 `Element`，日志不丢；在 iframe 上调用动作方法会给出可直接照做的提示（`iframe.locator("...").click()`）
- `FrameElement` / `AsyncFrameElement` 从 `just_go.web` 导出，页面对象里可直接用作类型注解；传给 `assert_xxx(...)` 时会转成指向 iframe 元素的 `Locator`（Playwright 的 `expect()` 不认 `FrameLocator`）
- `sleep()` 的日志改由 `@log` 装饰器按 docstring 生成：docstring 从静态的「等待 N 秒」改为占位式「等待 {{_time}} 秒」，日志里能看到实际秒数；原先手写的那行 `logger.info` 会与装饰器重复输出，已移除

### 修复
- **`AsyncElement` 的所有动作方法一调用就崩溃**：`_run` 里写的 `async with allure.step(...)`，而 `allure_commons` 的 `StepContext` 只实现同步上下文协议，没有 `__aenter__` / `__aexit__`，直接 `TypeError`。改为同步 `with` 包住 `await`（同步 `with` 块内 `await` 是合法的，进入/退出时机等价）
- **`__getattr__` 在原生对象不可用时无限递归**：`__getattr__` 里写 `self.native`，当 `native` 求值本身抛 `AttributeError`（如 owner 没有 `page`）时会再次触发 `__getattr__`，把真实错误吞成 `RecursionError`。四个类改用 `object.__getattribute__(self, "native")` 绕过钩子，真实原因能正常抛出
- **iframe 的提示文案会掩盖真实错误**：`FrameElement.__getattr__` 原先把所有 `AttributeError` 都翻译成「FrameLocator 只能继续定位子元素」，`native` 求值失败也被误译。现在只翻译「原生对象确实没有该成员」这一种情况
- `AsyncElement` 的 `TYPE_CHECKING` 声明里，`filter` / `nth` / `locator` / `get_by_*` / `and_` / `or_` / `within` 被错标成 `async def`，实际运行时它们和同步版一样是普通方法，静态检查会误报「未 await」。`normalize` 反过来——原生 `AsyncLocator.normalize` 确实是协程，异步版必须 `await` 后才能拿到元素

### 测试
- `tests/test_element.py` 新增：`visible` / `normalize` / `describe` 的包装与日志、`visible` 属性不可调用、`FrameElement` 的子定位与错误文案、嵌套 iframe 保持 `FrameElement`、`assert_xxx` 接受 `FrameElement`、原生对象不可用时不递归且不吞错误、异步 `normalize` 是协程而 `describe` 不是、`_run` 里禁止出现 `async with`（AST 校验，防止崩溃回归）

## [0.3.4] - 2026-11-17

### 新增
- **UI 断言补齐 Playwright 常用能力**：原有 13 个断言偏少，`to_have_class` / `to_have_attribute` 这类高频断言只能自己 `inner_text()` 手写，绕开了自动等待重试。本轮按 P0 补齐 7 个正向断言：
  - `assert_attribute(locator, name, value=None)`：断言属性值，省略 `value` 时只断言属性存在（`href` / `disabled` / `data-*`）
  - `assert_class(locator, expected)` / `assert_class_contains(locator, expected)`：class 完全一致 / 包含指定类名
  - `assert_values(locator, expected)`：多选控件（`multiple select`）的选中值列表
  - `assert_editable` / `assert_empty` / `assert_attached` / `assert_focused`：可编辑 / 内容为空 / 已挂载 DOM / 获得焦点
  - `assert_id(locator, expected)`：id 断言
- **全部 UI 断言自动生成反向断言 `assert_not_xxx`**：此前除 `assert_not_checked` 外一个都没有，「文本不等于」「属性不是 xx」无法用带重试的断言表达。新增 `@negates` 标记 + `@with_negations` 类装饰器，在导入时按正向签名生成反向方法，调用 Playwright 的 `not_to_*`；同步/异步共用同一份生成逻辑
- **参数透传补齐**：`assert_text` / `assert_text_contains` 支持 `ignore_case` / `use_inner_text`，`assert_url` 支持 `ignore_case`；`assert_text_contains` 的参数名由 `substring` 改为 `expected`，与 Playwright 一致（现在也接受正则与列表）

### 变更
- `assert_text_contains(locator, substring)` 的第二个位置参数改名为 `expected`，且接受正则 / 列表；按位置传参的老代码不受影响，按关键字 `substring=` 调用的需要改名（框架内无此用法）
- 项目模板 `pages/asserts/asserts.py` 的自定义断言示例改为 `assert_order_no`：原示例 `assert_text_contains` 会覆盖内置同名断言，导致自定义版（无自动等待）静默取代内置版

### 测试
- `tests/test_assertion.py` 新增断言覆盖测试：同步/异步方法集合必须一致、每个正向断言都有反向断言、正反签名一致、`@negates` 里的原生断言名在当前 Playwright 版本上真实存在；另有反向分派测试验证真的调用 `not_to_*` 且关键字原样透传（`tests/test_assertion.py` 曾捕获过一个 `not_` 前缀漏写 `to_` 的实现错误）

## [0.3.3] - 2026-11-16

### 变更
- **`just-go init` 不再生成 `config.ini`**：模板里那份全是注释和空值，没有一行真正生效，只是把「可调项清单」摆给用户看，却与 `conftest.py` 里的 `config.run.*` 示例重复。常改的项（`slow_time` / `show_browser` / `browser_type` / `storage_state` / `browser_path` / 报告标题语言）都写在 `conftest.py` 里即时生效；`log_path` / `report_path` / `cache_path` / `allure_path` / `ffmpeg_path` 在框架导入时已算成常量、conftest 覆盖不生效，需要时在项目根自建 `config.ini` 只写要改的项
- 模板 `.gitignore` 增加 `config.ini`：自建的这份是机器相关配置（浏览器/工具绝对路径、产物目录名），不应提交

### 文档
- `docs/reference.md` 的配置章节改为「项目级 `config.ini`（可选）」：列出自建时需要写的项（只含 conftest 改不动的路径项），并说明为什么这些项不能写进 conftest
- 模板 `README.md` / `conftest.py` 注释同步：区分「conftest 里写即时生效」与「必须自建 config.ini」两类配置

## [0.3.2] - 2026-11-16

### 新增
- **接口客户端 `page.api`**：`SyncWebUI` / `AsyncWebUI` 挂 `APIRequest` / `AsyncAPIRequest`，让 GUI 用例在同一会话里造数据、取数据，不必再裸用 `page.request` 手拼 query、每次传 headers
  - 方法：`get` / `post` / `put` / `patch` / `delete` / `request`，透传 `params` / `json` / `data` / `files` / `headers` / `timeout`；`json=` 转 Playwright 的 `data`，`data=dict` 转 `form`，`files=`（路径 / bytes / `(文件名, 内容[, MIME])`）转 `multipart`，同传冲突抛 `ValueError`
  - 统一响应 `ApiResponse` / `AsyncApiResponse`：`status_code` / `ok` / `headers` / `url`、`body()` / `text` / `json()`、`assert_status(*expected)` / `assert_ok()`，不命中抛 `RequestError` 并带 url 与响应前 200 字
  - 相对路径按 `JUSTGO_TEST_BASE_URL`（`setup_env()` 写入）解析，缺基址直接抛 `ConfigError`，不再拼出错误 URL 静默失败
  - 默认不抛非 2xx（业务接口状态码不等于用例失败），`fail_on_status=True` 才在非 2xx 时抛；`retry_times` 映射到 Playwright 的 `max_retries`
  - 超时单位为秒，`timeout=0` 表示不超时（与 Playwright 语义一致）
  - **自动沿用登录态鉴权**：页面对象构造时即 `bind_auth(context)`，监听同源业务请求把 `Authorization` / `X-Access-Token` / `X-Token` 同步进请求头，token 型鉴权（cookie 为空）的项目不必再在 conftest 里抓 token 再注入；显式 `set_headers` / `set_token` 或构造时传 headers 后停止自动覆盖
  - `wait_auth(timeout)` 靠 `page.wait_for_timeout` 推动 Playwright 派发事件，等首屏业务请求带上 token（单纯 `sleep` 等不到），判据是「抓到过鉴权头」而不是 headers 非空；`refresh_api()` 在 page 换 context 后重建并先 `unbind_auth()` 摘掉旧监听；`ensure_api()` 只在 context 真的变了才重建（同 context 切标签不丢已抓到的 token）
  - 边界：不支持流式下载与请求级代理/证书（`context.request` 是 context 级），大文件下载仍走 `Request.download()`；纯 API 套件仍建议用 `Request`，走这条路径会拉起驱动进程

### 修复
- **`--env` 完全不生效**：插件在 `pytest_sessionstart` 才写 `JUSTGO_ENV`，而项目 `conftest.py` 顶部的 `setup_env()` 在导入时就执行了；且它用 `setdefault`，即使环境变量后来变了也不会覆盖。`just-go run demo --env prod` 实际一直请求 dev 地址。改为 `setup_env()` 先从命令行原样取 `--env`，插件在 `pytest_configure` 用解析后的值再调 `apply_env()` 刷新（用户自己 export 的 `JUSTGO_TEST_BASE_URL` 仍优先）
- **`just-go init` 骨架无法被收集**：模板 `cases/login/test_login_1.py` 里写了 `test_login_2`，而 `CaseControl` 要求方法名包含用例文件名，生成项目第一步 `pytest --collect-only` 就 `CaseError` 中断。第二条用例拆到 `test_login_2.py`，`tag/login.csv` 同步登记
- **API 骨架模块名不一致**：`init [api]` 生成 `apis/base_api.py`，但 `user_manager_api.py` 与文档都是 `from .base import BaseApi`，生成项目导入即 `ModuleNotFoundError`。统一为 `apis/base.py`
- **`create_new_instance()` 对模板页面对象 TypeError**：同步版把 `only_keep_one` 透传给子类构造函数，而模板 `BasePage` / `PageExport` 的 `__init__` 只接收 `page`。改为先构造实例再关闭多余 tab（与异步版一致）
- **`--tag` 畸形表达式死循环**：`apply_operator()` 在操作数不足时只 `return` 而不弹出运算符，调用方 `while` 条件不变，`--tag "L1 and )"` / `"L1 and and L1"` 会把整个进程挂死。新增 `_is_well_formed()` 先做结构校验，并让 `apply_operator` 兜底抛错
- **`AsyncAssert` 不认 `AsyncElement`**：`_to_locator` 只处理 `Element`，异步用例 `await page.assert_visible(async_element(...))` 报 `Unsupported type`。两种包装都还原成原生 Locator
- **`assert_url` / `assert_title` 不能传 `PageExport`**：包装对象被 `expect()` 判为 `Unsupported type`，新增 `_to_page()` 还原原生 Page
- **`sleep()` 截断小数**：`int(_time) * 1000` 让 `sleep(0.5)` 实际等待 0ms，改为 `int(float(_time) * 1000)`
- **`close_current_tab()` 只剩一页时拿到已关闭页**：`pages[-1]` 会指向刚关闭的页或空列表；改为先检查数量并提示
- **`page.api` 预绑定失败会中断页面对象构造**：同步 fixture 里构造异步页面对象时没有运行中的事件循环，Playwright 的 `context.on()` 抛 `RuntimeError`。预绑定只是「尽早抓到首屏 token」的优化，任何失败都降级为 `api` 属性懒创建并记 debug 日志，不再打断构造

### 变更（不兼容）
- **`--env` 现在真正生效**：此前该参数被忽略，所有环境一律使用 `dev` 地址；升级后 `--env test` / `--env prod` 会按 `setup_env()` 的映射取地址。若映射里对应环境为空字符串，请求会因基址为空而失败，请补齐地址或只使用 `dev`
- **`page.api` 的 `files=` 语义**：Playwright 的 `fetch` 没有 `files` 参数，文件上传统一转成 `multipart`（`FilePayload`）；请求参数校验失败（`TypeError`）也统一包成 `RequestError`

### 文档
- **README 重写**：按「为什么用 → 30 秒看懂 → 核心能力 → 5 分钟跑通 → 用例怎么写 → 能力详解」重排，特性按工程结构 / 写用例 / 跑用例 / 看结果分组；删掉重复的登录示例与页面类定义；修正 5 处与代码不符的示例（`page.context` → `page.page.context`、不存在的 `BASE_URLS`、tag CSV 嵌套路径、未定义的 `resp`、断言清单从 7 个补全到 22 个）
- 参考手册拆分到 `docs/reference.md`（命令、配置、目录结构、环境要求、FAQ），README 只留主干
- 补充 `LICENSE` 文件（MIT），修复 README 徽章 404
- 异步用例说明更正：模板只生成同步 `PageExport`，异步用例直接用原生 page；需要异步页面对象与断言时给出 `AsyncBasePage` / `AsyncAssert` 的接入方式与混用风险
- 模板生成的 `README.md` 与 API 模板的用例链接配置、tag CSV 路径说明同步更正（`setup_env(case_base_url=...)`、`tag/<模块>.csv`）
- README 新增「在 GUI 用例里调接口：`page.api`」小节（方法、响应对象、鉴权、超时语义、边界）
- 模板 `pages/base_page.py` docstring 补 `self.api` 用法示例，并提醒「接口造数据后页面不会自动刷新，要重新 `goto` / `reload`」；`switch_to_latest_tab` / `close_current_tab` 切换后自动 `ensure_api()`

### 测试
- 246 passed、ruff 通过（新增 75 条用例：41 条接口客户端用例 `tests/test_api.py`，覆盖 URL 拼接与缺基址、`json` / `form` / `str` / `files` 载荷构造、`timeout=0`、敏感头打码、`assert_status` / `assert_ok`、异常包装、`retry_times` 映射、同步/异步双套、`bind_auth` 自动鉴权、`wait_auth`、`unbind_auth` / `ensure_api`、`create_new_instance`、`sleep` 小数秒、`_init_api` 预绑定失败时降级不中断构造（同步/异步）；32 条缺陷回归用例覆盖 `--env` 解析与优先级、畸形 tag 表达式不挂死、`AsyncElement` / `PageExport` 断言还原、骨架 `init` 后可收集、`pytest_configure` 应用 `--env`）
- 端到端验证：本地 HTTP 服务 + 真实 Playwright `APIRequestContext`，`timeout=0` 正常、`files=` 产出 `multipart/form-data` 且文件名保留、`Authorization` 自动沿用、非鉴权头不再让 `wait_auth` 误报；`init [all]` 生成 20 个文件后可 `--collect-only` 收集 3 条用例
- 实际项目验证（`D:/ProjectCode/autolib_autotest`）：升级后登录 + `page.api` 取数用例 1 passed，接口 200 且 `code == 0`，`Authorization` 由 `bind_auth` 自动带入
- 未覆盖：异步 `_async_page_lifecycle` 无真实异步用例可跑，仅代码结构与单测层面检查；`image/finder.py` 两处改动无自动化测试（cv2 为可选依赖，CI 不安装）

## [0.3.1] - 2026-11-13

### 新增
- **locator 入参归一化**：`SyncWebUI` / `AsyncWebUI` 新增 `_as_locator()` / `_as_selector()`，接收 locator 的方法统一支持三种入参——选择器字符串、`element()` 声明的 `Element`、原生 `Locator`
  - `scroll_to` / `upload_file` / `get_attribute` / `switch_to_frame` / `drag_and_drop` 五个方法同步支持；`drag_and_drop` 改走 `Locator.drag_to`
  - `Element` 取 `.native`（绑定它自己的 page，切标签页后仍定位正确，且保留 `first` / `nth` / `filter` 的派生链）；原生 `Locator` 原样返回，不再二次 `page.locator()` 包装
  - `switch_to_frame` 取 `Element.selector`（`frame_locator` 只接受字符串），`Element` 无选择器表达式时抛 `ValueError` 并说明原因
- **模板 `BasePage` 同步**：`pages/base_page.py` 的 `wait_visible` / `get_text` / `is_visible`（同步、异步两套）支持传 `Element`，子类不必再自己写兼容层
- **`AsyncElement.all`**：异步侧补齐与 `Element.all` 对齐，返回 `list[AsyncElement]`（需 `await`）
- **`Record.take_record_file()`**：取出录屏文件并清空引用，供 attach 之后调用
- **`just-go init` 预建 `images/` 目录**：`IMAGE_PATH` 就是项目根，给模板图一个明确的存放位置

### 修复
- **运行时依赖漏声明**：`pyproject.toml` 补齐 `requests`、`faker`。缺声明时干净环境会在 `GenerateReport.set_report_env()` 的 `version("requests")` 抛 `PackageNotFoundError`（用例全过也会在收尾崩溃），`from just_go.http import Request` / `from just_go.data import mock` 直接 `ModuleNotFoundError`
- **`import just_go` 的破坏性副作用**：旧实现在 import 时无条件 `shutil.rmtree(TMP_REPORT_PATH)` 并创建四个产物目录，导致 IDE 索引、`just-go --help`、以及另一个进程正在跑测试时都会删除正在使用的报告目录，目录只读时还会让 import 失败。改为各目录在使用时创建，allure 结果清空移到 `pytest_configure`
- **用例失败时录屏不停**：`record.stop()` 原先写在 fixture 的 `yield` 之后，用例抛异常就被跳过，导致 ffmpeg 进程残留、mp4 不封口。改到 `finally`，成功/失败/中断都会停录屏并关闭浏览器资源
- **录屏文件挂错用例**：`Record.stop()` 不重置输出路径，Windows 上视频删不掉时下一条用例的 teardown 会重复 attach 上一条的视频；新增 `take_record_file()` 在 attach 后取走引用
- **用例失败被误记为 Playwright 会话异常**：旧实现的 `except` 包住了 `yield`，任何断言失败都记成「Playwright 同步浏览器会话异常（首次失败的真实原因）」+ 完整栈。拆成「启动阶段」与「运行阶段」，启动失败单独报错
- **`--tag` 子串匹配误判**：`L1` 会命中 `L10`，token 还会匹配场景等自由文本。ASCII 标签改为按完整标签精确比对，中文 token 保留包含匹配（`--tag 登录` 仍能命中「登录接口」）；标签值支持 `|` / `,` / `;` 分隔多标签
- **tag CSV 缺列导致整套件退出**：`v.strip()` 不设防 `None`，CSV 少一列即 `AttributeError` 并被转成 `pytest.exit`。改为空串兜底，单个文件异常只跳过该文件并告警
- **缺 tag 中断全量**：新增用例还没登记 tag 时会 `pytest.exit` 终止整个会话。改为跳过该用例并汇总告警
- **用例 ID 提取过宽**：任意尾段都被当作 ID（`test_foo_bar_baz` 得到 `baz`）。改为只接受纯数字尾段
- **每列值都注册成 pytest marker**：除用例ID/跳过原因外所有列都被 `addinivalue_line` 注册，CSV 加列会把中文长句塞进 pytest 配置。改为只注册 `用例级别`（`MARKER_COLUMNS` 白名单）
- **日志把普通值当文件路径截断**：任何含 `/` 或 `\` 的值都取 basename，`fill("2026/11/13")` 记成 `"13"`、`evaluate("a/b")` 只剩后半段。改为只在带盘符 / 以分隔符开头 / 带常见文件扩展名时才取文件名
- **`_unwrap_args` 不认 `AsyncElement`**：异步元素互传（`a.drag_to(b)`、`a.filter(has=b)`）会把包装对象直接交给 Playwright 报类型错误
- **`IMAGE_PATH` 与实际解析基准不一致**：`settings.IMAGE_PATH` 是项目根，但模板图解析只认 `Path.cwd()`，IDE/CI 里 cwd ≠ 项目根时找不到图。改为先按 `IMAGE_PATH` 解析，再退回 cwd
- **`_load_template` 抛裸 `OSError`**：模板状态读取失败不在框架异常体系内，改为 `TemplateNotFoundError`
- **非 Function item 崩溃**：`pytest_runtest_setup` / `pytest_runtest_makereport` 直接取 `item.obj.__doc__`，项目含 doctest 等 item 时 `AttributeError`；改为安全取并退回占位标题
- **注册表写坏即静默清空**：`save_registry` 非原子写，写一半崩溃后 `load_registry` 静默返回 `{}`，用户会以为注册记录凭空消失。改为 `mkstemp` + `os.replace` 原子替换，损坏时打印明确警告
- **`@log` 破坏绑定语义 / 日志泄露密码**：`staticmethod` / `classmethod` 被包装成普通函数，静态方法经实例调用时会把 `self` 当第一个参数；docstring 里的 `{{password}}` 会把真实密码写进日志。改为保持原绑定类型、敏感参数打码 `***`
- **`slow_time` 非整数配置崩溃**：配置写成 `0.5`（本意是秒）时 `int()` 直接 `ValueError` 且报错看不出是哪一项；改为 `int(float())` 并抛带原始值的 `ConfigError`
- **`retries=-1` 得到空错误**：循环一次都不执行，最终抛 `RequestError("请求错误: None")`；改为拒绝负数与非整数
- **源码树 `just-go version` 显示旧版本**：先查已安装元数据，本地改了版本号却装过旧 wheel 时会显示成旧版本，误判「改动没生效」；改为源码树优先读 `pyproject.toml`
- **teardown 异常时用例标签残留**：`set_case_label("")` 在 teardown 抛异常时不执行，改为 `try/finally`
- **xdist 并行录屏互相覆盖**：录屏是全局单例 + 整屏抓取，多 worker 会同时录制并互删文件；检测到 `--record=yes` 与并行执行时明确告警（未做 per-worker 隔离）
- **日志取文件名不跨平台**：`Element` 记动作日志时用 `os.path.basename()` 截取文件名，POSIX（GitHub Actions）上它不把反斜杠当分隔符，Windows 盘符路径 `D:\data\logo.png` 会整串留在日志里，导致 Linux CI 的 `test_set_input_files_shows_basename` 失败；改为按最后一个分隔符切分的 `_basename()`，反斜杠与正斜杠都对

### 变更（不兼容）
- **CLI 模块位置**：`cli.py` 移入 `just_go/cli.py`，`[project.scripts]` 入口改为 `just_go.cli:main`，删除 `py-modules = ["cli"]`。此前会往 site-packages 根放一个顶层 `cli` 模块，任何项目的 `import cli` 都会命中它。**旧安装需 `pip uninstall -y just-go` 后重新安装**，否则命令仍指向旧的顶层模块
- **`--tag` 匹配语义**：ASCII 标签由「子串包含」改为「完整标签匹配」，`--tag L1` 不再命中 `L10`
- **缺 tag 的用例**：从「`pytest.exit` 中断整个套件」改为「跳过该用例 + 结束时汇总告警」
- **marker 注册范围**：只有 `用例级别` 列会注册成 `pytest.mark.<级别>`，`用例名称` / `步骤` / `场景` 等自由文本列不再注册
- **产物目录清理时机**：从 `import just_go` 移到 `pytest_configure`（会话开始），只有真正跑测试时才清理上一轮结果

### 文档
- 精简 `_internal/errors.py` 与 `_internal/image/` 各模块 docstring，去掉与实现重复的说明
- `.gitignore` 忽略本地 `tools/` 目录
- `settings.FRAMEWORK_ROOT` 注释更正为「just_go 包目录」（与实现一致）

### 测试
- 171 passed、ruff 通过（新增 23 条回归用例：locator 归一化 7 条、`_basename` 跨平台、`_looks_like_path` / 非路径值不截断、`AsyncElement` 参数还原与 `all`、tag 边界（`L1` vs `L10`、多标签分隔）、tag CSV 缺列、用例 ID 严格、marker 白名单、`take_record_file`、`_safe_version`、`slow_time` 解析、`_case_title`、`retries` 非法值、`@log` 的 staticmethod/classmethod/脱敏、注册表原子写与损坏提示、`init` 建 `images/`）
- 验证 `import just_go` 不再创建/删除产物目录（预置 `cache/report` 文件在 import 后仍存在）
- 模拟安装布局（把 `just_go` 拷到临时目录后 import）：`_build_templates("all")` 的 19 个模板全部成功加载
- 实际项目验证：登录用例 1 passed（13.09s，仓库源码路径）
- 未覆盖：异步 `_async_page_lifecycle` 无真实异步用例可跑，仅代码结构与单测层面检查；`image/finder.py` 两处改动无自动化测试（cv2 为可选依赖，CI 不安装）

## [0.3.0] - 2026-11-12

### 新增
- **属性式元素声明**：`element(selector, 描述, sensitive)` / `async_element()` 声明页面元素，访问后直接调 Playwright 动作，自动记日志与 Allure 步骤；`Element` / `AsyncElement` 从 `just_go.web` 导出，`.native` 取原生 Locator，链式定位（`first` / `nth` / `filter` / `get_by_*`）保持包装
- **屏幕找图能力**：合入 `image_recognition` 到 `just_go/_internal/image/`（模板匹配、截图、鼠标动作），对外门面 `just_go.image`
  （`find_image` / `wait_image` / `grab` / `screen_size` / `IMAGE_PATH`）；断言新增 `assert_image` / `assert_not_image`
- **图像识别可选依赖**：`just-go[image]`（numpy / opencv-python-headless / pillow / mss），不装不影响框架导入与运行（门面按需惰性取实现）
- **项目级配置覆盖**：`<项目根>/config.ini` 叠加框架默认配置，只写要改的项；`just-go init` 生成该项目级模板
- **日志用例标识**：每条用例的日志行带 `[用例标识]` 前缀（loguru patcher + contextvars），未设置时格式与原来一致
- **图像异常体系**：`ImageRecognitionError` 为域根共 15 类并入 `just_go/_internal/errors.py`，`just_go/errors.py` 对外导出 13 个
- **CLI**：`just-go init` 在机器无 pipenv 时提示跳过虚拟环境创建，不再抛 `TypeError`

### 变更（不兼容）
- **模块拆分**：删除 `just_go/core.py`，拆为 `just_go/config.py`（`config` / `setup_env`）、`just_go/log.py`（`log` / `logger`）、`just_go/case.py`（`CaseControl`）；模板、文档与示例 import 全部同步迁移
- **PO 模板结构**：元素类（`xxx_page_ele.py`）不再继承 `BasePage`，只做 `element` 声明；页面类在 `__init__` 里绑定 `self.page`；断言独立到 `pages/asserts/asserts.py` 的 `Asserts`，`PageExport` 只继承 `BasePage`，通过 `__getattr__` 把 `assert_` 前缀转发给 `Asserts`，用例写法（`page.assert_visible(...)`）不变
- **`IMAGE_PATH` 语义**：直接取测试项目根 `ROOTDIR`，模板图目录由用户自行拼接；删除 `config.framework.image_path` 配置项，不带目录的 `find_image("btn")` 现在找 `<项目根>/btn.png`
- 模板文件统一去掉 `# coding=utf-8` 声明、清理 BOM，并补 `pages/asserts/` 的 package-data

### 修复
- **登录态复用从未生效**：`launch_persistent_context()` 不接受 `storage_state` 参数，改为 `launch()` + `browser.new_context()` 两段式；`_page_setup()` 拆为 `launch` / `context` 两组参数，去掉临时 `user_data_dir`
- **首次运行死锁**：`storage_state` 文件由登录用例自身产出，启动时校验存在会永久卡住首次运行；改为存在才加载、缺失跳过且仅提示一次
- **Allure「行为」空分组**：`epic` / `feature` / `story` 仅在 CSV 对应列有值时才添加，避免出现无 value 的空分组
- **`CaseControl` 误判**：兼容 `case_base` / `base_case` 两种基类文件名；只校验函数（`inspect.isfunction`），`settings` / `data` 等类属性不再被当成用例方法
- **录屏 ffmpeg 定位**：`FFMPEG_PATH` 按 `config.framework.ffmpeg_path` → PATH → `~/.just-go/ffmpeg` 多级解析，一次安装供所有项目与虚拟环境复用
- **运行时依赖声明**：`pyproject.toml` 补齐 `loguru`、`allure-python-commons`，避免干净环境安装后导入报 `ModuleNotFoundError`

### 测试
- 全量 140 用例通过、ruff 通过（新增 `tests/test_element.py` 及 image 相关用例）
- 实际项目验证：登录用例通过，`state.json` 复用生效（无登录动作、无缺失告警）
- 生成骨架编译与导入通过；wheel 内含 `templates/gui/pages/asserts/asserts.py`

## [0.2.0] - 2026-10-22

### 新增
- **异步支持**：协程用例可直接使用web异步方法
- **分类导入**：用户通过公开模块导入
- **内部实现隐藏**：代码全部移入 `just_go/_internal/`，外层同名文件仅做 re-export 壳
- **setup_env()**：`just_go.core` 提供 `setup_env(base_urls, case_base_url="")`，一行替代 conftest.py 里的多环境样板代码

### 重构
- **CLI 精简**：删除 pipenv 虚拟环境引导死代码（`_ensure_pipenv_runtime`/`_pipenv_install`/`_parse_pyproject_deps`/`_install_core`/`_install_all_py`/`_pipenv_venv_path`/`_is_venv`）
- `just-go install` 只安装系统级工具（playwright 浏览器/allure 报告工具/ffmpeg 录屏编码器），Python 依赖由项目 Pipfile 自动安装
- 删除 `cmd_run` 里的 PYTHONPATH 回退逻辑

### 修复
- 见代码

### 测试
- 全量 109 用例通过

## [0.1.9] - 2026-10-21

### 新增
- 项目独立虚拟环境创建与使用

### 修复
- 无

### 测试
- 全量 102 用例通过、ruff 通过

## [0.1.8] - 2026-10-21

### 新增
- Allure 报告默认**单文件 HTML**（`--single-file`）、**中文界面**（`--lang zh`）、**标题为被测项目名**
  （`--name`）；参数按 allure 版本自动启用：`>=2.24` 单文件，`>=2.30` 报告名/语言
- 默认 allure 版本升至 2.30.0（`--name`/`--lang` 自 2.24 起被移除、2.30 恢复），新装即具备完整报告能力
- `just-go version` / `just-go --version` 版本查询命令（无需 pipenv / 框架依赖即可执行，
  已安装包元数据优先，源码运行回退读取 pyproject.toml）
- `config.ini` 新增 `report_name` / `report_language`（缺省=被测项目名 / 中文）

### 修复
- 修复 allure 2.24-2.29 无 `--name`/`--lang` 选项时参数被误当成结果目录的兼容问题
  （按版本自动跳过，老版本仅加 `--single-file`）

### 测试
- 新增 `tests/test_tools.py` 6 用例（GenerateReport 版本探测与命令组装），全量 102 用例通过、ruff 通过

## [0.1.5] - 2026-10-20

### 新增
- 多浏览器支持：`config.run.browser_type`（chromium / firefox / webkit）
- 登录态复用：`config.run.storage_state` 加载已保存登录态，跨用例免重复登录
- 多环境切换：`--env dev/test/prod` 写入 `JUSTGO_ENV`，骨架 conftest 按环境加载被测地址
- 失败自动重试：骨架默认 `--reruns=1 --reruns-delay=1`，支持 `@pytest.mark.flaky` 单用例覆盖
- 通用页面基类：init 骨架 `pages/base_page.py` 由空白模板改为现成实现
  （fill/click/wait_visible/get_text/is_visible/select_option/press/多标签页）
- 数据驱动工具：`just_go.data` 加载 JSON/CSV 测试数据供 pytest 参数化
- 接口令牌注入：`Request.set_token(token, prefix, header_name)` 全局请求头注入
- 框架自身单元测试：`tests/`（parse_tag / settings / exceptions / assertion / plugin / data / request）
- CI 测试流水线：`.github/workflows/test.yml`（push/PR 自动 pytest + ruff）
- PyPI 元数据：license（MIT，PEP 639 表达式）、authors、keywords、classifiers

### 重构与修复
- `just_go/__init__.py` 改显式导入 + `__all__`，消除 star import 隐式依赖链
- `plugin.py` 全部名字改显式导入（修复 `Function` 等依赖隐式链的潜在 NameError）
- `browser_utils.py` 去重 playwright 导入、修正 `expect` re-export、补 `__all__`
- `controller.py` 修复 `not in` 写法；`settings.py` 移除未用导入
- 全项目通过 ruff 检查（配置见 pyproject.toml `[tool.ruff]`）
- README 补充「浏览器与登录态」「多环境切换」「失败重试」「数据驱动」「接口令牌」说明

## [0.1.4] - 2026-10-20

### 重构
- init 骨架模板抽离为 `just_go/templates/` 独立文件，随包发布（不再内联于 cli.py）
- README 补充「浏览器与登录态」「多环境切换」「失败重试」说明（与模板同步）

## [0.1.3] - 2026-10-20

### 新增
- PyPI 发布自动化：GitHub Actions + Trusted Publishing，打 `v*` tag 自动构建发布
- `pyproject.toml` 补充项目主页与仓库链接

## [0.1.2] - 未记录

（早期发布版本，本次整理前无变更记录）

## [0.1.0] - 首次发布

（早期发布版本，本次整理前无变更记录）
