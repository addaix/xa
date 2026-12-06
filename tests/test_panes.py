"""Pane providers: tmux through xa.tmux (faked), iTerm through an injected osascript
runner, checked on the AppleScript text and arguments only. No tab is ever opened."""

import pytest

from xa import panes
from xa.panes import (
    ITermPanes,
    PaneAddress,
    PaneUnsupported,
    TmuxPanes,
    osascript_runner,
    pane_provider,
    parse_address,
)


def test_both_providers_satisfy_the_protocol():
    assert isinstance(TmuxPanes(), panes.PaneProvider)
    assert isinstance(ITermPanes(run=lambda s, a: ""), panes.PaneProvider)


def test_addresses_round_trip_and_old_bare_refs_read_as_tmux():
    for address in (PaneAddress("iterm", "ABC-1"), PaneAddress("tmux", "work:@1.%2")):
        assert parse_address(str(address)) == address
    assert parse_address("work") == PaneAddress("tmux", "work")
    assert parse_address("work:@1.%2") == PaneAddress("tmux", "work:@1.%2")
    assert parse_address("iterm:@odd") == PaneAddress("tmux", "iterm:@odd")


def test_the_registry_builds_providers_and_refuses_unknown_ones():
    assert pane_provider("tmux", binary="t").binary == "t"
    assert pane_provider("iterm", run=lambda s, a: "").name == "iterm"
    with pytest.raises(ValueError, match="screen"):
        pane_provider("screen")


def test_tmux_panes_delegate_to_xa_tmux(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(panes.tm, "new_session", lambda n, **k: calls.append(("new", n, k)))
    monkeypatch.setattr(panes.tm, "capture_pane", lambda r, **k: calls.append(("cap", r, k)) or "text")
    monkeypatch.setattr(panes.tm, "kill_session", lambda n, **k: calls.append(("kill", n, k)))
    monkeypatch.setattr(panes.tm, "pipe_pane_to_file", lambda n, **k: calls.append(("pipe", n, k)))
    p = TmuxPanes(binary="mytmux")
    assert p.create("w", command="claude") == PaneAddress("tmux", "w")
    assert p.capture("w:@1.%2", lines=5) == "text"
    p.kill("w:@1.%2")  # a pane ref tears down its session
    p.stream_to_file("w", tmp_path / "log")
    assert calls == [
        ("new", "w", {"command": "claude", "binary": "mytmux"}),
        ("cap", "w:@1.%2", {"lines": 5, "binary": "mytmux"}),
        ("kill", "w", {"binary": "mytmux"}),
        ("pipe", "w", {"path": tmp_path / "log", "binary": "mytmux"}),
    ]


class Recorder:
    def __init__(self, reply=""):
        self.reply, self.calls = reply, []

    def __call__(self, script, args):
        self.calls.append((script, list(args)))
        return self.reply


def test_iterm_create_passes_every_value_as_argv_never_in_the_script():
    run = Recorder("SESSION-1")
    nasty = 'my "dir"; do shell script "rm -rf /"'
    address = ITermPanes(profile="Work", run=run).create(
        'na"me', command="exec claude", cwd=nasty
    )
    assert address == PaneAddress("iterm", "SESSION-1")
    (script, args), = run.calls
    assert args[0] == "Work" and args[1] == 'na"me'
    assert args[2].startswith("cd '") and "exec claude" in args[2]
    assert nasty in args[2]
    for value in ("Work", 'na"me', "exec claude", "rm -rf"):
        assert value not in script  # nothing interpolated
    assert "on run argv" in script and "create tab with profile" in script
    assert "write text theCommand" in script


def test_iterm_create_without_cwd_sends_the_command_as_is():
    run = Recorder("S")
    ITermPanes(run=run).create("n", command="exec claude")
    assert run.calls[0][1] == [panes.DFLT_ITERM_PROFILE, "n", "exec claude"]


def test_iterm_refuses_an_unknown_profile_before_touching_the_gui():
    run = Recorder("S")
    p = ITermPanes(profile="Wrok", run=run, known_profiles=lambda: ["Default", "Work"])
    with pytest.raises(ValueError, match="Wrok"):
        p.create("n", command="c")
    assert run.calls == []


def test_iterm_create_refuses_an_empty_session_id():
    with pytest.raises(RuntimeError, match="no session id"):
        ITermPanes(run=Recorder("")).create("n", command="c")


def test_iterm_capture_takes_the_last_lines_and_is_empty_on_failure():
    run = Recorder("a\nb\nc\nd")
    p = ITermPanes(run=run)
    assert p.capture("S1", lines=2) == "c\nd"
    assert run.calls[0][1] == ["S1"] and "contents of theSession" in run.calls[0][0]

    def failing(script, args):
        raise RuntimeError("boom")

    assert ITermPanes(run=failing).capture("S1") == ""


def test_iterm_kill_closes_the_session_or_says_it_is_gone():
    run = Recorder("closed")
    ITermPanes(run=run).kill("S1")
    assert "close theSession" in run.calls[0][0]
    with pytest.raises(RuntimeError, match="no session"):
        ITermPanes(run=Recorder("")).kill("S1")


def test_iterm_cannot_stream_to_a_file(tmp_path):
    with pytest.raises(PaneUnsupported):
        ITermPanes(run=Recorder()).stream_to_file("S1", tmp_path / "x")


def test_osascript_runner_tries_direct_then_the_gui_namespace():
    seen = []

    class Done:
        def __init__(self, code, out="", err=""):
            self.returncode, self.stdout, self.stderr = code, out, err

    def run(command, **kw):
        seen.append(command)
        return Done(1, err="no gui") if command[0] == "osascript" else Done(0, " ok \n")

    assert osascript_runner(run=run, uid=501)("SCRIPT", ["a", "b"]) == "ok"
    assert seen[0] == ["osascript", "-e", "SCRIPT", "a", "b"]
    assert seen[1] == ["launchctl", "asuser", "501", "osascript", "-e", "SCRIPT", "a", "b"]


def test_osascript_runner_reports_the_last_error_when_both_fail():
    class Done:
        returncode, stdout, stderr = 1, "", "not allowed (-1743)"

    with pytest.raises(RuntimeError, match="-1743"):
        osascript_runner(run=lambda c, **k: Done(), uid=1)("S", [])


# --- the seam in use: Session addresses, spawn through a provider ---------------------


def _session(**kw):
    from xa import sessions as sess

    base = dict(
        id="x", claude_session_id="x", bridge_session_id=None, host="local", cwd="/",
        project_slug="/", state="live", live_pid=None, tmux_name=None, name=None,
        summary=None, first_user_message=None, turn_count=0, forked_from=None,
        created=None, modified=None, url=None, url_source=None, transcript_path=None,
    )  # fmt: skip
    return sess.Session(**{**base, **kw})


def test_a_session_file_with_only_the_old_tmux_keys_still_has_an_address():
    assert _session().pane_address is None
    assert _session(tmux_name="w").pane_address == PaneAddress("tmux", "w")
    # the exact pane wins over the bare session name, as it always did
    assert _session(tmux_name="w", tmux_pane="w:@1.%2").pane_address == PaneAddress(
        "tmux", "w:@1.%2"
    )


def test_the_neutral_fields_win_and_name_any_provider():
    s = _session(tmux_name="w", pane_provider="iterm", pane_ref="ABC")
    assert s.pane_address == PaneAddress("iterm", "ABC")
    assert _session(pane_ref="ABC").pane_address == PaneAddress("tmux", "ABC")


def test_the_http_host_reads_old_rows_and_new_rows(monkeypatch):
    import inspect

    from xa.hosts import http

    source = inspect.getsource(http)
    assert 'row.get("pane_provider")' in source and 'row.get("tmux_pane")' in source


class FakeProvider:
    name = "fake"

    def __init__(self, *, streams=True):
        self.streams, self.calls = streams, []

    def create(self, name, *, command, cwd=None):
        self.calls.append(("create", name))
        return PaneAddress("iterm", "SID")

    def capture(self, ref, *, lines=200):
        return ""

    def kill(self, ref):
        pass

    def stream_to_file(self, ref, path):
        self.calls.append(("stream", ref))
        if not self.streams:
            raise PaneUnsupported("no")


def _spawn(tmp_path, provider):
    from xa import claude_cli as ccli

    work = tmp_path / "w"
    work.mkdir()
    return ccli.prepare_spawn(
        "n1", cwd=str(work), claude_bin="true", claude_home=tmp_path / ".claude",
        pane_log_path=tmp_path / "pane.log", panes=provider,
    )  # fmt: skip


def test_prepare_spawn_creates_the_pane_through_the_given_provider(tmp_path, monkeypatch):
    from xa import claude_cli as ccli

    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    provider = FakeProvider()
    pending = _spawn(tmp_path, provider)
    assert pending.address == PaneAddress("iterm", "SID")
    assert provider.calls == [("create", "n1"), ("stream", "n1")]


def test_a_provider_that_cannot_stream_spawns_without_a_pane_log(tmp_path, monkeypatch):
    from xa import claude_cli as ccli

    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    pending = _spawn(tmp_path, FakeProvider(streams=False))
    assert pending.address.provider == "iterm"


def test_completing_a_spawn_is_refused_for_a_non_tmux_pane_until_it_is_implemented(
    tmp_path, monkeypatch
):
    from xa import claude_cli as ccli

    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    pending = _spawn(tmp_path, FakeProvider())
    with pytest.raises(PaneUnsupported, match="tmux"):
        ccli.complete_spawn(pending)


def test_the_local_host_marks_a_tmux_session_with_the_neutral_fields():
    from xa.hosts.local import _pane_fields

    assert _pane_fields("w", "w:@1.%2") == {"pane_provider": "tmux", "pane_ref": "w:@1.%2"}
    assert _pane_fields("w", None) == {"pane_provider": "tmux", "pane_ref": "w"}
    assert _pane_fields(None, None) == {}
