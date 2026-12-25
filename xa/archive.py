"""Postmortem archive of Claude Code sessions spawned by ``xa``.

Every session that ``xa`` spawns emits ``created`` + ``url_acquired`` events
into an append-only JSONL log and its tmux pane is tee'd to a per-session
file via ``tmux pipe-pane``. When a session disappears from the live list,
``reconcile()`` appends a ``gone`` event with an inferred death time and a
classified reason.

Death-reason taxonomy (most specific wins):

- ``replaced``    — same tmux name, different ``tmux_created_ts`` (the
  original died and got taken over by a new session of the same name).
- ``missing``     — no pane log exists (session predates our logging or
  the log was cleaned up).
- ``interrupted`` — transcript shows the user-interrupt marker AND the
  pane tail shows a clean exit. **Ambiguous**: the same marker fires on
  bridge-WebSocket resets (phone standby, reconnect), not only on human
  ESC. Don't derive user intent from this alone.
- ``oom_killed``  — last tool exited with 137 (SIGKILL) AND the pane log
  tail contains a kernel/shell OOM marker (``Killed``, ``Out of memory``,
  ``MemoryError``). Strongest single signal we can derive without root —
  the kernel's "Killed" message rides through the same tty bash uses to
  print SIGKILL notices, so it ends up in the tee'd pane log.
- ``tool_crash``  — pane tail shows clean exit AND the last tool use
  exited with a non-zero code (and we couldn't promote to ``oom_killed``).
- ``clean_exit``  — pane tail contains ``"Resume this session with:"``.
- ``abrupt``      — killed / crashed / bridge-dropped with no clean-exit
  marker.
"""

from __future__ import annotations

import contextlib
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Container, Iterable, Iterator, Literal, Optional, Union

from xa import claude_fs as cfs
from xa import store as st
from xa import tmux as tm


DeathReason = Literal[
    "clean_exit",
    "abrupt",
    "interrupted",
    "tool_crash",
    "oom_killed",
    "replaced",
    "missing",
]


_CLEAN_EXIT_MARKER = "Resume this session with:"

# Substrings that indicate a SIGKILL caused by the Linux OOM killer.
# Bash prints "Killed" to stderr when one of its children dies on signal 9
# and the kernel's oom-kill announcement reaches the same tty. Python
# allocators raise MemoryError before the kill; we match that too in case
# the host had enough headroom to surface it.
_OOM_PANE_MARKERS = ("Killed", "Out of memory", "MemoryError")


# --------------------------------------------------------------------------- #
# reading events
# --------------------------------------------------------------------------- #


def _is_text(value) -> bool:
    return isinstance(value, str)


def _is_number(value) -> bool:
    """One that a time or a pid can be: not NaN, nor beyond any date."""
    return isinstance(value, (int, float)) and abs(value) < 1e11


#: What each field that is read must be. Of a damaged row, what is not so is left out.
_FIELDS: dict[str, Callable[[object], bool]] = {
    **dict.fromkeys(("id", "event", "name", "cwd", "claude_home", "url"), _is_text),
    **dict.fromkeys(("claude_session_id", "label", "reason"), _is_text),
    **dict.fromkeys(("tmux_session_id", "tmux_program"), _is_text),
    **dict.fromkeys(
        ("ts", "death_ts", "tmux_created_ts", "tmux_server_pid"), _is_number
    ),
    "forensics": lambda value: isinstance(value, dict),
}


def _rows(events: Iterable[dict]) -> Iterator[dict]:
    """The ``events``, each with the fields that can be used: a damaged one must not stop
    what is said of the others.

    >>> list(_rows([{'id': 'a', 'name': ['x'], 'ts': 1.5}]))
    [{'id': 'a', 'ts': 1.5}]
    """
    for ev in events:
        yield {k: v for k, v in ev.items() if k not in _FIELDS or _FIELDS[k](v)}


# --------------------------------------------------------------------------- #
# event emission
# --------------------------------------------------------------------------- #


def append_created(
    events: st.JsonLinesStore,
    *,
    id: str,
    name: str,
    cwd: str,
    claude_bin: str,
    tmux_created_ts: Optional[int] = None,
    pane_log: Optional[str] = None,
    resumed_from: Optional[str] = None,
    resumed_claude_session_id: Optional[str] = None,
    tmux_server_pid: Optional[int] = None,
    tmux_session_id: Optional[str] = None,
    tmux_program: Optional[str] = None,
    claude_home: Union[str, Path, None] = None,
) -> None:
    """Record a session that started. ``tmux_server_pid`` and ``tmux_session_id`` say which
    one it is (:class:`xa.tmux.TmuxSession`), whatever it is called later;
    ``tmux_program`` is the name of that server's process. ``claude_home`` is the home of
    the account it runs under, where its transcript is."""
    ev: dict = {
        "ts": time.time(),
        "event": "created",
        "id": id,
        "name": name,
        "cwd": cwd,
        "claude_bin": claude_bin,
    }
    if tmux_created_ts is not None:
        ev["tmux_created_ts"] = tmux_created_ts
    if tmux_server_pid and tmux_session_id:
        ev["tmux_server_pid"] = tmux_server_pid
        ev["tmux_session_id"] = tmux_session_id
        if tmux_program:
            ev["tmux_program"] = tmux_program
    if claude_home is not None:
        ev["claude_home"] = str(Path(claude_home).expanduser().resolve())
    if pane_log is not None:
        ev["pane_log"] = pane_log
    if resumed_from is not None:
        ev["resumed_from"] = resumed_from
    if resumed_claude_session_id is not None:
        ev["resumed_claude_session_id"] = resumed_claude_session_id
    events.append(ev)


def append_url_acquired(
    events: st.JsonLinesStore,
    *,
    id: str,
    name: str,
    url: Optional[str] = None,
    claude_session_id: Optional[str] = None,
    claude_pid: Optional[int] = None,
) -> None:
    ev: dict = {
        "ts": time.time(),
        "event": "url_acquired",
        "id": id,
        "name": name,
    }
    if url:
        ev["url"] = url
    if claude_session_id:
        ev["claude_session_id"] = claude_session_id
    if claude_pid is not None:
        ev["claude_pid"] = claude_pid
    events.append(ev)


def append_gone(
    events: st.JsonLinesStore,
    *,
    id: str,
    name: str,
    reason: DeathReason,
    death_ts: Optional[float] = None,
    forensics: Optional[dict] = None,
) -> None:
    ev: dict = {
        "ts": time.time(),
        "event": "gone",
        "id": id,
        "name": name,
        "reason": reason,
    }
    if death_ts is not None:
        ev["death_ts"] = death_ts
    if forensics:
        ev["forensics"] = forensics
    events.append(ev)


def append_renamed(
    events: st.JsonLinesStore, *, id: str, old_name: str, name: str
) -> None:
    """Record that a live session's tmux name is now ``name``."""
    events.append(
        {
            "ts": time.time(),
            "event": "renamed",
            "id": id,
            "old_name": old_name,
            "name": name,
        }
    )


def append_label(events: st.JsonLinesStore, *, id: str, label: Optional[str]) -> None:
    """Set or clear a user-supplied display label for a session.

    ``id`` can be an archive id, a ``claude_session_id``, or the tmux name
    of a running session that xa started: the label is then that session's,
    not of a later one with that name. Empty-string or ``None`` label clears
    any prior label.
    """
    events.append(
        {
            "ts": time.time(),
            "event": "labeled",
            "id": id,
            "label": label or "",
        }
    )


def append_hidden(events: st.JsonLinesStore, *, id: str, hidden: bool) -> None:
    """Mark an archived session as hidden (or un-hide it)."""
    events.append(
        {
            "ts": time.time(),
            "event": "hidden",
            "id": id,
            "hidden": bool(hidden),
        }
    )


# --------------------------------------------------------------------------- #
# death inference
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PaneInspection:
    """Read-once view of a pane log tail used by death classification."""

    death_ts: Optional[float]
    kind: Literal["clean_exit", "abrupt", "missing", "unknown"]
    oom_markers: tuple[str, ...]  # which _OOM_PANE_MARKERS were found
    tail: str  # the decoded tail (may be empty)


def _inspect_pane(panes: st.FileStore, sid: str) -> PaneInspection:
    """Read the pane tail once and extract every signal we use downstream."""
    if sid not in panes:
        return PaneInspection(death_ts=None, kind="missing", oom_markers=(), tail="")
    mtime = panes.mtime(sid)
    try:
        tail = panes[sid][-4096:].decode("utf-8", errors="replace")
    except KeyError:
        return PaneInspection(death_ts=mtime, kind="unknown", oom_markers=(), tail="")
    kind: Literal["clean_exit", "abrupt"] = (
        "clean_exit" if _CLEAN_EXIT_MARKER in tail else "abrupt"
    )
    oom = tuple(m for m in _OOM_PANE_MARKERS if m in tail)
    return PaneInspection(death_ts=mtime, kind=kind, oom_markers=oom, tail=tail)


# Back-compat shim — older callers (and tests) used the simpler 2-tuple form.
def _infer_pane_death(
    panes: st.FileStore, sid: str
) -> tuple[Optional[float], Literal["clean_exit", "abrupt", "missing", "unknown"]]:
    insp = _inspect_pane(panes, sid)
    return insp.death_ts, insp.kind


def classify_death(
    pane_kind: Literal["clean_exit", "abrupt", "missing", "unknown"],
    *,
    replaced: bool = False,
    forensics: Optional[cfs.TranscriptForensics] = None,
    oom_markers: tuple[str, ...] = (),
) -> DeathReason:
    """Pick the most specific death reason from available signals.

    ``oom_markers`` is the tuple of OOM-shaped strings observed in the
    pane tail (see ``_OOM_PANE_MARKERS``). When the last tool exited
    with 137 and at least one marker is present, we promote the verdict
    to ``oom_killed`` — that pair is the strongest single signal we can
    get without reading kernel logs (which would need root and is not
    portable).
    """
    if replaced:
        return "replaced"
    if pane_kind == "missing":
        return "missing"
    last_exit = forensics.last_tool_exit_code if forensics is not None else None
    if last_exit == 137 and oom_markers:
        return "oom_killed"
    if pane_kind == "clean_exit":
        if forensics is not None and forensics.user_interrupted:
            return "interrupted"
        if last_exit not in (None, 0):
            return "tool_crash"
        return "clean_exit"
    return "abrupt"


# --------------------------------------------------------------------------- #
# diagnosis (human-readable hints from the same signals classify_death uses)
# --------------------------------------------------------------------------- #


def synthesize_diagnosis(
    *,
    state: Literal["live", "archived", "transcript_only"],
    reason: Optional[DeathReason] = None,
    forensics: Optional[cfs.TranscriptForensics] = None,
    oom_markers: tuple[str, ...] = (),
) -> str:
    """One-paragraph plain-English hint about what likely happened.

    Designed to be useful to both a human reading the UI and an LLM agent
    deciding whether to retry or escalate. The hint surfaces the actionable
    bit (e.g., "add swap", "re-run with --resume") rather than just naming
    the verdict — the structured fields next to it already do that.
    """
    if state == "live":
        return "Session is currently live. No postmortem to render."

    last_exit = forensics.last_tool_exit_code if forensics else None
    last_tool = forensics.last_tool_name if forensics else None
    last_cmd = forensics.last_tool_command if forensics else None
    user_marker = bool(forensics and forensics.user_interrupted)

    # Exit code 137 = SIGKILL. On a Linux server with Claude Code's tool
    # subtree, the dominant cause is the kernel OOM killer (other causes:
    # manual `kill -9`, container OOM cgroup, OS shutdown). When the pane
    # also shows "Killed" / "Out of memory", confidence is very high
    # (oom_killed). When it doesn't — usually because the kill hit a deep
    # grandchild and the kernel message went to dmesg, not the tty — we
    # still surface the likelihood since 137 alone is suggestive.
    sigkill = last_exit == 137
    pane_oom = bool(oom_markers)

    if reason == "oom_killed" or (sigkill and pane_oom):
        markers = ", ".join(repr(m) for m in oom_markers) or "none"
        cmd_part = f" while running `{last_cmd}`" if last_cmd else ""
        return (
            f"Last tool ({last_tool or 'unknown'}) exited 137{cmd_part} and the "
            f"pane log contains OOM-shaped markers ({markers}). Almost certainly "
            f"the Linux OOM killer. Mitigations: add swap, lower the process's "
            f"peak memory (stream instead of buffering), or split the work into "
            f"smaller batches. Resume after fixing the root cause — re-running "
            f"the same command on the same host will OOM again."
        )

    def _sigkill_caveat() -> str:
        return (
            " Exit 137 is SIGKILL — on a Linux host the dominant cause is the "
            "kernel OOM killer (the OOM message goes to dmesg, not the tty, so "
            "the pane log alone may not show it). Check `journalctl -k --since` "
            "around the death time and `free -h` for headroom; if confirmed, "
            "add swap or lower the process's peak memory before resuming."
        )

    if reason == "interrupted":
        cmd_part = f" while running `{last_cmd}`" if last_cmd else ""
        base = (
            f"Claude's tool runner emitted the user-interrupt marker"
            f"{cmd_part}. This marker is ambiguous: it fires on a real ESC, on "
            f"phone-standby/bridge resets, and on remote-stop. If no human input "
            f"is in the transcript leading up to it, blame infrastructure "
            f"(bridge WebSocket reset) rather than the user."
        )
        return base + _sigkill_caveat() if sigkill else base

    if reason == "tool_crash":
        cmd_part = f" `{last_cmd}`" if last_cmd else ""
        base = (
            f"Last tool ({last_tool or 'unknown'}){cmd_part} exited "
            f"{last_exit}. Pane closed cleanly afterwards, so claude itself shut "
            f"down rather than the orchestrator killing it. Open the transcript "
            f"to see the tool result."
        )
        return base + _sigkill_caveat() if sigkill else base

    if reason == "clean_exit":
        return (
            "Session exited cleanly (claude printed its 'Resume this session "
            "with:' marker). Safe to resume from this transcript."
        )

    if reason == "abrupt":
        hint = (
            "Session disappeared without a clean-exit marker. Common causes: "
            "tmux pane killed, the host rebooted, or claude crashed."
        )
        if user_marker:
            hint += (
                " The transcript also contains an interrupt marker — "
                "may have been a bridge reset cascading into a kill."
            )
        return hint

    if reason == "replaced":
        return (
            "A new tmux session took over this name. The original is gone; "
            "this archive entry is its postmortem."
        )

    if reason == "missing":
        return (
            "No pane log exists for this session — predates xa's logging or "
            "the log was cleaned up. We can still resume from the transcript."
        )

    return "No classified reason available; inspect the pane log and transcript."


# --------------------------------------------------------------------------- #
# reconcile
# --------------------------------------------------------------------------- #


def _index_alive(
    events: st.JsonLinesStore,
) -> dict[str, dict]:
    """Fold event stream into ``{id: {name, old_names, cwd, tmux_created_ts,
    tmux_server_pid, tmux_session_id, tmux_program, claude_home, claude_session_id}}`` for
    sessions that have a ``created`` event but no ``gone`` event yet.
    """
    alive: dict[str, dict] = {}
    for ev in _rows(events):
        _fold_alive(alive, ev)
    return alive


def _fold_alive(alive: dict[str, dict], ev: dict) -> None:
    """Bring ``alive`` (:func:`_index_alive`) up to date with the next event."""
    sid = ev.get("id")
    if not sid:
        return
    kind = ev.get("event")
    if kind == "created":
        server, session = ev.get("tmux_server_pid"), ev.get("tmux_session_id")
        server = server if type(server) is int and server > 0 else None
        session = session if session and re.fullmatch(r"\$\d+", session) else None
        alive[sid] = {
            "name": ev.get("name") or "",
            "old_names": (),
            "cwd": ev.get("cwd"),
            "tmux_created_ts": ev.get("tmux_created_ts"),
            "tmux_server_pid": server,
            # one server's id says nothing without that server; xa writes both or neither
            "tmux_session_id": server and session,
            "server_lost": not server
            and any(ev.get(k) for k in ("tmux_server_pid", "tmux_session_id")),
            "tmux_program": ev.get("tmux_program"),
            "claude_home": ev.get("claude_home"),
        }
    elif kind == "url_acquired":
        if sid in alive and ev.get("claude_session_id"):
            alive[sid]["claude_session_id"] = ev["claude_session_id"]
    elif kind == "renamed":
        if sid in alive and ev.get("name"):
            was = alive[sid]
            was["old_names"] = (*was["old_names"], was["name"])
            was["name"] = ev["name"]
    elif kind == "gone":
        alive.pop(sid, None)


def _same(meta: dict, live: tm.TmuxSession) -> bool:
    """Is ``live`` the archived session ``meta``?

    By tmux's own ids when both have them. An event without them (an older xa, or a tmux
    that did not answer when the session started) is matched by name, as given or as tmux
    may write it, and creation time, or by the name alone when it has no time. A rename is
    written before it is made, so until then, or if it failed, the session answers to an
    old name.
    """
    created = meta.get("tmux_created_ts")
    if meta["tmux_session_id"] and live.session_id:
        # after a reboot another server may have the pid, and it numbers from $0 again
        return (meta["tmux_server_pid"], meta["tmux_session_id"]) == (
            live.server_pid,
            live.session_id,
        ) and created in (None, live.created)
    if live.name in tm.names_for(meta["name"]):
        return created is None or abs(int(live.created) - int(created)) <= 2
    old_names = (n for old in meta["old_names"] for n in tm.names_for(old))
    return live.name in old_names and created in (None, live.created)


def _held(alive: Iterable[dict], live: Iterable[tm.TmuxSession]) -> set:
    """Those of the ``live`` sessions that an archived one is by tmux's own ids: one that
    has only a name is another. Its time must be known too, since after a reboot the ids of
    a record without one may be those of another session. A record of a name alone does not
    say its server: beside a holder of that name on the one asked, it counts as over."""
    known = [m for m in alive if m["tmux_session_id"] and m["tmux_created_ts"]]
    return {s for s in live if s.session_id and any(_same(m, s) for m in known)}


def _by_name_alone(meta: dict) -> bool:
    return not meta["tmux_session_id"] and meta["tmux_created_ts"] is None


def _server_runs(pid: int, *, program: str = "tmux") -> bool:
    """Whether the tmux server ``pid`` still runs: another program may have its pid now.
    ``program`` is the name it had, when that is not one with "tmux" in it."""
    if os.name != "nt":  # there is no tmux there, and signal 0 is not a question
        try:
            os.kill(int(pid), 0)
        except ProcessLookupError:
            return False
        except (OSError, ValueError, OverflowError):
            pass  # it is there, or that cannot be told
    name = cfs.process_name(int(pid))
    return not name or "tmux" in name or name == program


def _is_over(
    meta: dict,
    live: list[tm.TmuxSession],
    *,
    asked: set[int],
    held: Container[tm.TmuxSession] = (),
) -> bool:
    """Whether the archived session ``meta`` has ended, given the ``live`` ones of the tmux
    server that was ``asked`` (its pid; empty when that is not known). A session of another
    server ends with that server: this one cannot say anything of it. One with nothing but
    a name is none of those ``held`` (:func:`_held`)."""
    if _by_name_alone(meta):
        live = [s for s in live if s not in held]
    if any(_same(meta, s) for s in live):
        return False
    server = meta["tmux_server_pid"]
    if meta["server_lost"]:  # it may live on another server than the one asked
        return False
    if not server or (server in asked and meta["tmux_session_id"]):
        return True
    # without the id it had there, it may live on under a name it was given since
    recorded = {"program": meta["tmux_program"]} if meta["tmux_program"] else {}
    return not _server_runs(server, **recorded)


def ids_of_live(events: st.JsonLinesStore, session: tm.TmuxSession) -> list[str]:
    """Archive ids of the live tmux ``session`` (none when xa did not start it)."""
    alive = _index_alive(events)
    held = _held(alive.values(), [session])
    return [
        sid
        for sid, m in alive.items()
        if _same(m, session) and not (held and _by_name_alone(m))
    ]


def limit_pane_logs(
    events: st.JsonLinesStore, panes: st.FileStore, *, limit: Optional[int] = None
) -> None:
    """Keep the end of each running session's pane log that has grown past ``limit``
    (default :data:`xa.store.PANE_LOG_LIMIT`). The log of a session that has been written
    off is not touched again."""
    limit = st.PANE_LOG_LIMIT if limit is None else limit
    for sid in _index_alive(events):
        with contextlib.suppress(OSError):
            if panes.size(sid) > limit > 0:
                panes.keep_end(sid, limit=limit)


def reconcile(
    events: st.JsonLinesStore,
    panes: st.FileStore,
    live_sessions: Union[
        Iterable[tm.TmuxSession], Callable[[], Optional[Iterable[tm.TmuxSession]]]
    ],
    *,
    claude_home: Path = cfs.DEFAULT_CLAUDE_HOME,
    empty_server_pid: Callable[[], Optional[int]] = tm.empty_server_pid,
) -> list[dict]:
    """Emit ``gone`` events for archived sessions missing from ``live_sessions``.

    Returns the list of freshly-emitted events (handy for tests). Idempotent:
    calling twice with the same live list produces no new events the
    second time.

    ``live_sessions`` is best given as the function that asks (:func:`xa.tmux.known_sessions`):
    it is called after the log is read, so a session started in between is not missing
    from an older list, and its ``None`` (tmux did not answer) writes nothing, since a
    ``gone`` event is never taken back. A session of another tmux server than the one
    asked is gone only once that server is. An empty list does not name its server, so
    ``empty_server_pid`` asks for one that says it has no session.

    A session's transcript is read in the home it was recorded with; ``claude_home`` is for
    one whose event names none.

    The pane logs of the sessions that ran until now are kept to their limit too
    (:func:`limit_pane_logs`).
    """
    limit_pane_logs(events, panes)
    alive_by_id = _index_alive(events)
    if callable(live_sessions):
        live_sessions = live_sessions()
        if live_sessions is None:
            return []
    live = list(live_sessions)
    live_names = {s.name for s in live}
    asked = {s.server_pid for s in live if s.server_pid}
    if not live and any(m["tmux_server_pid"] for m in alive_by_id.values()):
        asked = {empty_server_pid()} - {None}
    emitted: list[dict] = []

    held = _held(alive_by_id.values(), live)
    suspects = {
        sid: m
        for sid, m in alive_by_id.items()
        if _is_over(m, live, asked=asked, held=held)
    }
    if suspects:  # one may have been renamed, or written off, while tmux answered
        now = _index_alive(events)
        held = _held(now.values(), live)
        suspects = {
            sid: now[sid]
            for sid in suspects
            if sid in now and _is_over(now[sid], live, asked=asked, held=held)
        }

    for sid, meta in suspects.items():
        name = meta["name"]
        # A session is "gone" if (a) no tmux session with that name exists,
        # or (b) a tmux session with that name exists but was created at a
        # different timestamp (the original died and got replaced).
        replaced = name in live_names

        insp = _inspect_pane(panes, sid)
        death_ts, pane_kind = insp.death_ts, insp.kind

        forensics: Optional[cfs.TranscriptForensics] = None
        cwd = meta.get("cwd")
        cs_id = meta.get("claude_session_id")
        if cwd and cs_id:
            home = Path(meta["claude_home"] or claude_home)
            path = cfs.transcript_path(cwd, cs_id, claude_home=home)
            if path is not None:
                try:
                    forensics = cfs.transcript_forensics(path)
                except OSError:
                    forensics = None

        reason = classify_death(
            pane_kind,
            replaced=replaced,
            forensics=forensics,
            oom_markers=insp.oom_markers,
        )

        forensics_summary: Optional[dict] = None
        if (
            forensics is not None
            and any(
                [
                    forensics.last_tool_name,
                    forensics.last_tool_exit_code is not None,
                    forensics.user_interrupted,
                ]
            )
            or insp.oom_markers
        ):
            forensics_summary = {
                "last_tool_name": forensics.last_tool_name if forensics else None,
                "last_tool_command": forensics.last_tool_command if forensics else None,
                "last_tool_exit_code": (
                    forensics.last_tool_exit_code if forensics else None
                ),
                "user_interrupted": (
                    forensics.user_interrupted if forensics else False
                ),
            }
            if insp.oom_markers:
                forensics_summary["oom_signals"] = list(insp.oom_markers)

        append_gone(
            events,
            id=sid,
            name=name,
            reason=reason,
            death_ts=death_ts,
            forensics=forensics_summary,
        )
        emitted.append(
            {"id": sid, "name": name, "reason": reason, "death_ts": death_ts}
        )
    return emitted


# --------------------------------------------------------------------------- #
# records (reduce events into per-session summaries)
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ArchiveRecord:
    id: str
    name: Optional[str]
    cwd: Optional[str]
    created: Optional[float]
    url: Optional[str]
    gone: Optional[float]
    gone_detected: Optional[float]
    gone_reason: Optional[DeathReason]
    pane_log_bytes: int
    claude_session_id: Optional[str]
    forensics: Optional[dict]
    label: Optional[str] = None  # user-set display label overlay
    hidden: bool = False  # user-set "hide from default view"
    claude_home: Optional[str] = None  # the home of the account it ran under


#: Events about how a session is shown, whose id may be another key than an archive id.
_OVERLAY_EVENTS = ("labeled", "hidden")

#: The most seconds between two events that one request wrote.
_ONE_REQUEST = 1.0


def _repeats(previous: dict, ev: dict) -> bool:
    """Whether ``ev`` gives the label that ``previous``, the event before it, gave to
    another id in the same request."""
    return (
        previous.get("event") == ev.get("event") == "labeled"
        and previous.get("id") != ev.get("id")
        and previous.get("label") == ev.get("label")
        and all(isinstance(e.get("ts"), (int, float)) for e in (previous, ev))
        and abs(ev["ts"] - previous["ts"]) <= _ONE_REQUEST
    )


def overlays(events: st.JsonLinesStore) -> dict[str, dict]:
    """Fold ``labeled`` / ``hidden`` events into ``{id: {label, hidden}}``.

    Later events win. Useful when rendering live sessions too — callers
    look up by the archive id or the claude_session_id and apply the
    overlay if present. An event whose id is a tmux name counts for the
    session that had that name when it was written, unless it only repeats
    the label given just before: up to 0.1.47 xa wrote each label under the
    session's ids and then under its old tmux name. A label is of the
    whole conversation: set by any of its ids, it is found under each.
    Do not look up a tmux name: the next session may have it.
    """
    changes: list[tuple[str, dict]] = []
    claude_ids: dict[str, str] = {}
    alive: dict[str, dict] = {}
    before: dict = {}
    for ev in _rows(events):
        _fold_alive(alive, ev)
        previous, before = before, ev
        kind = ev.get("event")
        sid = ev.get("id")
        if not sid:
            continue
        if kind == "url_acquired" and ev.get("claude_session_id"):
            claude_ids[sid] = ev["claude_session_id"]
        if kind in _OVERLAY_EVENTS:
            named = next((a for a in reversed(alive) if alive[a]["name"] == sid), None)
            # the copy follows a label under a session's id, never one under a name
            by_name = any(m["name"] == previous.get("id") for m in alive.values())
            if named and not by_name and _repeats(previous, ev):
                continue
            changes.append((named or sid, ev))
    out: dict[str, dict] = {}
    for key, ev in changes:
        if ev["event"] == "hidden":
            out.setdefault(key, {})["hidden"] = bool(ev.get("hidden"))
        else:
            key = claude_ids.get(key, key)
            out.setdefault(key, {})["label"] = ev.get("label") or None
    for archive_id, claude_id in claude_ids.items():
        if "label" in out.get(claude_id, {}):
            out.setdefault(archive_id, {})["label"] = out[claude_id]["label"]
    return out


def records(events: st.JsonLinesStore, panes: st.FileStore) -> list[ArchiveRecord]:
    """Return per-session summaries, newest-first (by creation time)."""
    by_id: dict[str, dict] = {}
    for ev in _rows(events):
        sid = ev.get("id")
        if not sid or ev.get("event") in _OVERLAY_EVENTS:  # may be of no record here
            continue
        rec = by_id.setdefault(
            sid,
            {
                "id": sid,
                "name": None,
                "cwd": None,
                "created": None,
                "url": None,
                "gone": None,
                "gone_detected": None,
                "gone_reason": None,
                "claude_session_id": None,
                "forensics": None,
                "claude_home": None,
            },
        )
        kind = ev.get("event")
        if kind == "created":
            rec["name"] = ev.get("name")
            rec["cwd"] = ev.get("cwd")
            rec["created"] = ev.get("ts")
            rec["claude_home"] = ev.get("claude_home")
        elif kind == "renamed":
            rec["name"] = ev.get("name") or rec["name"]
        elif kind == "url_acquired":
            if ev.get("url"):
                rec["url"] = ev.get("url")
            if ev.get("claude_session_id"):
                rec["claude_session_id"] = ev["claude_session_id"]
        elif kind == "gone":
            # Prefer inferred death time over reconcile-run time.
            rec["gone"] = ev.get("death_ts") or ev.get("ts")
            rec["gone_detected"] = ev.get("ts")
            rec["gone_reason"] = ev.get("reason")
            if ev.get("forensics"):
                rec["forensics"] = ev["forensics"]

    overlay = overlays(events)

    out: list[ArchiveRecord] = []
    for rec in by_id.values():
        ov = overlay.get(rec["id"], {})
        # Also by claude_session_id — so overlays set on a transcript id
        # follow the session into its archive record.
        if rec["claude_session_id"] and rec["claude_session_id"] in overlay:
            ov = {**overlay[rec["claude_session_id"]], **ov}
        out.append(
            ArchiveRecord(
                id=rec["id"],
                name=rec["name"],
                cwd=rec["cwd"],
                created=rec["created"],
                url=rec["url"],
                gone=rec["gone"],
                gone_detected=rec["gone_detected"],
                gone_reason=rec["gone_reason"],
                pane_log_bytes=panes.size(rec["id"]),
                claude_session_id=rec["claude_session_id"],
                forensics=rec["forensics"],
                label=ov.get("label"),
                hidden=bool(ov.get("hidden", False)),
                claude_home=rec["claude_home"],
            )
        )
    out.sort(key=lambda r: r.created or 0, reverse=True)
    return out
