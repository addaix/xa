"""What keeps a live session out of the archive's dead: a rename, a tmux that does not
answer, and a session started by any of xa's own commands."""

from __future__ import annotations

import dataclasses
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from types import SimpleNamespace

import pytest

from xa import archive as arch
from xa import claude_cli as ccli
from xa import claude_fs as cfs
from xa import cli
from xa import sessions as sess
from xa import store as st
from xa import tmux as tm


def _live(name, created=1000):
    return tm.TmuxSession(name=name, created=created, activity=created, attached=False)


@pytest.fixture
def stores(tmp_path):
    return (
        st.JsonLinesStore(tmp_path / "events.jsonl"),
        st.FileStore(tmp_path / "panes", suffix=".log"),
    )


@pytest.fixture
def archived(stores):
    events, panes = stores
    arch.append_created(
        events, id="a", name="old", cwd="/w", claude_bin="claude", tmux_created_ts=1000
    )
    return events, panes


# --- a tmux that does not answer -------------------------------------------------------


@pytest.mark.parametrize(
    "code, stderr, known",
    [
        (1, "no server running on /private/tmp/tmux-501/default", []),
        (1, "error connecting to /tmp/tmux-0/default (No such file or directory)", []),
        (1, "error connecting to /tmp/tmux-0/default (Connection refused)", []),
        (1, "error connecting to /tmp/tmux-0/default (Permission denied)", None),
        (1, "server exited unexpectedly", None),
        (124, "tmux: timed out after 10.0s", None),
        (127, "tmux: not found", None),
    ],
)
def test_no_sessions_is_not_the_same_as_no_answer(monkeypatch, code, stderr, known):
    done = subprocess.CompletedProcess([], code, "", stderr)
    monkeypatch.setattr(tm, "_run", lambda *a, **k: done)
    assert tm.known_sessions() == known
    assert tm.list_sessions() == []


def test_a_session_name_may_hold_the_separator(monkeypatch):
    done = subprocess.CompletedProcess([], 0, "77|$3|1000|1001|0|a|b\n", "")
    monkeypatch.setattr(tm, "_run", lambda *a, **k: done)
    (row,) = tm.known_sessions()
    assert (row.name, row.created) == ("a|b", 1000)
    assert (row.server_pid, row.session_id) == (77, "$3")


# --- which session it is ----------------------------------------------------------------


@pytest.fixture
def known(stores):
    """A session recorded with tmux's own ids: ``$3`` of the server 77."""
    events, panes = stores
    arch.append_created(
        events,
        id="a",
        name="old",
        cwd="/w",
        claude_bin="claude",
        tmux_created_ts=1000,
        tmux_server_pid=77,
        tmux_session_id="$3",
    )
    return events, panes


def _of(server, session, name="old", created=1000):
    return dataclasses.replace(
        _live(name, created), server_pid=server, session_id=session
    )


@pytest.mark.parametrize(
    "live, gone",
    [
        (_of(77, "$3"), False),
        (_of(77, "$3", "renamed-by-hand"), False),
        (_of(77, "$4"), True),  # its name was taken over
        (_of(77, "$4", "x"), True),
        (_of(77, "$3", created=5000), True),  # after a reboot, a server with that pid
    ],
)
def test_a_session_is_known_by_tmuxs_own_ids(known, monkeypatch, live, gone):
    """Its own server answered, which is enough: nothing else is asked."""
    monkeypatch.setattr(arch, "_server_runs", lambda pid: True)
    assert bool(arch.reconcile(*known, [live])) == gone


@pytest.mark.parametrize("listed", ["v1.2", "v1_2"])
def test_a_name_tmux_wrote_its_own_way_is_found(stores, monkeypatch, listed):
    monkeypatch.setattr(tm, "list_sessions", lambda **k: [_of(77, "$3", listed)])
    ctx = ccli._ArchiveCtx(events_store=stores[0], archive_id="a")
    ctx.emit_created(name="v1.2", cwd="/w", pane_log=None, tmux_bin="tmux")
    (created,) = stores[0]
    assert (created["tmux_server_pid"], created["tmux_session_id"]) == (77, "$3")
    assert created["tmux_created_ts"] == 1000


@pytest.mark.parametrize("live", [[], [_of(88, "$3")], [_of(88, "$9", "x")]])
def test_only_the_end_of_its_own_server_ends_a_session_not_listed(
    known, monkeypatch, live
):
    """Another tmux answered: one on another socket, or a new one where the first one's
    socket file was."""
    monkeypatch.setattr(arch, "_server_runs", lambda pid: pid == 77)
    assert arch.reconcile(*known, live) == []
    monkeypatch.setattr(arch, "_server_runs", lambda pid: False)
    assert len(arch.reconcile(*known, live)) == 1


@pytest.mark.skipif(os.name == "nt", reason="no tmux there")
def test_a_server_runs_when_its_pid_is_a_tmux(monkeypatch):
    here = os.getpid()
    for name, runs in (
        ("tmux: server", True),
        ("tmux", True),
        ("", True),
        ("vim", False),
    ):
        monkeypatch.setattr(cfs, "process_name", lambda pid, name=name: name)
        assert arch._server_runs(here) == runs

    def not_ours(pid, signal):
        raise PermissionError

    monkeypatch.setattr(cfs, "process_name", lambda pid: "tmux")
    with monkeypatch.context() as patched:
        patched.setattr(arch.os, "kill", not_ours)
        assert arch._server_runs(here)
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    assert not arch._server_runs(ended.pid)


@pytest.mark.skipif(not shutil.which("tmux"), reason="needs tmux")
def test_a_real_session_is_followed_through_a_rename_and_its_end(
    stores, tmp_path, monkeypatch
):
    # a socket path must be short, so not under tmp_path
    with tempfile.TemporaryDirectory(dir="/tmp") as sockets:
        monkeypatch.setenv("TMUX_TMPDIR", sockets)
        monkeypatch.delenv("TMUX", raising=False)
        monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
        monkeypatch.setattr(ccli, "launch_command", lambda *a, **k: "sleep 30")
        events, panes = stores
        ccli.prepare_spawn(
            "n", cwd=str(tmp_path), archive_store=events, pane_store=panes
        )
        try:
            tm.rename_session("n", "m")
            assert arch.reconcile(events, panes, tm.known_sessions) == []
        finally:
            tm.kill_session("m")
        # the server ends a moment after its last session; until then nothing is written
        deadline, gone = time.monotonic() + 10, []
        while not gone and time.monotonic() < deadline:
            gone = arch.reconcile(events, panes, tm.known_sessions)
            time.sleep(0.05)
        assert [e["name"] for e in gone] == ["n"]


# --- a tmux that does not answer, and the log --------------------------------------------


def test_a_tmux_that_does_not_answer_writes_no_session_off(archived):
    assert arch.reconcile(*archived, lambda: None) == []
    assert [e["id"] for e in arch.reconcile(*archived, lambda: [])] == ["a"]


def test_a_session_started_while_the_log_is_read_is_not_written_off(stores):
    """tmux is asked after the log is read, never before."""
    events, panes = stores
    asked = []

    class Log(st.JsonLinesStore):
        def __iter__(self):
            assert not asked
            return super().__iter__()

    log = Log(events.path)
    assert arch.reconcile(log, panes, lambda: asked.append(1) or []) == []
    assert asked == [1]


# --- a rename ---------------------------------------------------------------------------


def test_a_renamed_session_is_alive_until_it_really_ends(archived):
    events, _ = archived
    arch.append_renamed(events, id="a", old_name="old", name="new")
    assert arch.reconcile(*archived, [_live("new")]) == []
    assert arch.records(*archived)[0].name == "new"
    (gone,) = arch.reconcile(*archived, [])
    assert gone["name"] == "new" and gone["reason"] != "replaced"


def test_a_rename_written_but_not_made_yet_costs_nothing(archived):
    events, _ = archived
    arch.append_renamed(events, id="a", old_name="old", name="new")
    assert arch.ids_of_live(events, _live("old")) == ["a"]
    assert arch.reconcile(*archived, [_live("old")]) == []


def test_a_rename_of_a_session_without_a_time_is_followed_too(stores):
    events, panes = stores
    arch.append_created(events, id="a", name="old", cwd="/w", claude_bin="claude")
    arch.append_renamed(events, id="a", old_name="old", name="new")
    assert arch.reconcile(events, panes, [_live("old")]) == []
    assert arch.reconcile(events, panes, [_live("new")]) == []


def test_another_session_under_the_old_name_does_not_keep_it_alive(archived):
    events, _ = archived
    arch.append_renamed(events, id="a", old_name="old", name="new")
    assert arch.ids_of_live(events, _live("old", created=5000)) == []
    assert len(arch.reconcile(*archived, [_live("old", created=5000)])) == 1


def test_two_names_exchanged_within_a_second_are_told_apart(archived):
    """Under an old name only the very same creation time counts."""
    events, _ = archived
    arch.append_renamed(events, id="a", old_name="old", name="new")
    assert len(arch.reconcile(*archived, [_live("old", created=1001)])) == 1


def test_a_rename_made_while_tmux_answers_costs_nothing(archived):
    events, _ = archived

    def answer():
        arch.append_renamed(events, id="a", old_name="old", name="new")
        return [_live("new")]

    assert arch.reconcile(*archived, answer) == []


@pytest.mark.parametrize("answers, status", [(False, 503), (True, 500)])
def test_a_rename_that_is_not_made_leaves_the_archive_as_it_was(
    archived, tmp_path, monkeypatch, answers, status
):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from xa import service as svc

    events, panes = archived
    row = SimpleNamespace(
        id="sid", state="live", tmux_name="old", claude_session_id="sid"
    )
    tried = []

    def rename(old, new, **k):
        tried.append(new)
        raise RuntimeError("no")

    monkeypatch.setattr(sess, "get_session", lambda *a, **k: row)
    monkeypatch.setattr(
        tm, "known_sessions", lambda **k: [_live("old")] if answers else None
    )
    monkeypatch.setattr(tm, "rename_session", rename)
    api = svc.build_api(
        events_store=events, pane_store=panes, claude_home=tmp_path / ".claude"
    )
    reply = TestClient(api).patch("/sessions/sid/label", json={"label": "new"})
    assert reply.status_code == status and tried == ["new"] * answers
    assert arch.records(events, panes)[0].name == "old"


def test_the_label_route_records_the_rename(archived, tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from xa import service as svc

    events, panes = archived
    names = ["old"]
    row = SimpleNamespace(
        id="sid", state="live", tmux_name="old", claude_session_id="sid"
    )
    monkeypatch.setattr(sess, "get_session", lambda *a, **k: row)
    monkeypatch.setattr(tm, "known_sessions", lambda **k: [_live(n) for n in names])

    def rename(old, new, **k):
        arch.reconcile(events, panes, tm.known_sessions)  # a listing in between
        names[:] = [new]

    monkeypatch.setattr(tm, "rename_session", rename)
    api = svc.build_api(
        events_store=events, pane_store=panes, claude_home=tmp_path / ".claude"
    )
    client = TestClient(api)
    assert client.patch("/sessions/sid/label", json={"label": "new"}).status_code == 200
    rows = client.get("/archive").json()["sessions"]
    (rec,) = [r for r in rows if r["id"] == "a"]
    assert rec["name"] == "new" and rec["gone"] is None


# --- what the command line starts is recorded ------------------------------------------


def _recorded(opts):
    return (
        getattr(opts.get("archive_store"), "path", None),
        opts.get("pane_store") is not None,
    )


WHERE = (st.DEFAULT_STATE_DIR / "events.jsonl", True)
RESULT = ccli.SpawnResult(
    name="n",
    cwd="/w",
    claude_pid=None,
    claude_session_id=None,
    bridge_session_id=None,
    url=None,
    url_source=None,
    warning=None,
)


def test_spawn_is_recorded_in_tmux_and_not_in_iterm(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(
        ccli, "spawn_session", lambda name, **opts: seen.append(opts) or RESULT
    )
    monkeypatch.setattr(cli, "_iterm_panes", lambda profile: "tab")
    cli.spawn_cmd(str(tmp_path), name="n")
    cli.spawn_cmd(str(tmp_path), name="n", iterm=True)
    assert [_recorded(o) for o in seen] == [WHERE, (None, False)]


def test_fork_is_recorded(monkeypatch, tmp_path):
    seen = []
    source = SimpleNamespace(
        id="sid-9", name="t", cwd=str(tmp_path), claude_session_id="s", transcript_path=None
    )  # fmt: skip
    monkeypatch.setattr(cli, "_session_by_id_or_name", lambda ref: source)
    monkeypatch.setattr(
        ccli, "spawn_session", lambda name, **opts: seen.append(opts) or RESULT
    )
    cli.fork_cmd("t", split="a=x; b=y")
    assert [_recorded(o) for o in seen] == [WHERE, WHERE]


@pytest.mark.parametrize(
    "kind, provider, recorded",
    [("local", None, True), ("local", "tmux", True), ("local", "iterm", False), ("ssh", None, False)],
)  # fmt: skip
def test_resume_records_a_session_in_tmux_on_this_machine(
    kind, provider, recorded, monkeypatch
):
    seen = {}
    host = SimpleNamespace(
        kind=kind, resume=lambda sid, *, cwd, **opts: seen.update(opts) or RESULT
    )
    if provider:
        host.panes = SimpleNamespace(name=provider)
    row = SimpleNamespace(
        claude_session_id="s", host="h", transcript_path=None, cwd="/w"
    )
    monkeypatch.setattr(sess, "get_session", lambda *a, **k: row)
    monkeypatch.setattr(sess, "_host_for", lambda *a: host)
    cli.resume_cmd("s")
    assert _recorded(seen) == (WHERE if recorded else (None, False))


def test_the_service_records_a_resume(stores, tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from xa import service as svc

    events, panes = stores
    seen = {}
    row = SimpleNamespace(claude_session_id="s")
    monkeypatch.setattr(sess, "get_session", lambda *a, **k: row)
    monkeypatch.setattr(sess, "resume", lambda s, **opts: seen.update(opts) or RESULT)
    api = svc.build_api(
        events_store=events, pane_store=panes, claude_home=tmp_path / ".claude"
    )
    assert TestClient(api).post("/sessions/s/resume", json={}).status_code == 200
    assert seen["archive_store"] is events and seen["pane_store"] is panes


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux not installed")
def test_a_spawn_goes_on_when_the_archive_cannot_be_written(tmp_path, monkeypatch):
    blocked = tmp_path / "file"
    blocked.write_text("")
    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    monkeypatch.setattr(ccli, "launch_command", lambda *a, **k: "sleep 30")
    name = f"xa-test-{uuid.uuid4().hex[:8]}"
    try:
        pending = ccli.prepare_spawn(
            name,
            cwd=str(tmp_path),
            archive_store=st.JsonLinesStore(blocked / "events.jsonl"),
            pane_store=st.FileStore(blocked / "panes", suffix=".log"),
        )
        assert pending.name == name and name in {s.name for s in tm.list_sessions()}
    finally:
        tm.kill_session(name)


def test_a_pane_that_ends_at_once_is_still_recorded(stores, tmp_path, monkeypatch):
    """The session was started: what its pane showed cannot be kept, and that is all."""

    class Panes:
        def create(self, name, *, command):
            return SimpleNamespace(ref=name)

        def stream_to_file(self, ref, path):
            raise RuntimeError("tmux pipe-pane failed: can't find session")

    events, panes = stores
    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    monkeypatch.setattr(tm, "list_sessions", lambda **k: [])
    ccli.prepare_spawn(
        "n",
        cwd=str(tmp_path),
        archive_store=events,
        pane_store=panes,
        panes=Panes(),
    )
    (created,) = events
    assert created["event"] == "created" and created["name"] == "n"
    assert "pane_log" not in created and "tmux_server_pid" not in created


def test_a_recovery_records_what_it_resumes(stores, tmp_path, monkeypatch):
    from xa import recovery

    seen = {}

    def spawn(name, **opts):
        seen.update(opts)
        raise RuntimeError("enough")

    monkeypatch.setattr(ccli, "prepare_spawn", spawn)
    monkeypatch.setattr(tm, "list_sessions", lambda **k: [])
    monkeypatch.setattr(sess, "launch_opts", lambda *a, **k: ({}, None))
    monkeypatch.setattr(recovery, "tmux_name_for", lambda facts, *, taken: "n")
    facts = SimpleNamespace(cwd=str(tmp_path), session_id="s")
    events, panes = stores
    recovery.resume_all([facts], archive_store=events, pane_store=panes)
    assert seen["archive_store"] is events and seen["pane_store"] is panes


def test_the_archive_list_writes_nothing_off_when_tmux_does_not_answer(
    archived, monkeypatch, capsys
):
    events, panes = archived
    monkeypatch.setattr(st, "default_events_store", lambda: events)
    monkeypatch.setattr(st, "default_pane_store", lambda: panes)
    monkeypatch.setattr(tm, "known_sessions", lambda **k: None)
    monkeypatch.setattr(tm, "list_sessions", lambda **k: [])
    cli.archive_list_cmd(json_out=True)
    assert "gone" not in {e["event"] for e in events}


# --- a tmux of another name, and a server without sessions ------------------------------


@pytest.mark.parametrize(
    "recorded, program, gone",
    [
        ("mux-3.7: server", "mux-3.7: server", False),
        ("mux", "tmux: server", False),
        ("mux", "", False),  # its name cannot be told now
        ("mux", "mux-helper", True),
        ("mux", "vim", True),
        (None, "mux", True),  # an event of an older xa does not say
    ],
)
@pytest.mark.skipif(os.name == "nt", reason="no tmux there")
def test_a_server_runs_under_the_name_it_had(
    stores, monkeypatch, recorded, program, gone
):
    """The session is of a server that was not the one asked, so its process tells."""
    events, panes = stores
    arch.append_created(
        events, id="a", name="n", cwd="/w", claude_bin="claude", tmux_created_ts=1000,
        tmux_server_pid=os.getpid(), tmux_session_id="$3", tmux_program=recorded,
    )  # fmt: skip
    monkeypatch.setattr(cfs, "process_name", lambda pid: program)
    assert bool(arch.reconcile(events, panes, [_of(88, "$1", "other")])) == gone


@pytest.mark.parametrize("answered, gone", [(77, True), (88, False), (None, False)])
def test_a_server_without_sessions_ends_those_it_had(
    known, monkeypatch, answered, gone
):
    monkeypatch.setattr(arch, "_server_runs", lambda pid: True)
    emitted = arch.reconcile(*known, lambda: [], empty_server_pid=lambda: answered)
    assert bool(emitted) == gone


def test_a_server_with_sessions_is_not_asked_again(known, monkeypatch):
    monkeypatch.setattr(arch, "_server_runs", lambda pid: True)
    asked = []
    for live in ([_of(77, "$3")], [_of(88, "$1", "other")]):
        assert not arch.reconcile(
            *known, live, empty_server_pid=lambda: asked.append(1)
        )
    assert not asked


@pytest.mark.parametrize(
    "code, answer, pid",
    [
        (0, "77 0", 77),
        (0, "77 2", None),
        (0, "77 10", None),
        (0, "77 ", None),  # an older tmux that does not know the count
        (0, "", None),
        (1, "77 0", None),
    ],
)
def test_only_a_server_that_says_it_is_empty_is_named(monkeypatch, code, answer, pid):
    asked = []

    def run(args, **kwargs):
        asked.append(args[0])
        return subprocess.CompletedProcess(args, code, answer + "\n", "")

    monkeypatch.setattr(tm, "_run", run)
    assert tm.empty_server_pid(binary="mux") == pid and asked == ["mux"]


@pytest.mark.skipif(not shutil.which("tmux"), reason="needs tmux")
def test_a_real_server_of_another_name_with_and_without_its_session(
    stores, tmp_path, monkeypatch
):
    with tempfile.TemporaryDirectory(dir="/tmp") as sockets:
        monkeypatch.setenv("TMUX_TMPDIR", sockets)
        monkeypatch.delenv("TMUX", raising=False)
        monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
        monkeypatch.setattr(ccli, "launch_command", lambda *a, **k: "sleep 30")
        assert tm.empty_server_pid() is None
        mux = os.path.join(sockets, "mux")
        os.symlink(shutil.which("tmux"), mux)
        subprocess.run([mux, "-f", "/dev/null", "new-session", "-d", "sleep 30"])
        events, panes = stores
        try:
            # added by a tmux of the usual name to the server that "mux" started
            ccli.prepare_spawn(
                "n", cwd=str(tmp_path), archive_store=events, pane_store=panes
            )
            (created,) = events
            assert created["tmux_program"].startswith("mux")
            other = [_of(1, "$1", "other")]
            assert arch.reconcile(events, panes, other) == []
            # no server answered the list, and this one, with sessions, the next question
            assert arch.reconcile(events, panes, lambda: []) == []
            subprocess.run([mux, "set-option", "-s", "exit-empty", "off"], check=True)
            for session in tm.list_sessions():
                tm.kill_session(session.name)
            assert tm.known_sessions() == []
            assert tm.empty_server_pid() == created["tmux_server_pid"]
            assert len(arch.reconcile(events, panes, tm.known_sessions)) == 1
        finally:
            subprocess.run([mux, "kill-server"], check=False)


# --- what a listing and a log file keep --------------------------------------------------


@pytest.mark.parametrize("route", ["/sessions", "/archive"])
@pytest.mark.parametrize("answers", [False, True])
def test_the_service_writes_nothing_off_when_tmux_does_not_answer(
    archived, tmp_path, monkeypatch, route, answers
):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from xa import service as svc

    events, panes = archived
    monkeypatch.setattr(tm, "known_sessions", lambda **k: [] if answers else None)
    monkeypatch.setattr(tm, "list_sessions", lambda **k: [])
    api = svc.build_api(
        events_store=events, pane_store=panes, claude_home=tmp_path / ".claude"
    )
    assert TestClient(api).get(route).status_code == 200
    assert ("gone" in {e["event"] for e in events}) == answers


@pytest.mark.skipif(os.name == "nt", reason="no such modes there")
def test_what_a_pane_showed_is_its_owners_only(stores, tmp_path, monkeypatch):
    class Panes:
        def create(self, name, *, command):
            return SimpleNamespace(ref=name)

        def stream_to_file(self, ref, path):
            tm.pipe_pane_to_file(ref, path=path)

    events, panes = stores
    done = subprocess.CompletedProcess([], 0, "", "")
    monkeypatch.setattr(tm, "_run", lambda *a, **k: done)
    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    umask = os.umask(0)
    try:
        ccli.prepare_spawn(
            "n", cwd=str(tmp_path), archive_store=events, pane_store=panes, panes=Panes()
        )
    finally:
        os.umask(umask)
    log = panes.path_for(next(iter(events))["id"])
    assert log.stat().st_mode & 0o777 == 0o600
    assert log.parent.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("off, gone", [(-3, True), (-2, False), (2, False), (3, True)])
def test_an_event_without_ids_is_matched_within_two_seconds(archived, off, gone):
    assert bool(arch.reconcile(*archived, [_live("old", created=1000 + off)])) == gone


# --- the size of the pane logs ----------------------------------------------------------


def test_the_log_of_a_running_session_keeps_its_end(archived, monkeypatch):
    events, panes = archived
    monkeypatch.setattr(st, "PANE_LOG_LIMIT", 100)
    panes["a"] = b"x" * 80 + b"y" * 50
    panes["b"] = b"z" * 200  # not a running session's: written off before, or not ours
    path = panes.path_for("a")
    path.chmod(0o600)
    os.utime(path, (1000, 2000))
    with path.open("ab") as writer:  # as tmux's own: it never closes
        assert arch.reconcile(events, panes, lambda: None) == []
        assert panes["a"] == b"y" * 50 and len(panes["b"]) == 200
        assert panes.mtime("a") == 2000  # when the session last wrote, not when it was cut
        assert os.name == "nt" or path.stat().st_mode & 0o777 == 0o600
        writer.write(b"after")
        writer.flush()
    assert panes["a"] == b"y" * 50 + b"after"


def test_the_end_of_a_session_is_still_told_from_a_log_that_was_cut(
    archived, monkeypatch
):
    events, panes = archived
    monkeypatch.setattr(st, "PANE_LOG_LIMIT", 100)
    panes["a"] = b"x" * 200 + arch._CLEAN_EXIT_MARKER.encode()
    os.utime(panes.path_for("a"), (1000, 2000))
    (gone,) = arch.reconcile(events, panes, [])
    assert gone["reason"] == "clean_exit" and gone["death_ts"] == 2000
    panes["a"] = b"x" * 200  # written off now: left alone
    arch.reconcile(events, panes, [])
    assert len(panes["a"]) == 200


@pytest.mark.parametrize("limit", [0, 100, 130])
def test_a_log_within_the_limit_or_without_one_is_left_whole(archived, limit):
    events, panes = archived
    arch.limit_pane_logs(events, panes, limit=limit)  # no log at all
    assert "a" not in panes
    panes["a"] = b"x" * 130
    arch.limit_pane_logs(events, panes, limit=limit)
    assert len(panes["a"]) == (50 if limit == 100 else 130)


@pytest.mark.parametrize(
    "value, limit",
    [(None, 8 << 20), ("0", 0), ("0.5", 1 << 19), ("lots", 8 << 20), ("inf", 8 << 20)],
)
def test_the_limit_is_read_from_the_environment(monkeypatch, value, limit):
    monkeypatch.delenv("XA_TEST_MB", raising=False)
    if value is not None:
        monkeypatch.setenv("XA_TEST_MB", value)
    assert st._limit_from_env("XA_TEST_MB", 8) == limit


def test_the_limit_has_the_name_and_the_size_the_readme_gives():
    env = {k: v for k, v in os.environ.items() if k != "XA_PANE_LOG_MAX_MB"}
    ask = [sys.executable, "-c", "from xa import store; print(store.PANE_LOG_LIMIT)"]
    for extra, limit in (({}, 8 << 20), ({"XA_PANE_LOG_MAX_MB": "2"}, 2 << 20)):
        out = subprocess.run(ask, env={**env, **extra}, capture_output=True, text=True)
        assert int(out.stdout) == limit


def _around(monkeypatch, method, before, after=lambda: None):
    """Call these two around ``method`` of a file opened from now on."""

    class Hooked(io.BufferedRandom):
        pass

    def then(self, *args):
        before()
        done = getattr(io.BufferedRandom, method)(self, *args)
        after()
        return done

    setattr(Hooked, method, then)
    monkeypatch.setattr(
        st.Path, "open", lambda path, mode: Hooked(io.FileIO(path, "r+"))
    )


def test_a_log_is_never_empty_while_it_is_cut(archived, monkeypatch):
    """Stopped on either side of the cut, by a kill say, it still has its end."""
    _, panes = archived
    panes["a"] = b"x" * 80 + b"y" * 50
    path = panes.path_for("a")
    sizes = []

    def look():
        sizes.append(os.path.getsize(path))

    _around(monkeypatch, "truncate", look, look)
    assert panes.keep_end("a", limit=100)
    assert sizes == [130, 50] and panes["a"] == b"y" * 50


def test_a_log_that_another_process_cuts_first_is_left_as_it_made_it(
    archived, monkeypatch
):
    _, panes = archived
    panes["a"] = b"x" * 80 + b"y" * 50
    path = panes.path_for("a")
    _around(monkeypatch, "read", lambda: os.truncate(path, 50))
    assert not panes.keep_end("a", limit=100)
    assert path.stat().st_size == 50


def test_no_log_is_made_by_cutting_one_that_is_gone(archived):
    _, panes = archived
    with pytest.raises(FileNotFoundError):
        panes.keep_end("a", limit=100)
    assert "a" not in panes


def test_a_log_that_cannot_be_cut_stops_nothing(archived, monkeypatch):
    events, panes = archived
    monkeypatch.setattr(st, "PANE_LOG_LIMIT", 100)
    panes["a"] = b"x" * 200

    def refuse(*a, **k):
        raise PermissionError("no")

    monkeypatch.setattr(st.FileStore, "keep_end", refuse)
    assert arch.reconcile(events, panes, lambda: None) == []
    monkeypatch.setattr(st.FileStore, "size", refuse)  # nor one whose size nobody tells
    assert arch.reconcile(events, panes, lambda: None) == []


def test_starting_a_session_keeps_the_other_logs_to_their_limit(
    archived, monkeypatch, tmp_path
):
    events, panes = archived
    panes["a"] = b"x" * 200
    monkeypatch.setattr(st, "PANE_LOG_LIMIT", 100)
    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    monkeypatch.setattr(tm, "new_session", lambda *a, **k: None)
    monkeypatch.setattr(tm, "pipe_pane_to_file", lambda *a, **k: None)
    monkeypatch.setattr(tm, "list_sessions", lambda **k: [])
    ccli.prepare_spawn("n", cwd=str(tmp_path), archive_store=events, pane_store=panes)
    assert len(panes["a"]) == 50
    # and an events file with a line that is no event fails no start: the session runs
    with events.path.open("a") as f:
        f.write("5\n")
    panes["a"] = b"x" * 200
    ccli.prepare_spawn("m", cwd=str(tmp_path), archive_store=events, pane_store=panes)
