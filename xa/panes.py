"""Pane providers: where a session's terminal lives (tmux on a server, iTerm on a Mac).

Everything xa does with a session's terminal is four verbs: **create** a pane running a
command, **capture** its text, **address** it later, **tear it down**. A
:class:`PaneProvider` is that, and a :class:`PaneAddress` (``provider`` + ``ref``) is the
provider-neutral way to name a pane, so ``Session`` need not carry tmux-shaped fields.

- :class:`TmuxPanes`: the default; a thin layer over :mod:`xa.tmux`. Its ``ref`` is the
  tmux session name or a full pane ref (``session:@window.%pane``). Panes survive
  disconnection.
- :class:`ITermPanes`: an iTerm2 tab on a Mac, driven through an injected ``osascript``
  runner. Its ``ref`` is the iTerm session id, valid while iTerm runs. Every value
  reaches AppleScript through ``on run argv``, never spliced into the script text, so a
  directory or name containing a quote cannot break out.

>>> TmuxPanes().address("work").ref, TmuxPanes().address("work").provider
('work', 'tmux')
>>> str(PaneAddress("iterm", "ABC-1"))
'iterm:ABC-1'
"""

import json
import os
import plistlib
import shlex
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Protocol

from xa import tmux as tm

DFLT_PROVIDER = "tmux"
DFLT_ITERM_PROFILE = "Default"


class PaneUnsupported(RuntimeError):
    """The provider cannot do this (e.g. stream a pane to a file)."""


@dataclass(frozen=True)
class PaneAddress:
    """Provider-neutral name of one pane: which provider, and its own reference."""

    provider: str
    ref: str
    #: Which session tmux made for it (:func:`xa.tmux.new_session`), whatever its name.
    made: Optional[tuple[int, str]] = field(default=None, compare=False, repr=False)

    def __str__(self) -> str:
        return f"{self.provider}:{self.ref}"


class PaneProvider(Protocol):
    """Where panes live. Implementations: :class:`TmuxPanes`, :class:`ITermPanes`.

    One whose refs can go stale may also have ``locate(address) -> Optional[str]``: the ref
    that reaches the pane now, ``None`` when it is known to be over. Without it, a ref is
    good for as long as the pane is. One that gives an address its ``made`` may also have
    ``stream_made(made, path)``: :meth:`stream_to_file` for that very pane.
    """

    name: str

    def address(self, ref: str) -> PaneAddress:
        """The :class:`PaneAddress` of a pane of this provider."""

    def create(
        self, name: str, *, command: str, cwd: Optional[str] = None
    ) -> PaneAddress:
        """Start a pane named ``name`` running the shell ``command``; return its address."""

    def capture(self, ref: str, *, lines: int = 200) -> str:
        """The last ``lines`` of the pane's text, or "" when it cannot be read."""

    def kill(self, ref: str) -> None:
        """Tear the pane down."""

    def pane_pids(self, ref: str) -> list[int]:
        """The pids of the programs running in the pane (a root of each process tree; the
        claude process is one of them or below one). ``[]`` when the pane is gone."""

    def stream_to_file(self, ref: str, path: Path) -> None:
        """Append the pane's output to ``path`` as it appears (may raise
        :class:`PaneUnsupported`)."""

    def send_text(self, ref: str, text: str, *, enter: bool = True) -> None:
        """Type ``text`` into the pane, then Enter unless ``enter`` is false. Raises
        ``RuntimeError`` when the pane is gone."""


# --------------------------------------------------------------------------- #
# tmux
# --------------------------------------------------------------------------- #


class TmuxPanes:
    """tmux panes, through :mod:`xa.tmux` (``binary`` is the tmux executable)."""

    name = "tmux"

    def __init__(self, *, binary: str = tm.DEFAULT_TMUX_BIN):
        self.binary = binary

    def address(self, ref: str) -> PaneAddress:
        return PaneAddress(self.name, ref)

    def create(self, name, *, command, cwd=None) -> PaneAddress:
        made = tm.new_session(name, command=command, binary=self.binary)
        return PaneAddress(self.name, name, made=made)

    def locate(self, address) -> Optional[str]:
        """By what :meth:`create` made, so whatever name its session has now. A tmux that
        does not answer is asked once more: the name it was given may be another's by now."""
        made = getattr(address, "made", None)
        if made is None:
            return address.ref
        answered, ref = tm.session_made(made, binary=self.binary)
        if not answered:
            answered, ref = tm.session_made(made, binary=self.binary)
        return ref if answered else address.ref

    def capture(self, ref, *, lines=200) -> str:
        return tm.capture_pane(ref, lines=lines, binary=self.binary)

    def kill(self, ref) -> None:
        """A bare session name closes that session; a pane ref
        (``session:@window.%pane``) closes only that pane, never the workspace."""
        if ":" in ref:
            tm.kill_pane(ref, binary=self.binary)
        else:
            tm.kill_session(ref, binary=self.binary)

    def stream_to_file(self, ref, path) -> None:
        tm.pipe_pane_to_file(ref, path=Path(path), binary=self.binary)

    def stream_made(self, made, path) -> None:
        tm.pipe_made_to_file(made, path=Path(path), binary=self.binary)

    def pane_pids(self, ref) -> list[int]:
        return tm.pane_pids(ref, binary=self.binary)

    def send_text(self, ref, text, *, enter=True) -> None:
        tm.send_keys(ref, text, *(("Enter",) if enter else ()), binary=self.binary)


# --------------------------------------------------------------------------- #
# iTerm2
# --------------------------------------------------------------------------- #

#: ``Runner(script, args) -> stdout``: runs AppleScript with ``args`` as ``argv``.
Runner = Callable[[str, Sequence[str]], str]

_CREATE_SCRIPT = """\
on run argv
    set theProfile to item 1 of argv
    set theName to item 2 of argv
    set theCommand to item 3 of argv
    tell application "iTerm"
        if (count of windows) is 0 then
            set theWindow to (create window with profile theProfile)
            set theSession to current session of current tab of theWindow
        else
            tell current window
                set theTab to (create tab with profile theProfile)
                set theSession to current session of theTab
            end tell
        end if
        tell theSession
            set name to theName
            write text theCommand
            return id
        end tell
    end tell
end run
"""

_FIND_SESSION = """\
        repeat with theWindow in windows
            repeat with theTab in tabs of theWindow
                repeat with theSession in sessions of theTab
                    if id of theSession is theId then
{action}
                    end if
                end repeat
            end repeat
        end repeat
        return ""
"""

_CAPTURE_SCRIPT = (
    'on run argv\n    set theId to item 1 of argv\n    tell application "iTerm"\n'
    + _FIND_SESSION.format(
        action="                        return contents of theSession"
    )
    + "    end tell\nend run\n"
)

_KILL_SCRIPT = (
    'on run argv\n    set theId to item 1 of argv\n    tell application "iTerm"\n'
    + _FIND_SESSION.format(
        action='                        close theSession\n                        return "closed"'
    )
    + "    end tell\nend run\n"
)

_SEND_SCRIPT = (
    "on run argv\n    set theId to item 1 of argv\n    set theText to item 2 of argv\n"
    '    set theNewline to (item 3 of argv is "yes")\n    tell application "iTerm"\n'
    + _FIND_SESSION.format(
        action="                        write text theText newline theNewline\n"
        '                        return "sent"'
    )
    + "    end tell\nend run\n"
)

_TTY_SCRIPT = (
    'on run argv\n    set theId to item 1 of argv\n    tell application "iTerm"\n'
    + _FIND_SESSION.format(action="                        return tty of theSession")
    + "    end tell\nend run\n"
)

_LIST_SCRIPT = """\
on run argv
    if application "iTerm" is not running then return ""
    set out to ""
    tell application "iTerm"
        repeat with theWindow in windows
            repeat with theTab in tabs of theWindow
                repeat with theSession in sessions of theTab
                    set out to out & (id of theSession) & (character id 9) & (tty of theSession) & linefeed
                end repeat
            end repeat
        end repeat
    end tell
    return out
end run
"""

#: where iTerm keeps its profiles on macOS
ITERM_PLIST = Path("~/Library/Preferences/com.googlecode.iterm2.plist")
ITERM_DYNAMIC_PROFILES = Path("~/Library/Application Support/iTerm2/DynamicProfiles")


def iterm_profile_names(
    *, plist: Path = ITERM_PLIST, dynamic_dir: Path = ITERM_DYNAMIC_PROFILES
) -> set[str]:
    """The names of the iTerm profiles on this Mac: those in its preferences file and the
    JSON dynamic profiles. Empty when the preferences cannot be read (then there is
    nothing to check a name against, rather than every name being wrong)."""
    try:
        prefs = plistlib.loads(Path(plist).expanduser().read_bytes())
        names = {b["Name"] for b in prefs["New Bookmarks"] if "Name" in b}
    except Exception:  # missing, unreadable or unexpected shape: cannot check
        return set()
    for path in Path(dynamic_dir).expanduser().glob("*"):
        if path.name.startswith(".") or not path.is_file():
            continue
        try:
            data = path.read_bytes()
            try:
                profiles = json.loads(data)
            except ValueError:  # iTerm also takes these written as a plist
                profiles = plistlib.loads(data)
            names |= {p["Name"] for p in profiles["Profiles"]}
        except Exception:
            # a dynamic profile we cannot read: the list would be incomplete, so do
            # not use it to refuse a name
            return set()
    return names


_NOT_FOUND = (
    "iTerm has no session with that id (iTerm restarted, or the tab was closed)"
)


#: What ``osascript`` says when the caller is outside the GUI's launchd namespace
#: (an SSH login): only then is the ``launchctl asuser`` retry made, so a failure that
#: already did something (a tab opened, then an error) is never repeated.
NO_GUI_SESSION = ("-609", "-600", "Connection is invalid")
DFLT_OSASCRIPT_TIMEOUT = (
    30.0  # seconds; a macOS permission prompt over SSH never answers
)


def osascript_runner(
    *,
    run=subprocess.run,
    uid: Optional[int] = None,
    osascript: str = "osascript",
    timeout: float = DFLT_OSASCRIPT_TIMEOUT,
) -> Runner:
    """A :data:`Runner` for ``osascript``: directly first, and through
    ``launchctl asuser <uid>`` (which needs root) only when the direct call says the
    caller has no GUI session (:data:`NO_GUI_SESSION`). ``run`` is the subprocess seam."""

    def attempt(command):
        try:
            return run(command, capture_output=True, text=True, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RuntimeError(f"osascript could not run: {error}") from error

    def runner(script: str, args: Sequence[str]) -> str:
        direct = [osascript, "-e", script, *args]
        done = attempt(direct)
        if done.returncode == 0:
            return done.stdout.strip()
        first = done.stderr.strip()
        if not any(marker in first for marker in NO_GUI_SESSION):
            raise RuntimeError(f"osascript failed: {first}")
        uid_ = os.getuid() if uid is None else uid
        done = attempt(["launchctl", "asuser", str(uid_), *direct])
        if done.returncode == 0:
            return done.stdout.strip()
        raise RuntimeError(
            f"osascript failed: {first}; via launchctl asuser: {done.stderr.strip()}"
        )

    return runner


def _ps_on_tty(tty: str) -> str:
    """The pids of every process on ``tty`` (a name such as ``ttys003``), one per line."""
    try:
        done = subprocess.run(
            ["ps", "-t", tty, "-o", "pid="], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return done.stdout if done.returncode == 0 else ""


class ITermPanes:
    """iTerm2 tabs on a Mac. ``run`` is the AppleScript runner (default:
    :func:`osascript_runner`); ``known_profiles`` optionally lists the profile names
    iTerm has (:func:`iterm_profile_names`; an empty list means "cannot tell"), so a typo is an error before the GUI is touched (a typo otherwise opens
    a Default tab and looks like it worked)."""

    name = "iterm"

    def __init__(
        self,
        *,
        profile: str = DFLT_ITERM_PROFILE,
        run: Optional[Runner] = None,
        known_profiles: Optional[Callable[[], Iterable[str]]] = None,
        ps: Optional[Callable[[str], str]] = None,
    ):
        self.profile = profile
        self._run = run or osascript_runner()
        self._ps = ps or _ps_on_tty
        self._known_profiles = known_profiles

    def address(self, ref: str) -> PaneAddress:
        return PaneAddress(self.name, ref)

    def create(self, name, *, command, cwd=None) -> PaneAddress:
        if self._known_profiles is not None:
            known = sorted(self._known_profiles())
            if known and self.profile not in known:
                raise ValueError(
                    f"unknown iTerm profile {self.profile!r}; known: {known}"
                )
        line = command if cwd is None else f"cd {shlex.quote(cwd)} && {command}"
        ref = self._run(_CREATE_SCRIPT, [self.profile, name, line])
        if not ref:
            raise RuntimeError("iTerm returned no session id")
        return self.address(ref)

    def capture(self, ref, *, lines=200) -> str:
        try:
            text = self._run(_CAPTURE_SCRIPT, [ref])
        except RuntimeError:
            return ""
        return "\n".join(text.splitlines()[-lines:])

    def kill(self, ref) -> None:
        if self._run(_KILL_SCRIPT, [ref]) != "closed":
            raise RuntimeError(_NOT_FOUND)

    def stream_to_file(self, ref, path) -> None:
        raise PaneUnsupported("iTerm panes cannot be streamed to a file")

    def send_text(self, ref, text, *, enter=True) -> None:
        if self._run(_SEND_SCRIPT, [ref, text, "yes" if enter else "no"]) != "sent":
            raise RuntimeError(_NOT_FOUND)

    def pane_pids(self, ref) -> list[int]:
        """The pids on the tab's tty (its login shell and what it runs), found through
        iTerm's ``tty`` and ``ps -t``; ``[]`` when iTerm no longer has the tab."""
        try:
            tty = self._run(_TTY_SCRIPT, [ref]).strip()
        except RuntimeError:
            return []
        return self._pids_on(tty)

    def pids_by_ref(self) -> dict[str, list[int]]:
        """Every open tab's pids by session id (one AppleScript call); ``{}`` when iTerm
        is not running or cannot be asked. Does not start iTerm."""
        try:
            listing = self._run(_LIST_SCRIPT, [])
        except RuntimeError:
            return {}
        rows = (line.partition("\t") for line in listing.splitlines())
        return {ref: self._pids_on(tty.strip()) for ref, sep, tty in rows if sep}

    def _pids_on(self, tty: str) -> list[int]:
        if not tty.startswith("/dev/"):
            return []
        pids = []
        for line in self._ps(tty.removeprefix("/dev/")).splitlines():
            try:
                pids.append(int(line.strip()))
            except ValueError:
                continue
        return pids


# --------------------------------------------------------------------------- #
# registry
# --------------------------------------------------------------------------- #

#: Provider name -> factory (keyword arguments are the provider's own options).
PROVIDERS: Mapping[str, Callable[..., PaneProvider]] = {
    "tmux": TmuxPanes,
    "iterm": ITermPanes,
}


def pane_provider(name: str = DFLT_PROVIDER, **options) -> PaneProvider:
    """The provider called ``name`` (``tmux`` or ``iterm``), built with ``options``.

    >>> pane_provider("tmux", binary="tmux").name
    'tmux'
    """
    try:
        factory = PROVIDERS[name]
    except KeyError:
        raise ValueError(
            f"unknown pane provider {name!r}; known: {sorted(PROVIDERS)}"
        ) from None
    return factory(**options)
