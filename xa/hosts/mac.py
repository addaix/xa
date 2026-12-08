"""The local machine, when it is a Mac: new sessions open in iTerm2 tabs.

:class:`MacHost` is a :class:`~xa.hosts.local.LocalHost` with another pane provider.
``spawn`` and ``resume`` open a tab, a listed session that runs in a tab carries its
iTerm address (so it can be captured, typed into and closed), and sessions that run in
tmux on the same Mac keep working as on any local host.

An iTerm tab lives as long as iTerm does, unlike a tmux pane. Driving iTerm needs a
GUI login on the Mac, and macOS asks once for Automation permission for the calling
program; over SSH that prompt cannot be shown (see :func:`xa.panes.osascript_runner`).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Iterator, Optional

from xa import claude_cli as ccli
from xa import panes as pn
from xa import tmux as tm
from xa.hosts.local import LocalHost


def iterm_panes(profile: Optional[str] = None) -> pn.ITermPanes:
    """An :class:`~xa.panes.ITermPanes` that refuses a profile name this Mac lacks."""
    return pn.ITermPanes(
        profile=profile or pn.DFLT_ITERM_PROFILE,
        known_profiles=pn.iterm_profile_names,
    )


class MacHost(LocalHost):
    """This Mac, spawning into iTerm2. ``panes`` is the tab provider (default:
    :func:`iterm_panes` with ``profile``); other arguments are :class:`LocalHost`'s."""

    #: ``xa.sessions.kill_session`` stops the claude process rather than closing its tab
    signals_claude = True

    def __init__(
        self,
        name: str = "local",
        *,
        profile: Optional[str] = None,
        panes: Optional[pn.ITermPanes] = None,
        **local_options,
    ) -> None:
        super().__init__(name, **local_options)
        self.panes = panes or iterm_panes(profile)

    def iter_sessions(
        self, *, project_slug: Optional[str] = None, include_live: bool = True
    ) -> Iterator["Session"]:  # noqa: F821 — forward-ref
        sessions = super().iter_sessions(
            project_slug=project_slug, include_live=include_live
        )
        ref_of_pid = None  # asked once, and only if some session needs it
        for session in sessions:
            if (
                session.state == "live"
                and session.live_pid is not None
                and session.pane_address is None
            ):
                if ref_of_pid is None:
                    ref_of_pid = {
                        pid: ref
                        for ref, pids in self.panes.pids_by_ref().items()
                        for pid in pids
                    }
                if ref := ref_of_pid.get(session.live_pid):
                    session = replace(
                        session, pane_provider=self.panes.name, pane_ref=ref
                    )
            yield session

    def spawn(self, name: str, *, cwd: str, **opts) -> ccli.SpawnResult:
        opts.setdefault("panes", self.panes)
        return super().spawn(name, cwd=cwd, **opts)

    def resume(self, claude_session_id: str, *, cwd: str, **opts) -> ccli.SpawnResult:
        opts.setdefault("panes", self.panes)
        return super().resume(claude_session_id, cwd=cwd, **opts)

    def _is_tmux(self, name: str) -> bool:
        return any(t.name == name for t in tm.list_sessions(binary=self.tmux_bin))

    def kill(self, name: str) -> None:
        """Close the tmux session called ``name``, else the iTerm tab with that id."""
        if self._is_tmux(name):
            super().kill(name)
        elif name in self.panes.pids_by_ref():  # asking does not start iTerm
            self.panes.kill(name)
        else:
            raise RuntimeError(f"no tmux session or iTerm tab named {name!r}")

    def capture_pane(self, name: str, *, lines: int = 200) -> str:
        """``name`` as in :meth:`kill`; "" when there is no such pane."""
        if self._is_tmux(name):
            return super().capture_pane(name, lines=lines)
        if name in self.panes.pids_by_ref():
            return self.panes.capture(name, lines=lines)
        return ""
