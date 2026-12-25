"""Minimal key-value and append-log storage.

This is deliberately thin and stdlib-only — enough to back ``xa.archive``'s
event log and per-session pane captures without pulling in ``dol``. Two
types:

- ``JsonLinesStore`` — append-only JSONL. Iterable, multi-writer safe on
  POSIX (one line == one atomic ``write``), no random access.
- ``FileStore`` — dict-like view over a directory of flat files. Keys
  must match a strict allowlist regex so callers can't escape ``root``.

Later phases may swap these for ``dol`` equivalents without changing
the archive API.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Iterator, Optional


DEFAULT_STATE_DIR = Path(os.environ.get("XA_STATE_DIR") or Path.home() / ".xa")


def _limit_from_env(name: str, default_mb: float) -> int:
    """The bytes of the MB that ``name`` holds; the default when it is not a number."""
    try:
        return int(float(os.environ[name]) * 1024 * 1024)
    except (KeyError, ValueError, OverflowError):
        return int(default_mb * 1024 * 1024)


#: The bytes a pane log may hold while its session runs (``XA_PANE_LOG_MAX_MB``; 0: no
#: limit). What reads one reads its end.
PANE_LOG_LIMIT = _limit_from_env("XA_PANE_LOG_MAX_MB", 8)


_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


# --------------------------------------------------------------------------- #
# JsonLinesStore
# --------------------------------------------------------------------------- #


class JsonLinesStore:
    """Append-only JSONL file with an ``Iterable`` reader.

    A line that was cut short (a full disk, a program killed while it wrote) is skipped,
    like any that is not a JSON object, and the next event starts on a line of its own.

    >>> import tempfile, pathlib
    >>> with tempfile.TemporaryDirectory() as td:
    ...     s = JsonLinesStore(pathlib.Path(td) / 'log.jsonl')
    ...     s.append({'a': 1})
    ...     s.append({'b': 2})
    ...     list(s) == [{'a': 1}, {'b': 2}]
    True
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def append(self, event: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(event, separators=(",", ":")) + "\n"
        with self.path.open("a+b") as f:
            if f.seek(0, os.SEEK_END):
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    line = "\n" + line
            f.write(line.encode())

    def __iter__(self) -> Iterator[dict]:
        if not self.path.exists():
            return
        with self.path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except (ValueError, RecursionError):
                    continue
                if isinstance(event, dict):
                    yield event

    def __len__(self) -> int:
        return sum(1 for _ in self)


# --------------------------------------------------------------------------- #
# FileStore
# --------------------------------------------------------------------------- #


class FileStore:
    """Directory of files, accessed by key.

    Values are ``bytes``. Keys must match ``[A-Za-z0-9_.-]+`` — this
    rejects path traversal attempts like ``../etc/passwd``.
    """

    def __init__(self, root: Path, *, suffix: str = "") -> None:
        self.root = Path(root)
        self.suffix = suffix

    def _path_for(self, key: str) -> Path:
        if not _KEY_RE.match(key):
            raise KeyError(f"invalid key: {key!r}")
        return self.root / f"{key}{self.suffix}"

    def path_for(self, key: str) -> Path:
        """Public path accessor (for callers that need to hand the path to tmux)."""
        return self._path_for(key)

    def __contains__(self, key: str) -> bool:
        try:
            return self._path_for(key).is_file()
        except KeyError:
            return False

    def __getitem__(self, key: str) -> bytes:
        path = self._path_for(key)
        try:
            return path.read_bytes()
        except FileNotFoundError:
            raise KeyError(key)

    def __setitem__(self, key: str, value: bytes) -> None:
        path = self._path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)

    def size(self, key: str) -> int:
        try:
            return self._path_for(key).stat().st_size
        except (KeyError, FileNotFoundError):
            return 0

    def keep_end(self, key: str, *, limit: int) -> bool:
        """Cut a file of more than ``limit`` bytes down to the last half of that.

        In place, since a program may be appending to it (what it writes in the instant
        between the reading and the cut is lost), and never empty on the way: the end is
        written at the start before the rest goes, so a cut that is stopped there leaves it
        twice. The time of the last write stays: for a session that ended, it is when.

        >>> import tempfile
        >>> with tempfile.TemporaryDirectory() as td:
        ...     files = FileStore(Path(td))
        ...     files['a'] = b'one two three'
        ...     files.keep_end('a', limit=100), files.keep_end('a', limit=10), files['a']
        (False, True, b'three')
        """
        with self._path_for(key).open("r+b") as f:
            before = os.fstat(f.fileno())
            if limit <= 0 or before.st_size <= limit:
                return False
            f.seek(-(limit // 2), os.SEEK_END)
            end = f.read(limit // 2)
            if len(end) < limit // 2:  # another process has just cut it
                return False
            f.seek(0)
            f.write(end)
            f.truncate()
        os.utime(f.name, ns=(before.st_atime_ns, before.st_mtime_ns))
        return True

    def mtime(self, key: str) -> Optional[float]:
        try:
            return self._path_for(key).stat().st_mtime
        except (KeyError, FileNotFoundError, OSError):
            return None


# --------------------------------------------------------------------------- #
# conveniences
# --------------------------------------------------------------------------- #


def default_events_store(state_dir: Path = DEFAULT_STATE_DIR) -> JsonLinesStore:
    """The event log at ``<state_dir>/events.jsonl``."""
    return JsonLinesStore(state_dir / "events.jsonl")


def default_pane_store(state_dir: Path = DEFAULT_STATE_DIR) -> FileStore:
    """Per-session pane logs at ``<state_dir>/panes/<id>.log``."""
    return FileStore(state_dir / "panes", suffix=".log")


def default_revive_store(state_dir: Path = DEFAULT_STATE_DIR) -> FileStore:
    """Per-pane last-reconnect stamps for :class:`xa.revive.RateGuard`.

    On disk rather than in memory on purpose: the guard exists to stop a
    cron tick, a hook and a human from each sending ``/remote-control``
    into the same pane seconds apart, and every one of those is a
    different process.
    """
    return FileStore(state_dir / "revive", suffix=".stamp")


def default_revive_check_store(state_dir: Path = DEFAULT_STATE_DIR) -> FileStore:
    """The report-only check's streak counters (``<state_dir>/revive-check/streaks.json``).

    Kept apart from :func:`default_revive_store` so a check tick can never be mistaken for
    a reconnect attempt by the rate guard.
    """
    return FileStore(state_dir / "revive-check", suffix=".json")
