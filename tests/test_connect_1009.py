"""1009 作者：「连接 AI」一个模块——本机客户端一键写配置（写前备份、写完报结果、可撤销）。

测试一律用临时配置路径（CLAUDE_CONFIG_DIR / LWA_CLAUDE_DESKTOP_CONFIG 指到 tmp），绝不碰真的 Claude Code / Claude Desktop 配置。
真跑 claude 命令的那条默认跳过（LWA_TEST_REAL_CLAUDE=1 才跑，也只写临时目录）。
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from link_brain import cli, connect


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    desk = tmp_path / "AppData" / "Claude" / "claude_desktop_config.json"
    monkeypatch.setenv(connect.ENV_DESKTOP, str(desk))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cc"))
    (tmp_path / "cc").mkdir()
    real_home_cc = Path.home() / ".claude.json"
    before = real_home_cc.stat().st_mtime_ns if real_home_cc.exists() else None
    yield tmp_path, desk
    after = real_home_cc.stat().st_mtime_ns if real_home_cc.exists() else None
    assert before == after, "测试碰了真的 ~/.claude.json"


def _out(capsys) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_desktop_add_backup_keep_others_and_undo(sandbox, capsys):
    tmp, desk = sandbox
    desk.parent.mkdir(parents=True)
    desk.write_text(json.dumps({"preferences": {"x": 1}, "mcpServers": {"other": {"command": "node"}}}), "utf-8")
    assert cli.main(["connect", "add", "claude-desktop"]) == 0
    out = _out(capsys)
    assert out["ok"] is True and out["changed"] is True and "Claude Desktop" in out["message"]
    data = json.loads(desk.read_text("utf-8"))
    assert data["preferences"] == {"x": 1} and "other" in data["mcpServers"]
    spec = data["mcpServers"]["lwa"]
    assert spec["args"] == ["-m", "link_brain", "mcp"] and spec["env"]["LINK_BRAIN_VAULT"] and spec["env"]["PYTHONPATH"]
    assert Path(out["backup"]).is_file()  # 写前备份
    assert cli.main(["connect", "add", "claude-desktop"]) == 0 and _out(capsys)["changed"] is False
    st = connect.status()
    assert st["clients"]["claude-desktop"]["connected"] is True
    assert cli.main(["connect", "remove", "claude-desktop"]) == 0 and _out(capsys)["changed"] is True
    data = json.loads(desk.read_text("utf-8"))
    assert "lwa" not in data["mcpServers"] and "other" in data["mcpServers"] and data["preferences"] == {"x": 1}


def test_desktop_refuses_bad_json_and_missing_install(sandbox, capsys):
    tmp, desk = sandbox
    assert cli.main(["connect", "add", "claude-desktop"]) == 1
    assert "没找到 Claude Desktop" in _out(capsys)["message"]
    desk.parent.mkdir(parents=True)
    desk.write_text("{这不是 JSON", "utf-8")
    assert cli.main(["connect", "add", "claude-desktop"]) == 1
    assert "没敢改" in _out(capsys)["message"]
    assert desk.read_text("utf-8") == "{这不是 JSON"
    desk.write_text("", "utf-8")  # 空文件可以写
    assert cli.main(["connect", "add", "claude-desktop"]) == 0


def test_claude_code_add_uses_user_scope_and_undo(sandbox, capsys, monkeypatch):
    tmp, _ = sandbox
    cfg = tmp / "cc" / ".claude.json"
    cfg.write_text(json.dumps({"projects": {"x": {}}, "mcpServers": {}}), "utf-8")
    calls = []

    def fake(args, timeout=90):
        calls.append(list(args))
        data = json.loads(cfg.read_text("utf-8"))
        if args[:2] == ["mcp", "add"]:
            cut = args.index("--")
            env = dict(a.split("=", 1) for a in args[5:cut] if a != "-e")
            data["mcpServers"][args[2]] = {"type": "stdio", "command": args[cut + 1], "args": args[cut + 2:], "env": env}
        else:
            data["mcpServers"].pop(args[2], None)
        cfg.write_text(json.dumps(data), "utf-8")
        return 0, "ok"
    monkeypatch.setattr(connect, "_run_claude", fake)
    monkeypatch.setattr(connect, "claude_exe", lambda: "claude")
    assert cli.main(["connect", "add", "claude-code"]) == 0
    out = _out(capsys)
    assert out["ok"] and out["changed"] and Path(out["backup"]).is_file()
    add = calls[0]
    assert add[:5] == ["mcp", "add", "lwa", "-s", "user"] and add[add.index("--") + 2:] == ["-m", "link_brain", "mcp"]
    assert any(a.startswith("LINK_BRAIN_VAULT=") for a in add)
    assert connect.status()["clients"]["claude-code"]["connected"] is True
    assert cli.main(["connect", "add", "claude-code"]) == 0 and _out(capsys)["changed"] is False and len(calls) == 1
    assert cli.main(["connect", "remove", "claude-code"]) == 0 and _out(capsys)["changed"] is True
    assert calls[-1] == ["mcp", "remove", "lwa", "-s", "user"]
    assert json.loads(cfg.read_text("utf-8"))["projects"] == {"x": {}}  # 别的东西一律不碰


def test_claude_code_missing_cli_gives_command_to_copy(sandbox, capsys, monkeypatch):
    monkeypatch.setattr(connect, "claude_exe", lambda: None)
    assert cli.main(["connect", "add", "claude-code"]) == 1
    out = _out(capsys)
    assert out["manual"] is True and out["command"].startswith("claude mcp add lwa -s user -e ")


@pytest.mark.skipif(os.environ.get("LWA_TEST_REAL_CLAUDE") != "1", reason="真跑 claude 命令：LWA_TEST_REAL_CLAUDE=1 才跑（也只写临时目录）")
def test_real_claude_cli_writes_only_temp_config(sandbox, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    assert cli.main(["connect", "add", "claude-code"]) == 0
    data = json.loads((tmp_path / "cc" / ".claude.json").read_text("utf-8"))
    assert data["mcpServers"]["lwa"]["args"] == ["-m", "link_brain", "mcp"]
    assert cli.main(["connect", "remove", "claude-code"]) == 0


@pytest.fixture
def updated(sandbox, monkeypatch):
    """~/.link-brain 里有旧的 py 和更新后的 py-0.2.9，config.json 指到新的；各家配置都在临时目录。"""
    tmp, desk = sandbox
    from link_brain import sync_schedule
    home = tmp / "主 目录" / ".link-brain"
    (home / "py-0.2.9").mkdir(parents=True)
    (home / "config.json").write_text(json.dumps({"backend_dir": str(home / "py-0.2.9")}), "utf-8")
    monkeypatch.setenv("LINK_BRAIN_HOME", str(home))
    monkeypatch.setenv("CODEX_HOME", str(tmp / "codex"))
    monkeypatch.setattr(connect, "_home", lambda: tmp / "h")
    monkeypatch.setattr(sync_schedule, "refresh_tasks", lambda pattern, current: ([], []))
    old = lambda d="py": {"command": str(home / d / "Scripts" / "python.exe"), "args": ["-m", "link_brain", "mcp"],  # noqa: E731
                          "env": {"PYTHONPATH": str(home / d / "Lib" / "site-packages"), "LINK_BRAIN_VAULT": str(home / "py-books"), "LINK_BRAIN_AI_NAME": "小测"}}
    return tmp, desk, home, old


def _put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), "utf-8")


def test_refresh_moves_only_our_program_and_keeps_the_rest(updated, capsys):
    tmp, desk, home, old = updated
    new = {**old("py-0.2.9"), "disabled": True}
    other = {"command": str(home / "py" / "Scripts" / "python.exe"), "args": ["x.py"]}
    cursor, cc, codex = tmp / "h" / ".cursor" / "mcp.json", tmp / "cc" / ".claude.json", tmp / "codex" / "config.toml"
    for path, d in ((desk, "py"), (cursor, "py-0.2.8"), (cc, "py-repair-a1B2c3")):
        _put(path, {"keep": 1, "mcpServers": {"other": other, "lwa": {**old(d), "disabled": True}}})
    e = old()
    toml = (f"model = 'x'  # 我的注释\n[mcp_servers.lwa]\ncommand = {json.dumps(e['command'])}\nargs = ['-m', 'link_brain', 'mcp']\n"
            f"enabled = false\nenabled_tools = ['search']\ncwd = 'D:/库'\n[mcp_servers.lwa.env]\nPYTHONPATH = '{e['env']['PYTHONPATH']}'\n"
            f"LINK_BRAIN_VAULT = {json.dumps(str(home / 'py-books'), ensure_ascii=False)}\n")
    _put(codex, toml)

    assert cli.main(["connect", "refresh"]) == 0
    out = _out(capsys)
    assert out["moved"] == ["Claude Code", "Claude 桌面版", "Codex", "Cursor"] and "重启" in out["message"]
    for path in (desk, cursor, cc):
        assert json.loads(path.read_text("utf-8")) == {"keep": 1, "mcpServers": {"other": other, "lwa": new}}
    import tomllib
    before, after = tomllib.loads(toml), tomllib.loads(codex.read_text("utf-8"))
    before["mcp_servers"]["lwa"]["command"] = new["command"]
    before["mcp_servers"]["lwa"]["env"]["PYTHONPATH"] = new["env"]["PYTHONPATH"]
    assert after == before and "# 我的注释" in codex.read_text("utf-8")
    assert cli.main(["connect", "refresh"]) == 0 and _out(capsys)["moved"] == []          # 再跑一次什么都不动


@pytest.mark.parametrize("command", ["py-personal/Scripts/python.exe", "py/Scripts/别的.exe", "pyx/Scripts/python.exe", "../自己的/python.exe"])
def test_refresh_leaves_other_environments_alone(updated, capsys, command):
    _tmp, desk, home, old = updated
    _put(desk, {"mcpServers": {"lwa": {**old(), "command": str(home / command)}}})
    was = desk.read_bytes()
    assert cli.main(["connect", "refresh"]) == 0 and _out(capsys)["moved"] == [] and desk.read_bytes() == was


def test_refresh_reports_what_it_could_not_move_and_can_run_again(updated, monkeypatch, capsys):
    tmp, desk, home, old = updated
    _put(desk, '{"mcpServers": {"lwa": 坏的')
    _put(tmp / "h" / ".gemini" / "settings.json", "{ // 带注释，也没接过我们\n}")
    codex = tmp / "codex" / "config.toml"
    _put(codex, f"[mcp_servers.lwa]\ncommand = '{old()['command']}'\n")
    real = connect.storage.atomic_write_bytes

    def locked(path, data, *a, **k):
        if Path(path) == codex:
            raise PermissionError("被占用")
        return real(path, data, *a, **k)
    monkeypatch.setattr(connect.storage, "atomic_write_bytes", locked)
    was = codex.read_bytes()
    assert cli.main(["connect", "refresh"]) == 1
    out = _out(capsys)
    assert out["ok"] is False and [x.split("（")[0] for x in out["failed"]] == ["Claude 桌面版", "Codex"] and "管不到" in out["message"]
    assert codex.read_bytes() == was and "坏的" in desk.read_text("utf-8")                 # 原来的登记一个字没丢
    monkeypatch.setattr(connect.storage, "atomic_write_bytes", real)
    desk.unlink()
    assert cli.main(["connect", "refresh"]) == 0 and _out(capsys)["moved"] == ["Codex"]


def test_refresh_never_overwrites_a_change_made_meanwhile(updated, monkeypatch, capsys):
    """第一次替换时文件被占着，等重试的空当用户改了工具限制：用户改的要留下，程序路径也要换好。"""
    tmp, _desk, _home, old = updated
    codex = tmp / "codex" / "config.toml"
    body = "[mcp_servers.lwa]\ncommand = '" + old()["command"] + "'\nenabled_tools = {}\n"
    _put(codex, body.replace("{}", "['search']"))
    real, tries = os.replace, []

    def replace(src, dst):
        if Path(dst) == codex:
            tries.append(dst)
            if len(tries) == 1:
                _put(codex, body.replace("{}", "[]"))
                raise PermissionError("被占用")
        return real(src, dst)
    monkeypatch.setattr(os, "replace", replace)
    assert cli.main(["connect", "refresh"]) == 0 and _out(capsys)["moved"] == ["Codex"]
    import tomllib
    assert tomllib.loads(codex.read_text("utf-8"))["mcp_servers"]["lwa"] == {"command": old("py-0.2.9")["command"], "enabled_tools": []}


@pytest.mark.skipif(os.name != "nt", reason="Windows 计划任务")
def test_refresh_tells_a_missing_task_from_a_failed_query(tmp_path, monkeypatch):
    from link_brain import sync_schedule
    monkeypatch.setenv("LINK_BRAIN_HOME", str(tmp_path))
    monkeypatch.setenv("LINK_BRAIN_REMOTE_TASK", "LwaTestNone")
    monkeypatch.setattr(sync_schedule, "nightly_task_name", lambda: "LwaTestNone")
    monkeypatch.setattr(sync_schedule, "bili_task_name", lambda: "LwaTestNone")
    assert sync_schedule.refresh_tasks("^x", "y") == ([], [])
    real = sync_schedule._ps
    monkeypatch.setattr(sync_schedule, "_ps", lambda cmd: real("function Get-ScheduledTask { [CmdletBinding()]param($TaskName) Write-Error '拒绝访问' -Category PermissionDenied };" + cmd))
    moved, failed = sync_schedule.refresh_tasks("^x", "y")
    assert moved == [] and len(failed) == 3


@pytest.mark.skipif(os.name != "nt", reason="Windows 计划任务")
def test_refresh_moves_a_real_scheduled_task_and_keeps_its_time(tmp_path, monkeypatch):
    from link_brain import sync_schedule
    home = tmp_path / "主 目录" / ".link-brain"
    monkeypatch.setenv("LINK_BRAIN_HOME", str(home))
    name = f"LinkBrainTest{os.getpid()}"
    monkeypatch.setattr(sync_schedule, "nightly_task_name", lambda: name)
    monkeypatch.setattr(sync_schedule, "bili_task_name", lambda: name + "None")
    monkeypatch.setenv("LINK_BRAIN_REMOTE_TASK", name + "None2")
    q = sync_schedule._psq
    args = f'-m link_brain nightly --vault "{home / "py-0.2.8" / "库"}"'
    ok, out = sync_schedule._ps(
        f"$a=New-ScheduledTaskAction -Execute {q(home / 'py' / 'Scripts' / 'pythonw.exe')} -Argument {q(args)} -WorkingDirectory {q(home / 'py' / 'Lib' / 'site-packages')};"
        f"$b=New-ScheduledTaskAction -Execute {q(home / 'py' / 'Scripts' / 'mine.exe')} -WorkingDirectory {q(home / 'py')};"
        f"$c=New-ScheduledTaskAction -Execute {q(home / 'py' / 'Scripts' / 'python.exe')} -Argument 'other.py';"
        f"$t=New-ScheduledTaskTrigger -Daily -At 03:17; Register-ScheduledTask -TaskName {q(name)} -Action $a,$b,$c -Trigger $t | Out-Null;'ok'")
    if not ok:
        pytest.skip("这台机器不让注册计划任务：" + out[:80])
    try:
        assert sync_schedule.refresh_tasks(connect._managed_pattern(), str(home / "py-0.2.9")) == (["每晚同步"], [])
        want = [home / "py-0.2.9" / "Scripts" / "pythonw.exe", args, home / "py-0.2.9" / "Lib" / "site-packages", home / "py" / "Scripts" / "mine.exe", home / "py", home / "py" / "Scripts" / "python.exe"]
        got = ["$t.Actions[0].Execute", "$t.Actions[0].Arguments", "$t.Actions[0].WorkingDirectory", "$t.Actions[1].Execute", "$t.Actions[1].WorkingDirectory", "$t.Actions[2].Execute"]
        ok, out = sync_schedule._ps(f"$t=Get-ScheduledTask -TaskName {q(name)};" + ",".join(f"({g} -ceq {q(w)})" for g, w in zip(got, want))
                                    + ",($t.Triggers[0].StartBoundary -like '*03:17*') -join ','")
        assert ok and "False" not in out and out.count("True") == 7, out
        assert sync_schedule.refresh_tasks(connect._managed_pattern(), str(home / "py-0.2.9")) == ([], [])
    finally:
        sync_schedule._ps(f"Unregister-ScheduledTask -TaskName {q(name)} -Confirm:$false")
