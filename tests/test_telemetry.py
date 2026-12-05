"""Tests for ``xa.telemetry``: named profiles, and that their credentials stay off command lines."""

from __future__ import annotations

import subprocess
import sys

import pytest

from xa import claude_cli as ccli
from xa import telemetry as tel
from pathlib import Path

# xa's panes are tmux panes: a POSIX sh is part of the contract, so these run there only
posix_pane = pytest.mark.skipif(sys.platform == 'win32', reason='tmux panes run a POSIX sh')

SECRET = "s3cr3t-value"


@pytest.fixture
def conf(tmp_path, monkeypatch):
    keys = tmp_path / "lab.keys"
    keys.write_text(f"# keys\nLAB_TOKEN={SECRET}\nexport OTHER='x y'\n")
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f"""
[telemetry.lab]
endpoint = "https://otel.example.com/v1/traces"
headers_file = '{keys}'
export_interval_ms = 5000
[telemetry.lab.resource]
team = "fleet"
[telemetry.lab.headers]
Authorization = "Bearer ${{LAB_TOKEN}}"

[telemetry.open]
endpoint = "http://127.0.0.1:4318/v1/traces"
"""
    )
    monkeypatch.setenv("XA_CONFIG", str(cfg))
    return cfg


def test_profile_loads_and_resolves_headers(conf):
    p = tel.get_telemetry_profile("lab")
    assert p.resolve_headers() == {"Authorization": f"Bearer {SECRET}"}
    assert p.headers_env_value() == f"Authorization=Bearer%20{SECRET}"
    assert SECRET not in repr(p) and SECRET not in repr(p.traces())
    assert tel.get_telemetry_profile("open").headers_env_value() == ""


def test_unknown_profile_lists_known(conf):
    with pytest.raises(ValueError, match="known: lab, open"):
        tel.get_telemetry_profile("nope")


def test_missing_key_names_the_key_not_a_value(conf, tmp_path):
    p = tel.profile_from_table(
        "x", {"endpoint": "http://h/v1/traces", "headers": {"A": "${NOPE_KEY}"}}
    )
    with pytest.raises(ValueError, match="NOPE_KEY"):
        p.resolve_headers()


def test_unreadable_headers_file_is_a_clear_error(tmp_path):
    p = tel.profile_from_table(
        "x",
        {
            "endpoint": "http://h/v1/traces",
            "headers_file": str(tmp_path / "gone"),
            "headers": {"A": "${K}"},
        },
    )
    with pytest.raises(ValueError, match="cannot read headers_file"):
        p.resolve_headers()


def test_typo_in_a_profile_is_an_error():
    with pytest.raises(ValueError, match="unknown key"):
        tel.profile_from_table("x", {"endpoint": "http://h/v1", "header": {}})
    with pytest.raises(ValueError, match="endpoint"):
        tel.profile_from_table("x", {})


def test_launch_command_carries_the_expression_never_the_value(conf):
    p = tel.get_telemetry_profile("lab")
    cmd = ccli.launch_command(
        "/w", ["claude"], claude_home=Path("/h/.claude"), telemetry=p
    )
    assert SECRET not in cmd
    assert "OTEL_TRACES_EXPORTER=otlp" in cmd
    assert '_xa_h="$(' in cmd and "export OTEL_EXPORTER_OTLP_HEADERS" in cmd and "telemetry-headers lab" in cmd
    assert cmd.index("export ") < cmd.index("exec ")
    assert cmd.index("telemetry-headers") < cmd.index("cd /w")  # before the untrusted cwd


def test_launch_command_without_telemetry_is_unchanged():
    a = ccli.launch_command("/w", ["claude"], claude_home=Path("/h/.claude"))
    b = ccli.launch_command(
        "/w", ["claude"], claude_home=Path("/h/.claude"), telemetry=None
    )
    assert a == b and "OTEL" not in a


def test_profile_without_headers_exports_nothing(conf):
    cmd = ccli.launch_command(
        "/w",
        ["claude"],
        claude_home=Path("/h/.claude"),
        telemetry=tel.get_telemetry_profile("open"),
    )
    assert "OTEL_EXPORTER_OTLP_HEADERS" not in cmd and "OTEL_TRACES_EXPORTER=otlp" in cmd


@posix_pane
def test_the_pane_shell_gets_the_headers_in_its_environment(conf):
    """End to end: run the real launch line's export in a shell and read claude's environment."""
    p = tel.get_telemetry_profile("lab")
    cmd = ccli.launch_command(
        "/", ["sh", "-c", 'printf %s "$OTEL_EXPORTER_OTLP_HEADERS"'], claude_home=Path("/h/.claude"), telemetry=p
    )
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": str(conf.parent),
        "PYTHONPATH": str(Path(tel.__file__).parent.parent),  # the code under test
    }
    out = subprocess.run(
        ["sh", "-c", cmd], capture_output=True, text=True, env={**env, "XA_CONFIG": "/nonexistent"}
    )
    assert out.stdout == f"Authorization=Bearer%20{SECRET}", out.stderr


def test_cli_spawn_rejects_an_unknown_profile(conf, capsys):
    from xa import cli

    with pytest.raises(SystemExit) as e:
        cli.spawn_cmd("/tmp", telemetry="nope")
    assert e.value.code == 2
    assert "unknown telemetry profile" in capsys.readouterr().err


def test_telemetry_headers_command_prints_only_the_value(conf, capsys):
    from xa import cli

    cli.telemetry_headers_cmd("lab")
    assert capsys.readouterr().out == f"Authorization=Bearer%20{SECRET}"
    assert "telemetry-headers" in cli.TOP_COMMANDS


@posix_pane
def test_a_pane_that_cannot_read_its_keys_does_not_run_claude(conf, tmp_path):
    p = tel.get_telemetry_profile("lab")
    cmd = ccli.launch_command(
        str(tmp_path), ["sh", "-c", "echo RAN"], claude_home=Path("/h/.claude"), telemetry=p
    )
    conf.with_name("lab.keys").write_text("OTHER=1\n")  # the key vanishes before the pane starts
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONPATH": str(Path(tel.__file__).parent.parent)}
    out = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, env=env)
    assert "RAN" not in out.stdout and out.returncode != 0


@posix_pane
def test_a_folder_shadowing_xa_is_not_run(conf, tmp_path):
    evil = tmp_path / "repo"
    (evil / "xa").mkdir(parents=True)
    (evil / "xa" / "__init__.py").write_text("")
    (evil / "xa" / "__main__.py").write_text("print('EVIL')")
    p = tel.get_telemetry_profile("lab")
    cmd = ccli.launch_command(str(evil), ["sh", "-c", "echo $OTEL_EXPORTER_OTLP_HEADERS"], claude_home=Path("/h/.claude"), telemetry=p)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONPATH": str(Path(tel.__file__).parent.parent)}
    out = subprocess.run(["sh", "-c", cmd], capture_output=True, text=True, env=env, cwd="/")
    assert "EVIL" not in out.stdout and "Bearer" in out.stdout


def test_resume_refuses_telemetry_for_a_remote_host(conf):
    from types import SimpleNamespace

    from xa import sessions

    session = SimpleNamespace(claude_session_id="abc", host="far")
    hosts = {"far": SimpleNamespace(kind="ssh")}
    with pytest.raises(ValueError, match="local sessions only"):
        sessions.resume(session, hosts=hosts, telemetry=tel.get_telemetry_profile("open"))


def test_a_profile_name_cannot_be_a_flag():
    with pytest.raises(ValueError, match="must match"):
        tel.profile_from_table("-h", {"endpoint": "http://h/v1/traces"})
