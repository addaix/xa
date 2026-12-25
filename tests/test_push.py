"""``xa push``: the mirror holds exactly the live sessions, their transcripts, and a stamp."""

import json
import os
import shlex
import shutil
import subprocess
import time

import pytest

from xa.push import MIRROR_STAMP, live_records, push_commands


def _home(tmp_path):
    home = tmp_path / "home"
    (home / "sessions").mkdir(parents=True)
    (home / "projects" / "-w").mkdir(parents=True)
    for pid, sid in [(111, "live-a"), (222, "dead-b")]:
        (home / "sessions" / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": sid}))
        (home / "projects" / "-w" / f"{sid}.jsonl").write_text('{"x": 1}\n')
    return home


def test_live_records_keep_only_live_pids(tmp_path):
    home = _home(tmp_path)
    found = list(live_records(home, is_alive=lambda pid: pid == 111))
    assert [r.record.name for r in found] == ["111.json"]
    assert found[0].transcript == home / "projects" / "-w" / "live-a.jsonl"


@pytest.mark.skipif(shutil.which("rsync") is None, reason="needs rsync (not on Windows runners)")
def test_push_mirrors_live_sessions_and_drops_ended_ones(tmp_path):
    """Runs the real rsync, with a local directory standing in for the hub."""
    home = _home(tmp_path)
    hub = tmp_path / "hub" / "mac"
    (hub / "sessions").mkdir(parents=True)
    (hub / "sessions" / "999.json").write_text("{}")  # a session that has since ended
    records = list(live_records(home, is_alive=lambda pid: pid == 111))
    cmds = push_commands(records, home=home, target="ignored", dest=str(hub), staging=tmp_path / "stage")
    for argv in cmds:
        if argv[0] == "ssh":
            continue  # local stand-in: no ssh, and the dirs exist
        argv = [a.replace("ignored:", "") for a in argv if a not in ("-e", "ssh")]
        subprocess.run(argv, check=True)
    assert sorted(p.name for p in (hub / "sessions").iterdir()) == ["111.json"]
    assert (hub / "projects" / "-w" / "live-a.jsonl").read_text() == '{"x": 1}\n'
    assert not (hub / "projects" / "-w" / "dead-b.jsonl").exists()
    assert time.time() - os.stat(hub / MIRROR_STAMP).st_mtime < 60


def _hub(tmp_path):
    """``run`` for :func:`xa.push.push`, with a folder here as the hub's home; it keeps the
    commands in ``run.sent``."""
    home = tmp_path / "hub home"
    home.mkdir()

    def run(argv, **_):
        run.sent.append(argv)
        if argv[0] == "ssh":
            argv = ["sh", "-c", argv[-1]]
        else:
            argv = [a.replace("hub:", "") for a in argv if a not in ("-e", "ssh")]
        return subprocess.run(argv, cwd=home, capture_output=True, text=True)

    run.sent, run.projects = [], home / ".cache/xa/remotes/mac/projects"
    return run


@pytest.mark.skipif(shutil.which("rsync") is None, reason="needs rsync (not on Windows runners)")
def test_push_prunes_old_transcripts_of_ended_sessions_only(tmp_path, monkeypatch):
    """Real rsync and find: a live session keeps its transcript, however long it was idle."""
    from types import SimpleNamespace

    from xa import push as module

    home = _home(tmp_path)
    alive = {111}
    listed = module.live_records
    monkeypatch.setattr(module, "live_records", lambda h: listed(h, is_alive=alive.__contains__))
    old = time.time() - 30 * 86400
    idle = home / "projects" / "-w" / "live-a.jsonl"
    os.utime(idle, (old, old))
    run = _hub(tmp_path)
    host = SimpleNamespace(_target="hub", rsync_bin="rsync", ssh_bin="ssh")
    push = lambda: module.push(host, as_name="mac", home=home, run=run)
    there = lambda: sorted(p.name for p in run.projects.rglob("*.jsonl"))

    ended = run.projects / "-w"
    ended.mkdir(parents=True)
    for name, age in [("ended-old", 30), ("ended-new", 2)]:
        (ended / f"{name}.jsonl").write_text("{}\n")
        os.utime(ended / f"{name}.jsonl", (time.time() - age * 86400,) * 2)
    push()
    assert there() == ["ended-new.jsonl", "live-a.jsonl"]

    idle.rename(home / "elsewhere.jsonl")  # not found here for now: it is live all the same
    push()
    assert there() == ["ended-new.jsonl", "live-a.jsonl"]

    alive.clear()
    push()
    assert there() == ["ended-new.jsonl"]


@pytest.mark.skipif(shutil.which("rsync") is None, reason="needs rsync (not on Windows runners)")
@pytest.mark.parametrize("record", ['{"sessionId": "live-', "", "[]", '{"pid": 111}', '{"sessionId": 5}'])
def test_nothing_is_pruned_while_a_live_record_does_not_say_its_session(
    tmp_path, monkeypatch, record
):
    from types import SimpleNamespace

    from xa import push as module

    home, run = _home(tmp_path), _hub(tmp_path)
    listed = module.live_records
    monkeypatch.setattr(module, "live_records", lambda h: listed(h, is_alive=[111].__contains__))
    host = SimpleNamespace(_target="hub", rsync_bin="rsync", ssh_bin="ssh")
    kept = run.projects / "-w" / "live-a.jsonl"
    kept.parent.mkdir(parents=True)
    kept.write_text("{}\n")
    os.utime(kept, (time.time() - 30 * 86400,) * 2)
    (home / "sessions" / "111.json").write_text(record)
    sent = module.push(host, as_name="mac", home=home, run=run)
    assert kept.exists()
    whole = record.endswith("}")  # one that is no record is not sent, as before
    there = sorted(p.name for p in (run.projects.parent / "sessions").iterdir())
    assert (sent, there) == ((1, ["111.json"]) if whole else (0, []))
    (home / "sessions" / "111.json").unlink()
    module.push(host, as_name="mac", home=home, run=run)
    assert not kept.exists()


def test_the_prune_names_each_live_transcript_as_one_word(tmp_path):
    home = _home(tmp_path)
    odd = "a'b $(c)*[d]?"
    (home / "sessions" / "333.json").write_text(json.dumps({"sessionId": odd}))
    records = list(live_records(home, is_alive=lambda pid: pid in (111, 333)))
    *_, (_, _, prune) = push_commands(
        records, home=home, target="hub", dest="d", staging=tmp_path / "stage", keep_days=3
    )
    words = shlex.split(prune.removesuffix(" 2>/dev/null; true"))
    assert words == ["find", "d/projects", "-name", "*.jsonl", "-mtime", "+3"] + [
        "!", "-name", r"a'b $(c)\*\[d]\?.jsonl", "!", "-name", "live-a.jsonl", "-delete"
    ]  # fmt: skip
