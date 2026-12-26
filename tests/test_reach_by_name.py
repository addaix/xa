"""A session is reached by whatever it is called: a name tmux wrote in another way, one that
no target can say, one that no listing has yet, and one of a session that has ended."""

from __future__ import annotations

import shutil
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from xa import archive as arch
from xa import claude_cli as ccli
from xa import cli
from xa import recovery as rec
from xa import sessions as sess
from xa import store as st
from xa import tmux as tm
from xa.hosts import LocalHost

needs_tmux = pytest.mark.skipif(
    shutil.which("tmux") is None, reason="tmux not installed"
)


def _live(name, *, id="$3"):
    return tm.TmuxSession(name, 1000, 1000, False, server_pid=77, session_id=id)


@pytest.fixture
def tmux(monkeypatch):
    """A tmux of version ``version`` with the sessions ``live``; ``killed`` and ``renamed``
    hold what it was asked."""
    it = SimpleNamespace(version="3.6", live=[], killed=[], renamed=[])

    def run(args, **k):
        assert "display-message" in args, args
        return SimpleNamespace(returncode=0, stdout=f"{it.version}\n", stderr="")

    monkeypatch.setattr(tm, "_run", run)
    monkeypatch.setattr(tm, "known_sessions", lambda **k: list(it.live))
    monkeypatch.setattr(tm, "kill_session", lambda name, **k: it.killed.append(name))
    monkeypatch.setattr(tm, "rename_session", lambda *a, **k: it.renamed.append(a))
    return it


@pytest.fixture
def api(tmp_path, monkeypatch, tmux):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from xa import service as svc

    events = st.JsonLinesStore(tmp_path / "events.jsonl")
    panes = st.FileStore(tmp_path / "panes", suffix=".log")
    rows = []
    monkeypatch.setattr(sess, "list_sessions", lambda **k: list(rows))
    monkeypatch.setattr(
        sess, "get_session", lambda id, **k: pytest.fail(f"{id} was tried as an id")
    )
    app = svc.build_api(
        events_store=events, pane_store=panes, claude_home=tmp_path / ".claude"
    )
    labels = lambda: [e["id"] for e in events if e["event"] == "labeled"]  # noqa: E731
    return SimpleNamespace(
        client=TestClient(app), events=events, panes=panes, rows=rows, labels=labels
    )


# --- a name that tmux wrote in another way ------------------------------------------------


@pytest.mark.parametrize("version, found", [("3.6", "api_v1"), ("3.7a", None)])
def test_a_rewritten_name_is_found_where_tmux_rewrites_names(tmux, version, found):
    tmux.version, tmux.live = version, [_live("api_v1")]
    named = tm.find_session("api.v1")
    assert (named and named.name) == found


def test_the_name_itself_goes_before_a_rewritten_one(tmux):
    tmux.live = [_live("api_v1", id="$1"), _live("api.v1", id="$2")]
    assert tm.find_session("api.v1").session_id == "$2"


def test_the_command_line_kills_the_session_of_a_rewritten_name(tmux, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_configured_hosts", lambda: {"local": LocalHost()})
    tmux.live = [_live("api_v1")]
    cli.kill_cmd("api.v1")
    assert tmux.killed == ["api_v1"] and "api_v1" in capsys.readouterr().out


def test_the_routes_know_a_rewritten_name(api, tmux, tmp_path):
    tmux.live = [_live("api_v1")]
    made = api.client.post("/sessions", json={"name": "api.v1", "cwd": str(tmp_path)})
    assert made.status_code == 409
    assert api.client.request("DELETE", "/sessions/api.v1", json={}).status_code == 200
    assert tmux.killed == ["api_v1"]
    assert api.client.patch("/sessions/api.v1/label", json={}).status_code == 200
    assert api.labels() == ["api_v1"]


def test_recovery_takes_no_name_that_tmux_would_write_as_one_in_use():
    facts = rec.LaunchFacts(
        "0123456789", Path("t"), None, "", False, None, None, "api.v1", None, 0.0
    )
    assert rec.tmux_name_for(facts, taken={"api_v1"}) == "api.v1-2"
    assert rec.tmux_name_for(facts, taken={"api_v1", "api_v1-2"}) == "api.v1-3"
    assert rec.tmux_name_for(replace(facts, name="api_v1"), taken={"api.v1"}) == "api_v1-2"


# --- a name that no target can say --------------------------------------------------------


def test_the_command_line_kills_a_session_that_has_a_colon(tmux, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_configured_hosts", lambda: {"local": LocalHost()})
    tmux.version, tmux.live = "3.7a", [_live("fix: login")]
    cli.kill_cmd("fix: login")
    assert tmux.killed == ["$3"] and "fix: login" in capsys.readouterr().out


def test_a_listing_gives_what_reaches_it_and_no_warning_without_a_link(
    tmux, monkeypatch, tmp_path
):
    home = tmp_path / ".claude"
    (home / "sessions").mkdir(parents=True)
    (home / "projects").mkdir()
    (home / "sessions" / "42.json").write_text('{"pid": 42, "sessionId": "s"}')
    tmux.live = [_live("fix: login")]
    walked = []
    monkeypatch.setattr(
        ccli, "find_claude_pid", lambda ref, **k: walked.append(ref) or 42
    )
    monkeypatch.setattr(tm, "pane_finder", lambda **k: None)
    monkeypatch.setattr(tm, "capture_pane", lambda target, **k: "all quiet")
    for off, says in ((True, "unknown"), (False, "reconnectable")):
        monkeypatch.setattr(ccli, "without_remote_control", lambda pid, off=off: off)
        host = LocalHost(claude_home=home, alive_predicate=lambda eph: True)
        (row,) = host.iter_sessions()
        assert (row.tmux_name, row.attention) == ("$3", says)
    assert set(walked) == {"$3"}


def test_a_pane_is_listed_by_what_reaches_it(monkeypatch):
    lines = "$3|fix: login:@1.%4|42|/dev/pts/1|claude|/w|x\n$5|plain:@2.%6|43|/dev/pts/2|zsh|/w\n"
    done = SimpleNamespace(returncode=0, stdout=lines, stderr="")
    monkeypatch.setattr(tm, "_run", lambda args, **k: done)
    panes = tm.list_panes()
    assert [(p.target, p.pid) for p in panes] == [("$3:@1.%4", 42), ("plain:@2.%6", 43)]
    monkeypatch.setattr(tm, "_children_map", lambda: {42: [420]})
    assert tm.pane_finder()(420, "fix: login:@1.%4") == "$3:@1.%4"


@needs_tmux
def test_tmux_reaches_a_session_and_its_pane_by_its_id():
    name = f"xa-test-{uuid.uuid4().hex[:8]}"
    _, id = tm.new_session(name, command="cat")
    try:
        (pane,) = [p for p in tm.list_panes() if p.target.startswith(f"{name}:")]
        by_id = f"{id}:{pane.target.rpartition(':')[2]}"
        tm.send_keys(by_id, "typed-here", "Enter")
        assert tm.pane_pids(id) == tm.pane_pids(name) == [pane.pid]
        tm.rename_session(id, f"{name}-b")
        assert f"{name}-b" in {s.name for s in tm.list_sessions()}
    finally:
        tm.kill_session(id)
    assert f"{name}-b" not in {s.name for s in tm.list_sessions()}


@pytest.mark.parametrize("fails", [False, True])
def test_a_label_renames_a_session_that_has_a_colon(api, tmux, monkeypatch, fails):
    tmux.version, tmux.live = "3.7a", [_live("fix: login")]
    arch.append_created(
        api.events, id="a", name="fix: login", cwd="/w", claude_bin="claude",
        tmux_created_ts=1000, tmux_server_pid=77, tmux_session_id="$3",
    )  # fmt: skip
    api.rows.append(
        SimpleNamespace(id="sid", state="live", tmux_name="$3", claude_session_id="sid")
    )
    if fails:
        monkeypatch.setattr(tm, "rename_session", _no)
    reply = api.client.patch("/sessions/fix: login/label", json={"label": "login"})
    (record,) = arch.records(api.events, api.panes)
    if fails:
        assert reply.status_code == 500 and record.name == "fix: login"
    else:
        assert reply.status_code == 200 and record.name == "login"
        assert tmux.renamed == [("$3", "login")] and api.labels() == ["sid"]


def _no(*a, **k):
    raise RuntimeError("no")


# --- a name that no listed session has ----------------------------------------------------


def test_a_label_by_a_live_name_is_never_the_start_of_an_id(api, tmux):
    """``get_session`` would take it for one; the fixture's fails the test."""
    tmux.live = [_live("abc")]
    reply = api.client.patch("/sessions/abc/label", json={"label": "mine"})
    assert reply.status_code == 200 and api.labels() == ["abc"] and not tmux.renamed


def test_a_label_by_an_ended_name_is_never_the_start_of_an_id(api):
    arch.append_created(api.events, id="aaaaaa01", name="cafe", cwd="/w", claude_bin="c")
    arch.append_gone(api.events, id="aaaaaa01", name="cafe", reason="missing")
    reply = api.client.patch("/sessions/cafe/label", json={"label": "mine"})
    assert reply.status_code == 200 and api.labels() == ["aaaaaa01"]


@pytest.mark.parametrize("asked, own", [("$1", "$0"), ("$0", "$1")])
def test_a_label_reaches_a_session_named_like_the_id_of_another(api, tmux, asked, own):
    tmux.live = [_live("$1", id="$0"), _live("$0", id="$1")]
    for id in ("$0", "$1"):
        api.rows.append(
            SimpleNamespace(id=f"sid{id}", state="live", tmux_name=id, claude_session_id=None)
        )
    reply = api.client.patch(f"/sessions/{asked}/label", json={"label": "mine"})
    assert reply.status_code == 200 and tmux.renamed == [(own, "mine")]
    assert api.labels() == [f"sid{own}"]


def test_a_label_by_the_name_of_an_ended_session_is_that_of_the_last_one(
    api, monkeypatch
):
    monkeypatch.setattr(sess, "get_session", lambda id, **k: None)
    for id in ("aaaaaa01", "aaaaaa02"):
        arch.append_created(api.events, id=id, name="old.v1", cwd="/w", claude_bin="c")
        arch.append_gone(api.events, id=id, name="old.v1", reason="missing")
    for asked in ("old.v1", "old_v1"):
        reply = api.client.patch(f"/sessions/{asked}/label", json={"label": "mine"})
        assert reply.status_code == 200
    assert api.labels() == ["aaaaaa02"] * 2
    labels = {r.id: r.label for r in arch.records(api.events, api.panes)}
    assert labels == {"aaaaaa01": None, "aaaaaa02": "mine"}
    reply = api.client.patch("/sessions/nobody/label", json={"label": "mine"})
    assert reply.status_code == 404 and len(api.labels()) == 2


@pytest.mark.parametrize("fails", [False, True])
def test_the_log_has_the_name_a_renamed_session_had(api, tmux, monkeypatch, fails):
    """Not tmux's id for it, which is what reaches a name with a colon."""
    tmux.version, tmux.live = "3.7a", [_live("other", id="$1"), _live("fix: login")]
    arch.append_created(
        api.events, id="a", name="fix: login", cwd="/w", claude_bin="claude",
        tmux_created_ts=1000, tmux_server_pid=77, tmux_session_id="$3",
    )  # fmt: skip
    api.rows.append(
        SimpleNamespace(id="sid", state="live", tmux_name="$3", claude_session_id="sid")
    )
    wrote = []
    monkeypatch.setattr(
        arch, "append_renamed", lambda events, **k: wrote.append((k["old_name"], k["name"]))
    )
    if fails:
        monkeypatch.setattr(tm, "rename_session", _no)
    api.client.patch("/sessions/fix: login/label", json={"label": "login"})
    there, back = ("fix: login", "login"), ("login", "fix: login")
    assert wrote == ([there, back] if fails else [there])


_ENDED = SimpleNamespace(
    id="aaaaaa01", state="archived", tmux_name=None, claude_session_id="sid"
)


@pytest.mark.parametrize(
    "row, labeled", [(None, ["aaaaaa01"]), (_ENDED, ["aaaaaa01", "sid"])]
)
def test_a_label_by_an_archive_id_goes_before_a_session_of_that_name(
    api, monkeypatch, row, labeled
):
    monkeypatch.setattr(sess, "get_session", lambda id, **k: row)
    arch.append_created(api.events, id="aaaaaa01", name="one", cwd="/w", claude_bin="c")
    arch.append_gone(api.events, id="aaaaaa01", name="one", reason="missing")
    arch.append_created(
        api.events, id="aaaaaa02", name="aaaaaa01", cwd="/w", claude_bin="c"
    )
    arch.append_gone(api.events, id="aaaaaa02", name="aaaaaa01", reason="missing")
    reply = api.client.patch("/sessions/aaaaaa01/label", json={"label": "mine"})
    assert reply.status_code == 200 and api.labels() == labeled
