"""A session is found by its whole name: one that has ended is never taken for another
whose name begins with its name (``api`` and ``api-2``)."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import sys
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
def connected(pair, tmp_path, monkeypatch):
    """``pair``, with a connected claude running in ``other``."""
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
    return SimpleNamespace(**vars(pair), home=home, pid=pid)


@pytest.fixture
def ends_at_once(connected, tmp_path, monkeypatch):
    """What ``xa spawn --name <ended>`` leaves when its claude ends at once."""
    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    monkeypatch.setattr(ccli, "launch_command", lambda *a, **k: "true")
    events = st.JsonLinesStore(tmp_path / "events.jsonl")
    panes = st.FileStore(tmp_path / "panes", suffix=".log")
    before = time.time()
    result = ccli.spawn_session(
        connected.ended,
        cwd=str(tmp_path),
        claude_home=connected.home,
        url_timeout_sec=60,
        archive_store=events,
        pane_store=panes,
    )
    return SimpleNamespace(
        **vars(connected),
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
    "listed, now",
    [
        (None, "api"),  # tmux did not answer: not an end
        ([], None),
        ([(77, "$3", "renamed")], "renamed"),
        ([(77, "$4", "api")], None),  # another one took its name
        ([(88, "$3", "api")], None),  # and another server its number
    ],
)
def test_a_session_is_followed_by_what_tmux_made(monkeypatch, listed, now):
    rows = listed and [
        tm.TmuxSession(name, 1, 1, False, server_pid=pid, session_id=sid)
        for pid, sid, name in listed
    ]
    monkeypatch.setattr(tm, "known_sessions", lambda **k: rows)
    address = pn.PaneAddress("tmux", "api", made=MADE)
    assert pn.TmuxPanes().locate(address) == now


def test_a_tmux_that_does_not_answer_is_asked_where_a_session_is_once_more(monkeypatch):
    """The name it was given may be another session's by now."""
    renamed = tm.TmuxSession("renamed", 1, 1, False, server_pid=77, session_id="$3")
    answers = [None, [renamed]]
    monkeypatch.setattr(tm, "known_sessions", lambda **k: answers.pop(0))
    assert pn.TmuxPanes().locate(pn.PaneAddress("tmux", "api", made=MADE)) == "renamed"


@pytest.mark.parametrize(
    "said, made",
    [
        ("77 $3\n", MADE),
        ("a hook's line\n77 $3\n", MADE),  # of the person's own tmux
        ("", None),
    ],
)
def test_what_tmux_made_is_read_from_its_own_line(monkeypatch, said, made):
    done = subprocess.CompletedProcess([], 0, said, "")
    monkeypatch.setattr(tm, "_run", lambda *a, **k: done)
    assert tm.new_session("api", command="cat") == made


@needs_tmux
@pytest.mark.parametrize("name", ["{}.v1", "{} \u00e9t\u00e9"])
def test_a_new_session_is_located_whatever_tmux_calls_it(pair, monkeypatch, name):
    """Also in a locale without UTF-8, where tmux lists other letters than it was given."""
    monkeypatch.setenv("LC_ALL", "C")
    panes = pn.TmuxPanes()
    address = panes.create(name.format(pair.ended), command="echo mine; exec cat")
    try:
        deadline = time.time() + 10
        while "mine" not in panes.capture(panes.locate(address)):
            assert time.time() < deadline
            time.sleep(0.05)
        tm.rename_session(panes.locate(address), pair.ended)
        assert panes.locate(address) == pair.ended
        tm.kill_session(pair.ended)
        assert panes.locate(address) is None
    finally:
        _tmux("kill-session", "-t", f"={pair.ended}:")


@needs_tmux
def test_a_session_renamed_while_its_spawn_waits_is_still_the_one_reported(
    connected, tmp_path, monkeypatch
):
    """Its name goes to another session, a connected one, in the meantime."""
    c = connected
    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    monkeypatch.setattr(ccli, "launch_command", lambda *a, **k: "exec cat")
    pending = ccli.prepare_spawn(
        f"{c.ended}-new", cwd=str(tmp_path), claude_home=c.home, url_timeout_sec=1
    )
    mine = tm.pane_pid(pending.name)
    monkeypatch.setattr(cfs, "_looks_like_claude", lambda p, **k: p in (mine, c.pid))
    tm.rename_session(pending.name, c.ended)
    tm.rename_session(c.other, pending.name)
    try:
        result = ccli.complete_spawn(pending)
        assert (result.claude_pid, result.url) == (mine, None)
        assert "ended" not in result.warning
        tm.kill_session(c.ended)
        assert "ended" in ccli.complete_spawn(pending).warning
    finally:
        _tmux("kill-session", "-t", f"={c.ended}:")
        tm.rename_session(pending.name, c.other)


class _Tabs:
    """A provider that is not tmux, and cannot say where a pane is now."""

    name = "tabs"

    def create(self, name, *, command, cwd=None):
        return SimpleNamespace(provider=self.name, ref="TAB")

    def pane_pids(self, ref):
        return []

    def capture(self, ref, *, lines=200):
        return ""

    def stream_to_file(self, ref, path):
        raise pn.PaneUnsupported


@pytest.mark.parametrize("which", ["tabs", "another tmux", "a tmux of its own kind"])
def test_a_wait_goes_on_when_the_end_is_not_known(tmp_path, monkeypatch, which):
    """The provider that made the pane is asked, by what it made."""
    panes = _Tabs()
    if which != "tabs":
        panes = pn.TmuxPanes(binary="other-tmux")
        monkeypatch.setattr(tm, "new_session", lambda *a, **k: MADE)
        monkeypatch.setattr(tm, "pane_pids", lambda *a, **k: [])
        monkeypatch.setattr(tm, "capture_pane", lambda *a, **k: "")
    if which == "a tmux of its own kind":  # its addresses do not say what tmux made
        panes.create = _Tabs().create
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


# --- the pane a claude runs in, now ----------------------------------------------------


@pytest.fixture
def two_claudes(tmp_path, monkeypatch):
    """A tmux session with two claudes, one of them below a shell, and the listing's and
    ``xa revive``'s view of them: ``seen(recorded)``, where ``recorded`` makes each one's
    session file from the ids of its pane (``@1.%2``)."""
    name = f"xa-test-{uuid.uuid4().hex[:8]}"
    tm.new_session(name, command="exec sleep 300")
    _tmux("new-window", "-d", "-t", f"={name}:", "sh -c 'sleep 301 & wait'")
    fmt = "#{window_id}.#{pane_id} #{pane_pid}"
    rows = [
        line.split() for line in _tmux("list-panes", "-s", "-t", f"={name}:", "-F", fmt).splitlines()
    ]  # fmt: skip
    (ids1, pid1), (ids2, shell) = rows
    deadline = time.time() + 10
    while not (below := tm.descendants(int(shell))) and time.time() < deadline:
        time.sleep(0.05)
    claudes = {ids1: int(pid1), ids2: below[0]}
    monkeypatch.setattr(cfs, "_looks_like_claude", lambda p, **k: p in claudes.values())
    local_panes = rv.local_panes
    monkeypatch.setattr(rv, "local_panes", lambda: local_panes(claude_home=tmp_path))
    (tmp_path / "sessions").mkdir()

    def seen(recorded):
        for ids, pid in claudes.items():
            eph = {"pid": pid, "sessionId": f"s{pid}", "tmux": recorded(ids)}
            (tmp_path / "sessions" / f"{pid}.json").write_text(json.dumps(eph))
        listed = {s.tmux_pane for s in LocalHost(claude_home=tmp_path).iter_sessions()}
        names = {s.tmux_name for s in LocalHost(claude_home=tmp_path).iter_sessions()}
        return names, listed, set(rv.SessionPanes())

    yield SimpleNamespace(name=name, claudes=claudes, seen=seen)
    _tmux("kill-session", "-t", f"={name}:")


@needs_tmux
def test_panes_are_found_under_the_new_name_of_their_session(two_claudes):
    t = two_claudes
    now = {f"{t.name}:{ids}" for ids in t.claudes}
    assert t.seen(lambda ids: f"{t.name}:{ids}") == ({t.name}, now, now)
    assert t.seen(lambda ids: f"before:{ids}") == ({t.name}, now, now)


@needs_tmux
def test_a_moved_pane_is_found_where_it_is(two_claudes):
    t = two_claudes
    ids = list(t.claudes)[0]
    _tmux(
        "join-pane",
        "-d",
        "-s",
        ids.split(".")[1],
        "-t",
        list(t.claudes)[1].split(".")[1],
    )
    names, listed, revived = t.seen(lambda ids: f"{t.name}:{ids}")
    assert listed == revived and len(listed) == 2
    assert f"{t.name}:{ids}" not in listed and names == {t.name}


@needs_tmux
@pytest.mark.parametrize("same_name", [True, False])
def test_a_pane_another_program_runs_in_is_never_taken(
    two_claudes, tmp_path, monkeypatch, same_name
):
    """A claude in a tmux server of its own: its pane may have the very ref of one here."""
    t = two_claudes
    ids = list(t.claudes)[0]
    recorded = f"{t.name if same_name else 'elsewhere'}:{ids}"
    find = tm.pane_finder()
    assert find(os.getpid(), recorded) == (None if same_name else recorded)
    assert find(None, recorded) == (None if same_name else recorded)
    ref = rv.PaneRef(target=recorded, claude_pid=os.getpid())
    left = [r.target for r in rv.panes_as_named_now([ref])]
    assert left == ([] if same_name else [recorded])


@pytest.fixture
def orphans(tmp_path):
    """What the tests of programs that outlive their parent share: a session's name, its
    pane, ``start`` a program there. Those in ``pids`` are ended after."""
    name, pids = f"xa-orphan-{uuid.uuid4().hex[:8]}", []
    inner = tmp_path / "inner.sh"
    inner.write_text("echo $PPID $$ > $1.new; mv $1.new $1; exec sleep 60\n")

    def start(where):
        """Type into the pane; the parent and the pid of the program that starts."""
        said = tmp_path / where
        _tmux("send-keys", "-t", f"={name}:", f"sh -c 'sh {inner} {said}; :'", "Enter")
        deadline = time.time() + 10
        while not said.exists() and time.time() < deadline:
            time.sleep(0.05)
        parent, pid = map(int, said.read_text().split())
        pids.append(pid)
        return parent, pid

    def pane():
        (found,) = (p for p in tm.list_panes() if p.target.startswith(f"{name}:"))
        return found

    yield SimpleNamespace(name=name, start=start, pane=pane, said=tmp_path, pids=pids)
    _tmux("kill-session", "-t", f"={name}:")
    for pid in pids:
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, 9)


def _end(pid):
    """End ``pid`` and wait until its parent has taken note."""
    os.kill(pid, 9)
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    time.sleep(0.2)  # its shell takes the terminal back


@needs_tmux
def test_a_program_whose_parent_has_ended_is_found_in_the_pane_it_is_in_front_of(orphans):
    name = orphans.name
    here = "sh -c 'echo $$ > {0}.new; mv {0}.new {0}; exec sleep 60'"
    said = orphans.said / "one"
    _tmux("new-session", "-d", "-s", name, f"({here.format(said)} &); exec cat")
    deadline = time.time() + 10
    while not said.exists() and time.time() < deadline:
        time.sleep(0.05)
    orphans.pids.append(pid := int(said.read_text()))
    pane = orphans.pane()
    assert pid not in tm.descendants(pane.pid)  # else this tests nothing
    find = tm.pane_finder()
    assert find(pid, f"before:{pane.target.partition(':')[2]}") == pane.target
    assert find(pid, pane.target) == find(pid) == pane.target
    # another program of its kind, started by the pane's own
    again = orphans.said / "again"
    _tmux("respawn-pane", "-k", "-t", f"={name}:", f"({here.format(again)} &); sleep 60; :")
    while not again.exists() and time.time() < deadline + 10:
        time.sleep(0.05)
    orphans.pids.append(pid := int(again.read_text()))
    pane = orphans.pane()
    assert pid not in tm.descendants(pane.pid) and tm.descendants(pane.pid)
    assert tm.pane_finder()(pid, pane.target) is None
    # and two that were both left there
    both = [orphans.said / "a", orphans.said / "b"]
    left = "; ".join(f"({here.format(f)} &)" for f in both)
    _tmux("respawn-pane", "-k", "-t", f"={name}:", f"{left}; exec cat")
    while not all(f.exists() for f in both) and time.time() < deadline + 20:
        time.sleep(0.05)
    orphans.pids += (pair := [int(f.read_text()) for f in both])
    pane, find = orphans.pane(), tm.pane_finder()
    assert [find(pid, pane.target) for pid in pair] == [None, None]


@needs_tmux
@pytest.mark.skipif(shutil.which("bash") is None, reason="needs a shell with jobs")
def test_a_program_left_behind_the_shell_of_its_pane_has_no_pane(orphans):
    """What is typed there reaches the shell, or what was started after."""
    shell = "bash --norc --noprofile -i"
    _tmux("new-session", "-d", "-s", orphans.name, shell)
    parent, pid = orphans.start("old")
    pane = orphans.pane()
    assert tm.pane_finder()(pid, pane.target) == pane.target  # its parent lives
    _end(parent)
    assert pid not in tm.descendants(pane.pid)
    assert os.getsid(pid) == pane.pid
    assert tm.pane_finder()(pid, pane.target) is None
    _, new = orphans.start("new")
    find = tm.pane_finder()
    assert find(new, pane.target) == pane.target and find(pid, pane.target) is None


def test_a_tmux_that_does_not_answer_leaves_a_pane_as_recorded(monkeypatch):
    monkeypatch.setattr(tm, "list_panes", lambda **k: [])
    assert tm.pane_finder()(1, "api:@0.%0") == "api:@0.%0"


@needs_tmux
def test_a_process_table_that_cannot_be_read_leaves_panes_as_recorded(
    two_claudes, monkeypatch
):
    t = two_claudes
    recorded = {f"{t.name}:{ids}": pid for ids, pid in t.claudes.items()}
    monkeypatch.setattr(tm, "_children_map", lambda: {})
    find = tm.pane_finder()
    assert [find(pid, ref) for ref, pid in recorded.items()] == list(recorded)


@needs_tmux
def test_a_pane_shown_in_two_sessions_keeps_the_one_recorded(two_claudes):
    t = two_claudes
    other = f"{t.name}-grouped"
    _tmux("new-session", "-d", "-t", f"={t.name}:", "-s", other)
    try:
        find = tm.pane_finder()
        for ids, pid in t.claudes.items():
            for ref in (f"{t.name}:{ids}", f"{other}:{ids}"):
                assert find(pid, ref) == ref
    finally:
        _tmux("kill-session", "-t", f"={other}:")


@needs_tmux
@pytest.mark.skipif(sys.platform != "linux", reason="other systems refuse the name")
def test_a_folder_whose_name_is_not_utf8_hides_no_pane(two_claudes, tmp_path):
    t = two_claudes
    folder = os.fsencode(tmp_path) + b"/d\xe9j\xe0"
    os.mkdir(folder)
    subprocess.run(
        ["tmux", "new-window", "-d", "-t", f"={t.name}:", "-c", folder, "exec cat"],
        check=True,
        timeout=10,
    )
    now = {f"{t.name}:{ids}" for ids in t.claudes}
    deadline = time.time() + 10
    while not any("\ufffd" in p.current_path for p in tm.list_panes()):
        assert time.time() < deadline
        time.sleep(0.05)
    assert t.seen(lambda ids: f"{t.name}:{ids}") == ({t.name}, now, now)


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
