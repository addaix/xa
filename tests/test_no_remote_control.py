"""``--no-remote-control``: the session has no link, also where the host turns it on."""

from __future__ import annotations

import json
import shlex
from types import SimpleNamespace

import pytest

from xa import archive as arch
from xa import claude_cli as ccli
from xa import store as st
from xa.panes import PaneAddress


class _Clock:
    """Stands in for the module ``time``: a sleep takes no time."""

    now = 1000.0

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


class _Host:
    """One pane, whose claude says which session it is ``registers`` seconds after the
    start, and has a link after ``links`` seconds (``None``: never)."""

    name = "fake"

    def __init__(
        self,
        clock,
        *,
        registers=2.0,
        links=None,
        ends=None,
        exits=None,
        shows="nothing here",
    ):
        self.clock, self.start = clock, clock.time()
        self.registers, self.links, self.ends = registers, links, ends
        self.shows, self.exits = shows, exits
        self.command = None

    def _since(self, seconds):
        return seconds is not None and self.clock.time() - self.start >= seconds

    def create(self, name, *, command):
        self.command = command
        return PaneAddress("fake", "ref")

    def locate(self, address):
        return None if self._since(self.ends) else address.ref

    def pane_pids(self, ref):
        return [] if self._since(self.exits) else [4242]

    def capture(self, ref, *, lines=200):
        return self.shows

    def stream_to_file(self, ref, path):
        raise AssertionError("no pane log was asked for")

    def session(self, pid, **k):
        if not self._since(self.registers):
            return None
        link = {"bridgeSessionId": "b1"} if self._since(self.links) else {}
        return {"sessionId": "s1", **link}


@pytest.fixture
def spawn(tmp_path, monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(ccli, "time", clock)
    monkeypatch.setattr(ccli.cfs, "_looks_like_claude", lambda pid, **k: pid == 4242)
    monkeypatch.setattr(ccli.tm, "descendants", lambda pid: [])

    events = st.JsonLinesStore(tmp_path / "events.jsonl")
    monkeypatch.setattr(ccli.tm, "list_sessions", lambda **k: [])

    def run(*, asked=False, flags=ccli.ALL_FLAGS, startup=None, prompt=None, **host):
        if startup is not None:
            setting = json.dumps({"remoteControlAtStartup": startup})
            (tmp_path / "settings.json").write_text(setting)
        monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: flags)
        pane = _Host(clock, **host)
        monkeypatch.setattr(ccli.cfs, "read_ephemeral_session", pane.session)
        result = ccli.spawn_session(
            "n",
            cwd=str(tmp_path),
            claude_home=tmp_path,
            auto_remote_control=asked,
            url_timeout_sec=120,
            panes=pane,
            prompt=prompt,
            archive_store=events,
        )
        args = shlex.split(pane.command)
        settings = args[args.index("--settings") + 1] if "--settings" in args else None
        return SimpleNamespace(
            result=result,
            args=args,
            settings=settings and json.loads(settings),
            took=clock.time() - pane.start,
            linked=[e["url"] for e in events if e.get("url")],
            record=arch.records(events, st.FileStore(tmp_path / "panes"))[0],
        )

    return run


def test_it_is_turned_off_for_this_session(spawn):
    run = spawn()
    assert run.settings == {"remoteControlAtStartup": False}
    assert "--remote-control" not in run.args
    assert (run.result.url, run.result.warning) == (None, None)
    assert run.result.claude_session_id == "s1"
    assert run.took < 10  # not the two minutes a link is waited for


def test_its_claude_session_is_in_the_archive_without_a_link(spawn):
    for run in (spawn(), spawn(asked=True)):
        assert (run.record.claude_session_id, run.record.url) == ("s1", None)


def test_a_link_the_host_gives_all_the_same_is_reported(spawn):
    run = spawn(links=4.0)
    assert run.result.url.endswith("/b1") and run.linked == [run.result.url]
    assert "none was asked for" in run.result.warning


def test_a_link_only_the_pane_shows_ends_the_wait(spawn):
    link = "https://claude.ai/code/session_01ABC"
    run = spawn(registers=None, shows=f"Remote Control active: {link}")
    assert run.result.url == link and run.took < 1


@pytest.mark.parametrize(
    "startup, says", [(True, "turns it on."), (None, "if this host turns it on")]
)
def test_a_claude_that_cannot_be_told_is_waited_for_and_reported(spawn, startup, says):
    """Also when what claude can do could not be read."""
    run = spawn(flags=frozenset(), startup=startup, links=20.0)
    assert run.settings is None and says in run.result.warning
    assert run.result.url.endswith("/b1") and len(run.linked) == 1
    assert "none was asked for" not in run.result.warning  # it is said already
    assert says in spawn(flags=frozenset(), startup=startup).result.warning


def test_a_claude_that_need_not_be_told_is_not_waited_for(spawn):
    run = spawn(flags=frozenset(), startup=False)
    assert (run.settings, run.result.warning) == (None, None)
    assert run.took < 10


@pytest.mark.parametrize("registers", [2.0, None])
@pytest.mark.parametrize(
    "shows, attention",
    [
        ("Please run /login", "needs_login"),
        ("Do you trust the files in this folder?", "needs_trust"),
        ("Do you want to proceed?", "needs_human"),
    ],
)
def test_one_that_waits_for_a_person_is_reported(spawn, registers, shows, attention):
    run = spawn(registers=registers, shows=shows)
    assert run.result.attention == attention and run.result.warning


@pytest.mark.parametrize("registers", [2.0, None])
def test_one_whose_pane_outlives_it_is_reported_as_over(spawn, registers):
    """As in an iTerm tab, or a tmux that keeps the panes of programs that ended."""
    run = spawn(registers=registers, exits=4.0)
    assert run.result.attention == "no_claude" and "exited" in run.result.warning


@pytest.mark.parametrize(
    "shows",
    [
        "> fix the API error handling in client.py",
        "> add retrying in the client",
        "> what does 'ended or archived from another device' mean",
    ],
)
def test_a_first_message_that_quotes_a_marker_is_no_trouble(spawn, shows):
    result = spawn(shows=shows).result
    assert (result.attention, result.warning) == (None, None)


def test_a_pending_spawn_that_does_not_say_is_one_that_asks_for_a_link():
    fields = ccli.PendingSpawn.__dataclass_fields__
    assert fields["remote_control"].default is True


def test_one_that_never_says_which_session_it_is_is_waited_for(spawn):
    run = spawn(registers=None)
    assert 120 <= run.took < 121 and run.result.attention is None
    assert "has not said yet which session" in run.result.warning
    assert 120 <= spawn(registers=118.0).took < 121


def test_one_that_ends_is_reported_as_ended(spawn):
    run = spawn(registers=None, ends=3.0)
    assert "ended before it had a session id" in run.result.warning
    assert run.took < 4
    run = spawn(registers=2.0, ends=4.0)
    assert "ended: " in run.result.warning and run.took < 5
    assert run.result.claude_session_id == "s1"


def test_the_first_message_comes_after_every_option(spawn):
    run = spawn(prompt="-n is a flag")
    assert run.args[-2:] == ["--", "-n is a flag"] and run.settings


def test_a_session_that_is_to_have_a_link_is_started_as_before(spawn):
    run = spawn(asked=True, links=30.0)
    assert run.settings is None and "--remote-control" in run.args
    assert run.result.url.endswith("/b1") and run.result.warning is None
    assert "remote-control URL" in spawn(asked=True).result.warning
    ended = spawn(asked=True, ends=3.0).result.warning
    assert "ended before it had a remote-control URL" in ended


def test_a_line_that_says_neither_leaves_it_to_the_host():
    argv, _ = ccli._claude_argv("claude", supported=ccli.ALL_FLAGS)
    assert argv == ["claude"]


# --- on another machine -------------------------------------------------------------------


@pytest.mark.parametrize("start", ["spawn", "resume"])
def test_an_ssh_host_passes_it_on(tmp_path, monkeypatch, start):
    from xa.hosts import SSHHost

    given = []
    monkeypatch.setattr(
        SSHHost, "_start", lambda self, name, **k: given.append(k["claude_args"])
    )
    host = SSHHost("dev", host="devbox", cache_dir=tmp_path)
    for asked in (False, True, None):
        getattr(host, start)("a-b", cwd="/w", auto_remote_control=asked)
    off = ["--settings", ccli.NO_REMOTE_CONTROL]
    assert [args[-2:] == off for args in given] == [True, False, False]
    getattr(host, start)("a-b", cwd="/w", model="opus")
    assert given[-1][-2:] == ["--model", "opus"]


@pytest.mark.parametrize("start", ["spawn", "resume"])
def test_another_xa_server_is_not_asked_what_it_cannot_do(monkeypatch, start):
    from xa.hosts import HTTPHost

    asked = []
    monkeypatch.setattr(HTTPHost, "_request", lambda *a, **k: asked.append(a) or {})
    host = HTTPHost("phone", base_url="https://x.invalid")
    with pytest.raises(ValueError, match="without Remote Control"):
        getattr(host, start)("a-b", cwd="/w", auto_remote_control=False)
    assert asked == []
    getattr(host, start)("a-b", cwd="/w", auto_remote_control=True)
    assert len(asked) == 1
