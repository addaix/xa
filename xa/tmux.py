"""Pure tmux wrappers.

No Claude Code knowledge lives here. Every public function takes a
``binary`` keyword so callers can override the tmux executable (tests,
cross-platform installs, remote-host bridges).

Key gotchas encoded below:

- ``session_target(name)`` returns ``f"={name}:"`` — both ends are essential.
  Without the ``=``, tmux takes a session whose name only begins with ``name``
  when none has that name; without the colon, a bare session name can be
  silently resolved as a window or pane spec.
- ``list_sessions`` returns an empty list (not raises) when the tmux
  server isn't running; tmux exits non-zero in that case and we absorb it.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional


DEFAULT_TMUX_BIN = "tmux"


@dataclass(frozen=True)
class TmuxSession:
    """Minimal view of one tmux session, from ``list-sessions``."""

    name: str
    created: int  # unix seconds
    activity: int  # unix seconds of last activity
    attached: bool
    #: Which session it is, whatever its name: tmux's own id (``$3``), never given twice by
    #: one server, and that server's pid. ``0`` and ``""`` when not known.
    server_pid: int = 0
    session_id: str = ""


@dataclass(frozen=True)
class TmuxPane:
    """Minimal view of one tmux pane, from ``list-panes -a``."""

    target: (
        str  # "session:@window.%pane", the session by its name or tmux's id (ref_of)
    )
    pid: int
    current_command: str
    current_path: str


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #


def session_target(name: str) -> str:
    """Return the canonical target string for the session called ``name``, whole.

    >>> session_target('foo')
    '=foo:'
    """
    return f"={name}:"


def quoted_target(name: str) -> str:
    """:func:`session_target` as a word of a shell command. Always in quotes: zsh reads a
    bare word that starts with ``=`` as the path of a command.

    >>> print(quoted_target('foo'))
    '=foo:'
    """
    escaped = session_target(name).replace("'", "'\\''")
    return f"'{escaped}'"


def attach_command(name: str) -> str:
    """The command a person types to open the session called ``name``.

    >>> print(attach_command('foo'))
    tmux attach -t '=foo:'
    """
    return f"tmux attach -t {quoted_target(name)}"


def pane_target(ref: str) -> str:
    """Target string for pane-scoped commands (capture, send-keys).

    Accepts either a bare session name or a full tmux pane ref
    (``session:@window.%pane`` — the shape claude records in its ephemeral
    session file). A bare name targets the session's *active* pane, which
    may not be the claude pane in a multi-window session — pass the full
    ref whenever you have one. Session names in xa match
    ``[A-Za-z0-9_.-]`` so they can never contain a ``:``.

    >>> pane_target('foo')
    '=foo:'
    >>> pane_target('foo:@1.%2')
    '=foo:@1.%2'
    """
    return f"={ref}" if ":" in ref else session_target(ref)


def _run(args: list[str], *, timeout: float = 10.0) -> subprocess.CompletedProcess:
    """Run one tmux command, absorbing "no such binary" and timeouts.

    Returns a non-zero :class:`~subprocess.CompletedProcess` rather than
    raising, so the read-only wrappers below degrade to their documented
    empty result on a host with no tmux installed, and the wrappers that
    do raise name the tmux operation that failed instead of surfacing a
    bare ``FileNotFoundError`` from deep inside ``subprocess``. Exit codes
    follow the shell convention: 127 not-found, 124 timed-out.

    Output is read as UTF-8, with a replacement character for what is not: a folder's
    name may be any bytes, and one pane's must not hide the others.
    """
    try:
        return subprocess.run(
            args,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(args, 127, "", f"{args[0]}: not found")
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(
            args, 124, "", f"{args[0]}: timed out after {timeout}s"
        )


# --------------------------------------------------------------------------- #
# core operations
# --------------------------------------------------------------------------- #


#: What tmux says when no server runs, and so no session: it never started, it ended,
#: or its socket was left behind.
_NO_SERVER = re.compile(
    r"no server running on|error connecting to .*"
    r"\((?:No such file or directory|Connection refused)\)"
)


#: Lists a name as it is: in a locale without UTF-8, tmux writes ``_`` for each letter that
#: is not ASCII, and that is no name it finds the session by.
_UTF8 = ("-u",)


def list_sessions(*, binary: str = DEFAULT_TMUX_BIN) -> list[TmuxSession]:
    """Return all live tmux sessions; empty list if the server isn't running or did not
    answer (:func:`known_sessions` tells the two apart)."""
    return known_sessions(binary=binary) or []


def known_sessions(*, binary: str = DEFAULT_TMUX_BIN) -> Optional[list[TmuxSession]]:
    """All live tmux sessions, or ``None`` when tmux could not be asked (it timed out,
    it is not installed, it refused): then nothing is known of any session, which is not
    the same as there being none."""
    fmt = (
        "#{pid}|#{session_id}|"
        "#{session_created}|#{session_activity}|#{session_attached}|#{session_name}"
    )
    out = _run([binary, *_UTF8, "list-sessions", "-F", fmt])
    if out.returncode != 0:
        return [] if _NO_SERVER.search(out.stderr or "") else None
    rows: list[TmuxSession] = []
    for line in out.stdout.splitlines():
        parts = line.split("|", 5)  # the name last: one xa did not give may hold a "|"
        if len(parts) < 6:
            continue
        server_pid, session_id, created, activity, attached, name = parts
        try:
            rows.append(
                TmuxSession(
                    name=name,
                    created=int(created),
                    activity=int(activity),
                    attached=attached == "1",
                    server_pid=int(server_pid or 0),
                    session_id=session_id,
                )
            )
        except ValueError:
            continue
    return rows


def empty_server_pid(*, binary: str = DEFAULT_TMUX_BIN) -> Optional[int]:
    """The pid of the tmux server that answers and says it has no session, else ``None``.

    An empty :func:`known_sessions` does not say as much: no server may have answered it,
    and another one, with sessions, may answer the next question. A server kept running
    without sessions (``exit-empty off``) is the one case this names."""
    out = _run([binary, "display-message", "-p", "#{pid} #{server_sessions}"])
    answer = re.fullmatch(r"(\d+) 0", out.stdout.strip())
    return int(answer[1]) if out.returncode == 0 and answer else None


#: What tmux says when its server ended while it was asked for something.
_SERVER_ENDED = "server exited unexpectedly"


def new_session(
    name: str, *, command: str, binary: str = DEFAULT_TMUX_BIN
) -> Optional[tuple[int, str]]:
    """Create a detached tmux session running ``command`` as its pane's program.

    ``command`` is passed to a shell: the caller is responsible for quoting.
    Use ``shlex.quote`` for untrusted parts.

    Returns which session tmux made, whatever it is called now or later: the server's pid
    and tmux's own id (:class:`TmuxSession`), ``None`` when tmux does not say.

    A server that is just ending, its last session killed, may still take the request and
    end with it (:data:`_SERVER_ENDED`): the request is then made once more, of a new server.
    """
    which = ["-P", "-F", "#{pid} #{session_id}"]
    make = [binary, "new-session", "-d", *which, "-s", name, command]
    out = _run(make)
    if out.returncode != 0 and _SERVER_ENDED in out.stderr:
        out = _run(make)
    if out.returncode != 0:
        raise RuntimeError(f"tmux new-session failed: {out.stderr.strip()}")
    # a line of its own: a hook of the person's tmux may print too
    made = re.search(r"^(\d+) (\$\d+)$", out.stdout, re.MULTILINE)
    return (int(made[1]), made[2]) if made else None


def session_made(
    made: tuple[int, str], *, binary: str = DEFAULT_TMUX_BIN
) -> tuple[bool, Optional[str]]:
    """``(answered, ref)`` of the session tmux ``made`` (:func:`new_session`): whether tmux
    answers, and what reaches the session now (:func:`ref_of`), ``None`` when it has it no
    more."""
    live = known_sessions(binary=binary)
    found = (s for s in live or () if (s.server_pid, s.session_id) == made)
    return live is not None, next((ref_of(s.name, s.session_id) for s in found), None)


def ref_of(name: str, session_id: str) -> str:
    """What reaches the live session called ``name``: that, or tmux's own id for it when a
    target cannot say the name (from 3.7a on tmux keeps a ``:``, where a window begins).

    >>> ref_of('api.v1', '$3'), ref_of('fix: login', '$3'), ref_of('$0', '$3')
    ('api.v1', '$3', '$3')
    """
    return session_id if not name or ":" in name or name.startswith("$") else name


def names_for(name: str) -> tuple[str, ...]:
    """What tmux may call a session that was to be called ``name``: that, or, as
    versions 3.2 to 3.6 write it, with ``_`` for each ``.`` and ``:``.

    >>> names_for('api.v1'), names_for('api')
    (('api.v1', 'api_v1'), ('api',))
    """
    return tuple(dict.fromkeys((name, re.sub("[.:]", "_", name))))


def rewrites_names(*, binary: str = DEFAULT_TMUX_BIN) -> bool:
    """Whether the tmux that answers writes ``_`` for ``.`` and ``:`` in a session's name
    (up to 3.6 it does): only then is ``api_v1`` the session that ``api.v1`` names, and not
    another one. ``False`` when it does not say a version."""
    out = _run([binary, "display-message", "-p", "#{version}"])
    version = re.match(r"(\d+)\.(\d+)", out.stdout.strip())
    return bool(version) and (int(version[1]), int(version[2])) < (3, 7)


def find_session(name: str, *, binary: str = DEFAULT_TMUX_BIN) -> Optional[TmuxSession]:
    """The live session called ``name``, or the one this tmux made of that name."""
    live = {s.name: s for s in list_sessions(binary=binary)}
    if name in live:
        return live[name]
    made = next((live[n] for n in names_for(name) if n in live), None)
    return made if made and rewrites_names(binary=binary) else None


def kill_session(name: str, *, binary: str = DEFAULT_TMUX_BIN) -> None:
    out = _run([binary, "kill-session", "-t", session_target(name)])
    if out.returncode != 0:
        raise RuntimeError(f"tmux kill-session failed: {out.stderr.strip()}")


def kill_pane(ref: str, *, binary: str = DEFAULT_TMUX_BIN) -> None:
    """Close exactly one pane (``session:@window.%pane``), leaving its session and the
    other windows of a shared workspace alone."""
    out = _run([binary, "kill-pane", "-t", pane_target(ref)])
    if out.returncode != 0:
        raise RuntimeError(f"tmux kill-pane failed: {out.stderr.strip()}")


#: the longest session name xa accepts: its names match ``[A-Za-z0-9_.-]{1,48}``
NAME_MAX_CHARS = 48


def rename_session(
    old_name: str, new_name: str, *, binary: str = DEFAULT_TMUX_BIN
) -> None:
    """Rename a live tmux session.

    Both names must match the strict ``[A-Za-z0-9_.-]{1,48}`` pattern
    used elsewhere in ``xa``; callers should validate before calling.
    """
    out = _run([binary, "rename-session", "-t", session_target(old_name), new_name])
    if out.returncode != 0:
        raise RuntimeError(f"tmux rename-session failed: {out.stderr.strip()}")


def capture_pane(name: str, *, lines: int = 200, binary: str = DEFAULT_TMUX_BIN) -> str:
    """Return the last ``lines`` of the targeted pane, or '' on failure.

    ``name`` may be a session name (targets its active pane) or a full
    pane ref (``session:@w.%p``) for an exact pane.
    """
    out = _run(
        [binary, "capture-pane", "-t", pane_target(name), "-p", "-S", f"-{lines}"]
    )
    return out.stdout if out.returncode == 0 else ""


def send_keys(name: str, *keys: str, binary: str = DEFAULT_TMUX_BIN) -> None:
    """Send one or more keys/strings to the targeted pane.

    Always pass ``"Enter"`` for newline. ``name`` may be a session name
    (targets its active pane) or a full pane ref for an exact pane.
    """
    out = _run([binary, "send-keys", "-t", pane_target(name), *keys])
    if out.returncode != 0:
        raise RuntimeError(f"tmux send-keys failed: {out.stderr.strip()}")


def pipe_pane_to_file(name: str, *, path: Path, binary: str = DEFAULT_TMUX_BIN) -> None:
    """Start streaming the pane's output to ``path`` (append mode).

    Uses ``-o`` so a duplicate call toggles the pipe off, matching edualc's
    behavior. tmux stops piping automatically when the pane dies.
    """
    out = _run(
        [binary, "pipe-pane", "-t", session_target(name), "-o", _append_to(path)]
    )
    if out.returncode != 0:
        raise RuntimeError(f"tmux pipe-pane failed: {out.stderr.strip()}")


def pipe_made_to_file(
    made: tuple[int, str], *, path: Path, binary: str = DEFAULT_TMUX_BIN
) -> None:
    """:func:`pipe_pane_to_file` for the session tmux ``made`` (:func:`new_session`), whatever
    its name. tmux checks its own pid in the same command: a server started since numbers
    its sessions from ``$0`` again."""
    pid, session_id = made
    target = session_target(session_id)
    pipe = f"pipe-pane -t {_tmux_word(target)} -o {_tmux_word(_append_to(path))}"
    asked = [f"#{{==:#{{pid}},{pid}}}", pipe, f"display-message -p {_ANOTHER_SERVER}"]
    out = _run([binary, "if-shell", "-F", *asked])
    if out.returncode != 0:
        raise RuntimeError(f"tmux pipe-pane failed: {out.stderr.strip()}")
    # a line of its own: a hook of the person's tmux may print too
    if _ANOTHER_SERVER in out.stdout.splitlines():
        raise RuntimeError("tmux pipe-pane failed: the session's server has ended")


#: What tmux is told to say when it is not the server that was meant.
_ANOTHER_SERVER = "xa-another-server"


def _append_to(path: Path) -> str:
    """The shell command that ``pipe-pane`` runs to append to ``path``, which it makes."""
    path.touch(mode=0o600)  # a new one is its owner's: it holds what the session shows
    return f"cat >> {_shell_path(path)}"


def _shell_path(path: Path) -> str:
    """``path`` as a word of a shell command that tmux reads first: tmux expands ``#`` and
    ``%`` in it, each version in its way, so what is not plain is written by its number.

    >>> print(_shell_path(Path('/a/b.log')), _shell_path(Path('/a#b')))
    /a/b.log "$(printf '/a\\043b')"
    """
    raw = os.fsencode(path)
    name = raw.rstrip(
        b"\n"
    )  # the shell drops newlines at the end of what a command says
    ends = "\n" * (len(raw) - len(name))
    spelt = re.sub(rb"[^A-Za-z0-9_./-]", lambda c: b"\\%03o" % ord(c[0]), name).decode()
    return f"\"$(printf '{spelt}'){ends}\"" if ends or "\\" in spelt else spelt


def _tmux_word(text: str) -> str:
    """``text`` as one word of a tmux command, read by tmux as it is.

    >>> print(_tmux_word("it's $HOME"))
    'it'"'"'s $HOME'
    """
    return "'" + text.replace("'", "'\"'\"'") + "'"


def pane_pids(name: str, *, binary: str = DEFAULT_TMUX_BIN) -> list[int]:
    """PIDs of every pane program in the session (all windows, all panes).

    Empty list when the session is gone. ``name`` may be a session name
    or a full pane ref — ``-s`` scopes to the containing session either way.
    """
    out = _run(
        [binary, "list-panes", "-s", "-t", pane_target(name), "-F", "#{pane_pid}"]
    )
    if out.returncode != 0:
        return []
    pids: list[int] = []
    for line in out.stdout.splitlines():
        try:
            pids.append(int(line.strip()))
        except ValueError:
            continue
    return pids


def list_panes(*, binary: str = DEFAULT_TMUX_BIN) -> list[TmuxPane]:
    """Every pane on the server, or ``[]`` when no server is running.

    ``target`` is the full pane ref, the same shape claude records in its
    ephemeral session file, so the two views join without parsing. A session whose name no
    target can say has tmux's own id there (:func:`ref_of`).
    """
    fmt = (
        "#{session_id}|#{session_name}:#{window_id}.#{pane_id}|#{pane_pid}"
        "|#{pane_current_command}|#{pane_current_path}"
    )
    out = _run([binary, *_UTF8, "list-panes", "-a", "-F", fmt])
    if out.returncode != 0:
        return []
    panes: list[TmuxPane] = []
    for line in out.stdout.splitlines():
        parts = line.split("|", 4)
        if len(parts) < 5:
            continue
        session_id, target, pid, command, path = parts
        name, _, pane = target.rpartition(":")
        try:
            panes.append(
                TmuxPane(
                    target=f"{ref_of(name, session_id)}:{pane}",
                    pid=int(pid),
                    current_command=command,
                    current_path=path,
                )
            )
        except ValueError:
            continue
    return panes


def pane_current_path(name: str, *, binary: str = DEFAULT_TMUX_BIN) -> Optional[str]:
    """Working directory of the targeted pane's program, or None.

    This is where a pane's shell would run a command, which is what
    ``claude remote-control -c`` keys its per-directory record on.
    """
    out = _run(
        [
            binary,
            "display-message",
            "-p",
            "-t",
            pane_target(name),
            "#{pane_current_path}",
        ]
    )
    if out.returncode != 0:
        return None
    path = out.stdout.strip()
    return path or None


def pane_count(name: str, *, binary: str = DEFAULT_TMUX_BIN) -> int:
    """Number of panes (across all windows) in the session; 0 if gone."""
    return len(pane_pids(name, binary=binary))


def pane_pid(name: str, *, binary: str = DEFAULT_TMUX_BIN) -> Optional[int]:
    """Return the pid of the first pane's program, or None if the session is gone."""
    pids = pane_pids(name, binary=binary)
    return pids[0] if pids else None


# --------------------------------------------------------------------------- #
# process tree walk — /proc on Linux, ps elsewhere (no pstree dependency)
# --------------------------------------------------------------------------- #


def _children_map_proc(proc_root: Path) -> dict[int, list[int]]:
    """``{ppid: [child pid, ...]}`` from ``/proc/*/status`` (Linux)."""
    children_of: dict[int, list[int]] = {}
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            for line in (entry / "status").read_text().splitlines():
                if line.startswith("PPid:"):
                    ppid = int(line.split()[1])
                    children_of.setdefault(ppid, []).append(int(entry.name))
                    break
        except (
            FileNotFoundError,
            PermissionError,
            ProcessLookupError,
            OSError,
            ValueError,
        ):
            # Races: process dies between iterdir and read. Also tolerate
            # OSError, which covers Linux's ESRCH surfaced as OSError.
            continue
    return children_of


def _children_map_ps() -> dict[int, list[int]]:
    """``{ppid: [child pid, ...]}`` from ``ps`` (macOS/BSD, no ``/proc``)."""
    try:
        out = subprocess.run(
            ["ps", "-Ao", "pid=,ppid="],
            capture_output=True,
            text=True,
            timeout=10.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return {}

    children_of: dict[int, list[int]] = {}
    for line in out.stdout.splitlines():
        fields = line.split()
        if len(fields) < 2:
            continue
        try:
            child, parent = int(fields[0]), int(fields[1])
        except ValueError:
            continue
        children_of.setdefault(parent, []).append(child)
    return children_of


def _children_map() -> dict[int, list[int]]:
    """``{ppid: [child pid, ...]}`` of this machine."""
    proc_root = Path("/proc")
    return _children_map_proc(proc_root) if proc_root.is_dir() else _children_map_ps()


def in_front_of(pid: int) -> Optional[int]:
    """The first program of the terminal session ``pid`` is in (in a pane, the pane's own),
    when ``pid`` is in front there, so that what is typed reaches it; else ``None``. A
    program stays in its session when what started it ends, but may leave the front."""
    front = "+" in _run(["ps", "-o", "stat=", "-p", str(pid)]).stdout
    return _first_of_session(pid) if front else None


def _first_of_session(pid: int) -> Optional[int]:
    try:
        return os.getsid(pid)
    except (AttributeError, OSError):  # AttributeError: no such thing on Windows
        return None


def pane_finder(
    *, binary: str = DEFAULT_TMUX_BIN
) -> Callable[[Optional[int], Optional[str]], Optional[str]]:
    """``find(pid, recorded)``: the full ref of the pane the program ``pid`` runs in now.

    A ref ``recorded`` earlier goes stale when its session is renamed or its pane moved,
    and another tmux server may have a pane of that very ref: so the pane is the one whose
    program is ``pid`` or started it, or, when what started it has ended, the one it is in
    front of (:func:`in_front_of`). When no listed pane is, ``find`` gives ``recorded``
    back, or ``None`` if that is a listed pane, since it is then taken for another
    program's. A ``pid`` the process table does not have tells nothing: ``recorded``.

    tmux and the process table are read once, here.
    """
    panes = list_panes(binary=binary)
    listed = {p.target for p in panes}
    targets: dict[int, list[str]] = {}
    for p in panes:  # a window linked to two sessions is listed under both
        targets.setdefault(p.pid, []).append(p.target)
    children = _children_map() if panes else {}
    parent = {pid: ppid for ppid, pids in children.items() for pid in pids}

    def alone_with(first: int, pid: int) -> bool:
        """Whether no other program of ``pid``'s kind is in the session of ``first``: what is
        typed may reach that one. Those ``pid`` started are its own."""
        there = (p for p in parent if p != pid and _first_of_session(p) == first)
        kind = proc_comm(pid)
        return not {p for p in there if proc_comm(p) == kind} - {*descendants(pid)}

    def find(pid: Optional[int], recorded: Optional[str] = None) -> Optional[str]:
        if pid and pid not in parent and pid not in targets:
            return recorded
        seen: set[int] = set()
        above = pid
        while above and above not in seen and above not in targets:
            seen.add(above)
            above = parent.get(above)
        if pid and targets and above not in targets:
            above = in_front_of(pid)
            if above in targets and not alone_with(above, pid):
                above = None
        if above in targets:
            here = targets[above]
            return recorded if recorded in here else here[0]
        return None if recorded in listed else recorded

    return find


def descendants(pid: int) -> list[int]:
    """All transitive descendant PIDs of ``pid``.

    Uses ``/proc/*/status`` where available and ``ps`` elsewhere (macOS),
    so the process-tree walk behaves the same on every platform xa runs
    on. Silently tolerates races (processes dying mid-scan) and returns
    ``[]`` when neither source can be read.
    """
    children_of = _children_map()

    seen: list[int] = []
    stack = [pid]
    while stack:
        p = stack.pop()
        for c in children_of.get(p, []):
            if c not in seen:
                seen.append(c)
                stack.append(c)
    return seen


def proc_comm(pid: int) -> str:
    """Return the ``comm`` name of a pid (kernel-level process name), '' if unreadable.

    Linux reads ``/proc/<pid>/comm``, which is a bare name (``claude``).
    ``ps -o comm=`` on macOS reports a *path* (``/usr/local/bin/claude``),
    so the fallback takes the basename — callers compare against bare
    names (see :func:`xa.claude_fs._looks_like_claude`) and must not have
    to care which platform answered.
    """
    proc_root = Path("/proc")
    if proc_root.is_dir():
        try:
            return (proc_root / str(pid) / "comm").read_text().strip()
        except (FileNotFoundError, PermissionError, ProcessLookupError, OSError):
            return ""
    try:
        out = subprocess.run(
            ["ps", "-p", str(pid), "-o", "comm="],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return ""
    return out.stdout.strip().rsplit("/", 1)[-1]
