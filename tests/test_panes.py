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
)


def test_each_provider_addresses_its_own_panes():
    assert TmuxPanes().address("w") == PaneAddress("tmux", "w")
    assert ITermPanes(run=lambda s, a: "").address("S") == PaneAddress("iterm", "S")
    assert str(PaneAddress("iterm", "S")) == "iterm:S"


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
    monkeypatch.setattr(panes.tm, "kill_pane", lambda n, **k: calls.append(("killpane", n, k)))
    monkeypatch.setattr(panes.tm, "pipe_pane_to_file", lambda n, **k: calls.append(("pipe", n, k)))
    p = TmuxPanes(binary="mytmux")
    assert p.create("w", command="claude") == PaneAddress("tmux", "w")
    assert p.capture("w:@1.%2", lines=5) == "text"
    p.kill("w:@1.%2")  # a pane ref closes that pane only, never the shared workspace
    p.kill("w")  # a bare name closes the session
    p.stream_to_file("w", tmp_path / "log")
    assert calls == [
        ("new", "w", {"command": "claude", "binary": "mytmux"}),
        ("cap", "w:@1.%2", {"lines": 5, "binary": "mytmux"}),
        ("killpane", "w:@1.%2", {"binary": "mytmux"}),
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


class Done:
    def __init__(self, code, out="", err=""):
        self.returncode, self.stdout, self.stderr = code, out, err


def test_osascript_runner_retries_in_the_gui_namespace_only_when_it_has_none():
    seen = []

    def run(command, **kw):
        seen.append(command)
        if command[0] == "osascript":
            return Done(1, err="execution error: Connection is invalid. (-609)")
        return Done(0, " ok \n")

    assert osascript_runner(run=run, uid=501)("SCRIPT", ["a", "b"]) == "ok"
    assert seen[0] == ["osascript", "-e", "SCRIPT", "a", "b"]
    assert seen[1] == ["launchctl", "asuser", "501", "osascript", "-e", "SCRIPT", "a", "b"]


def test_osascript_runner_does_not_repeat_a_call_that_already_acted():
    seen = []

    def run(command, **kw):
        seen.append(command)
        return Done(1, err="not allowed assistive access (-1743)")

    with pytest.raises(RuntimeError, match="-1743"):
        osascript_runner(run=run, uid=1)("S", [])
    assert len(seen) == 1  # no second tab


def test_osascript_runner_reports_both_errors_when_the_retry_fails_too():
    def run(command, **kw):
        err = "(-609)" if command[0] == "osascript" else "must be root"
        return Done(1, err=err)

    with pytest.raises(RuntimeError, match=r"-609.*must be root"):
        osascript_runner(run=run, uid=1)("S", [])


def test_osascript_runner_turns_a_missing_binary_and_a_hang_into_runtime_errors():
    import subprocess

    def missing(command, **kw):
        raise FileNotFoundError("osascript")

    def hangs(command, **kw):
        assert kw["timeout"] == 3
        raise subprocess.TimeoutExpired(command, 3)

    for run in (missing, hangs):
        with pytest.raises(RuntimeError, match="could not run"):
            osascript_runner(run=run, timeout=3)("S", [])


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
    from xa.hosts import HTTPHost

    old = dict(id="a", state="live", tmux_name="w", tmux_pane="w:@1.%2")
    new = dict(id="b", state="live", pane_provider="iterm", pane_ref="SID")
    host = HTTPHost("remote", base_url="http://unused")
    monkeypatch.setattr(host, "_request", lambda *a, **k: {"sessions": [old, new]})
    a, b = list(host.iter_sessions())
    assert a.pane_address == PaneAddress("tmux", "w:@1.%2")  # an old server's row
    assert b.pane_address == PaneAddress("iterm", "SID")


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

    def pane_pids(self, ref):
        self.calls.append(("pids", ref))
        return [4242]

    def stream_to_file(self, ref, path):
        self.calls.append(("stream", ref))
        if not self.streams:
            raise PaneUnsupported("no")


def _spawn(tmp_path, provider):
    from xa import claude_cli as ccli

    work = tmp_path / "w"
    work.mkdir(exist_ok=True)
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
    assert provider.calls == [("create", "n1"), ("stream", "SID")]  # the ref, not the name


def test_a_provider_that_cannot_stream_spawns_without_a_pane_log(tmp_path, monkeypatch):
    from xa import claude_cli as ccli

    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    emitted = []

    class Ctx:
        def emit_created(self, **kw):
            emitted.append(kw)

    monkeypatch.setattr(ccli, "_build_archive_ctx", lambda **k: (Ctx(), None, None))
    pending = _spawn(tmp_path, FakeProvider(streams=False))
    assert pending.address.provider == "iterm"
    assert emitted[0]["pane_log"] is None  # nothing is claimed to be logged


def test_the_service_reads_an_unreadable_pane_as_empty_not_as_an_error():
    from xa import service as svc

    for provider in ("iterm", "screen"):  # no osascript here / an unknown provider
        s = _session(pane_provider=provider, pane_ref="x")
        assert svc._capture_pane(s, lines=5) == ""


def test_completing_a_spawn_reads_the_pane_through_its_provider(tmp_path, monkeypatch):
    from xa import claude_cli as ccli

    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    monkeypatch.setattr(ccli.cfs, "_looks_like_claude", lambda pid: pid == 4242)
    monkeypatch.setattr(ccli.tm, "descendants", lambda pid: [])
    monkeypatch.setattr(
        ccli.cfs,
        "read_ephemeral_session",
        lambda pid, **k: {"bridgeSessionId": "b1", "sessionId": "s1"} if pid == 4242 else None,
    )
    provider = FakeProvider()
    result = ccli.complete_spawn(_spawn(tmp_path, provider))
    assert result.url.endswith("/b1") and result.url_source == "session_file"
    assert result.claude_pid == 4242 and result.claude_session_id == "s1"
    pids_calls = [c for c in provider.calls if c[0] == "pids"]
    assert pids_calls and all(ref == "SID" for _, ref in pids_calls)  # the ref, not the name


def test_completing_a_spawn_falls_back_to_the_provider_capture_and_diagnoses(tmp_path, monkeypatch):
    from xa import claude_cli as ccli

    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    monkeypatch.setattr(ccli.cfs, "_looks_like_claude", lambda pid: False)
    monkeypatch.setattr(ccli.tm, "descendants", lambda pid: [])
    url = "https://claude.ai/code/session_01ABC"
    provider = FakeProvider()
    provider.capture = lambda ref, *, lines=200: f"Remote Control active: {url}"
    pending = _spawn(tmp_path, provider)
    result = ccli.complete_spawn(pending)
    assert result.url == url and result.url_source == "pane_capture"
    quiet = FakeProvider()
    quiet.capture = lambda ref, *, lines=200: "nothing here"
    import dataclasses

    late = dataclasses.replace(_spawn(tmp_path, quiet), deadline=0)
    result = ccli.complete_spawn(late)
    assert result.url is None and result.warning  # the diagnosis ran on the provider's capture


def test_iterm_pane_pids_come_from_the_tab_tty():
    seen = {}

    def run(script, args):
        seen["args"] = list(args)
        return "/dev/ttys003"

    ps = lambda tty: seen.setdefault("tty", tty) and "101\n 202 \nnot-a-pid\n"
    assert ITermPanes(run=run, ps=ps).pane_pids("SID") == [101, 202]
    assert seen["args"] == ["SID"] and seen["tty"] == "ttys003"


def test_iterm_pane_pids_are_empty_when_the_tab_is_gone_or_has_no_tty():
    def gone(script, args):
        raise RuntimeError("no such tab")

    assert ITermPanes(run=gone, ps=lambda t: "1").pane_pids("S") == []
    assert ITermPanes(run=lambda s, a: "", ps=lambda t: "1").pane_pids("S") == []


def test_tmux_panes_list_pids_through_xa_tmux(monkeypatch):
    monkeypatch.setattr(panes.tm, "pane_pids", lambda ref, **k: [7] if ref == "w" else [])
    assert TmuxPanes(binary="t").pane_pids("w") == [7]


def test_the_local_host_marks_a_tmux_session_with_the_neutral_fields():
    from xa.hosts.local import _pane_fields

    assert _pane_fields("w", "w:@1.%2") == {"pane_provider": "tmux", "pane_ref": "w:@1.%2"}
    assert _pane_fields("w", None) == {"pane_provider": "tmux", "pane_ref": "w"}
    assert _pane_fields(None, None) == {}


def test_tmux_send_text_types_the_text_then_enter(monkeypatch):
    sent = []
    monkeypatch.setattr(panes.tm, "send_keys", lambda t, *k, **kw: sent.append((t, k, kw)))
    p = TmuxPanes(binary="mytmux")
    p.send_text("w:@1.%2", "/remote-control")
    p.send_text("w", "partial", enter=False)
    assert sent == [
        ("w:@1.%2", ("/remote-control", "Enter"), {"binary": "mytmux"}),
        ("w", ("partial",), {"binary": "mytmux"}),
    ]


def test_iterm_send_text_passes_text_as_argv_and_says_when_the_tab_is_gone():
    run = Recorder("sent")
    nasty = 'x" & (do shell script "rm -rf /") & "'
    ITermPanes(run=run).send_text("S1", nasty)
    ITermPanes(run=run).send_text("S1", "hi", enter=False)
    (script, args), (_, args2) = run.calls
    assert args == ["S1", nasty, "yes"] and args2 == ["S1", "hi", "no"]
    assert nasty not in script and "write text theText newline theNewline" in script
    with pytest.raises(RuntimeError, match="no session"):
        ITermPanes(run=Recorder("")).send_text("S1", "hi")


# --- migrate: the pane fields are filled wherever a session comes from (#19) ---------------------------------------

def test_with_pane_fields_fills_the_new_fields_from_the_tmux_ones_and_is_idempotent():
    from xa.sessions import with_pane_fields

    old = _session(tmux_name="w", tmux_pane="w:@1.%2")
    new = with_pane_fields(old)
    assert (new.pane_provider, new.pane_ref) == ("tmux", "w:@1.%2")
    assert new.tmux_name == "w" and new.tmux_pane == "w:@1.%2"  # expand step: still written
    assert with_pane_fields(new) is new
    assert with_pane_fields(_session(tmux_name="w")).pane_ref == "w"
    bare = _session(tmux_name=None)
    assert with_pane_fields(bare) is bare  # no terminal: nothing to fill
    other = _session(tmux_name="w", pane_provider="iterm", pane_ref="ABC")
    assert with_pane_fields(other) is other


def test_list_sessions_migrates_rows_from_a_host_that_only_knows_tmux_names():
    from xa import sessions as sess

    class OldHost:
        name = "old"

        def iter_sessions(self, **kw):
            yield _session(tmux_name="w")

    [row] = sess.list_sessions(hosts=[OldHost()])
    assert (row.pane_provider, row.pane_ref) == ("tmux", "w")
