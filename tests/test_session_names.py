"""A session is found by its whole name: one that has ended is never taken for another
whose name begins with its name (``api`` and ``api-2``)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from types import SimpleNamespace

import pytest

from xa import archive as arch
from xa import claude_cli as ccli
from xa import claude_fs as cfs
from xa import cli
from xa import panes as pn
from xa import revive as rv
from xa import store as st
from xa import tmux as tm
from xa.hosts import LocalHost
from xa.hosts.ssh import SSHHost

needs_tmux = pytest.mark.skipif(
    shutil.which("tmux") is None, reason="tmux not installed"
)


def _tmux(*args) -> str:
    return subprocess.run(
        ["tmux", *args], capture_output=True, text=True, timeout=10
    ).stdout.strip()


@pytest.fixture
def pair(tmp_path):
    """``ended``, a name no session has, and ``other``, a live session's: it begins with
    the first one and shows ``other-screen``. Its output goes to ``log``."""
    ended = f"xa-test-{uuid.uuid4().hex[:8]}"
    other, log = f"{ended}-2", tmp_path / "other.log"
    tm.new_session(other, command="sh -c 'echo other-screen; exec cat'")
    try:
        deadline = time.time() + 10
        while "other-screen" not in tm.capture_pane(other) and time.time() < deadline:
            time.sleep(0.05)
        tm.pipe_pane_to_file(other, path=log)
        yield SimpleNamespace(ended=ended, other=other, log=log)
    finally:
        subprocess.run(
            ["tmux", "kill-session", "-t", f"={other}:"], capture_output=True
        )


def _untouched(other: str) -> bool:
    """Whether ``other`` still runs under its name, with its log on and nothing typed."""
    fmt = "#{session_name} #{pane_pipe}"
    return (
        _tmux("list-panes", "-a", "-f", f"#{{==:#{{session_name}},{other}}}", "-F", fmt)
        == f"{other} 1"
        and tm.capture_pane(other).strip() == "other-screen"
    )


@needs_tmux
def test_reading_an_ended_session_reads_no_other(pair):
    assert tm.pane_pids(pair.other) and tm.pane_current_path(pair.other)
    assert tm.capture_pane(pair.ended) == ""
    assert tm.pane_pids(pair.ended) == []
    assert tm.pane_pid(pair.ended) is None and tm.pane_count(pair.ended) == 0
    assert tm.pane_current_path(pair.ended) is None


@needs_tmux
@pytest.mark.parametrize(
    "act",
    [
        lambda name, ref, path: tm.kill_session(name),
        lambda name, ref, path: tm.kill_pane(ref),
        lambda name, ref, path: tm.rename_session(name, f"{name}-new"),
        lambda name, ref, path: tm.send_keys(name, "typed", "Enter"),
        lambda name, ref, path: tm.send_keys(ref, "typed", "Enter"),
        lambda name, ref, path: tm.pipe_pane_to_file(name, path=path),
    ],
    ids=["kill", "kill-pane", "rename", "send", "send-to-pane", "log"],
)
def test_acting_on_an_ended_session_touches_no_other(pair, tmp_path, act):
    ref = _tmux(
        "list-panes", "-s", "-t", f"={pair.other}:", "-F", "#{window_id}.#{pane_id}"
    )
    with pytest.raises(RuntimeError):
        act(pair.ended, f"{pair.ended}:{ref}", tmp_path / "log")
    time.sleep(0.2)  # what was typed would show by now
    assert _untouched(pair.other)


@needs_tmux
def test_a_whole_name_and_a_pane_ref_still_reach_their_session(pair):
    ref = _tmux(
        "list-panes", "-s", "-t", f"={pair.other}:",
        "-F", "#{session_name}:#{window_id}.#{pane_id}",
    )  # fmt: skip
    assert "other-screen" in tm.capture_pane(pair.other)
    assert "other-screen" in tm.capture_pane(ref)
    tm.send_keys(ref, "typed", "Enter")
    tm.rename_session(pair.other, f"{pair.other}-new")
    tm.rename_session(f"{pair.other}-new", pair.other)
    tm.kill_session(pair.other)
    assert pair.other not in {s.name for s in tm.list_sessions()}


@pytest.fixture
def ends_at_once(pair, tmp_path, monkeypatch):
    """What ``xa spawn --name <ended>`` leaves when its claude ends at once, beside
    ``other``, which a connected claude runs in."""
    home = tmp_path / ".claude"
    (home / "sessions").mkdir(parents=True)
    pid = tm.pane_pid(pair.other)
    (home / "sessions" / f"{pid}.json").write_text(
        json.dumps(
            {
                "pid": pid,
                "sessionId": "0a0a0a0a-0000-4000-8000-000000000000",
                "bridgeSessionId": "session_other",
                "cwd": str(tmp_path),
            }
        )
    )
    monkeypatch.setattr(cfs, "_looks_like_claude", lambda p, **k: p == pid)
    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    monkeypatch.setattr(ccli, "launch_command", lambda *a, **k: "true")
    events = st.JsonLinesStore(tmp_path / "events.jsonl")
    panes = st.FileStore(tmp_path / "panes", suffix=".log")
    before = time.time()
    result = ccli.spawn_session(
        pair.ended,
        cwd=str(tmp_path),
        claude_home=home,
        url_timeout_sec=60,
        archive_store=events,
        pane_store=panes,
    )
    return SimpleNamespace(
        **vars(pair),
        home=home,
        result=result,
        took=time.time() - before,
        events=events,
        panes=panes,
    )


@needs_tmux
def test_a_spawn_that_ends_at_once_is_reported_as_ended(ends_at_once):
    got = ends_at_once.result
    assert (got.claude_pid, got.claude_session_id, got.url) == (None, None, None)
    assert got.name in got.warning and "ended" in got.warning
    assert ends_at_once.took < 30  # it does not wait for the link of an ended session
    assert _untouched(ends_at_once.other)


@needs_tmux
def test_the_archive_keeps_nothing_of_another_session(ends_at_once):
    e = ends_at_once
    tm.send_keys(e.other, "typed-in-other", "Enter")
    time.sleep(0.3)
    assert "typed-in-other" in e.log.read_text()
    arch.reconcile(e.events, e.panes, tm.known_sessions, claude_home=e.home)
    (record,) = arch.records(e.events, e.panes)
    assert record.name == e.ended and record.gone
    assert (record.url, record.claude_session_id) == (None, None)
    assert b"other" not in e.panes[record.id]


@needs_tmux
def test_ending_an_ended_session_ends_no_other(ends_at_once):
    pytest.importorskip("fastapi")
    pytest.importorskip("httpx")
    from fastapi.testclient import TestClient

    from xa import service as svc

    e = ends_at_once
    api = TestClient(
        svc.build_api(events_store=e.events, pane_store=e.panes, claude_home=e.home)
    )
    (record,) = arch.records(e.events, e.panes)
    for name in (record.id, e.ended):
        assert api.delete(f"/sessions/{name}").status_code == 404
    with pytest.raises(SystemExit):
        cli.kill_cmd(e.ended)
    assert _untouched(e.other)


MADE = (77, "$3")


@pytest.mark.parametrize(
    "listed, ended",
    [
        (None, False),  # tmux did not answer
        ([], True),
        ([(77, "$3", "renamed")], False),
        ([(77, "$4", "api")], True),  # another one took its name
        ([(88, "$3", "api")], True),  # and another server its number
    ],
)
def test_a_session_has_ended_when_tmux_no_longer_has_it(monkeypatch, listed, ended):
    def known(**kwargs):
        return listed and [
            tm.TmuxSession(n, 1, 1, False, server_pid=p, session_id=i)
            for p, i, n in listed
        ] or listed  # fmt: skip

    monkeypatch.setattr(tm, "known_sessions", known)
    assert tm.session_ended(MADE) is ended


@needs_tmux
def test_a_new_session_is_known_by_what_tmux_calls_it(pair):
    """The identity a listing gives, also for a name tmux writes its own way."""
    name = f"{pair.ended}.v1"
    made = tm.new_session(name, command="cat")
    try:
        (row,) = [
            s for s in tm.known_sessions() if (s.server_pid, s.session_id) == made
        ]
        assert not tm.session_ended(made)
        tm.rename_session(row.name, pair.ended)
        assert not tm.session_ended(made)
        tm.kill_session(pair.ended)
        assert tm.session_ended(made)
    finally:
        _tmux("kill-session", "-t", f"={pair.ended}:")


class _Tabs:
    """A provider that is not tmux, and cannot say whether a pane is over."""

    name = "tabs"

    def create(self, name, *, command, cwd=None):
        return pn.PaneAddress(self.name, "TAB")

    def pane_pids(self, ref):
        return []

    def capture(self, ref, *, lines=200):
        return ""

    def stream_to_file(self, ref, path):
        raise pn.PaneUnsupported


@pytest.mark.parametrize(
    "provider", ["tabs", "tmux with another binary", "tmux, by ref"]
)
def test_a_wait_goes_on_when_the_end_is_not_known(tmp_path, monkeypatch, provider):
    """The provider that made the pane is asked, by what it made."""
    panes = _Tabs()
    if provider != "tabs":
        made = MADE if "binary" in provider else None
        panes = pn.TmuxPanes(binary="other-tmux")
        monkeypatch.setattr(tm, "new_session", lambda *a, **k: made)
        monkeypatch.setattr(tm, "pane_pids", lambda *a, **k: [])
        monkeypatch.setattr(tm, "capture_pane", lambda *a, **k: "")
    row = tm.TmuxSession("n", 1, 1, False, server_pid=77, session_id="$3")
    monkeypatch.setattr(
        tm, "known_sessions", lambda *, binary: [row] if binary == "other-tmux" else []
    )
    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    before = time.time()
    result = ccli.spawn_session(
        "n", cwd=str(tmp_path), claude_home=tmp_path, url_timeout_sec=1, panes=panes
    )
    assert time.time() - before >= 1 and "ended" not in result.warning


@needs_tmux
def test_a_pane_is_found_under_the_new_name_of_its_session(pair, tmp_path, monkeypatch):
    ids = _tmux(
        "list-panes", "-s", "-t", f"={pair.other}:", "-F", "#{window_id}.#{pane_id}"
    )
    pid = tm.pane_pid(pair.other)
    monkeypatch.setattr(cfs, "_looks_like_claude", lambda p, **k: p == pid)
    (tmp_path / "sessions").mkdir()
    eph = {
        "pid": pid,
        "sessionId": "s",
        "tmux": f"{pair.ended}:{ids}",
    }  # before the rename
    (tmp_path / "sessions" / f"{pid}.json").write_text(json.dumps(eph))
    now = f"{pair.other}:{ids}"
    assert [
        r.target for r in rv.panes_as_named_now(rv.local_panes(claude_home=tmp_path))
    ] == [now]
    (row,) = LocalHost(claude_home=tmp_path).iter_sessions()
    assert (row.tmux_name, row.tmux_pane, row.pane_ref) == (pair.other, now, now)


@needs_tmux
def test_a_pane_of_another_tmux_with_the_same_ids_is_not_taken(pair, tmp_path):
    ids = _tmux(
        "list-panes", "-s", "-t", f"={pair.other}:", "-F", "#{window_id}.#{pane_id}"
    )
    (tmp_path / "sessions").mkdir()
    eph = {"pid": os.getpid(), "sessionId": "s", "tmux": f"elsewhere:{ids}"}
    (tmp_path / "sessions" / "1.json").write_text(json.dumps(eph))
    (ref,) = rv.panes_as_named_now(rv.local_panes(claude_home=tmp_path))
    assert ref.target == f"elsewhere:{ids}"


def test_an_ssh_host_names_a_session_whole(tmp_path, monkeypatch):
    """Quoted: zsh reads a word that starts with ``=`` as the path of a command."""
    host = SSHHost(name="dev", host="devbox", cache_dir=tmp_path)
    sent = []
    done = subprocess.CompletedProcess([], 0, "", "")
    monkeypatch.setattr(host, "_run", lambda argv, **k: sent.append(argv[-1]) or done)
    host.kill("api")
    host.capture_pane("api")
    assert [cmd.split(" -t ")[1].split()[0] for cmd in sent] == ["'=api:'", "'=api:'"]


def test_the_command_a_person_is_given_names_the_session_whole():
    assert "tmux attach -t '=api:'" in rv.hint_for(rv.NEEDS_LOGIN, tmux_name="api")
