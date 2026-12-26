"""Unit tests for ``xa.claude_fs`` — fixture-based, no real ~/.claude access."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from xa import claude_fs as cfs


SESSION_UUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
FORK_PARENT_UUID = "11111111-2222-3333-4444-555555555555"


def _write_jsonl(path: Path, events: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w") as f:
        for ev in events:
            f.write(json.dumps(ev) + "\n")


@pytest.fixture()
def fake_home(tmp_path: Path) -> Path:
    """Build a fake ~/.claude/ with one project, one session, some ephemerals."""
    home = tmp_path / ".claude"
    projects = home / "projects" / "-foo-bar"

    events = [
        {
            "type": "user",
            "sessionId": SESSION_UUID,
            "cwd": "/foo/bar",
            "message": {"role": "user", "content": [{"type": "text", "text": "hello"}]},
        },
        {
            "type": "assistant",
            "sessionId": SESSION_UUID,
            "cwd": "/foo/bar",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "reply one"},
                    {"type": "tool_use", "name": "Bash", "input": {"command": "ls"}},
                ],
            },
        },
        {
            "type": "user",
            "sessionId": SESSION_UUID,
            "cwd": "/foo/bar",
            "message": {
                "role": "user",
                "content": [
                    {"type": "tool_result", "content": "total 0\nExit code 0"}
                ],
            },
        },
        {
            "type": "summary",
            "summary": "Talked about files.",
        },
    ]
    _write_jsonl(projects / f"{SESSION_UUID}.jsonl", events)

    # A non-session file inside a project dir (the memory/ subdir case).
    (projects / "memory").mkdir()
    (projects / "memory" / "MEMORY.md").write_text("# memory\n")

    # Ephemeral session file.
    sessions = home / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "4242.json").write_text(
        json.dumps(
            {
                "pid": 4242,
                "sessionId": SESSION_UUID,
                "cwd": "/foo/bar",
                "bridgeSessionId": "session_abc123",
            }
        )
    )
    # A bogus file that should be ignored.
    (sessions / "not-a-pid.json").write_text("{}")

    # history.jsonl
    (home / "history.jsonl").write_text(
        json.dumps({"cwd": "/foo/bar", "display": "hello"}) + "\n"
        + json.dumps({"cwd": "/baz", "display": "goodbye"}) + "\n"
    )
    return home


# --------------------------------------------------------------------------- #
# slug round-trip
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "cwd",
    [
        "/foo/bar",
        "/root/py/proj/tt/glossa",
        "/Users/thorwhalen/Dropbox/py/proj",
        "/",
    ],
)
def test_slug_roundtrip(cwd: str) -> None:
    assert cfs.parse_project_slug(cfs.encode_project_slug(cwd)) == cwd


# --------------------------------------------------------------------------- #
# project / transcript enumeration
# --------------------------------------------------------------------------- #


def test_iter_project_slugs(fake_home: Path) -> None:
    assert list(cfs.iter_project_slugs(claude_home=fake_home)) == ["-foo-bar"]


def test_iter_transcript_files_filters_non_uuid(fake_home: Path) -> None:
    files = list(cfs.iter_transcript_files(claude_home=fake_home))
    assert len(files) == 1
    assert files[0].stem == SESSION_UUID
    # The memory/ subdir contents must not be yielded.
    assert "memory" not in str(files[0])


def test_iter_transcript_files_empty_when_no_projects(tmp_path: Path) -> None:
    assert list(cfs.iter_transcript_files(claude_home=tmp_path)) == []


def test_iter_transcript_files_scoped_by_project(fake_home: Path) -> None:
    files = list(
        cfs.iter_transcript_files(claude_home=fake_home, project_slug="-foo-bar")
    )
    assert len(files) == 1
    assert (
        list(
            cfs.iter_transcript_files(
                claude_home=fake_home, project_slug="-does-not-exist"
            )
        )
        == []
    )


# --------------------------------------------------------------------------- #
# ephemeral
# --------------------------------------------------------------------------- #


def test_read_ephemeral_session(fake_home: Path) -> None:
    data = cfs.read_ephemeral_session(4242, claude_home=fake_home)
    assert data is not None
    assert data["bridgeSessionId"] == "session_abc123"
    assert cfs.read_ephemeral_session(9999, claude_home=fake_home) is None


def test_iter_ephemeral_sessions_skips_bogus(fake_home: Path) -> None:
    sessions = list(cfs.iter_ephemeral_sessions(claude_home=fake_home))
    assert len(sessions) == 1
    assert sessions[0]["pid"] == 4242


# --------------------------------------------------------------------------- #
# transcript metadata / forensics
# --------------------------------------------------------------------------- #


def test_transcript_metadata(fake_home: Path) -> None:
    path = next(cfs.iter_transcript_files(claude_home=fake_home))
    meta = cfs.transcript_metadata(path)
    assert meta.session_id == SESSION_UUID
    assert meta.cwd == "/foo/bar"
    assert meta.project_slug == "-foo-bar"
    assert meta.turn_count == 3  # 2 user + 1 assistant
    assert meta.first_user_message == "hello"
    assert meta.summary == "Talked about files."
    assert meta.forked_from is None


def test_transcript_metadata_handles_fork(tmp_path: Path) -> None:
    path = tmp_path / "projects" / "-foo" / f"{SESSION_UUID}.jsonl"
    _write_jsonl(
        path,
        [
            {
                "type": "user",
                "sessionId": SESSION_UUID,
                "cwd": "/foo",
                "forkedFrom": {"sessionId": FORK_PARENT_UUID},
                "message": {"role": "user", "content": [{"type": "text", "text": "hi"}]},
            }
        ],
    )
    meta = cfs.transcript_metadata(path)
    assert meta.forked_from == FORK_PARENT_UUID


def test_transcript_forensics(fake_home: Path) -> None:
    path = next(cfs.iter_transcript_files(claude_home=fake_home))
    f = cfs.transcript_forensics(path)
    assert f.last_tool_name == "Bash"
    assert f.last_tool_command == "ls"
    assert f.last_tool_exit_code == 0
    assert f.final_assistant_text == "reply one"
    assert f.user_interrupted is False


def test_transcript_forensics_detects_interrupt_marker(tmp_path: Path) -> None:
    path = tmp_path / "p" / f"{SESSION_UUID}.jsonl"
    _write_jsonl(
        path,
        [
            {
                "type": "user",
                "sessionId": SESSION_UUID,
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "content": "Request interrupted by user for tool use",
                        }
                    ],
                },
            }
        ],
    )
    f = cfs.transcript_forensics(path)
    assert f.user_interrupted is True


# --------------------------------------------------------------------------- #
# history
# --------------------------------------------------------------------------- #


def test_history_iter(fake_home: Path) -> None:
    entries = list(cfs.history_iter(claude_home=fake_home))
    assert [e.display for e in entries] == ["hello", "goodbye"]


def test_history_iter_missing_file(tmp_path: Path) -> None:
    assert list(cfs.history_iter(claude_home=tmp_path)) == []


# --------------------------------------------------------------------------- #
# transcript_path
# --------------------------------------------------------------------------- #


def test_transcript_path_found_and_missing(fake_home: Path) -> None:
    p = cfs.transcript_path("/foo/bar", SESSION_UUID, claude_home=fake_home)
    assert p is not None and p.is_file()
    assert cfs.transcript_path("/foo/bar", "nope", claude_home=fake_home) is None


# --------------------------------------------------------------------------- #
# ephemeral_session_alive (stale session-file detection)
# --------------------------------------------------------------------------- #


def test_alive_rejects_missing_or_bad_pid() -> None:
    assert cfs.ephemeral_session_alive({}) is False
    assert cfs.ephemeral_session_alive({"pid": "42"}) is False
    assert cfs.ephemeral_session_alive({"pid": -3}) is False
    assert cfs.ephemeral_session_alive({"pid": 0}) is False


def test_alive_rejects_dead_pid() -> None:
    # 4194303 is Linux's default pid_max ceiling — effectively never in
    # use; on non-/proc platforms os.kill(pid, 0) raises for it the same.
    assert cfs.ephemeral_session_alive({"pid": 4194303}) is False


def test_alive_procstart_match_and_mismatch() -> None:
    import os

    if not Path("/proc").is_dir():
        pytest.skip("requires /proc")
    me = os.getpid()
    started = cfs._proc_starttime(me)
    assert started is not None
    # Matching procStart proves the pid wasn't reused — alive even though
    # this process isn't named "claude" (procStart beats the comm gate).
    assert cfs.ephemeral_session_alive({"pid": me, "procStart": started}) is True
    # Mismatching procStart = the recorded process died and the pid was
    # reused — must read as dead.
    assert cfs.ephemeral_session_alive({"pid": me, "procStart": "1"}) is False


def test_alive_comm_gate_without_procstart() -> None:
    import os

    if not Path("/proc").is_dir():
        pytest.skip("requires /proc")
    # No procStart (older claude file shape): fall back to requiring
    # comm == "claude". This test process is python — must be rejected
    # even though the pid is alive.
    assert cfs.ephemeral_session_alive({"pid": os.getpid()}) is False


# --------------------------------------------------------------------------- #
# remoteControlAtStartup
# --------------------------------------------------------------------------- #


def test_remote_control_at_startup_reads_the_setting(tmp_path) -> None:
    home = tmp_path / ".claude"
    home.mkdir()
    (home / "settings.json").write_text(json.dumps({"remoteControlAtStartup": True}))
    assert cfs.remote_control_at_startup(claude_home=home) is True
    (home / "settings.json").write_text(json.dumps({"remoteControlAtStartup": False}))
    assert cfs.remote_control_at_startup(claude_home=home) is False


@pytest.mark.parametrize(
    "content",
    [
        None,                                    # no file at all
        "{ not json",                            # unreadable
        "{}",                                    # key absent
        '{"remoteControlAtStartup": "yes"}',     # present but not a bool
    ],
)
def test_remote_control_at_startup_is_none_when_unknowable(tmp_path, content) -> None:
    """Every "can't tell" case must be None, never a guessed False.

    A False would read as "this host is configured off" and send the user
    to change a setting that may already be right.
    """
    home = tmp_path / ".claude"
    home.mkdir()
    if content is not None:
        (home / "settings.json").write_text(content)
    assert cfs.remote_control_at_startup(claude_home=home) is None


# --------------------------------------------------------------------------- #
# is this pid claude, where there is no /proc (macOS)
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(
    "comm, command, is_claude",
    [
        ("/Users/x/.local/bin/claude", "/Users/x/.local/bin/claude --name a", True),
        ("claude", "claude", True),
        ("node", "node /opt/homebrew/bin/claude --name a", True),
        ("node", "node server.js", False),
        ("vim", "vim /Users/x/notes/claude", False),
        ("/bin/zsh", "/bin/zsh -c cd /w && /Users/x/.local/bin/claude", False),
        ("", "", False),  # no such pid
    ],
)
def test_claude_is_told_by_ps_where_there_is_no_proc(
    comm, command, is_claude, tmp_path, monkeypatch
):
    def ps(argv, **kwargs):
        assert argv[:3] == ["ps", "-p", "7"]
        out = {"comm=": comm, "command=": command}[argv[-1]]
        return cfs.subprocess.CompletedProcess(argv, 0 if out else 1, out + "\n", "")

    monkeypatch.setattr(cfs.subprocess, "run", ps)
    assert cfs._looks_like_claude(7, proc_root=tmp_path / "none") is is_claude


def test_a_ps_that_does_not_answer_is_not_claude(tmp_path, monkeypatch):
    def ps(argv, **kwargs):
        raise cfs.subprocess.TimeoutExpired(argv, 5)

    monkeypatch.setattr(cfs.subprocess, "run", ps)
    assert not cfs._looks_like_claude(7, proc_root=tmp_path / "none")


# --------------------------------------------------------------------------- #
# which programs are claude, whatever path or runtime starts them
# --------------------------------------------------------------------------- #

#: name of a program (its path where ``ps`` answers), its arguments, is it claude
_PROGRAMS = [
    ("/h/x/claude/versions/2.1.358", ["/h/x/claude/versions/2.1.358", "--name", "a"], True),
    ("/h/My Apps/claude/versions/2.1.358", ["/h/My Apps/claude/versions/2.1.358"], True),
    ("/h/lib/claude-code/bin/claude.exe", ["/h/lib/claude-code/bin/claude.exe"], True),
    ("node", ["node", "/h/lib/@anthropic-ai/claude-code/cli.js", "--name", "a"], True),
    ("node", ["node", "--max-old-space-size=4096", "-r", "/h/hook.js", "/h/bin/claude"], True),
    ("node", ["node", "--", "/h/bin/claude"], True),
    ("node", ["node", "--require=/h/hook.js", "/h/bin/claude"], True),
    ("bun", ["bun", "run", "/h/bin/claude"], True),
    ("bun", ["bun", "--bun", "run", "/h/bin/claude"], True),
    # claude's own helpers and other tools under a versions folder
    ("rg", ["rg", "-n", "claude"], False),
    ("/h/x/other/versions/2.1.358", ["/h/x/other/versions/2.1.358"], False),
    # a runtime that runs something else, with claude among its arguments
    ("node", ["node", "x.js", "--root", "/x/projects/claude"], False),
    ("node", ["node", "/h/app/cli.js", "/h/lib/claude-code/cli.js"], False),
    ("node", ["node", "-e", "setTimeout(f, 9)", "/x/projects/claude"], False),
    ("node", ["node", "--eval=f()", "/x/projects/claude"], False),
    ("node", ["node", "-p", "f()", "/x/projects/claude"], False),
    ("node", ["node"], False),
]


def _is_claude_by_ps(name, argv, tmp_path, monkeypatch) -> bool:
    def ps(args, **kwargs):
        out = {"comm=": name, "command=": " ".join(argv)}[args[-1]]
        return cfs.subprocess.CompletedProcess(args, 0, out + "\n", "")

    monkeypatch.setattr(cfs.subprocess, "run", ps)
    return cfs._looks_like_claude(7, proc_root=tmp_path / "none")


@pytest.mark.parametrize("name, argv, is_claude", _PROGRAMS)
def test_claude_is_told_whatever_starts_it_by_ps(
    name, argv, is_claude, tmp_path, monkeypatch
):
    assert _is_claude_by_ps(name, argv, tmp_path, monkeypatch) is is_claude


@pytest.mark.parametrize("name, argv, is_claude", _PROGRAMS)
def test_claude_is_told_whatever_starts_it_by_proc(name, argv, is_claude, tmp_path):
    proc = tmp_path / "7"
    proc.mkdir()
    # the kernel keeps the first 15 characters of the file's name, without its folder
    (proc / "comm").write_text(name.rsplit("/", 1)[-1][:15] + "\n")
    (proc / "cmdline").write_bytes("".join(a + "\0" for a in argv).encode())
    assert cfs._looks_like_claude(7, proc_root=tmp_path) is is_claude


@pytest.mark.parametrize(
    "started_as, name, is_claude",
    [
        ("claude", "2.1.358", True),
        ("./2.1.358", "2.1.358", True),
        ("/h/claude/versions/2.1.358-beta.20261224", "2.1.358-beta.20", True),
        ("rg", "2.1.358", False),  # the search tool claude carries in the same file
    ],
)
@pytest.mark.skipif(os.name == "nt", reason="no /proc, nor links, there")
def test_the_file_a_process_runs_tells_a_versioned_claude(
    started_as, name, is_claude, tmp_path
):
    proc = tmp_path / "7"
    proc.mkdir()
    (proc / "comm").write_text(name + "\n")
    (proc / "cmdline").write_bytes(f"{started_as}\0-n\0claude\0".encode())
    os.symlink("/h/claude/versions/2.1.358 (deleted)", proc / "exe")
    assert cfs._looks_like_claude(7, proc_root=tmp_path) is is_claude


@pytest.mark.parametrize("option", sorted(cfs._RUNTIME_VALUE_OPTIONS))
def test_the_value_of_a_runtime_option_is_not_the_script(option):
    assert cfs._runtime_script(["node", option, "x", "claude", "-n"]) == ["claude", "-n"]


def test_a_script_path_with_a_space_is_read_whole_by_ps(tmp_path, monkeypatch):
    """``ps`` gives one line; the script is the file that exists, not its first word."""
    claude = tmp_path / "my tools" / "claude"
    claude.parent.mkdir()
    claude.write_text("")
    other = tmp_path / "projects" / "claude tools" / "run.js"
    other.parent.mkdir(parents=True)
    other.write_text("")
    named = tmp_path / "about claude"
    named.write_text("")
    for script, is_claude in ((claude, True), (other, False), (named, False)):
        argv = ["node", script.as_posix(), "--name", "a"]
        assert _is_claude_by_ps("node", argv, tmp_path, monkeypatch) is is_claude


@pytest.mark.parametrize(
    "recorded, alive",
    [
        ("Thu Dec 24 09:05:18 2026", True),
        ("Thu Dec 24 18:05:18 2026", True),  # the same, written in another zone
        ("Thu Dec 24 03:20:18 2026", True),
        ("Thu Dec 24 09:05:19 2026", False),  # the pid went to another process
        ("Thu Dec 24 18:05:19 2026", False),
        ("Thu Dec  3 09:05:18 2026", False),
        ("Wed Dec 23 07:05:18 2026", True),  # 26 hours: the two ends of the world
        ("Wed Dec 23 06:50:18 2026", False),
        # nothing to compare: not a date, or one in another language ("mar" is Tuesday)
        ("123456", True),
        ("Mar 22 déc 21:32:22 2026", True),
        ("Thu Dec 24 09:05:18 99999", True),
        (1766567118, True),
        (None, True),
    ],
)
def test_a_recycled_pid_is_told_by_its_start_where_there_is_no_proc(
    recorded, alive, tmp_path, monkeypatch
):
    def ps(args, *, env, **kwargs):
        assert args[-1] == "lstart=" and env["LC_ALL"] == "C" and env["PATH"]
        out = "Thu Dec 24 09:05:18 2026    \n"
        return cfs.subprocess.CompletedProcess(args, 0, out, "")

    def not_ours(pid, signal):
        raise PermissionError

    monkeypatch.setattr(cfs.subprocess, "run", ps)
    eph = {"pid": 7, "procStart": recorded}
    for answer in (lambda pid, signal: None, not_ours):
        monkeypatch.setattr(cfs.os, "kill", answer)
        assert cfs.ephemeral_session_alive(eph, proc_root=tmp_path / "none") is alive


def test_a_ps_that_does_not_answer_leaves_a_session_alive(tmp_path, monkeypatch):
    def ps(args, **kwargs):
        raise cfs.subprocess.TimeoutExpired(args, 5)

    monkeypatch.setattr(cfs.subprocess, "run", ps)
    monkeypatch.setattr(cfs.os, "kill", lambda pid, sig: None)
    eph = {"pid": 7, "procStart": "Thu Dec 24 09:05:18 2026"}
    assert cfs.ephemeral_session_alive(eph, proc_root=tmp_path / "none") is True


@pytest.mark.skipif(
    os.name == "nt" or shutil.which("ps") is None, reason="no ps that takes -o"
)
def test_ps_gives_the_whole_command_line_in_a_narrow_terminal(monkeypatch) -> None:
    monkeypatch.setenv("COLUMNS", "40")
    long = [f"--word-{i}" for i in range(60)]
    code = "import sys; print('up', flush=True); sys.stdin.read()"
    with subprocess.Popen(
        [sys.executable, "-c", code, *long, "--last"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as process:
        process.stdout.readline()
        said = cfs._process_argv(process.pid, proc_root=Path("/no such folder"))
        process.stdin.close()
    assert said[-61:] == [*long, "--last"]
