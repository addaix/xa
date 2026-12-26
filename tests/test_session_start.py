"""What a session is started with is stated on its own line, whatever the environment of
the tmux server that hosts it: the account's home, on this machine and over SSH."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from xa import claude_cli as ccli
from xa import claude_env as cenv
from xa import tmux as tm
from xa.hosts.ssh import SSHHost

needs_tmux = pytest.mark.skipif(
    shutil.which("tmux") is None, reason="tmux not installed"
)

#: Not "claude": a test that looks it up by name must never find a real one.
FAKE = "xa-test-claude"

#: What the tmux server of another account's session holds. The names after the two
#: homes are given here once more, so that one missing from a list of xa's shows.
OTHERS = {
    "CLAUDE_CONFIG_DIR": "/h/other",
    "XA_CLAUDE_HOME": "/h/other",
    **{
        name: "value-other"
        for name in (
            "ANTHROPIC_BASE_URL",
            "ANTHROPIC_UNIX_SOCKET",
            "ANTHROPIC_BEDROCK_BASE_URL",
            "ANTHROPIC_BEDROCK_MANTLE_BASE_URL",
            "ANTHROPIC_VERTEX_BASE_URL",
            "ANTHROPIC_FOUNDRY_BASE_URL",
            "ANTHROPIC_FOUNDRY_RESOURCE",
            "ANTHROPIC_AWS_BASE_URL",
            "ANTHROPIC_GOOGLE_CLOUD_BASE_URL",
            "CLAUDE_CODE_USE_GATEWAY",
            "CLAUDE_CODE_USE_BEDROCK",
            "CLAUDE_CODE_USE_MANTLE",
            "CLAUDE_CODE_USE_VERTEX",
            "CLAUDE_CODE_USE_FOUNDRY",
            "CLAUDE_CODE_USE_ANTHROPIC_AWS",
            "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
            "ANTHROPIC_CUSTOM_HEADERS",
            "ANTHROPIC_CONFIG_DIR",
            "ANTHROPIC_AWS_API_KEY",
            "AWS_BEARER_TOKEN_BEDROCK",
            *cenv.CREDENTIAL_VARS,
            *cenv.DROPPED_VARS,
            *cenv.SESSION_VARS,
        )
    },
}


@pytest.fixture
def server(tmp_path, monkeypatch):
    """A tmux server that holds ``OTHERS`` and another ``HOME``. Its panes' shell adds a
    folder with a claude to PATH. ``server.record(start)`` gives the folder, arguments and
    environment of the claude that ``start(name, claude)`` runs."""
    out, bin_dir = tmp_path / "out", tmp_path / "bin"
    bin_dir.mkdir()

    def script(name: str, text: str) -> str:
        path = bin_dir / name
        path.write_text("#!/bin/sh\n" + text)
        path.chmod(0o755)
        return str(path)

    done = shlex.quote(str(out))
    claude = script(
        FAKE,
        '[ "$1" = --help ] && exit 0\n'
        f'{{ pwd; echo "$*"; env; }} > {done}.part\nmv {done}.part {done}\nsleep 30\n',
    )
    shell = script(
        "panes-shell",
        f'PATH={shlex.quote(str(bin_dir))}:$PATH SHELL_USED=1 exec /bin/sh "$@"\n',
    )
    conf = tmp_path / "tmux.conf"
    conf.write_text(f'set -g default-shell "{shell}"\n')

    def record(start) -> tuple[list[str], dict]:
        start(f"xa-test-{uuid.uuid4().hex[:8]}", claude)
        deadline = time.time() + 20
        while not out.exists() and time.time() < deadline:
            time.sleep(0.05)
        lines = out.read_text().splitlines()
        return lines[:2], dict(ln.split("=", 1) for ln in lines[2:] if "=" in ln)

    # a socket path must be short, so not under tmp_path
    with tempfile.TemporaryDirectory(dir="/tmp") as sockets:
        monkeypatch.setenv("TMUX_TMPDIR", sockets)
        subprocess.run(
            ["tmux", "-f", str(conf), "new-session", "-d", "-s", "keep", "sleep 60"],
            env={**os.environ, **OTHERS, "HOME": "/h/other-user"},
            check=True,
        )
        yield SimpleNamespace(record=record)
        sock = Path(sockets) / f"tmux-{os.getuid()}" / "default"
        subprocess.run(["tmux", "-S", str(sock), "kill-server"], capture_output=True)


def _of_others(env: dict) -> dict:
    return {k: v for k, v in env.items() if v in OTHERS.values() or "/h/other" in v}


@needs_tmux
@pytest.mark.parametrize("second", [False, True])
def test_a_session_of_this_machine_runs_under_the_home_it_was_given(
    server, tmp_path, monkeypatch, second
):
    """Started by an xa of a third account: what is unset for its own one is less."""
    for name in (*OTHERS, "CLAUDE_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    user = tmp_path / "user"
    monkeypatch.setenv("HOME", str(user))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "third"))
    home = tmp_path / "second" if second else user / ".claude"
    _, env = server.record(
        lambda name, claude: ccli.prepare_spawn(
            name, cwd=str(tmp_path), claude_bin=claude, claude_home=home
        )
    )
    assert env.get("CLAUDE_CONFIG_DIR") == (str(home) if second else None)
    assert env["HOME"] == str(user)
    assert _of_others(env) == {}


@pytest.fixture
def host(tmp_path, monkeypatch):
    """``host(home, claude)``: an ssh host whose commands a shell here runs, with the
    environment of a login of ``host.user``, which has no ``SHELL``."""
    user = tmp_path / "the user"
    (user / ".claude").mkdir(parents=True)
    login = {**os.environ, "HOME": str(user)}
    login.pop("SHELL", None)
    monkeypatch.setattr(
        SSHHost,
        "_run",
        lambda self, argv, **k: subprocess.run(
            ["sh", "-c", argv[-1]], env=login, capture_output=True, text=True
        ),
    )

    def make(home="~/.claude", claude=FAKE) -> SSHHost:
        return SSHHost(
            "dev",
            host="devbox",
            cache_dir=tmp_path / "cache",
            claude_bin=claude,
            remote_claude_home=home,
        )

    make.user = user
    return make


@needs_tmux
@pytest.mark.parametrize(
    "remote_home, stated",
    [
        ("~/.claude", None),
        ("~/.claude/", None),
        ("~//.claude", None),
        ("{user}/.claude", None),  # the default home, by its whole path
        ("{user}/link", None),
        ("~/my second", "{user}/my second"),
        ("/h/b", "/h/b"),
    ],
)
@pytest.mark.parametrize("resumed", [False, True])
def test_a_session_of_an_ssh_host_runs_under_the_home_of_the_host(
    server, host, tmp_path, remote_home, stated, resumed
):
    user = host.user
    (user / "link").symlink_to(user / ".claude")
    cwd = tmp_path / "a b'c"
    cwd.mkdir()

    def start(name, claude):
        there = host(remote_home.format(user=user), claude)
        if resumed:
            return there.resume("sid 1", cwd=str(cwd), name=name)
        return there.spawn(name, cwd=str(cwd))

    (where, args), env = server.record(start)
    assert Path(where).resolve() == cwd.resolve()
    assert args == ("--resume sid 1" if resumed else "")
    assert env["HOME"] == str(user)
    assert env.get("CLAUDE_CONFIG_DIR") == (stated and stated.format(user=user))
    assert _of_others(env) == {}


@needs_tmux
def test_an_ssh_start_uses_the_shell_that_tmux_gives_its_panes(server, host):
    """Here only that one finds claude. A folder may be given from ``~`` too."""
    (host.user / "-w").mkdir()
    (where, _), env = server.record(lambda name, _: host().spawn(name, cwd="~/-w"))
    assert env["SHELL_USED"] == "1"
    assert Path(where).resolve() == (host.user / "-w").resolve()


@pytest.mark.parametrize(
    "path", ["", ".claude", "$HOME/.claude", "~ann/x", "-", "a\\b"]
)
def test_an_ssh_start_refuses_a_folder_it_cannot_place(host, monkeypatch, path):
    monkeypatch.setattr(SSHHost, "_run", lambda *a, **k: pytest.fail("it was run"))
    with pytest.raises(ValueError, match="remote_claude_home"):
        host(path).spawn("n", cwd="/w")
    with pytest.raises(ValueError, match="cwd"):
        host().resume("sid", cwd=path)


def test_an_ssh_start_sends_no_backslash(host, monkeypatch):
    """fish reads one between quotes in its own way."""
    monkeypatch.setattr(SSHHost, "_run", lambda *a, **k: pytest.fail("it was run"))
    with pytest.raises(ValueError, match="backslash"):
        host("/h/a\\b").spawn("n", cwd="/w")
    with pytest.raises(ValueError, match="backslash"):
        host().spawn("n", cwd="/w/a\\b")
    with pytest.raises(ValueError, match="backslash"):
        host().resume("s\\d", cwd="/w", name="n")


def test_an_ssh_start_that_fails_says_which(host, monkeypatch):
    done = subprocess.CompletedProcess([], 1, "", "duplicate session: n\n")
    monkeypatch.setattr(SSHHost, "_run", lambda self, argv, **k: done)
    with pytest.raises(RuntimeError, match="ssh spawn failed: duplicate session: n"):
        host().spawn("n", cwd="/w")
    with pytest.raises(RuntimeError, match="ssh resume failed: duplicate session: n"):
        host().resume("sid", cwd="/w")


def test_a_child_environment_with_a_home_has_no_other_choice_of_home(tmp_path):
    mine = {"XA_CLAUDE_HOME": "/h/a", "CLAUDE_CONFIG_DIR": "/h/a"}
    home = str(tmp_path.resolve())
    assert cenv.child_env(mine, home=home) == {"CLAUDE_CONFIG_DIR": home}
    assert cenv.child_env(mine) == mine


def test_a_line_a_person_pastes_leaves_their_home_alone():
    line = cenv.account_env_tokens(Path.home() / ".claude", environ={}, markers=())
    assert not any(token.startswith("HOME=") for token in line)
    assert "XA_CLAUDE_HOME" not in line
