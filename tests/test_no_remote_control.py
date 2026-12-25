"""``--no-remote-control``: the session has no link, also where the host turns it on."""

from __future__ import annotations

import json
import shlex
from types import SimpleNamespace

import pytest

from xa import claude_cli as ccli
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

    def __init__(self, clock, *, registers=2.0, links=None, ends=None):
        self.clock, self.start = clock, clock.time()
        self.registers, self.links, self.ends = registers, links, ends
        self.command = None

    def _since(self, seconds):
        return seconds is not None and self.clock.time() - self.start >= seconds

    def create(self, name, *, command):
        self.command = command
        return PaneAddress("fake", "ref")

    def locate(self, address):
        return None if self._since(self.ends) else address.ref

    def pane_pids(self, ref):
        return [4242]

    def capture(self, ref, *, lines=200):
        return "nothing here"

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

    def run(*, asked=False, flags=ccli.ALL_FLAGS, **host):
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
        )
        args = shlex.split(pane.command)
        settings = args[args.index("--settings") + 1] if "--settings" in args else None
        return SimpleNamespace(
            result=result,
            args=args,
            settings=settings and json.loads(settings),
            took=clock.time() - pane.start,
        )

    return run


def test_it_is_turned_off_for_this_session(spawn):
    run = spawn()
    assert run.settings == {"remoteControlAtStartup": False}
    assert "--remote-control" not in run.args
    assert (run.result.url, run.result.warning) == (None, None)
    assert run.result.claude_session_id == "s1"
    assert run.took < 10  # not the two minutes a link is waited for


def test_a_link_the_host_gives_all_the_same_is_reported(spawn):
    for flags in (ccli.ALL_FLAGS, ccli.ALL_FLAGS - {"--settings"}):
        run = spawn(flags=flags, links=4.0)
        assert run.result.url.endswith("/b1")
        assert "none was asked for" in run.result.warning


def test_a_claude_without_the_option_is_not_given_it(spawn):
    run = spawn(flags=frozenset())
    assert run.settings is None and run.result.warning is None


def test_one_that_never_says_which_session_it_is_is_waited_for(spawn):
    run = spawn(registers=None)
    assert 120 <= run.took < 130
    assert "no session id" in run.result.warning


def test_one_that_ends_is_reported_as_ended(spawn):
    run = spawn(registers=None, ends=3.0)
    assert "ended before it had a session id" in run.result.warning
    assert run.took < 10


def test_a_session_that_is_to_have_a_link_is_started_as_before(spawn):
    run = spawn(asked=True, links=30.0)
    assert run.settings is None and "--remote-control" in run.args
    assert run.result.url.endswith("/b1") and run.result.warning is None
    assert "remote-control URL" in spawn(asked=True).result.warning


def test_a_line_that_says_neither_leaves_it_to_the_host():
    argv, _ = ccli._claude_argv("claude", supported=ccli.ALL_FLAGS)
    assert argv == ["claude"]
