"""``xa kill``, ``info`` and ``resume`` reach a session on every configured host, and a kill
ends that session alone: over SSH, through another xa server, and on this machine."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import time
import uuid
from dataclasses import replace
from http.client import BadStatusLine
from pathlib import Path
from types import SimpleNamespace

import pytest

from xa import claude_cli as ccli
from xa import claude_fs as cfs
from xa import cli
from xa import config as cfg
from xa import sessions as sess
from xa import tmux as tm
from xa.hosts import HTTPHost, LocalHost, SSHHost

needs_tmux = pytest.mark.skipif(
    shutil.which("tmux") is None, reason="tmux not installed"
)
needs_sh = pytest.mark.skipif(os.name == "nt", reason="needs a POSIX shell and ps")


def _session(id: str, *, host="local", state="live", pid=None, tmux=None, cwd="/w"):
    return sess.Session(
        id=id, claude_session_id=id, bridge_session_id=None, host=host, cwd=cwd,
        project_slug="-w", state=state, live_pid=pid, tmux_name=tmux, name=None,
        summary=None, first_user_message=None, turn_count=0, forked_from=None,
        created=None, modified=None, url=None, url_source=None, transcript_path=None,
    )  # fmt: skip


def _ended(process, *, within=5.0) -> bool:
    try:
        process.wait(within)
    except subprocess.TimeoutExpired:
        return False
    return True


# --------------------------------------------------------------------------- #
# an SSH host
# --------------------------------------------------------------------------- #


@pytest.fixture
def devbox(tmp_path, monkeypatch):
    """An ssh host whose commands a shell here runs. ``run(record=...)`` starts a program
    there, with a registry record of it, and gives ``(process, session)``."""
    user = tmp_path / "the user"
    home = user / ".claude"
    (home / "sessions").mkdir(parents=True)
    # its zone is not UTC: a start is read in the zone there, and in UTC
    login = {**os.environ, "HOME": str(user), "TZ": "America/New_York"}
    monkeypatch.setattr(
        SSHHost,
        "_run",
        lambda self, argv, **k: subprocess.run(
            ["sh", "-c", argv[-1]], env=login, capture_output=True, text=True
        ),
    )
    host = SSHHost("dev", host="devbox", cache_dir=tmp_path / "cache")
    monkeypatch.setattr(host, "sync", lambda **k: None)
    host.cache_dir.mkdir(parents=True)
    (host.cache_dir / "sessions").symlink_to(home / "sessions")
    started = []

    def run(**record):
        process = subprocess.Popen(["sleep", "60"])
        started.append(process)
        sid = str(uuid.uuid4())
        row = {"pid": process.pid, "sessionId": sid, "cwd": "/w", **record}
        row = {k: v for k, v in row.items() if v is not None}
        path = home / "sessions" / f"{process.pid}.json"
        path.write_text(json.dumps(row, separators=(",", ":")))
        return SimpleNamespace(
            process=process, record=path, session=_session(sid, host="dev", pid=process.pid)
        )

    yield SimpleNamespace(host=host, run=run, home=home)
    for process in started:
        process.kill()
        process.wait()


def _start_of(pid: int) -> str:
    """When ``pid`` started, as Claude Code records it on this platform."""
    if Path("/proc/self/stat").exists():
        return cfs._proc_starttime(pid)
    return cfs._ps_field(pid, "lstart", env={"LC_ALL": "C"})


def _record_start(run) -> None:
    row = json.loads(run.record.read_text())
    row["procStart"] = _start_of(run.process.pid)
    run.record.write_text(json.dumps(row, separators=(",", ":")))


@needs_sh
def test_an_ssh_kill_ends_that_session_alone(devbox):
    one, other = devbox.run(), devbox.run()
    _record_start(one), _record_start(other)
    said = sess.kill_session(one.session, hosts={"dev": devbox.host})
    assert said == f"dev pid:{one.process.pid}"
    assert _ended(one.process)
    assert other.process.poll() is None


@needs_sh
@pytest.mark.parametrize("zone", ["UTC", "America/New_York", "Asia/Tokyo"])
def test_an_ssh_kill_reads_a_start_as_a_mac_records_it(devbox, zone):
    run = devbox.run()
    lstart = cfs._ps_field(run.process.pid, "lstart", env={"LC_ALL": "C", "TZ": zone})
    row = json.loads(run.record.read_text())
    run.record.write_text(json.dumps({**row, "procStart": lstart}))
    kill = lambda: sess.kill_session(run.session, hosts={"dev": devbox.host})  # noqa: E731
    if zone != "Asia/Tokyo":
        kill()
        assert _ended(run.process)
    else:  # neither the zone there nor UTC: not shown to be the same start
        with pytest.raises(RuntimeError, match="still the recorded one"):
            kill()
        assert run.process.poll() is None


@needs_sh
@pytest.mark.parametrize(
    "change, why",
    [
        ({"procStart": "1"}, "still the recorded one"),
        ({"procStart": 1}, "still the recorded one"),
        ({"procStart": ""}, "still the recorded one"),
        ({"sessionId": str(uuid.uuid4())}, "does not name this session"),
        ({}, "is still a claude"),  # no start recorded: a sleep
        (None, "has ended"),
    ],
)
def test_an_ssh_kill_ends_nothing_when_the_pid_is_not_that_sessions(devbox, change, why):
    run = devbox.run()
    if change is None:
        run.record.unlink()
    else:
        row = json.loads(run.record.read_text())
        run.record.write_text(json.dumps({**row, **change}))
    with pytest.raises(RuntimeError, match=f"nothing was ended on dev: .*{why}"):
        sess.kill_session(run.session, hosts={"dev": devbox.host})
    time.sleep(0.1)
    assert run.process.poll() is None


@needs_sh
def test_an_ssh_kill_of_a_process_that_is_gone_says_so(devbox):
    run = devbox.run()
    _record_start(run)
    run.process.kill()
    run.process.wait()
    with pytest.raises(RuntimeError, match=f"the process {run.process.pid} has ended"):
        sess.kill_session(run.session, hosts={"dev": devbox.host})


@needs_sh
@pytest.mark.parametrize("longer", ["sessionId", "procStart"])
def test_an_ssh_kill_compares_the_whole_id_and_the_whole_start(devbox, longer):
    run = devbox.run()
    _record_start(run)
    row = json.loads(run.record.read_text())
    run.record.write_text(json.dumps({**row, longer: f"{row[longer]}0"}))
    with pytest.raises(RuntimeError, match="nothing was ended"):
        sess.kill_session(run.session, hosts={"dev": devbox.host})
    assert run.process.poll() is None


@needs_sh
def test_an_ssh_kill_takes_a_start_recorded_as_a_number(devbox):
    run = devbox.run()
    start = _start_of(run.process.pid)
    if not start.isdigit():
        pytest.skip("a start is not a number here")
    row = json.loads(run.record.read_text())
    run.record.write_text(json.dumps({**row, "procStart": int(start)}, indent=2))
    sess.kill_session(run.session, hosts={"dev": devbox.host})
    assert _ended(run.process)


@needs_sh
def test_an_ssh_kill_reads_the_records_of_the_configured_account(devbox, tmp_path):
    run, home = devbox.run(), tmp_path / "another account"
    _record_start(run)
    devbox.home.rename(home)
    host = SSHHost(
        "dev", host="devbox", cache_dir=tmp_path / "c", remote_claude_home=str(home)
    )
    sess.kill_session(run.session, hosts={"dev": host})
    assert _ended(run.process)


@needs_sh
@pytest.mark.parametrize("says", [{}, {"procStart": None}])
@pytest.mark.parametrize(
    "name, is_claude", [("claude", True), ("claude.exe", True), ("claude-helper", False)]
)
def test_an_ssh_kill_knows_an_older_claude_by_its_name(
    devbox, tmp_path, name, is_claude, says
):
    """Its record does not say when it started."""
    program = tmp_path / name
    shutil.copy(os.path.realpath(shutil.which("sh")), program)
    process = subprocess.Popen([program, "-c", "read x; read y"], stdin=subprocess.PIPE)
    try:
        time.sleep(0.2)
        if process.poll() is not None:
            pytest.skip("a copy of the shell does not run here")
        run = devbox.run(pid=process.pid)
        row = {**json.loads(run.record.read_text()), **says}
        run.record.with_name(f"{process.pid}.json").write_text(json.dumps(row))
        session = replace(run.session, live_pid=process.pid)
        if is_claude:
            sess.kill_session(session, hosts={"dev": devbox.host})
            assert process.wait(5) == -signal.SIGTERM
        else:
            with pytest.raises(RuntimeError, match="is still a claude"):
                sess.kill_session(session, hosts={"dev": devbox.host})
            assert process.poll() is None
        assert run.process.poll() is None
    finally:
        process.kill()
        process.communicate()


@needs_sh
@pytest.mark.parametrize("crashed_first", [True, False])
def test_an_ssh_session_with_two_records_is_the_one_started_last(
    devbox, monkeypatch, crashed_first
):
    """A claude that crashed leaves its record, and the session was resumed since."""
    monkeypatch.setattr(SSHHost, "_remote_tmux_list", lambda self: [])
    run = devbox.run(startedAt=2000)
    row = json.loads(run.record.read_text())
    crashed = json.dumps({**row, "pid": 999_999_999, "startedAt": 1000})
    rows = [json.loads(crashed), row][:: 1 if crashed_first else -1]
    monkeypatch.setattr(cfs, "iter_ephemeral_sessions", lambda **k: iter(rows))
    (listed,) = devbox.host.iter_sessions()
    assert listed.live_pid == run.process.pid


@pytest.mark.parametrize("pid, sid", [(None, "a-b"), (0, "a-b"), (1, "a-b"), (77, "a b")])
def test_an_ssh_kill_sends_nothing_without_a_pid_and_an_id(tmp_path, monkeypatch, pid, sid):
    monkeypatch.setattr(SSHHost, "_run", lambda *a, **k: pytest.fail("it was run"))
    host = SSHHost("dev", host="devbox", cache_dir=tmp_path)
    with pytest.raises(ValueError, match="names no process"):
        sess.kill_session(_session(sid, host="dev", pid=pid), hosts={"dev": host})


def test_an_ssh_kill_sends_no_backslash(tmp_path, monkeypatch):
    """fish reads one between quotes in its own way."""
    sent = []
    done = subprocess.CompletedProcess([], 0, "", "")
    monkeypatch.setattr(SSHHost, "_run", lambda self, a, **k: sent.append(a[-1]) or done)
    host = SSHHost("dev", host="devbox", cache_dir=tmp_path)
    sess.kill_session(_session("a-b", host="dev", pid=77), hosts={"dev": host})
    assert "\\" not in sent[0] and "\n" not in sent[0]


@needs_sh
def test_an_ssh_kill_that_fails_does_not_say_what_was_ended(devbox, monkeypatch):
    session = _session("a-b", host="dev", pid=77)
    kill = lambda: sess.kill_session(session, hosts={"dev": devbox.host})  # noqa: E731
    lost = subprocess.CompletedProcess([], 255, "", "connection lost")
    monkeypatch.setattr(SSHHost, "_run", lambda self, argv, **k: lost)
    with pytest.raises(RuntimeError, match="^ssh kill on dev failed: connection lost"):
        kill()

    def late(self, argv, **k):
        raise subprocess.TimeoutExpired("ssh", 60)

    monkeypatch.setattr(SSHHost, "_run", late)
    with pytest.raises(RuntimeError, match="no answer in 60 s; .* may or may not have"):
        kill()


@needs_sh
def test_an_ssh_session_has_the_tmux_name_it_recorded_and_no_guess(devbox, monkeypatch):
    names = ["work"]
    monkeypatch.setattr(
        SSHHost,
        "_remote_tmux_list",
        lambda self: [tm.TmuxSession(n, 0, 0, False) for n in names],
    )
    recorded, gone, silent = (
        devbox.run(tmux="work:@1.%1").session.id,
        devbox.run(tmux="ended:@2.%2").session.id,
        devbox.run().session.id,
    )
    named = {s.id: s.tmux_name for s in devbox.host.iter_sessions()}
    assert named == {recorded: "work", gone: None, silent: None}


def test_an_ssh_resume_passes_on_what_was_asked(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(
        SSHHost, "_start", lambda self, name, **k: started.append(k["claude_args"])
    )
    host = SSHHost("dev", host="devbox", cache_dir=tmp_path)
    session = _session("a-b", host="dev", state="transcript_only")
    asked = {"model": "opus", "effort": "high", "permission_mode": "plan"}
    sess.resume(session, hosts={"dev": host}, url_timeout_sec=1.0, **asked)
    sess.resume(session, hosts={"dev": host}, model=None)
    sess.resume(session, hosts={"dev": host}, allow_bypass=True)
    flags = "--resume a-b --permission-mode plan --model opus --effort high"
    allowed = "--resume a-b --allow-dangerously-skip-permissions"
    assert [" ".join(a) for a in started] == [flags, "--resume a-b", allowed]


def test_an_ssh_resume_names_what_it_does_not_bring_back(tmp_path, monkeypatch):
    monkeypatch.setattr(SSHHost, "_start", lambda self, name, **k: None)
    transcript = tmp_path / "a-b.jsonl"
    rows = [
        {"type": "permission-mode", "permissionMode": "bypassPermissions"},
        {"type": "user", "permissionMode": "bypassPermissions", "cwd": "/w"},
        {"type": "assistant", "message": {"model": "claude-opus-5-6"}},
    ]
    transcript.write_text("".join(json.dumps(r) + "\n" for r in rows))
    host = SSHHost("dev", host="devbox", cache_dir=tmp_path)
    session = replace(
        _session("a-b", host="dev", state="transcript_only"), transcript_path=transcript
    )
    resume = lambda **k: sess.resume(session, hosts={"dev": host}, **k).warning  # noqa: E731
    lost = "its transcript had: model=claude-opus-5-6, permission_mode=bypassPermissions"
    assert lost in resume()
    assert "transcript had" not in resume(model="opus", permission_mode="plan")
    for last, lost in [("plan", "permission_mode=plan, the bypass"), ("default", "the bypass")]:
        rows[1]["permissionMode"] = last
        transcript.write_text("".join(json.dumps(r) + "\n" for r in [*rows, rows[1]]))
        assert f"had: {lost} mode allowed" in resume(model="opus")
    assert "transcript had" not in resume(model="opus", allow_bypass=True)
    transcript.write_text(json.dumps({**rows[1], "permissionMode": "default"}) + "\n")
    assert "transcript had" not in resume()


def test_a_session_without_a_folder_needs_one_except_on_a_server(tmp_path):
    host = SSHHost("dev", host="devbox", cache_dir=tmp_path)
    session = _session("a-b", host="dev", state="transcript_only", cwd=None)
    with pytest.raises(ValueError, match="pass cwd="):
        sess.resume(session, hosts={"dev": host})


def test_an_ssh_start_without_an_answer_is_an_error_that_xa_reports(tmp_path, monkeypatch):
    def late(self, argv, **k):
        raise subprocess.TimeoutExpired(argv, 60)

    monkeypatch.setattr(SSHHost, "_run", late)
    host = SSHHost("dev", host="devbox", cache_dir=tmp_path)
    for start in (host.spawn, host.resume):
        with pytest.raises(RuntimeError, match="in 60 s; the session may or may not"):
            start("a-b", cwd="/w")


# --------------------------------------------------------------------------- #
# another xa server
# --------------------------------------------------------------------------- #


def test_a_server_is_told_which_session_to_end_not_which_tmux_name(monkeypatch):
    asked = []

    def request(self, method, path, *, body=None):
        asked.append((method, path))
        return {"killed": "pid 77"}

    monkeypatch.setattr(HTTPHost, "_request", request)
    host = HTTPHost("phone", base_url="https://x.invalid")
    session = _session("a-b", host="phone", pid=77, tmux="workspace")
    assert sess.kill_session(session, hosts={"phone": host}) == "pid 77"
    sess.kill_session(replace(session, id="../archive/x"), hosts={"phone": host})
    assert asked == [
        ("DELETE", "/sessions/a-b"),
        ("DELETE", "/sessions/..%2Farchive%2Fx"),
    ]


def test_a_tmux_name_is_one_part_of_the_address(monkeypatch):
    asked = []
    monkeypatch.setattr(HTTPHost, "_request", lambda self, m, p, body=None: asked.append(p))
    HTTPHost("phone", base_url="https://x.invalid").kill("a/b c")
    assert asked == ["/sessions/a%2Fb%20c"]


@pytest.mark.parametrize("error", [ConnectionResetError, TimeoutError, BadStatusLine])
def test_a_server_that_breaks_off_is_an_error_that_xa_reports(monkeypatch, error):
    def cut(*a, **k):
        raise error("cut")

    monkeypatch.setattr("xa.hosts.http.urlrequest.urlopen", cut)
    host = HTTPHost("phone", base_url="https://x.invalid")
    with pytest.raises(RuntimeError, match="a-b → no whole answer; it may or may not"):
        sess.kill_session(_session("a-b", host="phone", pid=7), hosts={"phone": host})


@pytest.mark.parametrize("answer", ["<html>sign in</html>", None, {}, {"killed": ""}])
def test_a_server_that_does_not_say_what_it_ended_ended_nothing(monkeypatch, answer):
    monkeypatch.setattr(HTTPHost, "_request", lambda *a, **k: answer)
    host = HTTPHost("phone", base_url="https://x.invalid")
    with pytest.raises(RuntimeError, match="does not say that it ended"):
        sess.kill_session(_session("a-b", host="phone", pid=7), hosts={"phone": host})


@pytest.mark.parametrize("answer", ["<html>sign in</html>", None, ""])
def test_a_server_that_does_not_say_what_it_started_is_an_error(monkeypatch, answer):
    monkeypatch.setattr(HTTPHost, "_request", lambda *a, **k: answer)
    host = HTTPHost("phone", base_url="https://x.invalid")
    for start in (host.spawn, host.resume):
        with pytest.raises(RuntimeError, match="does not say that it started"):
            start("a-b", cwd="/w")


def test_a_start_is_waited_for_longer_than_the_server_waits_for_the_link(monkeypatch):
    waited = []

    def answer(req, *, timeout):
        waited.append((req.get_method(), timeout))
        raise TimeoutError("late")

    monkeypatch.setattr("xa.hosts.http.urlrequest.urlopen", answer)
    host = HTTPHost("phone", base_url="https://x.invalid", timeout=5)
    for ask in (
        lambda: host.resume("a-b", cwd="/w"),
        lambda: host.spawn("n", cwd="/w"),
        lambda: list(host.iter_sessions()),
    ):
        with pytest.raises(RuntimeError, match="no whole answer"):
            ask()
    assert waited == [("POST", 150), ("POST", 150), ("GET", 5)]
    with pytest.raises(RuntimeError):
        HTTPHost("phone", base_url="https://x.invalid", timeout=300).spawn("n", cwd="/w")
    assert waited[-1] == ("POST", 300)


def test_a_server_resumes_a_session_whose_folder_it_did_not_say(monkeypatch):
    monkeypatch.setattr(HTTPHost, "_request", lambda *a, **k: {"name": "r", "cwd": "/w"})
    hosts = {"phone": HTTPHost("phone", base_url="https://x.invalid")}
    session = _session("a-b", host="phone", state="transcript_only", cwd=None)
    assert sess.resume(session, hosts=hosts).cwd == "/w"


def test_a_server_is_not_asked_for_a_folder_it_cannot_take(monkeypatch):
    asked = []
    monkeypatch.setattr(
        HTTPHost, "_request", lambda self, m, p, **k: asked.append(p) or {}
    )
    hosts = {"phone": HTTPHost("phone", base_url="https://x.invalid")}
    session = _session("a-b", host="phone", state="transcript_only", cwd="/w")
    with pytest.raises(ValueError, match="its own folder"):
        sess.resume(session, hosts=hosts, cwd="/other")
    assert asked == []
    sess.resume(session, hosts=hosts, cwd="/w")
    assert asked == ["/sessions/a-b/resume"]


# --------------------------------------------------------------------------- #
# whichever host
# --------------------------------------------------------------------------- #


def test_a_session_of_a_host_not_given_is_not_ended_here(monkeypatch):
    """Its pid may be another claude's on this machine."""
    monkeypatch.setattr(ccli, "pid_is_claude", lambda pid: True)
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("a signal was sent"))
    with pytest.raises(ValueError, match="'dev', which is not one of"):
        sess.kill_session(_session("a-b", host="dev", pid=77))


def test_a_session_of_a_host_not_given_is_not_resumed_here(monkeypatch):
    monkeypatch.setattr(LocalHost, "resume", lambda *a, **k: pytest.fail("it was"))
    for hosts in (None, {"local": LocalHost()}):
        with pytest.raises(ValueError, match="'dev', which is not one of"):
            sess.resume(_session("a-b", host="dev"), hosts=hosts)


class _Host:
    """A host of ``rows``; ``asked`` counts its listings, ``ended`` holds its kills."""

    def __init__(self, name, *rows, kind="ssh", fails=None):
        self.name, self.kind, self.fails = name, kind, fails
        self.rows = [replace(r, host=name) for r in rows]
        self.asked, self.ended, self.resumed = 0, [], []

    def iter_sessions(self, **_):
        self.asked += 1
        if self.fails:
            raise self.fails
        yield from self.rows

    def kill_session(self, session):
        self.ended.append(session.id)
        return f"{self.name} pid:{session.live_pid}"

    def resume(self, session_id, *, cwd, **opts):
        self.resumed.append(session_id)
        self.opts = {"cwd": cwd, **opts}
        return ccli.SpawnResult(
            name="r", cwd=cwd, claude_pid=None, claude_session_id=session_id,
            bridge_session_id=None, url=None, url_source=None, warning=None,
        )  # fmt: skip


A, B = "aaaaaaaa-1111-4222-8333-444444444444", "aaaabbbb-1111-4222-8333-444444444444"


@pytest.fixture
def configured(monkeypatch):
    """``configured(*hosts)`` makes these the hosts of the config."""

    def use(*hosts):
        monkeypatch.setattr(cfg, "load_hosts", lambda: {h.name: h for h in hosts})
        monkeypatch.setattr(tm, "list_sessions", lambda **k: [])
        return hosts

    return use


@pytest.mark.parametrize("given", [A, A[:8], A[:6]])
def test_the_commands_find_a_session_of_another_host(configured, capsys, given):
    _, dev = configured(_Host("here", kind="local"), _Host("dev", _session(A, pid=7)))
    cli.info_cmd(given)
    assert "host:            dev" in capsys.readouterr().out
    cli.resume_cmd(given)
    assert dev.resumed == [A]
    cli.kill_cmd(given)
    assert dev.ended == [A]
    assert "killed: dev pid:7" in capsys.readouterr().out


def test_this_machine_answers_first_for_an_id_as_the_table_shows_it(configured, capsys):
    here = _Host("here", _session(A, state="transcript_only"), kind="local")
    _, dev = configured(here, _Host("dev", _session(A, pid=7)))
    cli.info_cmd(A[:8])
    assert "host:            here" in capsys.readouterr().out and dev.asked == 0
    cli.kill_cmd(A[:8])  # it has ended here, and runs there
    assert dev.ended == [A]


@pytest.mark.parametrize("given", [A, A[:8], A[:6]])
def test_the_length_of_the_start_does_not_change_which_machine_resumes(
    configured, capsys, given
):
    here = _Host("here", _session(A, state="transcript_only"), kind="local")
    _, dev = configured(here, _Host("dev", _session(A, pid=7)))
    cli.info_cmd(given)
    cli.resume_cmd(given)
    assert "host:            here" in capsys.readouterr().out
    assert (here.resumed, dev.resumed) == ([A], [])


def test_resume_passes_every_option_on_and_names_the_host(configured, capsys, monkeypatch):
    from xa import claude_env as cenv

    monkeypatch.setattr(cenv, "bypass_refused", lambda *a, **k: True)  # root, here
    profile = object()
    monkeypatch.setattr(cli, "_telemetry_profile", lambda name: name and profile)
    here = _Host("here", _session(B, state="transcript_only"), kind="local")
    _, dev = configured(here, _Host("dev", _session(A, state="transcript_only")))
    asked = dict(name="n", cwd="/other", timeout=5.0, model="opus", effort="high")
    cli.resume_cmd(A, permission_mode="bypass", **asked)
    assert "host:            dev" in capsys.readouterr().out
    passed = dict(name="n", cwd="/other", url_timeout_sec=5.0, model="opus", effort="high")
    bypass = dict(permission_mode="bypassPermissions", allow_bypass=False)
    assert dev.opts == passed | bypass
    dev.resumed.clear()
    with pytest.raises(SystemExit) as e:  # which claude refuses to root on this machine
        cli.resume_cmd(B, A, permission_mode="bypass")
    assert e.value.code == 1 and here.resumed == [] and dev.resumed == [A]
    with pytest.raises(SystemExit) as e:
        cli.resume_cmd(since_shutdown=True, permission_mode="bypass")
    assert e.value.code == 2
    capsys.readouterr()
    cli.resume_cmd(A, json_out=True)
    assert json.loads(capsys.readouterr().out)["host"] == "dev"
    cli.resume_cmd(B, permission_mode="plan", telemetry="t")
    assert "host:" not in capsys.readouterr().out
    assert here.opts["permission_mode"] == "plan" and here.opts["telemetry"] is profile


def test_a_short_start_is_compared_with_every_host(configured, capsys):
    here = _Host("here", _session(A, state="transcript_only"), kind="local")
    _, dev = configured(here, _Host("dev", _session(B, pid=7)))
    for command in (cli.info_cmd, cli.resume_cmd, cli.kill_cmd):
        with pytest.raises(SystemExit) as e:
            command("aaaa")
        assert e.value.code == 2
        assert "Ambiguous session id 'aaaa'" in capsys.readouterr().err
    assert dev.ended == dev.resumed == []


def test_one_session_with_two_transcripts_is_one(configured):
    row = _session(A, pid=7)
    (dev,) = configured(_Host("dev", row, row))
    cli.kill_cmd(A[:8])
    assert dev.ended == [A]


def test_one_session_seen_through_two_hosts_is_one(configured, capsys):
    row = _session(A, pid=7)
    dev, phone = configured(_Host("dev", row), _Host("phone", row, kind="http"))
    cli.kill_cmd(A)
    assert (dev.ended, phone.ended) == ([A], [])


def test_a_session_run_twice_is_not_ended_by_a_guess(configured, capsys):
    dev, box = configured(
        _Host("dev", _session(A, pid=7)), _Host("box", _session(A, pid=8))
    )
    with pytest.raises(SystemExit) as e:
        cli.kill_cmd(A)
    assert e.value.code == 2
    assert "runs on several hosts: dev, box" in capsys.readouterr().err
    assert dev.ended == box.ended == []


@pytest.mark.parametrize("error", [RuntimeError("no route"), KeyError("cwd")])
def test_a_host_that_does_not_answer_is_named_and_left_out(configured, capsys, error):
    _, dev = configured(_Host("off", fails=error), _Host("dev", _session(A, pid=7)))
    cli.kill_cmd(A)
    assert dev.ended == [A]
    assert f"warn: host 'off' left out: {error!r}" in capsys.readouterr().err


def test_an_ssh_host_that_is_off_is_named(configured, capsys, monkeypatch, tmp_path):
    off = subprocess.CompletedProcess([], 255, "", "no route to host")
    monkeypatch.setattr(SSHHost, "_run", lambda self, argv, **k: off)
    configured(SSHHost("dev", host="devbox", cache_dir=tmp_path))
    with pytest.raises(SystemExit):
        cli.info_cmd(A)
    said = capsys.readouterr().err
    assert "host 'dev' could not be read now" in said and "no route to host" in said
    monkeypatch.setattr(off, "returncode", 0)
    with pytest.raises(SystemExit):
        cli.kill_cmd(A)
    said = capsys.readouterr().err
    assert "could not be read" not in said and "`xa sync --force`" in said


def test_one_host_with_two_sessions_of_that_start_is_no_reason_to_go_on(configured):
    rows = _session(A, pid=7), _session(B, pid=8)
    _, dev = configured(_Host("box", *rows), _Host("dev", _session(A, pid=7)))
    with pytest.raises(SystemExit) as e:
        cli.kill_cmd("aaaa")
    assert e.value.code == 2 and dev.ended == []


def test_a_pick_acts_on_the_row_that_was_picked(configured, monkeypatch, capsys):
    """Also when this machine has a copy of that session."""
    here = _Host("here", _session(A, state="transcript_only"), kind="local")
    here, dev = configured(here, _Host("dev", _session(A, pid=7)))
    for action in ("resume", "kill"):
        answers = iter(["1", action])
        monkeypatch.setattr("builtins.input", lambda *_: next(answers))
        cli.pick_cmd()
    assert (dev.resumed, dev.ended, here.resumed) == ([A], [A], [])


def test_resume_with_a_home_keeps_the_programs_of_the_config(monkeypatch, tmp_path):
    used = []
    mine = LocalHost("mine", claude_bin="my-claude", tmux_bin="my-tmux")
    monkeypatch.setattr(cfg, "load_hosts", lambda: {"mine": mine, "dev": _Host("dev")})
    monkeypatch.setattr(
        cli, "_find_session", lambda sid, hosts, **k: used.append(hosts) or None
    )
    with pytest.raises(SystemExit):
        cli.resume_cmd(A, home=str(tmp_path))
    (hosts,) = used
    assert list(hosts) == ["mine"]
    host = hosts["mine"]
    assert (host.claude_bin, host.tmux_bin) == ("my-claude", "my-tmux")
    assert host.claude_home == tmp_path != mine.claude_home


def test_one_process_whose_link_one_host_does_not_know_yet_is_one(configured):
    rows = _session(A, pid=7), replace(_session(A, pid=7), bridge_session_id="x")
    dev, phone = configured(_Host("dev", rows[0]), _Host("phone", rows[1]))
    cli.kill_cmd(A)
    assert (dev.ended, phone.ended) == ([A], [])


def test_the_very_id_goes_before_longer_ones(configured):
    box, dev = configured(
        _Host("box", _session("abc-1", pid=7), _session("abc-2", pid=8)),
        _Host("dev", _session("abc", pid=9)),
    )
    cli.kill_cmd("abc")
    assert (box.ended, dev.ended) == ([], ["abc"])


def test_a_live_copy_goes_first_when_this_machine_has_none(configured, capsys):
    ended = _Host("dev", _session(A, state="transcript_only"))
    configured(ended, _Host("box", _session(A, pid=7)))
    cli.info_cmd(A)
    assert "host:            box" in capsys.readouterr().out


def test_two_machines_that_gave_the_same_pid_are_two_processes(configured, capsys):
    rows = [replace(_session(A, pid=7), bridge_session_id=b) for b in ("x", "y")]
    dev, box = configured(_Host("dev", rows[0]), _Host("box", rows[1]))
    with pytest.raises(SystemExit):
        cli.kill_cmd(A)
    assert "xa pick --host" in capsys.readouterr().err
    assert dev.ended == box.ended == []


@needs_tmux
def test_kill_by_a_tmux_name_asks_the_tmux_of_the_config(monkeypatch, tmp_path, capsys):
    log = tmp_path / "log"
    mine = tmp_path / "my-tmux"
    mine.write_text(f'#!/bin/sh\necho "$1" >> "{log}"\nexec tmux "$@"\n')
    mine.chmod(0o755)
    name = f"xa-test-{uuid.uuid4().hex[:8]}"
    tm.new_session(name, command="sleep 60")
    monkeypatch.setattr(
        cfg, "load_hosts", lambda: {"local": LocalHost(tmux_bin=str(mine))}
    )
    cli.kill_cmd(name)
    assert f"killed: {name}" in capsys.readouterr().out
    assert name not in {t.name for t in tm.list_sessions()}
    assert "kill-session" in log.read_text()


def test_each_host_is_asked_once_for_all_the_ids_of_a_command(configured, capsys):
    rows = [_session(id, state="transcript_only") for id in (A, B)]
    here, dev, off = configured(
        _Host("here", kind="local"),
        _Host("dev", *rows),
        _Host("off", fails=OSError("no route")),
    )
    cli.resume_cmd(A, B)
    assert dev.resumed == [A, B]
    assert (here.asked, dev.asked, off.asked) == (1, 1, 1)
    assert capsys.readouterr().err.count("'off' left out") == 1


def test_a_host_with_only_its_last_copy_is_named_once_for_a_command(configured, capsys):
    rows = [_session(id, state="transcript_only") for id in (A, B)]
    _here, dev = configured(_Host("here", kind="local"), _Host("dev", *rows))
    dev._last_sync_error = "no route"
    cli.resume_cmd(A, B)
    assert dev.resumed == [A, B]
    assert capsys.readouterr().err.count("only its last copy") == 1


def test_a_search_without_a_listing_of_its_own_asks_again():
    dev = _Host("dev", _session(A, state="transcript_only"))
    for _ in range(2):
        assert sess.find_session(A[:8], {"dev": dev}).id == A
    assert dev.asked == 2
    listed: dict = {}
    for _ in range(2):
        assert sess.find_session(A[:8], {"dev": dev}, listed=listed).id == A
    assert dev.asked == 3
