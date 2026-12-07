"""Tests for xa.trust: pre-accepting the workspace-trust prompt, safely (no real claude config)."""

import json
import os
import stat
import sys

import pytest

from xa import claude_cli as ccli
from xa import trust
from xa.panes import PaneAddress


def _cfg(tmp_path, data=None, *, raw=None):
    path = tmp_path / ".claude.json"
    if raw is not None:
        path.write_text(raw)
    elif data is not None:
        path.write_text(json.dumps(data))
    return path


def test_sets_only_the_one_key_and_keeps_everything_else(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    other = {
        "numStartups": 7,
        "projects": {
            "/elsewhere": {"allowedTools": ["x"], "hasTrustDialogAccepted": False}
        },
    }
    path = _cfg(tmp_path, other)
    assert trust.preseed_trust(work, config_path=path) is True
    got = json.loads(path.read_text())
    assert got["numStartups"] == 7
    assert got["projects"]["/elsewhere"] == other["projects"]["/elsewhere"]
    assert got["projects"][str(work.resolve())] == {"hasTrustDialogAccepted": True}


def test_an_existing_entry_keeps_its_other_fields(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    path = _cfg(
        tmp_path,
        {
            "projects": {
                str(work.resolve()): {
                    "allowedTools": ["a"],
                    "hasTrustDialogAccepted": False,
                }
            }
        },
    )
    assert trust.preseed_trust(work, config_path=path)
    assert json.loads(path.read_text())["projects"][str(work.resolve())] == {
        "allowedTools": ["a"], "hasTrustDialogAccepted": True,
    }  # fmt: skip


def test_already_trusted_writes_nothing(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    path = _cfg(
        tmp_path, {"projects": {str(work.resolve()): {"hasTrustDialogAccepted": True}}}
    )
    before = path.stat().st_mtime_ns
    assert trust.preseed_trust(work, config_path=path) is False
    assert path.stat().st_mtime_ns == before


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_missing_file_is_created_private(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    path = tmp_path / "sub" / ".claude.json"
    assert trust.preseed_trust(work, config_path=path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert json.loads(path.read_text()) == {
        "projects": {str(work.resolve()): {"hasTrustDialogAccepted": True}}
    }


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_existing_file_mode_is_kept(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    path = _cfg(tmp_path, {})
    os.chmod(path, 0o640)
    trust.preseed_trust(work, config_path=path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


@pytest.mark.parametrize(
    "raw", ["[1, 2]", "not json", '{"projects": []}', '{"projects": {"%s": 3}}']
)
def test_a_file_that_is_not_the_expected_shape_is_refused_untouched(tmp_path, raw):
    work = tmp_path / "w"
    work.mkdir()
    path = _cfg(tmp_path, raw=raw.replace("%s", str(work.resolve())))
    before = path.read_text()
    with pytest.raises(trust.TrustConfigError):
        trust.preseed_trust(work, config_path=path)
    assert path.read_text() == before
    assert [
        p.name for p in tmp_path.iterdir() if p.name.endswith(".tmp")
    ] == []  # no stray temp file


def test_config_path_follows_the_account(tmp_path):
    default = tmp_path / ".claude"
    second = tmp_path / "second"
    assert (
        trust.claude_config_path(default, default_home=default)
        == tmp_path / ".claude.json"
    )
    assert (
        trust.claude_config_path(second, default_home=default)
        == second / ".claude.json"
    )


# --- prepare_spawn: off by default, on when asked --------------------------------------------


class _Provider:
    name = "fake"

    def create(self, name, *, command, cwd=None):
        return PaneAddress("iterm", "SID")

    def stream_to_file(self, ref, path):
        pass


def _spawn(tmp_path, monkeypatch, **kw):
    monkeypatch.setattr(ccli, "supported_cli_flags", lambda *a, **k: frozenset())
    work = tmp_path / "w"
    work.mkdir(exist_ok=True)
    home = tmp_path / "acct"
    ccli.prepare_spawn("n1", cwd=str(work), claude_bin="true", claude_home=home,
                       pane_log_path=tmp_path / "p.log", panes=_Provider(), **kw)  # fmt: skip
    return home / ".claude.json", work


def test_spawn_does_not_touch_the_trust_config_by_default(tmp_path, monkeypatch):
    cfg, _ = _spawn(tmp_path, monkeypatch)
    assert not cfg.exists()


def test_spawn_with_trust_folder_seeds_the_account_config(tmp_path, monkeypatch):
    cfg, work = _spawn(tmp_path, monkeypatch, trust_folder=True)
    assert (
        json.loads(cfg.read_text())["projects"][str(work.resolve())][
            "hasTrustDialogAccepted"
        ]
        is True
    )


def test_spawn_with_trust_folder_does_not_launch_when_the_config_is_unsafe(
    tmp_path, monkeypatch
):
    home = tmp_path / "acct"
    home.mkdir()
    (home / ".claude.json").write_text("[]")
    with pytest.raises(trust.TrustConfigError):
        _spawn(tmp_path, monkeypatch, trust_folder=True)
