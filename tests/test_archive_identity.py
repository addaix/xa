"""What is recorded of a session stays that session's: its label, whatever it or another
one is called later, and the home its transcript is in. A damaged log loses one line."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from xa import archive as arch
from xa import claude_cli as ccli
from xa import claude_fs as cfs
from xa import cli
from xa import sessions as sess
from xa import store as st
from xa import tmux as tm

URL = "https://claude.ai/code/session_x"


@pytest.fixture
def stores(tmp_path):
    return (
        st.JsonLinesStore(tmp_path / "events.jsonl"),
        st.FileStore(tmp_path / "panes", suffix=".log"),
    )


# --- labels ----------------------------------------------------------------------------


class _Machine:
    """The web page's view of a machine whose tmux sessions are ``live``: ``{name: n}``,
    where session ``n`` runs claude ``sid-n`` and is archived as ``a…n``."""

    def __init__(self, stores, tmp_path, monkeypatch):
        pytest.importorskip("fastapi")
        pytest.importorskip("httpx")
        from fastapi.testclient import TestClient

        from xa import service as svc

        self.events, panes = stores
        self.live: dict[str, int] = {}
        monkeypatch.setattr(sess, "list_sessions", self._list)
        self.home = tmp_path
        monkeypatch.setattr(tm, "known_sessions", lambda **k: self._tmux())
        monkeypatch.setattr(tm, "rename_session", self._rename)
        self.client = TestClient(
            svc.build_api(
                events_store=self.events, pane_store=panes, claude_home=tmp_path
            )
        )

    def _rename(self, old, new, **k):
        self.live[new] = self.live.pop(old)

    def _list(self, *, claude_home, limit=100, **k):
        assert claude_home == self.home
        return self._rows()[: limit or None]

    def _tmux(self):
        return [
            tm.TmuxSession(name, 1000 + n, 1000, False, 77, f"${n}")
            for name, n in self.live.items()
        ]

    def _rows(self):
        blank = dict.fromkeys(f for f in sess.Session.__dataclass_fields__)
        return [
            sess.Session(
                **{
                    **blank,
                    "id": f"sid-{n}",
                    "claude_session_id": f"sid-{n}",
                    "state": "live",
                    "tmux_name": name,
                }
            )
            for name, n in self.live.items()
        ]

    def start(self, name, n):
        self.live[name] = n
        ids = {"id": f"aaaaa{n}", "name": name}
        arch.append_created(
            self.events,
            **ids,
            cwd="/w",
            claude_bin="claude",
            tmux_created_ts=1000 + n,
            tmux_server_pid=77,
            tmux_session_id=f"${n}",
        )
        arch.append_url_acquired(
            self.events, **ids, url=URL, claude_session_id=f"sid-{n}"
        )

    def label(self, id, label):
        reply = self.client.patch(f"/sessions/{id}/label", json={"label": label})
        assert reply.status_code == 200

    def labels(self):
        """``({tmux name: label}, {archive id: label})``, as listed."""
        live = self.client.get("/sessions").json()["sessions"]
        archived = self.client.get("/archive").json()["sessions"]
        return (
            {r["tmux_name"]: r["label"] for r in live},
            {r["id"]: r["label"] for r in archived},
        )


@pytest.fixture
def machine(stores, tmp_path, monkeypatch):
    return _Machine(stores, tmp_path, monkeypatch)


@pytest.mark.parametrize("by", ["sid-1", "work"])
def test_a_new_session_has_no_label_of_the_one_that_had_its_name(machine, by):
    machine.start("work", 1)
    machine.label(by, "old-work")
    machine.start("work", 2)
    assert machine.labels() == (
        {"old-work": "old-work", "work": None},
        {"aaaaa1": "old-work", "aaaaa2": None},
    )


def test_two_sessions_that_exchange_names_keep_their_labels(machine):
    machine.start("one", 1)
    machine.start("two", 2)
    for old, new in [("one", "tmp"), ("two", "one"), ("tmp", "two")]:
        machine.label(old, new)
    assert machine.labels() == (
        {"one": "one", "two": "two"},
        {"aaaaa1": "two", "aaaaa2": "one"},
    )


def test_the_label_route_writes_no_label_under_a_tmux_name(machine):
    machine.start("work", 1)
    machine.label("work", "old-work")
    written = [e["id"] for e in machine.events if e["event"] == "labeled"]
    assert written == ["sid-1"]


def test_a_tmux_name_is_not_taken_for_the_start_of_an_id(machine):
    machine.start("one", 1)
    machine.start("sid", 2)
    machine.label("sid", "mine")
    assert machine.labels()[0] == {"one": None, "mine": "mine"}


@pytest.mark.parametrize("set_by", ["work", "sid-1", "aaaaa1"])
@pytest.mark.parametrize("cleared_by", ["tmux name", "sid-1", "aaaaa1"])
def test_a_label_that_is_cleared_is_gone_everywhere(machine, set_by, cleared_by):
    machine.start("work", 1)
    machine.label(set_by, "old-work")
    (name,) = machine.live
    assert machine.labels() == ({name: "old-work"}, {"aaaaa1": "old-work"})
    machine.label(name if cleared_by == "tmux name" else cleared_by, "")
    assert machine.labels() == ({name: None}, {"aaaaa1": None})


def test_a_session_xa_did_not_start_keeps_a_label_given_by_its_tmux_name(machine):
    machine.live["mine"] = 5
    machine.label("mine", "nice")
    assert machine.labels() == ({"nice": "nice"}, {})


def test_labels_written_by_an_older_xa_stay_with_their_session(machine):
    """It wrote each label under the session's old tmux name too."""
    machine.start("work", 1)
    arch.append_renamed(machine.events, id="aaaaa1", old_name="work", name="old-work")
    machine._rename("work", "old-work")
    for key in ("sid-1", "work"):
        arch.append_label(machine.events, id=key, label="old-work")
    machine.start("work", 2)
    assert machine.labels() == (
        {"old-work": "old-work", "work": None},
        {"aaaaa1": "old-work", "aaaaa2": None},
    )


def test_an_older_xas_second_copy_of_a_label_goes_to_no_other_session(machine):
    """``work`` was renamed by hand, which the log does not say, and a new one got its name."""
    machine.start("work", 1)
    machine.label("work", "precious")
    machine._rename("precious", "work")
    arch.append_renamed(machine.events, id="aaaaa1", old_name="precious", name="work")
    machine._rename("work", "foo")
    machine.start("work", 2)
    arch.append_renamed(machine.events, id="aaaaa2", old_name="work", name="x")
    machine._rename("work", "x")
    for key in ("sid-2", "work"):
        arch.append_label(machine.events, id=key, label="x")
    assert machine.labels() == (
        {"foo": "precious", "x": "x"},
        {"aaaaa1": "precious", "aaaaa2": "x"},
    )


@pytest.mark.parametrize(
    "first, second",
    [
        ((100.0, "aa", "same"), (100.1, "bb", "same")),  # each by its name
        ((100.0, "a", "same"), (200.0, "bb", "same")),  # later
        ((100.0, "a", "one"), (100.1, "bb", "two")),  # another label
        ((100.0, "a", "same"), (100.1, "b", "same")),  # each by its id
        (("text", "a", "same"), (None, "bb", "same")),  # when is not known
    ],
)
def test_a_label_given_to_a_second_session_is_no_copy(stores, first, second):
    events, panes = stores
    for id in ("a", "b"):
        arch.append_created(events, id=id, name=id * 2, cwd="/w", claude_bin="claude")
        arch.append_label(events, id=id, label=f"old-{id}")
    for ts, id, label in (first, second):
        events.append({"ts": ts, "event": "labeled", "id": id, "label": label})
    labels = {r.id: r.label for r in arch.records(events, panes)}
    assert labels == {"a": first[2], "b": second[2]}


def test_a_hidden_record_hides_no_other_of_its_conversation(stores):
    events, panes = stores
    for id in ("a", "b"):
        arch.append_created(events, id=id, name=id, cwd="/w", claude_bin="claude")
        arch.append_url_acquired(events, id=id, name=id, claude_session_id="sid")
        arch.append_gone(events, id=id, name=id, reason="abrupt")
    arch.append_hidden(events, id="a", hidden=True)
    hidden = {r.id: r.hidden for r in arch.records(events, panes)}
    assert hidden == {"a": True, "b": False}


def test_a_label_by_a_tmux_name_is_of_the_session_that_has_it_then(machine, stores):
    machine.start("work", 1)
    arch.append_label(machine.events, id="work", label="mine")
    arch.append_hidden(machine.events, id="work", hidden=True)
    arch.append_gone(machine.events, id="aaaaa1", name="work", reason="abrupt")
    machine.start("work", 2)
    assert machine.labels() == ({"work": None}, {"aaaaa1": "mine", "aaaaa2": None})
    assert {r.id: r.hidden for r in arch.records(*stores)} == {
        "aaaaa1": True,
        "aaaaa2": False,
    }


def test_the_last_label_of_a_conversation_is_its_label(stores):
    """Whichever id it is given by, and in each of the conversation's records."""
    events, panes = stores

    def labels():
        return {r.id: r.label for r in arch.records(events, panes)}

    arch.append_created(events, id="a", name="work", cwd="/w", claude_bin="claude")
    arch.append_label(events, id="work", label="by-name")
    assert labels() == {"a": "by-name"}
    arch.append_url_acquired(events, id="a", name="work", claude_session_id="sid")
    assert labels() == {"a": "by-name"}
    arch.append_label(events, id="sid", label="by-id")
    assert labels() == {"a": "by-id"}
    arch.append_gone(events, id="a", name="work", reason="abrupt")
    arch.append_created(events, id="b", name="work2", cwd="/w", claude_bin="claude")
    arch.append_url_acquired(events, id="b", name="work2", claude_session_id="sid")
    arch.append_label(events, id="work2", label="again")
    assert labels() == {"a": "again", "b": "again"}
    assert arch.overlays(events)["a"] == arch.overlays(events)["sid"]
    arch.append_label(events, id="a", label="")
    assert labels() == {"a": None, "b": None}


def test_a_name_is_of_the_last_session_that_got_it(stores):
    """The one before it has ended, and nothing has written that yet."""
    events, panes = stores
    for id in ("a", "b"):
        arch.append_created(events, id=id, name="work", cwd="/w", claude_bin="claude")
    arch.append_label(events, id="work", label="mine")
    assert {r.id: r.label for r in arch.records(events, panes)} == {
        "a": None,
        "b": "mine",
    }


def test_a_label_adds_no_record(machine, stores):
    machine.start("work", 1)
    machine.label("work", "old-work")
    arch.append_label(machine.events, id="a-transcript", label="x")
    arch.append_hidden(machine.events, id="another", hidden=True)
    assert [r.id for r in arch.records(*stores)] == ["aaaaa1"]


# --- the home of a session -------------------------------------------------------------


@pytest.fixture
def ended(stores, tmp_path):
    """A session of the home ``second`` whose last tool failed, and which has ended."""
    events, panes = stores
    home = tmp_path / "second"
    transcript = home / "projects" / cfs.encode_project_slug("/w") / "sid.jsonl"
    transcript.parent.mkdir(parents=True)
    tool = {"type": "tool_use", "id": "t", "name": "Bash", "input": {"command": "x"}}
    result = {
        "type": "tool_result",
        "tool_use_id": "t",
        "is_error": True,
        "content": "Exit code 3",
    }
    transcript.write_text(
        "".join(
            json.dumps({"type": who, "message": {"role": who, "content": [part]}})
            + "\n"
            for who, part in (("assistant", tool), ("user", result))
        )
    )
    arch.append_created(
        events, id="aaaaaa", name="s", cwd="/w", claude_bin="claude", claude_home=home
    )
    arch.append_url_acquired(events, id="aaaaaa", name="s", claude_session_id="sid")
    panes["aaaaaa"] = b"Resume this session with: claude --resume sid"
    return SimpleNamespace(events=events, panes=panes, home=home, transcript=transcript)


def test_a_death_is_read_in_the_home_of_the_session(ended, tmp_path):
    (gone,) = arch.reconcile(
        ended.events, ended.panes, [], claude_home=tmp_path / "first"
    )
    (record,) = arch.records(ended.events, ended.panes)
    assert gone["reason"] == record.gone_reason == "tool_crash"
    assert record.forensics["last_tool_exit_code"] == 3
    assert record.claude_home == str(ended.home.resolve())


def test_an_event_without_a_home_is_read_in_the_one_given(ended):
    lines = [{k: v for k, v in e.items() if k != "claude_home"} for e in ended.events]
    ended.events.path.write_text("".join(json.dumps(e) + "\n" for e in lines))
    (gone,) = arch.reconcile(ended.events, ended.panes, [], claude_home=ended.home)
    assert gone["reason"] == "tool_crash"
    assert arch.records(ended.events, ended.panes)[0].claude_home is None


def test_forensics_are_read_in_the_home_of_the_session(
    ended, tmp_path, monkeypatch, capsys
):
    monkeypatch.setattr(st, "default_events_store", lambda: ended.events)
    monkeypatch.setattr(st, "default_pane_store", lambda: ended.panes)
    cli.archive_forensics_cmd("aaaaaa")
    shown = json.loads(capsys.readouterr().out)["transcript_forensics"]
    assert shown["transcript_path"] == str(ended.transcript)

    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from xa import service as svc

    monkeypatch.setattr(tm, "known_sessions", lambda **k: None)
    api = svc.build_api(
        events_store=ended.events, pane_store=ended.panes, claude_home=tmp_path
    )
    shown = TestClient(api).get("/archive/aaaaaa/forensics").json()
    assert shown["transcript_forensics"]["last_tool_exit_code"] == 3


def test_a_started_session_is_recorded_with_its_home(stores, tmp_path, monkeypatch):
    events, panes = stores
    monkeypatch.setattr(tm, "new_session", lambda *a, **k: None)
    monkeypatch.setattr(tm, "list_sessions", lambda **k: [])
    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    ccli.prepare_spawn(
        "s",
        cwd=str(tmp_path),
        claude_home=tmp_path / "second",
        archive_store=events,
    )
    (record,) = arch.records(events, panes)
    assert record.claude_home == str((tmp_path / "second").resolve())


@pytest.mark.skipif(sys.platform == "win32", reason="a link needs a right there")
def test_a_home_given_through_a_link_is_the_one_it_leads_to(stores, tmp_path):
    """As the session's own environment has it: the link may lead elsewhere later."""
    events, panes = stores
    (tmp_path / "home").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "home")
    for home in (tmp_path / "link", "~/.claude"):
        arch.append_created(
            events, id="a", name="s", cwd="/w", claude_bin="claude", claude_home=home
        )
        (record,) = arch.records(events, panes)
        assert record.claude_home == str(Path(home).expanduser().resolve())


# --- a damaged log ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "damage",
    [
        '{"ts":1,"event":"cre',
        '["no object"]\n',
        "7\n",
        '"text"',
        "\x00\x00",
        pytest.param("[" * 200_000 + "\n", id="deep"),
    ],
)
def test_a_damaged_line_costs_no_other_event(stores, damage):
    events, panes = stores
    arch.append_created(events, id="a", name="one", cwd="/w", claude_bin="claude")
    with events.path.open("a") as f:
        f.write(damage)
    arch.append_created(events, id="b", name="two", cwd="/w", claude_bin="claude")
    arch.append_gone(events, id="b", name="two", reason="abrupt")
    assert {r.id: r.name for r in arch.records(events, panes)} == {
        "a": "one",
        "b": "two",
    }
    assert len(events) == 3


def test_a_line_that_is_not_utf8_is_skipped(stores):
    events, _ = stores
    events.append({"id": "a"})
    with events.path.open("ab") as f:
        f.write(b"\xff\xfe\n")
    events.append({"id": "\u00e9"})
    assert [e["id"] for e in events] == ["a", "\u00e9"]


@pytest.mark.parametrize(
    "ids",
    [
        {"tmux_server_pid": 77, "tmux_session_id": "seven"},
        {"tmux_server_pid": 77},
        {"tmux_server_pid": -77, "tmux_session_id": "$7"},
        {"tmux_server_pid": 7.5, "tmux_session_id": "$7"},
        {"tmux_server_pid": -77},
    ],
)
def test_a_damaged_record_of_a_renamed_session_ends_with_its_server_only(
    tmp_path, monkeypatch, ids
):
    """Which session it is cannot be told, so it may be the one that has another name now."""
    events = st.JsonLinesStore(tmp_path / "events.jsonl")
    panes = st.FileStore(tmp_path / "panes", suffix=".log")
    events.append(
        {"event": "created", "id": "a", "name": "old", "ts": 1.0, "tmux_created_ts": 1000}
        | ids
    )
    now = tm.TmuxSession("new", 1000, 1000, False, server_pid=77, session_id="$7")
    asked = []
    monkeypatch.setattr(arch, "_server_runs", lambda pid, **k: asked.append(pid) or True)
    assert arch.reconcile(events, panes, [now]) == []
    if ids["tmux_server_pid"] == 77:
        monkeypatch.setattr(arch, "_server_runs", lambda pid, **k: False)
        assert [e["id"] for e in arch.reconcile(events, panes, [now])] == ["a"]
    else:
        assert asked == []  # that is no pid to ask about
