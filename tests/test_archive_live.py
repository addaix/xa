"""What keeps a live session out of the archive's dead: a rename, a tmux that does not
answer, and a session started by any of xa's own commands."""

from __future__ import annotations

import shutil
import subprocess
import uuid
from types import SimpleNamespace

import pytest

from xa import archive as arch
from xa import claude_cli as ccli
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


@pytest.mark.parametrize("found, known", [(1, []), (0, None), (127, None)])
def test_a_missing_socket_is_no_server_only_when_no_tmux_runs(monkeypatch, found, known):
    """A server outlives its socket file when a clean-up of ``/tmp`` takes it."""
    said = "error connecting to /tmp/tmux-0/default (No such file or directory)"

    def run(args, **kwargs):
        code = found if args[0] == "pgrep" else 1
        return subprocess.CompletedProcess(args, code, "", said)

    monkeypatch.setattr(tm, "_run", run)
    assert tm.known_sessions() == known


def test_a_session_name_may_hold_the_separator(monkeypatch):
    done = subprocess.CompletedProcess([], 0, "a|b|1000|1001|0\n", "")
    monkeypatch.setattr(tm, "_run", lambda *a, **k: done)
    assert [(t.name, t.created) for t in tm.known_sessions()] == [("a|b", 1000)]


def test_the_socket_is_the_one_tmux_would_use(monkeypatch, tmp_path):
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.delenv("TMUX_TMPDIR", raising=False)
    usual = tm.socket_path()
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path / "not-there"))
    assert tm.socket_path() == usual
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    own = tm.socket_path()
    assert own != usual
    monkeypatch.setenv("TMUX", f"{own},123,0")
    monkeypatch.delenv("TMUX_TMPDIR")
    assert tm.socket_path() == own


def test_only_the_server_of_a_session_can_say_it_is_gone(stores, monkeypatch):
    events, _ = stores
    monkeypatch.setattr(tm, "socket_path", lambda: "/other")
    arch.append_created(
        events, id="a", name="n", cwd="/w", claude_bin="claude", tmux_socket="/one"
    )
    assert arch.reconcile(*stores, lambda: []) == []
    monkeypatch.setattr(tm, "socket_path", lambda: "/one")
    assert len(arch.reconcile(*stores, lambda: [])) == 1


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
    assert "pane_log" not in created and created["tmux_socket"] == tm.socket_path()
