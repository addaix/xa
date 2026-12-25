"""What a session is started with is stated on its own line, whatever the environment of
the tmux server that hosts it: the account's home, on this machine and over SSH."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from xa import claude_cli as ccli
from xa import claude_env as cenv
from xa import tmux as tm
from xa.hosts.ssh import SSHHost

needs_tmux = pytest.mark.skipif(
    shutil.which("tmux") is None, reason="tmux not installed"
)

#: What the tmux server of another account's session holds.
OTHERS = {
    "CLAUDE_CONFIG_DIR": "/h/other",
    "XA_CLAUDE_HOME": "/h/other",
    "CLAUDECODE": "1",
    "CLAUDE_CODE_SESSION_ID": "other-session",
    **{name: "value-other" for name in (*cenv.CREDENTIAL_VARS, *cenv.DROPPED_VARS)},
}


@pytest.fixture
def record(tmp_path, monkeypatch):
    """``record(start)``: the environment and arguments of the claude ``start(name,
    claude_bin)`` runs, in a tmux server that holds ``OTHERS`` and another ``HOME``."""
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    out, claude = tmp_path / "out", tmp_path / "bin" / "claude"
    claude.parent.mkdir()
    claude.write_text(
        '#!/bin/sh\n[ "$1" = --help ] && exit 0\n'
        f'{{ pwd; echo "$*"; env; }} > {shlex.quote(str(out))}.part\n'
        f"mv {shlex.quote(str(out))}.part {shlex.quote(str(out))}\nsleep 30\n"
    )
    claude.chmod(0o755)
    sock = tmp_path / f"tmux-{os.getuid()}" / "default"
    server = {**os.environ, **OTHERS, "HOME": "/h/other-user"}
    subprocess.run(
        ["tmux", "new-session", "-d", "-s", "keep", "sleep 60"], env=server, check=True
    )

    def run(start) -> tuple[list[str], dict]:
        start(f"xa-test-{uuid.uuid4().hex[:8]}", str(claude))
        deadline = time.time() + 20
        while not out.exists() and time.time() < deadline:
            time.sleep(0.05)
        lines = out.read_text().splitlines()
        return lines[:2], dict(ln.split("=", 1) for ln in lines[2:] if "=" in ln)

    yield run
    subprocess.run(["tmux", "-S", str(sock), "kill-server"], capture_output=True)


def _nothing_of_others(env: dict) -> bool:
    return not {v for v in env.values() if "other" in v and v != env.get("PATH")}


@needs_tmux
@pytest.mark.parametrize("second", [False, True])
def test_a_session_of_this_machine_runs_under_the_home_it_was_given(
    record, tmp_path, monkeypatch, second
):
    for name in (*OTHERS, "CLAUDE_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    user = tmp_path / "user"
    monkeypatch.setenv("HOME", str(user))
    home = tmp_path / "second" if second else user / ".claude"
    if (
        not second
    ):  # else the line would leave the shell this very account's credentials
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "third"))
    _, env = record(
        lambda name, claude: ccli.prepare_spawn(
            name, cwd=str(tmp_path), claude_bin=claude, claude_home=home
        )
    )
    assert env.get("CLAUDE_CONFIG_DIR") == (str(home) if second else None)
    if not second:
        assert env["HOME"] == str(user)
    env.pop("HOME")
    assert "XA_CLAUDE_HOME" not in env and _nothing_of_others(env)


@needs_tmux
@pytest.mark.parametrize(
    "remote_home, stated",
    [
        ("~/.claude", None),
        ("~/.claude/", None),
        ("{user}/.claude", None),  # the default home, by its whole path
        ("~/my second", "{user}/my second"),
        ("/h/b", "/h/b"),
    ],
)
@pytest.mark.parametrize("resumed", [False, True])
def test_a_session_of_an_ssh_host_runs_under_the_home_of_the_host(
    record, tmp_path, monkeypatch, remote_home, stated, resumed
):
    """The ssh command is run by a shell here, with the login's environment."""
    user = tmp_path / "the user"
    cwd = tmp_path / "a b"
    cwd.mkdir()
    login = {**os.environ, "HOME": str(user), "SHELL": "/bin/sh"}

    def over_ssh(self, argv, **kwargs):
        return subprocess.run(
            ["sh", "-c", argv[-1]], env=login, capture_output=True, text=True
        )

    monkeypatch.setattr(SSHHost, "_run", over_ssh)

    def start(name, claude):
        host = SSHHost(
            "dev",
            host="devbox",
            cache_dir=tmp_path / "cache",
            claude_bin=claude,
            remote_claude_home=remote_home.format(user=user),
        )
        if resumed:
            return host.resume("sid 1", cwd=str(cwd), name=name)
        return host.spawn(name, cwd=str(cwd))

    (where, args), env = record(start)
    assert Path(where).resolve() == cwd.resolve()
    assert args == ("--resume sid 1" if resumed else "")
    assert env["HOME"] == str(user)
    assert env.get("CLAUDE_CONFIG_DIR") == (stated and stated.format(user=user))
    assert "XA_CLAUDE_HOME" not in env and _nothing_of_others(env)


def test_an_ssh_start_that_fails_says_which(tmp_path, monkeypatch):
    done = subprocess.CompletedProcess([], 1, "", "duplicate session: n\n")
    monkeypatch.setattr(SSHHost, "_run", lambda self, argv, **k: done)
    host = SSHHost("dev", host="devbox", cache_dir=tmp_path)
    with pytest.raises(RuntimeError, match="ssh spawn failed: duplicate session: n"):
        host.spawn("n", cwd="/w")
    with pytest.raises(RuntimeError, match="ssh resume failed: duplicate session: n"):
        host.resume("sid", cwd="/w")


def test_a_child_environment_with_a_home_has_no_other_choice_of_home():
    mine = {"XA_CLAUDE_HOME": "/h/a", "CLAUDE_CONFIG_DIR": "/h/a"}
    assert cenv.child_env(mine, home="/h/b") == {"CLAUDE_CONFIG_DIR": "/h/b"}
    assert cenv.child_env(mine) == mine


def test_a_line_a_person_pastes_leaves_their_home_alone():
    line = cenv.account_env_tokens(Path.home() / ".claude", environ={}, markers=())
    assert not any(token.startswith("HOME=") for token in line)
