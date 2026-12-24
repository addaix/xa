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
