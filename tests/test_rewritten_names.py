"""tmux may write another name than it was given (``_`` for ``.`` and ``:``): the pane log
and the archive follow the session it made, not the name."""

from __future__ import annotations

import shutil
import time
import uuid

import pytest

from xa import archive as arch
from xa import claude_cli as ccli
from xa import panes as pn
from xa import store as st
from xa import tmux as tm

needs_tmux = pytest.mark.skipif(
    shutil.which("tmux") is None, reason="tmux not installed"
)


@pytest.fixture
def stores(tmp_path):
    return (
        st.JsonLinesStore(tmp_path / "events.jsonl"),
        st.FileStore(tmp_path / "panes", suffix=".log"),
    )


@pytest.fixture
def start(tmp_path, stores, monkeypatch):
    """Starts a session that runs ``command`` in place of a claude."""
    events, panes = stores
    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    started = []

    def run(name, command, **opts):
        monkeypatch.setattr(ccli, "launch_command", lambda *a, **k: command)
        pending = ccli.prepare_spawn(
            name,
            cwd=str(tmp_path),
            claude_home=tmp_path,
            archive_store=events,
            pane_store=panes,
            archive_id=f"id-{len(started)}",
            **opts,
        )
        started.append(pending.address)
        return pending.address

    yield run
    for address in started:
        if address.made and pn.TmuxPanes().locate(address):
            tm.kill_session(address.made[1])


@needs_tmux
@pytest.mark.parametrize("name", ["{} fix: login", "{}.v1", "${}", "{}"])
def test_a_session_has_its_pane_log_and_record_whatever_it_is_called(
    start, stores, name
):
    events, panes = stores
    name = name.format(f"xa-test-{uuid.uuid4().hex[:8]}")
    try:
        address = start(name, "while :; do echo from-the-pane; sleep 0.2; done")
    except RuntimeError as e:
        if "invalid session name" not in str(e) and "bad session name" not in str(e):
            raise
        pytest.skip(f"this tmux takes no such name: {e}")
    log = panes.path_for("id-0")
    deadline = time.time() + 10
    while "from-the-pane" not in (log.read_text() if log.exists() else ""):
        assert time.time() < deadline, "nothing was logged"
        time.sleep(0.05)
    (event,) = events
    assert (event["tmux_server_pid"], event["tmux_session_id"]) == address.made
    assert event["tmux_created_ts"] and event["pane_log"] == str(log)
    assert arch.reconcile(events, panes, tm.known_sessions()) == []


def _live(name, *, id="$7", created=1000):
    return tm.TmuxSession(
        name=name,
        created=created,
        activity=created,
        attached=False,
        server_pid=77,
        session_id=id,
    )


class _Panes(pn.TmuxPanes):
    """A tmux that makes ``$3`` of server 77, which ends at once."""

    def create(self, name, *, command, cwd=None):
        return pn.PaneAddress("tmux", name, made=(77, "$3"))

    def stream_to_file(self, ref, path):
        self.asked_for = ref
        raise RuntimeError("no such session")


def test_one_that_ends_at_once_is_not_taken_for_one_of_its_rewritten_name(
    start, stores, monkeypatch
):
    events, _ = stores
    other = _live("v1_2")
    monkeypatch.setattr(tm, "known_sessions", lambda **k: [other])
    monkeypatch.setattr(tm, "list_sessions", lambda **k: [other])
    tmux = _Panes()
    start("v1.2", "true", panes=tmux)
    assert tmux.asked_for == "$3"
    (event,) = events
    assert (event["tmux_server_pid"], event["tmux_session_id"]) == (77, "$3")
    assert "tmux_created_ts" not in event and "pane_log" not in event


def test_a_session_recorded_while_tmux_did_not_answer_keeps_what_it_was_made(
    stores, monkeypatch
):
    events, _ = stores
    monkeypatch.setattr(tm, "list_sessions", lambda **k: [])
    ccli._ArchiveCtx(events, "a").emit_created(
        name="v1.2", cwd="/w", pane_log=None, tmux_bin="tmux", made=(77, "$7")
    )
    (meta,) = arch._index_alive(events).values()
    assert arch._same(meta, _live("v1_2")) and arch._same(meta, _live("renamed"))
    assert not arch._same(meta, _live("v1.2", id="$8"))


@pytest.mark.parametrize("created", [None, 1000])
def test_one_recorded_without_ids_is_found_under_its_rewritten_name(stores, created):
    events, panes = stores
    arch.append_created(
        events,
        id="a",
        name="fix: v1.2",
        cwd="/w",
        claude_bin="claude",
        tmux_created_ts=created,
    )
    assert arch.reconcile(events, panes, [_live("fix_ v1_2")]) == []
    assert len(arch.reconcile(events, panes, [_live("fix_ v1_3")])) == 1


@pytest.mark.parametrize("name", [None, 7])
def test_a_damaged_row_does_not_stop_the_others(stores, name):
    events, panes = stores
    for id, called in (("bad", name), ("ended", "work")):
        events.append({"event": "created", "id": id, "name": called, "cwd": "/w"})
    gone = arch.reconcile(events, panes, [_live("another")])
    assert "ended" in {event["id"] for event in gone}
