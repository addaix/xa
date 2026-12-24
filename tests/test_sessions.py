"""Unit tests for ``xa.sessions`` — fixture-based."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from xa import sessions as sess


SID_A = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
SID_B = "11111111-2222-3333-4444-555555555555"
SID_C = "99999999-8888-7777-6666-555555555555"


@pytest.fixture(autouse=True)
def _fake_alive(monkeypatch):
    """This module's ephemeral fixtures use made-up PIDs (1, 42, 4242, …)
    that would fail the real process-liveness gate — trust every dict here.
    Stale-file behavior (the gate itself) is covered in test_hosts_local.
    """
    from xa import claude_fs as cfs

    monkeypatch.setattr(cfs, "ephemeral_session_alive", lambda eph: True)


def _mk_transcript(home: Path, slug: str, sid: str, cwd: str, *, forked_from=None) -> Path:
    pdir = home / "projects" / slug
    pdir.mkdir(parents=True, exist_ok=True)
    path = pdir / f"{sid}.jsonl"
    events = [
        {
            "type": "user",
            "sessionId": sid,
            "cwd": cwd,
            "message": {"role": "user", "content": [{"type": "text", "text": f"hi from {slug}"}]},
        },
        {
            "type": "assistant",
            "sessionId": sid,
            "cwd": cwd,
            "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
        },
    ]
    if forked_from is not None:
        events[0]["forkedFrom"] = {"sessionId": forked_from}
    with path.open("w") as f:
        for ev in events:
            f.write(json.dumps(ev) + "\n")
    return path


@pytest.fixture()
def fake_home(tmp_path: Path) -> Path:
    home = tmp_path / ".claude"
    a = _mk_transcript(home, "-foo-bar", SID_A, "/foo/bar")
    b = _mk_transcript(home, "-foo-baz", SID_B, "/foo/baz", forked_from=SID_A)
    c = _mk_transcript(home, "-foo-baz", SID_C, "/foo/baz")
    # Stagger mtimes so ordering is predictable: C is newest.
    import os, time
    os.utime(a, (1000, 1000))
    os.utime(b, (2000, 2000))
    os.utime(c, (3000, 3000))
    return home


def test_list_sessions_orders_newest_first(fake_home: Path) -> None:
    rows = sess.list_sessions(claude_home=fake_home)
    assert [s.id for s in rows] == [SID_C, SID_B, SID_A]


def test_list_sessions_project_filter(fake_home: Path) -> None:
    rows = sess.list_sessions(project="baz", claude_home=fake_home)
    assert [s.id for s in rows] == [SID_C, SID_B]
    assert sess.list_sessions(project="nowhere", claude_home=fake_home) == []


def test_list_sessions_excludes_forks(fake_home: Path) -> None:
    rows = sess.list_sessions(include_forks=False, claude_home=fake_home)
    # B is a fork of A → excluded.
    assert {s.id for s in rows} == {SID_A, SID_C}


def test_list_sessions_limit(fake_home: Path) -> None:
    rows = sess.list_sessions(limit=1, claude_home=fake_home)
    assert len(rows) == 1
    assert rows[0].id == SID_C


def test_session_state_and_fields(fake_home: Path) -> None:
    row = sess.list_sessions(claude_home=fake_home)[0]
    assert row.state == "transcript_only"
    assert row.host == "local"
    assert row.bridge_session_id is None
    assert row.live_pid is None
    assert row.transcript_path is not None


def test_get_session_exact(fake_home: Path) -> None:
    s = sess.get_session(SID_A, claude_home=fake_home)
    assert s is not None and s.id == SID_A


def test_get_session_prefix(fake_home: Path) -> None:
    s = sess.get_session(SID_A[:8], claude_home=fake_home)
    assert s is not None and s.id == SID_A


def test_get_session_missing(fake_home: Path) -> None:
    assert sess.get_session("deadbeef", claude_home=fake_home) is None


def test_get_session_ambiguous(tmp_path: Path) -> None:
    home = tmp_path / ".claude"
    _mk_transcript(home, "-p", "abcd1111-0000-0000-0000-000000000000", "/p")
    _mk_transcript(home, "-p", "abcd2222-0000-0000-0000-000000000000", "/p")
    with pytest.raises(LookupError):
        sess.get_session("abcd", claude_home=home)


# --------------------------------------------------------------------------- #
# Phase 3: live-state merging
# --------------------------------------------------------------------------- #


def test_live_merge_promotes_matching_transcript(fake_home: Path, monkeypatch) -> None:
    """A transcript whose sessionId matches an ephemeral file is state='live'."""
    from xa import claude_cli as ccli
    from xa import claude_fs as cfs
    from xa import tmux as tm

    fake_tmux = tm.TmuxSession(name="tmux-A", created=0, activity=0, attached=False)
    monkeypatch.setattr(
        cfs, "iter_ephemeral_sessions",
        lambda claude_home=None: iter([
            {"pid": 4242, "sessionId": SID_A, "bridgeSessionId": "session_live_a"}
        ]),
    )
    monkeypatch.setattr(tm, "list_sessions", lambda binary=None: [fake_tmux])
    monkeypatch.setattr(
        ccli, "find_claude_pid",
        lambda name, tmux_bin=None: 4242 if name == "tmux-A" else None,
    )

    rows = sess.list_sessions(claude_home=fake_home)
    live = [r for r in rows if r.state == "live"]
    assert len(live) == 1
    assert live[0].id == SID_A
    assert live[0].bridge_session_id == "session_live_a"
    assert live[0].url == "https://claude.ai/code/session_live_a"
    assert live[0].url_source == "session_file"
    assert live[0].tmux_name == "tmux-A"
    assert live[0].live_pid == 4242
    # And the fork + the other one stay transcript_only.
    assert {r.state for r in rows if r.id != SID_A} == {"transcript_only"}


def test_live_only_surfaces_ephemeral_without_transcript(
    tmp_path: Path, monkeypatch
) -> None:
    """A live claude with no transcript yet still shows up."""
    from xa import claude_cli as ccli
    from xa import claude_fs as cfs
    from xa import tmux as tm

    empty_home = tmp_path / ".claude"
    empty_home.mkdir()
    fake_tmux = tm.TmuxSession(name="tmux-X", created=1000, activity=1000, attached=False)
    NEW_ID = "ffffffff-eeee-dddd-cccc-bbbbbbbbbbbb"
    monkeypatch.setattr(
        cfs, "iter_ephemeral_sessions",
        lambda claude_home=None: iter([
            {
                "pid": 9999,
                "sessionId": NEW_ID,
                "bridgeSessionId": "session_xfresh",
                "cwd": "/tmp/x",
                "startedAt": 1_700_000_000_000,
            }
        ]),
    )
    monkeypatch.setattr(tm, "list_sessions", lambda binary=None: [fake_tmux])
    monkeypatch.setattr(
        ccli, "find_claude_pid",
        lambda name, tmux_bin=None: 9999 if name == "tmux-X" else None,
    )

    rows = sess.list_sessions(claude_home=empty_home)
    assert len(rows) == 1
    assert rows[0].state == "live"
    assert rows[0].id == NEW_ID
    assert rows[0].cwd == "/tmp/x"
    assert rows[0].url == "https://claude.ai/code/session_xfresh"
    assert rows[0].transcript_path is None


def test_pre_first_turn_flag(tmp_path: Path, monkeypatch) -> None:
    """A live session older than the grace period with no transcript is
    flagged as ``pre_first_turn`` (likely wedged on a startup TUI prompt).
    A freshly-spawned one within the grace period is not."""
    import time as _time
    from xa import claude_cli as ccli
    from xa import claude_fs as cfs
    from xa import tmux as tm
    from xa.hosts import local as local_host

    empty_home = tmp_path / ".claude"
    empty_home.mkdir()
    fake_tmux = tm.TmuxSession(name="t", created=0, activity=0, attached=False)
    monkeypatch.setattr(tm, "list_sessions", lambda binary=None: [fake_tmux])
    monkeypatch.setattr(ccli, "find_claude_pid", lambda *a, **kw: 42)

    # Session 1: 10 minutes old, no transcript → flagged.
    # Session 2: just spawned, still within grace → not flagged.
    now_ms = int(_time.time() * 1000)
    monkeypatch.setattr(
        cfs, "iter_ephemeral_sessions",
        lambda claude_home=None: iter([
            {
                "pid": 42,
                "sessionId": "11111111-1111-1111-1111-111111111111",
                "bridgeSessionId": "session_old",
                "cwd": "/tmp/a",
                "startedAt": now_ms - 10 * 60 * 1000,  # 10 min ago
            },
            {
                "pid": 42,
                "sessionId": "22222222-2222-2222-2222-222222222222",
                "bridgeSessionId": "session_fresh",
                "cwd": "/tmp/b",
                "startedAt": now_ms - 5 * 1000,  # 5 s ago
            },
        ]),
    )
    by_id = {r.id: r for r in sess.list_sessions(claude_home=empty_home)}
    assert by_id["11111111-1111-1111-1111-111111111111"].pre_first_turn is True
    assert by_id["22222222-2222-2222-2222-222222222222"].pre_first_turn is False
    # Grace threshold constant is the single source of truth.
    assert local_host.PRE_FIRST_TURN_GRACE_SEC > 5


def test_pre_first_turn_never_set_when_transcript_exists(
    fake_home: Path, monkeypatch
) -> None:
    """A live session matched to an existing transcript must never be
    flagged — it has clearly completed at least one turn."""
    from xa import claude_cli as ccli
    from xa import claude_fs as cfs
    from xa import tmux as tm

    fake_tmux = tm.TmuxSession(name="t", created=0, activity=0, attached=False)
    monkeypatch.setattr(tm, "list_sessions", lambda binary=None: [fake_tmux])
    monkeypatch.setattr(ccli, "find_claude_pid", lambda *a, **kw: 1)
    monkeypatch.setattr(
        cfs, "iter_ephemeral_sessions",
        # SID_A has a transcript in fake_home; starting "1970" is billions
        # of seconds ago, well past the grace period — still must be False.
        lambda claude_home=None: iter([
            {
                "pid": 1,
                "sessionId": SID_A,
                "bridgeSessionId": "session_a",
                "startedAt": 1_000,
            }
        ]),
    )
    rows = sess.list_sessions(claude_home=fake_home)
    live = [r for r in rows if r.state == "live"]
    assert len(live) == 1
    assert live[0].pre_first_turn is False


def test_no_live_flag_skips_tmux_scan(fake_home: Path, monkeypatch) -> None:
    """include_live=False must not touch tmux."""
    from xa import claude_cli as ccli
    from xa import tmux as tm

    def _boom(*a, **kw):
        raise AssertionError("tmux should not be consulted when include_live=False")

    monkeypatch.setattr(tm, "list_sessions", _boom)
    monkeypatch.setattr(ccli, "find_claude_pid", _boom)

    rows = sess.list_sessions(include_live=False, claude_home=fake_home)
    assert all(r.state == "transcript_only" for r in rows)


def test_state_filter(fake_home: Path, monkeypatch) -> None:
    from xa import claude_cli as ccli
    from xa import claude_fs as cfs
    from xa import tmux as tm

    fake_tmux = tm.TmuxSession(name="t", created=0, activity=0, attached=False)
    monkeypatch.setattr(
        cfs, "iter_ephemeral_sessions",
        lambda claude_home=None: iter([
            {"pid": 1, "sessionId": SID_A, "bridgeSessionId": "session_a"}
        ]),
    )
    monkeypatch.setattr(tm, "list_sessions", lambda binary=None: [fake_tmux])
    monkeypatch.setattr(ccli, "find_claude_pid", lambda *a, **kw: 1)

    live_rows = sess.list_sessions(state="live", claude_home=fake_home)
    assert [r.id for r in live_rows] == [SID_A]
    archive_rows = sess.list_sessions(state="transcript_only", claude_home=fake_home)
    assert SID_A not in {r.id for r in archive_rows}


def test_kill_session_rejects_non_live() -> None:
    s = sess.Session(
        id="x", claude_session_id="x", bridge_session_id=None, host="local",
        cwd="/", project_slug="/", state="transcript_only", live_pid=None,
        tmux_name=None, name=None, summary=None, first_user_message=None,
        turn_count=0, forked_from=None, created=None, modified=None,
        url=None, url_source=None, transcript_path=None,
    )
    with pytest.raises(ValueError):
        sess.kill_session(s)


def test_kill_session_closes_a_non_tmux_pane_through_its_provider(monkeypatch) -> None:
    s = sess.Session(
        id="x", claude_session_id="x", bridge_session_id=None, host="local",
        cwd="/", project_slug="/", state="live", live_pid=4242,
        tmux_name=None, name=None, summary=None, first_user_message=None,
        turn_count=0, forked_from=None, created=None, modified=None,
        url=None, url_source=None, transcript_path=None,
        pane_provider="iterm", pane_ref="TAB-9",
    )
    closed = []

    class Fake:
        def kill(self, ref):
            closed.append(ref)

    monkeypatch.setattr(sess, "pane_provider", lambda name, **kw: Fake())
    monkeypatch.setattr("os.kill", lambda *a: pytest.fail("a pane of another provider is never signalled"))
    assert sess.kill_session(s) == "iterm:TAB-9"
    assert closed == ["TAB-9"]


# --------------------------------------------------------------------------- #
# resume_shell_command (#27)
# --------------------------------------------------------------------------- #


def _facts(**kw):
    from xa.claude_fs import LaunchFacts

    base = dict(
        session_id="11111111-2222-3333-4444-555555555555",
        transcript=Path("/t.jsonl"),
        cwd="/work dir/it's",
        permission_mode="bypassPermissions",
        bypass_seen=True,
        model=None,
        effort=None,
        name=None,
        last_type=None,
        last_write=0.0,
    )
    return LaunchFacts(**{**base, **kw})


def test_resume_shell_command_quotes_and_carries_the_launch_facts(tmp_path):
    import shlex

    from xa import sessions

    cmd, warning = sessions.resume_shell_command(
        _facts(), claude_home=tmp_path, euid=1000
    )
    assert warning is None
    first, _, rest = cmd.partition(" && exec ")
    assert shlex.split(first) == ["cd", "/work dir/it's"]
    tokens = shlex.split(rest)
    assert tokens[0] == "env"
    i = tokens.index("--resume")
    assert tokens[i + 1] == "11111111-2222-3333-4444-555555555555"
    assert "--dangerously-skip-permissions" in tokens
    assert "--remote-control" not in tokens


def test_resume_shell_command_warns_when_bypass_is_refused_to_root(tmp_path, monkeypatch):
    from xa import claude_env, sessions

    monkeypatch.delenv(claude_env.SANDBOX_VAR, raising=False)

    cmd, warning = sessions.resume_shell_command(_facts(), claude_home=tmp_path, euid=0)
    assert warning and "--dangerously-skip-permissions" not in cmd


def test_resume_shell_command_override_and_remote_control(tmp_path, monkeypatch):
    from xa import claude_env, sessions

    monkeypatch.delenv(claude_env.SANDBOX_VAR, raising=False)

    cmd, warning = sessions.resume_shell_command(
        _facts(),
        claude_home=tmp_path,
        permission_mode="",
        remote_control=True,
        euid=0,
    )
    assert warning is None
    assert "--dangerously-skip-permissions" not in cmd
    assert cmd.rstrip().endswith("--remote-control")


def test_resume_shell_command_needs_a_cwd(tmp_path):
    from xa import sessions

    with pytest.raises(ValueError):
        sessions.resume_shell_command(_facts(cwd=None), claude_home=tmp_path)


def test_resume_shell_command_has_a_short_form_for_a_person_to_paste(
    tmp_path, monkeypatch
):
    """#47: only the identity markers unset, nothing copied from this process, no exec."""
    import shlex

    from xa import claude_env, sessions

    monkeypatch.setenv("CLAUDE_PROFILE", "work")
    monkeypatch.setenv("CLAUDE_CODE_SOME_SETTING", "1")
    monkeypatch.setenv("CLAUDE_BG_BACKEND", "x")
    pane, _ = sessions.resume_shell_command(_facts(), claude_home=tmp_path, euid=1000)
    line, warning = sessions.resume_shell_command(
        _facts(), claude_home=tmp_path, euid=1000, for_person=True
    )
    assert warning is None and " && exec " in pane  # the pane's line is unchanged
    first, _, rest = line.partition(" && ")
    assert shlex.split(first) == ["cd", "/work dir/it's"]
    tokens = shlex.split(rest)
    assert tokens[0] == "env" and "exec" not in tokens
    unset = [tokens[i + 1] for i, t in enumerate(tokens) if t == "-u"]
    # a shell a session handed its markers to does not lend them to the resumed one: what a
    # session puts in its tools' shells, and a background job's credentials
    lent = {
        "CLAUDECODE", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_ENTRYPOINT",
        "CLAUDE_CODE_EXECPATH", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
        "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_SESSION_ID", "CLAUDE_EFFORT", "CLAUDE_PID",
        "CLAUDE_CODE_SESSION_ACCESS_TOKEN", "CLAUDE_BG_RV_AUTH", "CLAUDE_BG_PTY_AUTH",
        "CLAUDE_BG_SESSION_PERMISSION_RULES",
    }  # fmt: skip
    assert lent <= set(unset)
    account = {"CLAUDE_PROFILE", "ANTHROPIC_API_KEY"}
    assert set(unset) <= {*claude_env.SESSION_VARS, *account}
    # short: exactly the paste markers and the account variables, each once (#52)
    assert sorted(unset) == sorted({*claude_env.PASTE_MARKERS, *account})
    assert len(unset) == len(set(unset)) < len(claude_env.SESSION_VARS)
    assert f"CLAUDE_CONFIG_DIR={tmp_path}" in tokens
    assert (
        "SOME_SETTING" not in line and "CLAUDE_BG_BACKEND" not in line
    )  # nothing of ours
    assert (
        tokens[tokens.index("--resume") + 1] == "11111111-2222-3333-4444-555555555555"
    )
    assert len(line) < len(pane)


def test_a_line_for_a_person_drops_a_bypass_root_has_only_through_this_process(
    tmp_path, monkeypatch
):
    """Root here may bypass under IS_SANDBOX; the person's shell is not known to have it."""
    from xa import claude_env, sessions

    monkeypatch.setenv(claude_env.SANDBOX_VAR, "1")
    pane, pane_warning = sessions.resume_shell_command(
        _facts(), claude_home=tmp_path, euid=0
    )
    line, warning = sessions.resume_shell_command(
        _facts(), claude_home=tmp_path, euid=0, for_person=True
    )
    assert pane_warning is None and "--dangerously-skip-permissions" in pane
    assert "IS_SANDBOX=1" in pane
    assert "--dangerously-skip-permissions" not in line
    assert warning and "IS_SANDBOX=1" in warning and "add the flag" in warning


def test_a_line_without_exec_keeps_a_telemetry_export_out_of_the_shell():
    from pathlib import Path

    from xa import claude_cli as ccli

    class _Telemetry:
        def traces(self):
            return None

        def shell_export(self):
            return "export OTEL_EXPORTER_OTLP_HEADERS=x"

    line = ccli.launch_command(
        "/w",
        ["claude"],
        claude_home=Path("/h/.claude"),
        telemetry=_Telemetry(),
        exec_=False,
    )
    assert line.startswith("( export ") and line.endswith(" )")
    pane = ccli.launch_command(
        "/w", ["claude"], claude_home=Path("/h/.claude"), telemetry=_Telemetry()
    )
    assert pane.startswith("export ") and " && exec " in pane


@pytest.mark.parametrize(
    "home_here, name, warned",
    [
        ("other", "CLAUDE_CODE_OAUTH_TOKEN", True),
        ("other", "ANTHROPIC_PROFILE", True),
        ("other", None, False),
        ("same", "CLAUDE_CODE_OAUTH_TOKEN", False),  # this account's own token
    ],
)
def test_a_line_for_a_person_says_when_another_accounts_token_may_win(
    tmp_path, monkeypatch, home_here, name, warned
):
    """#67: their shell is not read; this process holding one is the reason to say so."""
    from xa import claude_env, sessions

    for var in claude_env.CREDENTIAL_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / home_here))
    if name:
        monkeypatch.setenv(name, "value-a")
    resume = {"claude_home": tmp_path / "same", "euid": 1000}
    line, warning = sessions.resume_shell_command(_facts(), for_person=True, **resume)
    assert bool(warning) == warned and "value-a" not in f"{line}{warning}"
    if warned:
        assert "may resume" in warning and f"unset {name}" in warning
        assert str(tmp_path / "same") in warning
    # a pane's line has nothing to add, and the line itself is the same either way
    assert sessions.resume_shell_command(_facts(), **resume)[1] is None
    monkeypatch.delenv(name or "NONE", raising=False)
    assert line == sessions.resume_shell_command(_facts(), for_person=True, **resume)[0]


def test_a_line_for_a_person_gives_both_warnings(tmp_path, monkeypatch):
    from xa import sessions

    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "other"))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "value-a")
    _, warning = sessions.resume_shell_command(
        _facts(permission_mode="bypassPermissions"),
        claude_home=tmp_path,
        euid=0,
        for_person=True,
    )
    assert "left off" in warning and "unset CLAUDE_CODE_OAUTH_TOKEN" in warning
