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


@pytest.fixture
def own_tmux(tmp_path):
    """A tmux server of the test's own, so that it can end."""
    binary = tmp_path / "tmux-of-its-own"
    binary.write_text(f'#!/bin/sh\nexec tmux -L xa-test-{uuid.uuid4().hex[:8]} "$@"\n')
    binary.chmod(0o755)
    yield str(binary)
    tm._run([str(binary), "kill-server"])


def _logged(log, text):
    deadline = time.time() + 10
    while text not in (log.read_text() if log.exists() else ""):
        assert time.time() < deadline, "nothing was logged"
        time.sleep(0.05)


_SAYS = "while :; do echo from-the-pane; sleep 0.1; done"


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

    def stream_made(self, made, path):
        self.asked_for = made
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
    assert tmux.asked_for == (77, "$3")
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


@needs_tmux
@pytest.mark.parametrize(
    "folder", ["it's $HOME; x", "#{pid} #S", "100%Y %1c", "#[b", "é\\\\~", ""]
)
@pytest.mark.parametrize("by_id", [True, False])
def test_a_pane_is_logged_in_a_folder_of_any_name(own_tmux, tmp_path, folder, by_id):
    made = tm.new_session("work", command=_SAYS, binary=own_tmux)
    log = tmp_path / folder / ("a.log" if folder else "ends in lines\n\n")
    log.parent.mkdir(exist_ok=True)
    if by_id:
        tm.pipe_made_to_file(made, path=log, binary=own_tmux)
    else:
        tm.pipe_pane_to_file("work", path=log, binary=own_tmux)
    _logged(log, "from-the-pane")


@needs_tmux
def test_what_a_hook_of_the_person_prints_is_no_failure(own_tmux, tmp_path):
    made = tm.new_session("work", command=_SAYS, binary=own_tmux)
    hook = ["set-hook", "-g", "after-pipe-pane", "display-message -p hi"]
    assert tm._run([own_tmux, *hook]).returncode == 0
    tm.pipe_made_to_file(made, path=tmp_path / "a.log", binary=own_tmux)
    _logged(tmp_path / "a.log", "from-the-pane")


@needs_tmux
def test_a_later_server_with_the_same_ids_is_left_alone(own_tmux, tmp_path):
    ended = tm.new_session("work", command=_SAYS, binary=own_tmux)
    tm._run([own_tmux, "kill-server"])
    with pytest.raises(RuntimeError):
        tm.pipe_made_to_file(ended, path=tmp_path / "none.log", binary=own_tmux)
    other = tm.new_session("other", command=_SAYS, binary=own_tmux)
    assert other[1] == ended[1] and other[0] != ended[0]
    tm.pipe_made_to_file(other, path=tmp_path / "other.log", binary=own_tmux)
    with pytest.raises(RuntimeError, match="ended"):
        tm.pipe_made_to_file(ended, path=tmp_path / "ended.log", binary=own_tmux)
    size = (tmp_path / "other.log").stat().st_size
    _logged(tmp_path / "other.log", "from-the-pane")
    time.sleep(0.3)
    assert (tmp_path / "other.log").stat().st_size > size  # it goes on
    assert (tmp_path / "ended.log").read_text() == ""


@pytest.mark.parametrize(
    "name, ref", [("fix: login", "$7"), ("$0", "$7"), ("", "$7"), ("api.v1", "api.v1")]
)
def test_a_session_is_reached_by_id_where_a_target_cannot_say_its_name(
    monkeypatch, name, ref
):
    """As from tmux 3.7a on, which keeps the ``:``."""
    monkeypatch.setattr(tm, "known_sessions", lambda **k: [_live(name)])
    tmux = pn.TmuxPanes()
    assert tmux.locate(pn.PaneAddress("tmux", name, made=(77, "$7"))) == ref
    assert tmux.locate(pn.PaneAddress("tmux", name, made=(78, "$7"))) is None


def test_the_record_is_of_the_server_that_made_the_session(stores, monkeypatch):
    events, _ = stores
    others = [_live("other", id="$3")]
    monkeypatch.setattr(tm, "list_sessions", lambda **k: others)
    ccli._ArchiveCtx(events, "a").emit_created(
        name="work", cwd="/w", pane_log=None, tmux_bin="tmux", made=(78, "$3")
    )
    (event,) = events
    assert event["tmux_server_pid"] == 78 and "tmux_created_ts" not in event


def _created(events, id, name, **known):
    arch.append_created(events, id=id, name=name, cwd="/w", claude_bin="c", **known)


def test_a_record_of_a_name_alone_is_not_a_session_another_record_is(stores):
    events, panes = stores
    _created(events, "old", "v1.2")
    ids = dict(tmux_server_pid=77, tmux_session_id="$7", tmux_created_ts=1000)
    _created(events, "new", "v1_2", **ids)
    assert arch.ids_of_live(events, _live("v1_2")) == ["new"]
    gone = arch.reconcile(events, panes, [_live("v1_2")])
    assert [event["id"] for event in gone] == ["old"]


def test_an_old_name_is_found_as_tmux_wrote_it(stores):
    """A rename that is written, and not made yet."""
    events, panes = stores
    _created(events, "a", "v1.2", tmux_created_ts=1000)
    arch.append_renamed(events, id="a", old_name="v1.2", name="v2.0")
    assert arch.reconcile(events, panes, [_live("v1_2")]) == []


def test_a_live_session_is_not_written_off_for_one_of_an_earlier_server(stores):
    """After a reboot a server may have the pid again, and it numbers from $0."""
    events, panes = stores
    _created(events, "over", "x", tmux_server_pid=77, tmux_session_id="$7")
    _created(events, "live", "api.v1")
    assert arch.reconcile(events, panes, [_live("api_v1")]) == []
    assert "live" in arch.ids_of_live(events, _live("api_v1"))


def test_a_record_with_a_time_is_found_beside_one_that_has_the_ids(stores):
    events, panes = stores
    _created(events, "older-xa", "work", tmux_created_ts=1000)
    ids = dict(tmux_server_pid=77, tmux_session_id="$7", tmux_created_ts=1000)
    _created(events, "by-ids", "work", **ids)
    assert arch.reconcile(events, panes, [_live("work")]) == []
    assert set(arch.ids_of_live(events, _live("work"))) == {"older-xa", "by-ids"}


_READ = """id event name cwd claude_home url claude_session_id label reason forensics
    tmux_session_id tmux_program ts death_ts tmux_created_ts tmux_server_pid""".split()
_ANY = [
    None,
    True,
    7,
    -1,
    1e400,
    float("nan"),
    10**400,
    "x",
    "",
    [],
    ["x"],
    {},
    {"a": 1},
]


@pytest.mark.parametrize("field", _READ)
@pytest.mark.parametrize(
    "kind", ["created", "renamed", "url_acquired", "labeled", "gone"]
)
def test_a_damaged_row_of_any_kind_does_not_stop_the_others(
    stores, tmp_path, monkeypatch, kind, field
):
    events, panes = stores
    ids = dict(tmux_server_pid=77, tmux_session_id="$9", tmux_created_ts=1000)
    monkeypatch.setattr(arch, "_server_runs", lambda pid, **k: False)
    for n, value in enumerate(_ANY):
        row = {"id": f"bad{n}", "name": "another", "ts": 5.0, "cwd": "/w", **ids}
        events.append({"event": "created", **row, "claude_session_id": "s"})
        events.append({"event": kind, **row, field: value})
    _created(events, "ended", "work", **ids)
    arch.append_label(events, id="ended", label="mine")
    gone = arch.reconcile(events, panes, [_live("another")])
    assert "ended" in {event["id"] for event in gone}
    assert arch.ids_of_live(events, _live("work")) == []
    assert arch.overlays(events)["ended"]["label"] == "mine"
    assert "ended" in {r.id for r in arch.records(events, panes)}


def test_the_table_of_the_archive_shows_the_others(stores, monkeypatch, capsys):
    from xa import cli

    events, panes = stores
    events.append({"event": "created", "id": "bad", "name": 7, "ts": "x", "cwd": []})
    _created(events, "good", "work")
    for r in arch.records(events, panes):
        assert cli._truncate(r.name, 10) in ("", "work")


def test_a_live_session_whose_record_lost_its_server_is_kept(stores):
    events, panes = stores
    row = {"id": "a", "name": "work", "tmux_created_ts": 1000, "tmux_session_id": "$7"}
    events.append({"event": "created", "tmux_server_pid": "x", **row})
    assert arch.reconcile(events, panes, [_live("work")]) == []
    assert arch.reconcile(events, panes, [_live("renamed by hand")]) == []


@pytest.mark.parametrize("time", [1e400, float("nan"), 10**400, "x", []])
def test_a_time_that_is_none_is_left_out(stores, time):
    events, panes = stores
    row = {"id": "a", "name": "work", "tmux_created_ts": time}
    events.append({"event": "created", **row})
    assert arch.reconcile(events, panes, [_live("work")]) == []
