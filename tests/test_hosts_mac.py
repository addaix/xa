"""MacHost with a fake AppleScript runner: no tab is opened, no iTerm is asked."""

import json
import plistlib
from pathlib import Path

import pytest

from xa import claude_cli as ccli
from xa import panes as pn
from xa import sessions as sess
from xa.config import Settings, _build_host
from xa.hosts import LocalHost, MacHost


class FakeITerm:
    """A runner answering like iTerm with one tab on ttys001."""

    def __init__(self):
        self.calls = []

    def __call__(self, script, args):
        self.calls.append((script, list(args)))
        if "set out to out" in script:
            return "TAB-1\t/dev/ttys001\n"
        return "closed" if "close theSession" in script else "text"


def _host(tmp_path, runner, **kw):
    panes = pn.ITermPanes(run=runner, ps=lambda tty: "  41\n  42\n")
    return MacHost(panes=panes, claude_home=tmp_path, tmux_bin="no-such-tmux", **kw)


def test_spawn_and_resume_open_in_the_hosts_panes(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(ccli, "spawn_session", lambda name, **kw: seen.update(s=kw))
    monkeypatch.setattr(ccli, "resume_session", lambda sid, **kw: seen.update(r=kw))
    host = _host(tmp_path, FakeITerm())
    host.spawn("n", cwd=str(tmp_path))
    host.resume("sid", cwd=str(tmp_path))
    assert seen["s"]["panes"] is host.panes and seen["r"]["panes"] is host.panes


def test_spawn_session_hands_its_panes_to_prepare_spawn(monkeypatch):
    seen = []
    monkeypatch.setattr(ccli, "prepare_spawn", lambda name, **kw: seen.append(kw))
    monkeypatch.setattr(ccli, "complete_spawn", lambda pending: None)
    marker = object()
    ccli.spawn_session("n", cwd="/", panes=marker)
    ccli.resume_session("sid", cwd="/", name="n", panes=marker)
    assert [kw["panes"] for kw in seen] == [marker, marker]


def test_a_live_session_in_a_tab_gets_its_iterm_address(tmp_path):
    (tmp_path / "sessions").mkdir()
    for pid, sid in ((42, "in-a-tab"), (99, "elsewhere")):
        (tmp_path / "sessions" / f"{pid}.json").write_text(
            json.dumps({"pid": pid, "sessionId": sid, "cwd": "/w"})
        )
    runner = FakeITerm()
    host = _host(tmp_path, runner, alive_predicate=lambda eph: True)
    found = {s.id: s.pane_address for s in host.iter_sessions()}
    assert found == {"in-a-tab": pn.PaneAddress("iterm", "TAB-1"), "elsewhere": None}
    assert len(runner.calls) == 1  # one listing for any number of sessions


def test_no_live_session_means_iterm_is_not_asked(tmp_path):
    runner = FakeITerm()
    assert list(_host(tmp_path, runner).iter_sessions()) == []
    assert runner.calls == []


def test_kill_and_capture_go_to_iterm_unless_the_name_is_a_tmux_session(
    tmp_path, monkeypatch
):
    runner = FakeITerm()
    host = _host(tmp_path, runner)
    host.kill("TAB-1")
    assert host.capture_pane("TAB-1") == "text"
    assert [args for _, args in runner.calls if args] == [["TAB-1"], ["TAB-1"]]
    runner.calls.clear()
    with pytest.raises(RuntimeError, match="no tmux session or iTerm tab"):
        host.kill("typo")
    assert host.capture_pane("typo") == ""
    assert all(not args for _, args in runner.calls)  # only listings, no action
    killed = []
    monkeypatch.setattr(MacHost, "_is_tmux", lambda self, name: True)
    monkeypatch.setattr(LocalHost, "kill", lambda self, name: killed.append(name))
    runner.calls.clear()
    host.kill("work")
    assert killed == ["work"] and runner.calls == []


def test_killing_a_discovered_session_stops_claude_and_leaves_the_tab(
    tmp_path, monkeypatch
):
    (tmp_path / "sessions").mkdir()
    (tmp_path / "sessions" / "42.json").write_text(
        json.dumps({"pid": 42, "sessionId": "s", "cwd": "/w"})
    )
    runner = FakeITerm()
    host = _host(tmp_path, runner, alive_predicate=lambda eph: True)
    (session,) = host.iter_sessions()
    runner.calls.clear()
    signalled = []
    monkeypatch.setattr("os.kill", lambda pid, sig: signalled.append(pid))
    monkeypatch.setattr(ccli, "pid_is_claude", lambda pid: True)
    assert sess.kill_session(session, hosts={"local": host}) == "pid:42"
    monkeypatch.setattr(ccli, "pid_is_claude", lambda pid: False)
    with pytest.raises(ValueError, match="cannot kill safely"):
        sess.kill_session(session, hosts={"local": host})
    assert signalled == [42] and runner.calls == []


def test_profile_names_come_from_the_plist_and_dynamic_profiles(tmp_path):
    plist = tmp_path / "iterm.plist"
    plist.write_bytes(
        plistlib.dumps({"New Bookmarks": [{"Name": "Default"}, {"Name": "Work"}]})
    )
    dynamic = tmp_path / "dyn"
    dynamic.mkdir()
    (dynamic / "a.json").write_text(json.dumps({"Profiles": [{"Name": "Dyn"}]}))
    names = pn.iterm_profile_names(plist=plist, dynamic_dir=dynamic)
    assert names == {"Default", "Work", "Dyn"}
    (dynamic / ".DS_Store").write_bytes(b"junk")
    (dynamic / "p.plist").write_bytes(plistlib.dumps({"Profiles": [{"Name": "Pl"}]}))
    names = pn.iterm_profile_names(plist=plist, dynamic_dir=dynamic)
    assert names == {"Default", "Work", "Dyn", "Pl"}
    (dynamic / "b.json").write_text("not json")
    assert pn.iterm_profile_names(plist=plist, dynamic_dir=dynamic) == set()
    assert pn.iterm_profile_names(plist=tmp_path / "none", dynamic_dir=dynamic) == set()


def test_an_unreadable_profile_list_refuses_nothing():
    panes = pn.ITermPanes(profile="Any", run=lambda s, a: "ID", known_profiles=set)
    assert panes.create("n", command="c").ref == "ID"


def test_config_kind_mac_builds_a_mac_host():
    host = _build_host(
        "laptop", {"kind": "mac", "profile": "Work"}, Settings(Path("cache"))
    )
    assert isinstance(host, MacHost) and host.kind == "local"
    assert host.panes.profile == "Work"
