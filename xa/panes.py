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
>>> parse_address("iterm:ABC-1")
PaneAddress(provider='iterm', ref='ABC-1')
>>> parse_address("work")  # a bare ref is a tmux pane: how old session files read
PaneAddress(provider='tmux', ref='work')
>>> str(PaneAddress("iterm", "ABC-1"))
'iterm:ABC-1'
"""

import os
import shlex
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Protocol, runtime_checkable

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

    def __str__(self) -> str:
        return f"{self.provider}:{self.ref}"


def parse_address(text: str, *, default_provider: str = DFLT_PROVIDER) -> PaneAddress:
    """The address named by ``text``: ``"<provider>:<ref>"`` for a known provider, else
    the whole text is a ``default_provider`` ref. A tmux pane ref (``work:@1.%2``) has a
    colon too: what follows its colon starts with ``@``, which no provider ref does.

    >>> parse_address("work:@1.%2")
    PaneAddress(provider='tmux', ref='work:@1.%2')
    """
    head, sep, rest = text.partition(":")
    if sep and rest and head in PROVIDERS and not rest.startswith("@"):
        return PaneAddress(head, rest)
    return PaneAddress(default_provider, text)


@runtime_checkable
class PaneProvider(Protocol):
    """Where panes live. Implementations: :class:`TmuxPanes`, :class:`ITermPanes`."""

    name: str

    def create(self, name: str, *, command: str, cwd: Optional[str] = None) -> PaneAddress:
        """Start a pane named ``name`` running the shell ``command``; return its address."""

    def capture(self, ref: str, *, lines: int = 200) -> str:
        """The last ``lines`` of the pane's text, or "" when it cannot be read."""

    def kill(self, ref: str) -> None:
        """Tear the pane down."""

    def stream_to_file(self, ref: str, path: Path) -> None:
        """Append the pane's output to ``path`` as it appears (may raise
        :class:`PaneUnsupported`)."""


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
        tm.new_session(name, command=command, binary=self.binary)
        return self.address(name)

    def capture(self, ref, *, lines=200) -> str:
        return tm.capture_pane(ref, lines=lines, binary=self.binary)

    def kill(self, ref) -> None:
        tm.kill_session(ref.split(":", 1)[0], binary=self.binary)

    def stream_to_file(self, ref, path) -> None:
        tm.pipe_pane_to_file(ref, path=Path(path), binary=self.binary)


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
    "on run argv\n    set theId to item 1 of argv\n    tell application \"iTerm\"\n"
    + _FIND_SESSION.format(action="                        return contents of theSession")
    + "    end tell\nend run\n"
)

_KILL_SCRIPT = (
    "on run argv\n    set theId to item 1 of argv\n    tell application \"iTerm\"\n"
    + _FIND_SESSION.format(
        action="                        close theSession\n                        return \"closed\""
    )
    + "    end tell\nend run\n"
)

_NOT_FOUND = "iTerm has no session with that id (iTerm restarted, or the tab was closed)"


def osascript_runner(
    *, run=subprocess.run, uid: Optional[int] = None, osascript: str = "osascript"
) -> Runner:
    """A :data:`Runner` that tries ``osascript`` directly, then again through
    ``launchctl asuser <uid>``: an SSH login is not in the GUI's launchd namespace and
    which one is needed cannot be known up front, so it attempts rather than predicts.
    ``run`` is the subprocess seam."""

    def runner(script: str, args: Sequence[str]) -> str:
        uid_ = os.getuid() if uid is None else uid
        direct = [osascript, "-e", script, *args]
        via_gui = ["launchctl", "asuser", str(uid_), *direct]
        errors = []
        for command in (direct, via_gui):
            done = run(command, capture_output=True, text=True)
            if done.returncode == 0:
                return done.stdout.strip()
            errors.append(done.stderr.strip())
        raise RuntimeError(f"osascript failed: {errors[-1] or errors[0]}")

    return runner


class ITermPanes:
    """iTerm2 tabs on a Mac. ``run`` is the AppleScript runner (default:
    :func:`osascript_runner`); ``known_profiles`` optionally lists the profile names
    iTerm has, so a typo is an error before the GUI is touched (a typo otherwise opens
    a Default tab and looks like it worked)."""

    name = "iterm"

    def __init__(
        self,
        *,
        profile: str = DFLT_ITERM_PROFILE,
        run: Optional[Runner] = None,
        known_profiles: Optional[Callable[[], Iterable[str]]] = None,
    ):
        self.profile = profile
        self._run = run or osascript_runner()
        self._known_profiles = known_profiles

    def address(self, ref: str) -> PaneAddress:
        return PaneAddress(self.name, ref)

    def create(self, name, *, command, cwd=None) -> PaneAddress:
        if self._known_profiles is not None:
            known = sorted(self._known_profiles())
            if self.profile not in known:
                raise ValueError(f"unknown iTerm profile {self.profile!r}; known: {known}")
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
        raise ValueError(f"unknown pane provider {name!r}; known: {sorted(PROVIDERS)}") from None
    return factory(**options)
