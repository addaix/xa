"""Pre-accept Claude Code's workspace-trust prompt for a folder, safely.

A first ``claude`` launch in a folder the account has not trusted waits on "do you trust the
files in this folder?" until a human answers. From a phone that is a dead pane. Claude Code
records the answer as ``projects["<abs path>"].hasTrustDialogAccepted`` in its global config
file, so :func:`preseed_trust` sets that one key before the launch.

That file is large, live and shared with every running ``claude`` of the account, so the write is
a read-modify-write that touches one key, keeps the file's mode, and lands by atomic replace; a
file that is not a JSON object is refused, never overwritten. Pre-accepting trust is a security
decision (a trusted folder may run its hooks and project settings), so nothing here is on by
default: :func:`xa.claude_cli.prepare_spawn` calls it only for ``trust_folder=True``.

>>> import json, tempfile, pathlib
>>> d = pathlib.Path(tempfile.mkdtemp()); cfg = d / ".claude.json"
>>> _ = cfg.write_text(json.dumps({"numStartups": 3}))
>>> preseed_trust(d, config_path=cfg)
True
>>> json.loads(cfg.read_text())["projects"][str(d)]["hasTrustDialogAccepted"]
True
>>> preseed_trust(d, config_path=cfg)  # already trusted: nothing to write
False
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Optional

from xa import claude_fs as cfs
from xa.claude_env import same_home

__all__ = ["claude_config_path", "preseed_trust", "TrustConfigError"]

#: The key Claude Code reads under ``projects[<abs path>]``.
TRUST_KEY = "hasTrustDialogAccepted"
#: Claude Code's global config file name.
CONFIG_NAME = ".claude.json"


class TrustConfigError(RuntimeError):
    """The account's config file cannot be edited safely (not a JSON object, unreadable), or
    cannot be written."""


def claude_config_path(
    claude_home: Optional[Path] = None, *, default_home: Optional[Path] = None
) -> Path:
    """Where Claude Code keeps its global config for the account at ``claude_home``.

    The default account's file is ``~/.claude.json`` (beside ``~/.claude``); any other
    ``CLAUDE_CONFIG_DIR`` holds it inside (``<dir>/.claude.json``). The default home is
    the default one by whatever path it is given (:func:`xa.claude_env.same_home`), as it
    is for the session that reads the file. Raises ``RuntimeError`` or ``ValueError`` for a
    path that names no folder ("~name" nobody has).

    >>> from pathlib import Path
    >>> claude_config_path(Path('/h/.claude'), default_home=Path('/h/.claude'))
    PosixPath('/h/.claude.json')
    >>> claude_config_path(Path('/h/second'), default_home=Path('/h/.claude'))
    PosixPath('/h/second/.claude.json')
    """
    # where links lead, as for the session: the folder may not be there yet
    home = Path(claude_home or cfs.default_claude_home()).expanduser().resolve()
    default = Path(default_home) if default_home else Path.home() / ".claude"
    return (default.parent if same_home(home, default) else home) / CONFIG_NAME


def preseed_trust(
    cwd: "str | os.PathLike[str]",
    *,
    claude_home: Optional[Path] = None,
    config_path: Optional[Path] = None,
) -> bool:
    """Mark ``cwd`` trusted in the account's config. ``True`` if the file changed.

    ``config_path`` overrides the file (tests, a non-standard install); otherwise it is
    derived from ``claude_home`` by :func:`claude_config_path`. A missing file is created
    holding just the one key. Raises :class:`TrustConfigError` for a file that is not a JSON
    object, and leaves it untouched.
    """
    path = Path(config_path) if config_path else claude_config_path(claude_home)
    folder = str(Path(cwd).expanduser().resolve())
    try:
        raw = path.read_text()
    except FileNotFoundError:
        raw, config = "", {}
    except OSError as e:
        raise TrustConfigError(f"cannot read {path}: {e}") from e
    else:
        try:
            config = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError as e:
            raise TrustConfigError(f"{path} is not valid JSON: {e}") from e
    if not isinstance(config, dict):
        raise TrustConfigError(f"{path} is not a JSON object; refusing to edit it")
    projects = config.setdefault("projects", {})
    if not isinstance(projects, dict):
        raise TrustConfigError(
            f"{path}: 'projects' is not an object; refusing to edit it"
        )
    entry = projects.setdefault(folder, {})
    if not isinstance(entry, dict):
        raise TrustConfigError(f"{path}: projects[{folder!r}] is not an object")
    if entry.get(TRUST_KEY) is True:
        return False
    entry[TRUST_KEY] = True
    try:
        _atomic_write(path, json.dumps(config, indent=2) + "\n")
    except OSError as e:
        raise TrustConfigError(f"cannot write {path}: {e}") from e
    return True


def _atomic_write(path: Path, text: str) -> None:
    """Write ``text`` beside ``path`` and replace it in one step, keeping its mode."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        if path.exists():
            os.chmod(tmp, path.stat().st_mode & 0o777)
        else:
            os.chmod(tmp, 0o600)  # the config can hold tokens
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
