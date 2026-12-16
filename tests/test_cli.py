# -*- coding: utf-8 -*-
"""cli：被测项目独立 pipenv 环境路由 + shell 命令"""
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from just_go import cli  # noqa: E402


class FakeResult:
    def __init__(self, returncode=0, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class _Args:
    """构造 cmd_install 需要的参数对象"""

    def __init__(self, component, version=None):
        self.component = component
        self.version = version


def _mk_project(tmp_path, with_pipfile=True):
    proj = tmp_path / "demo"
    proj.mkdir()
    if with_pipfile:
        (proj / "Pipfile").write_text("[packages]\njust-go = \"*\"\n", encoding="utf-8")
    return proj


def test_project_venv_path_ok(tmp_path, monkeypatch):
    """项目有 Pipfile 且 pipenv venv 存在时返回 venv 路径"""
    proj = _mk_project(tmp_path)
    venv = tmp_path / "venvs" / "demo"
    venv.mkdir(parents=True)
    monkeypatch.setattr(cli.shutil, "which", lambda name: "pipenv")
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: FakeResult(stdout=str(venv)))
    assert cli._project_venv_path(str(proj)) == str(venv)


def test_project_venv_path_no_pipfile(tmp_path, monkeypatch):
    """项目无 Pipfile 时不查询（返回 None）"""
    proj = _mk_project(tmp_path, with_pipfile=False)
    calls = []
    monkeypatch.setattr(cli.shutil, "which", lambda name: "pipenv")
    monkeypatch.setattr(
        cli.subprocess, "run", lambda *a, **k: calls.append(a) or FakeResult(stdout="x")
    )
    assert cli._project_venv_path(str(proj)) is None
    assert calls == []


def test_project_venv_path_no_venv(tmp_path, monkeypatch):
    """pipenv --venv 无结果/目录不存在时返回 None"""
    proj = _mk_project(tmp_path)
    monkeypatch.setattr(cli.shutil, "which", lambda name: "pipenv")
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: FakeResult(returncode=1))
    assert cli._project_venv_path(str(proj)) is None


def test_cmd_run_uses_project_venv(tmp_path, monkeypatch):
    """被测项目有 venv：用 pipenv run 执行，不注入框架源码"""
    proj = _mk_project(tmp_path)
    calls = []
    monkeypatch.setattr(cli, "_project_venv_path", lambda root: str(tmp_path / "venv"))
    monkeypatch.setattr(
        cli.shutil, "which", lambda name: "pipenv" if name == "pipenv" else None
    )
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: calls.append((a, k)) or FakeResult())
    args = SimpleNamespace(target=str(proj), output=None, pytest_args=[], parallel=None)
    cli.cmd_run(args)
    pos_args, kwargs = calls[0]
    cmd = pos_args[0]
    assert cmd[0] == "pipenv" and cmd[1] == "run" and cmd[3] == "-m" and cmd[4] == "pytest"
    assert "-p" in cmd
    assert kwargs["cwd"] == str(proj)
    # 独立环境模式：不注入框架根到 PYTHONPATH
    env = kwargs["env"]
    assert env["JUSTGO_PROJECT_ROOT"] == str(proj)
    assert env["JUSTGO_PROJECT_NAME"] == "demo"
    assert "PYTHONPATH" not in env or cli.FRAMEWORK_ROOT not in env["PYTHONPATH"]


def test_cmd_run_fallback_to_framework(tmp_path, monkeypatch):
    """被测项目无 venv：用当前 Python 环境直接执行"""
    proj = _mk_project(tmp_path, with_pipfile=False)
    calls = []
    monkeypatch.setattr(cli, "_project_venv_path", lambda root: None)
    monkeypatch.setattr(cli.subprocess, "run", lambda *a, **k: calls.append((a, k)) or FakeResult())
    args = SimpleNamespace(target=str(proj), output=None, pytest_args=[], parallel=None)
    cli.cmd_run(args)
    pos_args, kwargs = calls[0]
    cmd = pos_args[0]
    assert cmd[0] == sys.executable
    assert "PYTHONPATH" not in kwargs["env"] or cli.FRAMEWORK_ROOT not in kwargs["env"].get("PYTHONPATH", "")


def test_cmd_shell_auto_creates_env(tmp_path, monkeypatch):
    """shell：旧项目自动生成 Pipfile、创建环境后进入 shell"""
    proj = _mk_project(tmp_path, with_pipfile=False)
    calls = []
    monkeypatch.setattr(cli, "_project_venv_path", lambda root: None)
    monkeypatch.setattr(
        cli.shutil, "which", lambda name: "pipenv" if name == "pipenv" else None
    )
    monkeypatch.setattr(cli.subprocess, "call", lambda *a, **k: calls.append(a[0]) or 0)
    args = SimpleNamespace(target=str(proj))
    assert cli.cmd_shell(args) == 0
    assert (proj / "Pipfile").exists()
    assert "just-go" in (proj / "Pipfile").read_text(encoding="utf-8")
    assert calls == [["pipenv", "install", "--skip-lock"], ["pipenv", "shell"]]
    assert "shell" in calls[-1]


def test_cmd_shell_existing_env_skips_install(tmp_path, monkeypatch):
    """shell：项目已有 venv 时不重复安装，直接进入"""
    proj = _mk_project(tmp_path)
    calls = []
    monkeypatch.setattr(cli, "_project_venv_path", lambda root: str(tmp_path / "venv"))
    monkeypatch.setattr(
        cli.shutil, "which", lambda name: "pipenv" if name == "pipenv" else None
    )
    monkeypatch.setattr(cli.subprocess, "call", lambda *a, **k: calls.append(a[0]) or 0)
    args = SimpleNamespace(target=str(proj))
    cli.cmd_shell(args)
    assert calls == [["pipenv", "shell"]]


def test_save_registry_is_atomic(tmp_path, monkeypatch):
    """注册表先写临时文件再替换：不残留半成品，写坏时旧文件也不受影响"""
    monkeypatch.setattr(cli, "REGISTRY_DIR", str(tmp_path))
    monkeypatch.setattr(cli, "REGISTRY_FILE", str(tmp_path / "projects.json"))
    cli.save_registry({"demo": "/x"})
    assert cli.load_registry() == {"demo": "/x"}
    # 临时文件不残留在 ~/.just-go
    assert [p.name for p in tmp_path.iterdir()] == ["projects.json"]


def test_load_registry_reports_corrupted_file(tmp_path, monkeypatch, capsys):
    """注册表 JSON 损坏时给出提示，而不是静默当成“没有注册项目”"""
    broken = tmp_path / "projects.json"
    broken.write_text("{oops", encoding="utf-8")
    monkeypatch.setattr(cli, "REGISTRY_FILE", str(broken))
    assert cli.load_registry() == {}
    assert "注册表读取失败" in capsys.readouterr().out


def test_cmd_init_creates_images_dir(tmp_path, monkeypatch):
    """init 骨架要预建 images/：IMAGE_PATH 就是项目根，用户需要明确的放图位置"""
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)  # 跳过 pipenv
    target = tmp_path / "proj"
    assert cli.cmd_init(SimpleNamespace(target=f"{target}[gui]")) == 0
    assert (target / "images").is_dir()
    assert (target / "pages" / "base_page.py").is_file()


def test_cmd_init_does_not_generate_config_ini(tmp_path, monkeypatch):
    """init 不生成 config.ini：常改的项都在 conftest.py，路径类的项按需自建"""
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)  # 跳过 pipenv
    target = tmp_path / "proj"
    assert cli.cmd_init(SimpleNamespace(target=f"{target}[all]")) == 0
    assert not (target / "config.ini").exists()
    # conftest 里保留 config.run.* 的覆盖示例
    conftest = (target / "conftest.py").read_text(encoding="utf-8")
    assert "config.run.slow_time" in conftest


def test_cmd_init_scaffold_collects(tmp_path, monkeypatch):
    """init 生成的骨架必须能被 pytest 收集：CaseControl 要求方法名含用例文件名"""
    import subprocess

    monkeypatch.setattr(cli.shutil, "which", lambda name: None)  # 跳过 pipenv
    target = tmp_path / "proj"
    assert cli.cmd_init(SimpleNamespace(target=f"{target}[all]")) == 0

    r = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        cwd=str(target),
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": cli.FRAMEWORK_ROOT},
    )
    assert r.returncode == 0, r.stdout + r.stderr
    assert "test_login_1" in r.stdout
    assert "test_login_2" in r.stdout


def test_template_cases_do_not_share_file_name_rule():
    """模板里每个用例文件只能放同 ID 的用例，否则收集阶段 CaseError"""
    templates, _ = cli._build_templates("gui")
    for rel, content in templates.items():
        if not rel.startswith("cases/login/test_"):
            continue
        stem = os.path.splitext(os.path.basename(rel))[0]
        for line in content.splitlines():
            line = line.strip()
            if not line.startswith("def test_"):
                continue
            method = line.split("(")[0].removeprefix("def ")
            assert stem == method or stem.startswith(method + "_") or method in stem, (
                f"{rel}: 方法 {method} 与文件名 {stem} 不匹配"
            )


def test_install_record_installs_both_encoders(monkeypatch):
    """install record：page 模式装 Playwright 编码器，desktop 模式装桌面 ffmpeg"""
    from just_go import cli

    calls = []
    monkeypatch.chdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    monkeypatch.delenv("JUSTGO_SKIP_PROJECT_VENV", raising=False)
    monkeypatch.setattr(cli, "_project_venv_path", lambda root: None)
    monkeypatch.setattr(cli, "playwright_ffmpeg_path", lambda: "")
    monkeypatch.setattr(cli.subprocess, "call", lambda cmd, *a, **k: calls.append(cmd) or 0)
    monkeypatch.setattr(cli, "_install_ffmpeg", lambda version=None: calls.append("desktop") or 0)
    monkeypatch.setattr(cli, "FFMPEG_PATH", "/fake/ffmpeg")

    assert cli._install_record() == 0
    assert calls[0][1:] == ["-m", "playwright", "install", "ffmpeg"]
    assert "desktop" in calls


def test_install_record_idempotent_when_encoder_present(monkeypatch, tmp_path):
    """编码器已在时不重复调用 playwright install（避免每次都联网）"""
    from just_go import cli

    calls = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "playwright_ffmpeg_path", lambda: "/fake/ffmpeg-win64.exe")
    monkeypatch.setattr(cli.subprocess, "call", lambda cmd, *a, **k: calls.append(cmd) or 0)
    monkeypatch.setattr(cli, "_install_ffmpeg", lambda version=None: 0)
    monkeypatch.setattr(cli, "FFMPEG_PATH", "/fake/ffmpeg")

    assert cli._install_record() == 0
    assert calls == []


def test_install_component_choices_are_playwright_allure_record_all():
    """install 组件只有 playwright / allure / record / all（ffmpeg 已合并进 record）"""
    from just_go import cli

    parser = cli.build_parser()
    assert parser.parse_args(["install", "record"]).component == "record"
    with pytest.raises(SystemExit):
        parser.parse_args(["install", "ffmpeg"])


def test_install_ffmpeg_points_to_record(capsys):
    """旧命令 `install ffmpeg` 要直接告知改用 record，而不是甩 invalid choice"""
    from just_go import cli

    with pytest.raises(SystemExit) as exc:
        cli.main(["install", "ffmpeg"])
    msg = str(exc.value)
    assert "install record" in msg
    assert "已合并" in msg


def test_install_record_via_main(monkeypatch, tmp_path):
    """`install record` 经 main 走通（确保迁移提示没误伤正常命令）"""
    from just_go import cli

    called = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "_install_record", lambda version=None: called.append(version) or 0)
    assert cli.main(["install", "record"]) == 0
    assert called == [None]


def test_install_all_includes_record_once(monkeypatch, tmp_path):
    """all 里录屏只出现一次（之前 ffmpeg + record 会装两遍）"""
    from just_go import cli

    seen = []
    monkeypatch.setattr(cli, "_install_playwright", lambda: 0)
    monkeypatch.setattr(cli, "_install_allure", lambda version=None: 0)
    monkeypatch.setattr(cli, "_install_record", lambda version=None: seen.append("record") or 0)

    assert cli.cmd_install(_Args(component="all", version=None)) == 0
    assert seen == ["record"]


def test_install_record_routes_encoder_to_project_venv(tmp_path, monkeypatch):
    """项目有独立虚拟环境时，编码器要用项目解释器装（revision 才对得上）"""
    from just_go import cli

    proj = _mk_project(tmp_path)
    venv = tmp_path / "venvs" / "demo"
    venv.mkdir(parents=True)
    monkeypatch.chdir(proj)
    monkeypatch.delenv("JUSTGO_SKIP_PROJECT_VENV", raising=False)

    calls = []
    monkeypatch.setattr(cli, "playwright_ffmpeg_path", lambda: "")
    monkeypatch.setattr(cli, "_project_venv_path", lambda root: str(venv))
    monkeypatch.setattr(cli.shutil, "which", lambda name: "pipenv")
    monkeypatch.setattr(cli.subprocess, "call", lambda cmd, *a, **k: calls.append(cmd) or 0)
    monkeypatch.setattr(cli, "_install_ffmpeg", lambda version=None: 0)
    monkeypatch.setattr(cli, "FFMPEG_PATH", "/fake/ffmpeg")

    assert cli._install_record() == 0
    assert calls[0][:2] == ["pipenv", "run"]
    assert calls[0][-3:] == ["playwright", "install", "ffmpeg"]


def test_install_record_skips_encoder_when_present(tmp_path, monkeypatch):
    """编码器已在时不重复下载，也不需要路由"""
    from just_go import cli

    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(cli, "playwright_ffmpeg_path", lambda: "/fake/ffmpeg-win64.exe")
    monkeypatch.setattr(cli.subprocess, "call", lambda cmd, *a, **k: calls.append(cmd) or 0)
    monkeypatch.setattr(cli, "_install_ffmpeg", lambda version=None: 0)
    monkeypatch.setattr(cli, "FFMPEG_PATH", "/fake/ffmpeg")

    assert cli._install_record() == 0
    assert calls == []


def test_cli_importable_without_pytest_or_allure():
    """回归：CLI 不能在导入阶段拉起 pytest/allure

    全新环境只装框架依赖（pyproject 的 dependencies 里没有 pytest），
    若 cli 的导入链经过 tools.py（顶层 import pytest/allure），`just-go -h`
    会直接 ModuleNotFoundError。这里用子进程隔离，屏蔽这些模块后导入 cli。
    """
    import subprocess

    code = (
        "import sys\n"
        "class Block:\n"
        "    def find_spec(self, fullname, path=None, target=None):\n"
        "        if fullname.split('.')[0] in {'pytest','_pytest','allure','allure_commons'}:\n"
        "            raise ModuleNotFoundError(fullname, name=fullname)\n"
        "        return None\n"
        "sys.meta_path.insert(0, Block())\n"
        "import just_go.cli as cli\n"
        "cli.build_parser()\n"
        "print('ok')\n"
    )
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run(
        [sys.executable, "-c", code], cwd=root, capture_output=True, text=True
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().endswith("ok")
