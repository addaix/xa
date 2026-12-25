"""One account's home is one home, by whatever path it is given."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from xa import claude_env as cenv
from xa import claude_fs as cfs
from xa import sessions as sess
from xa import trust

links = pytest.mark.skipif(sys.platform == "win32", reason="a link needs a right there")

#: Invented.
TOKEN = {"CLAUDE_CODE_OAUTH_TOKEN": "t"}


@pytest.fixture
def user(tmp_path, monkeypatch):
    """The folder of a user with the default home and a second one."""
    folder = tmp_path.resolve() / "user"
    for home in (".claude", "second"):
        (folder / home).mkdir(parents=True)
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    return folder


@pytest.fixture
def no_letter_case(monkeypatch):
    """A disk that does not tell letter case apart, as a Mac's."""
    real = os.stat

    def stat(path, **options):
        try:
            return real(path, **options)
        except FileNotFoundError:
            for there in Path(path).parent.iterdir():
                if there.name.lower() == Path(path).name.lower():
                    return real(there, **options)
            raise

    monkeypatch.setattr(os, "stat", stat)


def test_a_home_in_another_letter_case_is_the_same_account(user, no_letter_case):
    default, second = user / ".claude", user / "second"
    assert cenv.same_home(user / "Second", second)
    assert not cenv.same_home(user / "Second", default)
    mine = {"CLAUDE_CONFIG_DIR": str(second), **TOKEN}
    assert "ANTHROPIC_AUTH_TOKEN" in cenv.account_env_tokens(default, environ=mine)
    assert cenv.foreign_credentials(user / "SECOND", environ=mine) == []
    assert cenv.child_env(mine, home=user / "SECOND").items() >= TOKEN.items()
    line = cenv.account_env_tokens(user / "SECOND", environ=mine)
    assert not {"CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_AUTH_TOKEN"} & set(line)
    assert "CLAUDE_CONFIG_DIR" not in cenv.child_env({}, home=user / ".Claude")
    assert trust.claude_config_path(user / ".Claude") == user / ".claude.json"


def test_two_folders_that_differ_in_letter_case_are_two_accounts(user):
    try:
        (user / "Second").mkdir()
    except FileExistsError:
        pytest.skip("this disk does not tell letter case apart")
    assert not cenv.same_home(user / "Second", user / "second")
    mine = {"CLAUDE_CONFIG_DIR": str(user / "second"), **TOKEN}
    assert not cenv.child_env(mine, home=user / "Second").keys() & TOKEN.keys()


@pytest.mark.parametrize("number", [0, 2**64 - 1, 2**128 - 1])
def test_two_folders_the_system_has_no_number_for_are_not_one(
    user, monkeypatch, number
):
    nothing = SimpleNamespace(st_mode=0o40000, st_ino=number, st_dev=1)
    with monkeypatch.context() as m:
        m.setattr(os, "stat", lambda path, **k: nothing)
        same = cenv.same_home(user / "second", user / ".claude")
    assert not same


def test_two_folders_of_one_number_on_two_disks_are_not_one(user, monkeypatch):
    disk = {user / "second": 1, user / ".claude": 2}
    with monkeypatch.context() as m:
        m.setattr(
            os, "stat", lambda p, **k: SimpleNamespace(st_ino=7, st_dev=disk[Path(p)])
        )
        same = cenv.same_home(user / "second", user / ".claude")
    assert not same


def test_a_home_that_is_not_there_yet_is_no_other(user):
    assert cenv.same_home(user / "new", user / "x" / ".." / "new")
    assert not cenv.same_home(user / "new", user / ".claude")
    env = cenv.child_env(TOKEN, home=user / "new")
    assert env == {"CLAUDE_CONFIG_DIR": str(user / "new")}


@links
def test_the_trust_answer_goes_where_the_session_reads_it(user):
    (user / "far").mkdir()
    link = user / "far" / "link"
    link.symlink_to(user / ".claude")
    for home in (link, user / "second" / ".." / ".claude", "~/.claude"):
        assert "CLAUDE_CONFIG_DIR" not in cenv.child_env({}, home=home)
        trust.preseed_trust(user, claude_home=home)
    config = json.loads((user / ".claude.json").read_text())
    assert config["projects"] == {str(user): {"hasTrustDialogAccepted": True}}
    assert list((user / ".claude").iterdir()) == []


@links
def test_the_trust_answer_with_a_default_home_that_is_a_link(user):
    disk = user / "far" / "disk"
    disk.mkdir(parents=True)
    (user / ".claude").rmdir()
    (user / ".claude").symlink_to(disk)
    for home in (disk, user / ".claude"):
        assert trust.claude_config_path(home) == user / ".claude.json"


def test_the_trust_answer_of_a_second_home(user):
    assert trust.claude_config_path("~/second") == user / "second" / ".claude.json"


@links
def test_the_trust_answer_of_a_home_whose_folder_is_not_there_yet(user):
    (user / "link").symlink_to(user / "new")
    for home in ("link", "link/sub"):
        assert trust.preseed_trust(user, claude_home=user / home)
        assert cenv.child_env({}, home=user / home)["CLAUDE_CONFIG_DIR"] == str(
            (user / home).resolve()
        )
    assert (user / "new" / ".claude.json").is_file()
    assert (user / "new" / "sub" / ".claude.json").is_file()


def test_a_home_that_cannot_be_read_is_an_error_of_the_trust_answer(user):
    """Which the command line prints. A name this long is refused by every system, when
    it is read or, on Windows, when it is written."""
    with pytest.raises(trust.TrustConfigError):
        trust.preseed_trust(user, claude_home=user / ("x" * 300))


def test_a_home_that_cannot_be_written_is_one_too(user, monkeypatch):
    def refuse(*args, **options):
        raise PermissionError(13, "Permission denied")

    with monkeypatch.context() as m:
        m.setattr(trust.tempfile, "mkstemp", refuse)
        with pytest.raises(trust.TrustConfigError, match="cannot write"):
            trust.preseed_trust(user, claude_home=user / "second")
    assert list((user / "second").iterdir()) == []


def test_the_model_of_a_home_is_read_whatever_way_it_is_given(user):
    (user / "second" / "settings.json").write_text('{"model": "sonnet"}')
    assert cfs.account_default_model(claude_home="~/second") == "sonnet"
    assert cfs.account_default_model(claude_home="~nobody-here/x") is None


@pytest.mark.parametrize("given", [None, "{}/second", "~/second"])
def test_a_resume_compares_the_model_with_the_home_it_runs_under(user, given):
    """The second home's default is of another family than the session's model."""
    for home, model in ((".claude", "opus"), ("second", "sonnet")):
        (user / home / "settings.json").write_text(json.dumps({"model": model}))
    transcript = user / "s.jsonl"
    turn = {"role": "assistant", "model": "claude-opus-5-5", "content": []}
    transcript.write_text(
        json.dumps({"type": "assistant", "cwd": str(user), "message": turn}) + "\n"
    )
    assert cfs.launch_facts(transcript).model == "claude-opus-5-5"
    started = {}
    host = SimpleNamespace(
        kind="local",
        claude_home=user / ".claude",
        resume=lambda sid, **opts: started.update(opts),
    )
    session = SimpleNamespace(
        claude_session_id="sid", host="local", transcript_path=transcript, cwd=str(user)
    )
    opts = {"claude_home": given.format(user)} if given else {}
    sess.resume(session, hosts={"local": host}, **opts)
    assert started["model"] == ("claude-opus-5-5" if given else None)
