"""The unified ``Session`` domain model and multi-host discovery.

This layer is the single thing CLI / HTTP / UI renderers iterate over.
Discovery and actions are delegated to :mod:`xa.hosts`; this module
composes them into a host-agnostic API.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Iterable, Iterator, Literal, Mapping, Optional

from xa import claude_cli as ccli
from xa import claude_env as cenv
from xa import claude_fs as cfs
from xa.panes import DFLT_PROVIDER, PaneAddress, pane_provider


SessionState = Literal["live", "archived", "transcript_only"]

#: How much of a session id the tables show, and so what a person types back.
SHORT_ID_CHARS = 8


@dataclass(frozen=True)
class Session:
    """Canonical session record — valid across hosts and states.

    Fields that don't apply to a given state are ``None``. Discovery
    functions return fresh instances; callers should treat it as
    immutable.
    """

    # identity
    id: str
    claude_session_id: Optional[str]
    bridge_session_id: Optional[str]
    # location
    host: str
    cwd: Optional[str]
    project_slug: str
    # status
    state: SessionState
    live_pid: Optional[int]
    tmux_name: Optional[str]
    # content
    name: Optional[str]
    summary: Optional[str]
    first_user_message: Optional[str]
    turn_count: int
    forked_from: Optional[str]
    # times
    created: Optional[float]
    modified: Optional[float]
    # derived
    url: Optional[str]
    url_source: Optional[Literal["session_file", "pane_capture"]]
    # provenance
    transcript_path: Optional[Path]
    # A live session old enough to have completed a turn but with no
    # transcript on disk — almost certainly wedged on a startup-time
    # TUI prompt (/login, workspace-trust, /remote-control submenu,
    # permission dialog, …). Purely structural — no TUI text matching.
    # Only meaningful when ``state=="live"``.
    pre_first_turn: bool = False
    # Adverse TUI state classified from the pane of a live, *bridgeless*
    # session (``login_required``, ``trust_prompt``, …) plus a human
    # fix-it hint. ``None`` for healthy / non-live / bridged sessions.
    attention: Optional[str] = None
    attention_hint: Optional[str] = None
    # Full tmux pane ref ("session:@window.%pane") of the claude pane,
    # from the ephemeral session file. ``tmux_name`` targets the session
    # (kill, attach hints); this targets the exact pane (capture,
    # send-keys) — a bare session name resolves to the *active* pane,
    # which may be a different window in a shared workspace.
    tmux_pane: Optional[str] = None
    # (Both hold tmux's id, ``$3``, for a session whose name no target can say, as one
    # with a ``:``: see :func:`xa.tmux.ref_of`.)
    # Provider-neutral address of the session's terminal pane (see
    # :mod:`xa.panes`): the provider ("tmux", "iterm") and its own reference
    # (a tmux pane ref, an iTerm session id). ``tmux_name`` / ``tmux_pane`` stay
    # filled for tmux sessions (old servers and files only have those): read the
    # address through :attr:`pane_address`, which falls back to them.
    pane_provider: Optional[str] = None
    pane_ref: Optional[str] = None

    @property
    def pane_address(self) -> Optional[PaneAddress]:
        """Where this session's pane is, or ``None`` (a session with no terminal)."""
        if self.pane_ref:
            return PaneAddress(self.pane_provider or DFLT_PROVIDER, self.pane_ref)
        ref = self.tmux_pane or self.tmux_name
        return PaneAddress(DFLT_PROVIDER, ref) if ref else None


def with_pane_fields(session: Session) -> Session:
    """The session with ``pane_provider`` / ``pane_ref`` filled from ``tmux_pane`` / ``tmux_name`` when absent.

    The *migrate* step of the pane-address change (#19): rows from an older server or an
    older session file carry only the tmux-shaped fields, and a host that builds a session
    from tmux facts (ssh) may not fill the new ones. Idempotent; a session that already has
    ``pane_ref``, or no terminal at all, is returned as it is.
    """
    if session.pane_ref:
        return session
    address = session.pane_address
    if address is None:
        return session
    return replace(session, pane_provider=address.provider, pane_ref=address.ref)


def _session_from_transcript_meta(
    meta: cfs.TranscriptMeta, *, host: str = "local"
) -> Session:
    """Build a transcript-only ``Session`` from a parsed transcript."""
    return Session(
        id=meta.session_id or meta.path.stem,
        claude_session_id=meta.session_id or meta.path.stem,
        bridge_session_id=None,
        host=host,
        cwd=meta.cwd,
        project_slug=meta.project_slug,
        state="transcript_only",
        live_pid=None,
        tmux_name=None,
        name=meta.custom_title,
        summary=meta.summary,
        first_user_message=meta.first_user_message,
        turn_count=meta.turn_count,
        forked_from=meta.forked_from,
        created=meta.created,
        modified=meta.modified,
        url=None,
        url_source=None,
        transcript_path=meta.path,
    )


# --------------------------------------------------------------------------- #
# multi-host discovery
# --------------------------------------------------------------------------- #


def _default_hosts() -> dict[str, "Host"]:  # noqa: F821
    # Local import — avoid the sessions ↔ hosts cycle at module load.
    from xa.hosts import default_hosts

    return default_hosts()


def list_sessions(
    *,
    hosts: Optional[Iterable] = None,
    project: Optional[str] = None,
    include_forks: bool = True,
    include_live: bool = True,
    state: Optional[SessionState] = None,
    limit: Optional[int] = None,
    # Legacy shortcut for the single-local-host path used by tests.
    claude_home: Optional[Path] = None,
    tmux_bin: Optional[str] = None,
) -> list[Session]:
    """Return sessions sorted by recency (live first, then newest-modified).

    When ``hosts`` is ``None`` we default to a single :class:`LocalHost`.
    If ``claude_home`` or ``tmux_bin`` are given, they're forwarded into
    that default :class:`LocalHost` — handy for fixture-based tests.

    Filters:

    - ``project`` — substring match against ``cwd`` (case-insensitive)
    - ``include_forks=False`` — drop sessions with a ``forked_from``
    - ``include_live=False`` — skip live discovery (per host)
    - ``state`` — one of ``"live"`` / ``"archived"`` / ``"transcript_only"``
    """
    if hosts is None:
        if claude_home is not None or tmux_bin is not None:
            from xa.hosts import LocalHost

            kwargs: dict = {}
            if claude_home is not None:
                kwargs["claude_home"] = claude_home
            if tmux_bin is not None:
                kwargs["tmux_bin"] = tmux_bin
            hosts = [LocalHost(**kwargs)]
        else:
            hosts = list(_default_hosts().values())

    rows: list[Session] = []
    for h in hosts:
        for s in h.iter_sessions(include_live=include_live):
            rows.append(
                with_pane_fields(s)
            )  # migrate: every consumer reads the pane fields

    if project is not None:
        needle = project.lower()
        rows = [s for s in rows if s.cwd and needle in s.cwd.lower()]
    if not include_forks:
        rows = [s for s in rows if s.forked_from is None]
    if state is not None:
        rows = [s for s in rows if s.state == state]

    def _recency(s: Session) -> float:
        base = 2e10 if s.state == "live" else 0.0
        return base + (s.modified or s.created or 0.0)

    rows.sort(key=_recency, reverse=True)
    if limit is not None:
        rows = rows[:limit]
    return rows


def iter_local_sessions(
    *,
    claude_home: Path = cfs.DEFAULT_CLAUDE_HOME,
    project_slug: Optional[str] = None,
    include_live: bool = True,
    tmux_bin: Optional[str] = None,
) -> Iterator[Session]:
    """Legacy local-only iterator.

    Retained for backward compatibility and because some tests construct
    sessions directly from a fake ``~/.claude/``. Wraps a fresh
    :class:`LocalHost`.
    """
    from xa.hosts import LocalHost

    kwargs: dict = {"claude_home": claude_home}
    if tmux_bin is not None:
        kwargs["tmux_bin"] = tmux_bin
    yield from LocalHost(**kwargs).iter_sessions(
        project_slug=project_slug, include_live=include_live
    )


# --------------------------------------------------------------------------- #
# lookup + actions
# --------------------------------------------------------------------------- #


class AmbiguousSession(LookupError):
    """The start of an id that several sessions have."""


def get_session(
    session_id: str,
    *,
    hosts: Optional[Iterable] = None,
    claude_home: Optional[Path] = None,
    listed: Optional[dict] = None,
) -> Optional[Session]:
    """Find one session by full ID or unique prefix.

    Raises :class:`AmbiguousSession` (a ``LookupError``) if several have the prefix.
    ``listed`` keeps what the ``hosts`` answered: give one dict to several searches and
    the same hosts are listed once.
    """
    if listed is None:
        rows = list_sessions(hosts=hosts, claude_home=claude_home, limit=None)
    else:
        hosts = hosts if hosts is None else list(hosts)
        key = _asked(hosts)
        if key not in listed:
            listed[key] = list_sessions(
                hosts=hosts, claude_home=claude_home, limit=None
            )
        rows = listed[key]
    exact = [s for s in rows if s.id == session_id]
    if exact:
        return exact[0]
    prefix = [s for s in rows if s.id.startswith(session_id)]
    if not prefix:
        return None
    if len({s.id for s in prefix}) > 1:  # one session may have several transcripts
        names = ", ".join(s.id[:12] for s in prefix[:5])
        more = "" if len(prefix) <= 5 else f" (+{len(prefix) - 5} more)"
        raise AmbiguousSession(
            f"Ambiguous session id '{session_id}' matches: {names}{more}"
        )
    return prefix[0]


def _asked(hosts: Optional[list]) -> Optional[tuple[int, ...]]:
    """What the listing of ``hosts`` is kept under in one command, which holds them."""
    return hosts if hosts is None else tuple(map(id, hosts))


def is_local_host(host) -> bool:
    """Whether ``host`` is this machine."""
    return getattr(host, "kind", None) == "local"


def find_session(
    session_id: str,
    hosts: Mapping[str, object],
    *,
    live: bool = False,
    listed: Optional[dict] = None,
    warn: Callable[[str], object] = lambda message: None,
) -> Optional[Session]:
    """The session of ``hosts`` with this id, or whose id alone starts so.

    This machine is looked at first, and a match there of at least the characters the
    tables show (:data:`SHORT_ID_CHARS`) is the answer: another machine may take a minute,
    or be off. A shorter start is compared with every host's sessions. With ``live``, one
    that has ended here is looked for on the others. ``warn`` is told of a host that cannot
    be asked; what is known of it is its last copy, if any. When this machine has none, a
    live one goes first. ``LookupError`` when several sessions fit, or when (``live``) one
    runs on several hosts as different processes.

    ``listed`` keeps what each host answered: give one dict to the searches of one command,
    and each host is asked, and warned of, once.
    """
    listed = {} if listed is None else listed

    here = [h for h in hosts.values() if is_local_host(h)]
    s = get_session(session_id, hosts=here, listed=listed) if here else None
    enough = len(session_id) >= SHORT_ID_CHARS
    if s is not None and enough and (s.state == "live" or not live):
        return s
    found = [s] if s is not None else []
    ambiguous = None
    for host in hosts.values():
        if is_local_host(host):
            continue
        first = _asked([host]) not in listed
        try:
            s = get_session(session_id, hosts=[host], listed=listed)
        except AmbiguousSession as e:  # another host may have one of that very id
            ambiguous, s = ambiguous or e, None
        except Exception as e:  # whatever another machine answers
            listed[_asked([host])] = []
            warn(f"host '{host.name}' left out: {e!r}")
            continue
        if first and (err := getattr(host, "_last_sync_error", None)) is not None:
            warn(
                f"host '{host.name}' could not be read now, only its last copy, "
                f"if there is one: {err or 'no reason given'}"
            )
        if s is not None:
            found.append(s)
    if len(found) < 2 and not ambiguous:
        return found[0] if found else None
    exact = [s for s in found if s.id == session_id]
    if ambiguous and not exact:
        raise ambiguous
    found = exact or found
    if len(ids := {s.id for s in found}) > 1:
        shown = ", ".join(sorted(i[:12] for i in ids))
        raise LookupError(f"Ambiguous session id '{session_id}' matches: {shown}")
    running = [s for s in found if s.state == "live"]
    if not live:  # this machine's, however few characters were given
        here = is_local_host(hosts.get(found[0].host))
        return found[0] if here else [*running, *found][0]
    # one process may be seen through two hosts, and one of them not know its link yet
    links = {s.bridge_session_id for s in running if s.bridge_session_id}
    if len({s.live_pid for s in running}) > 1 or len(links) > 1:
        where = ", ".join(s.host for s in running)
        raise LookupError(
            f"session '{session_id}' runs on several hosts: {where} "
            "(`xa pick --host <name>` acts on the one you pick)"
        )
    return next(iter(running), found[0])


def kill_session(
    session: Session,
    *,
    hosts: Optional[Mapping[str, object]] = None,
) -> str:
    """Kill a live ``Session``, scoped to what actually belongs to it.

    Kills the backing tmux session only when it is *dedicated* to this
    claude (single pane, claude verified in it) — a claude living in one
    window of a shared multi-window workspace must not take the whole
    workspace down, so there we SIGTERM the identity-verified pid
    instead. A remote host is given the session itself (its ``kill_session``)
    and ends that one alone; a host of your own that only has ``kill(name)`` is
    given the tmux name. ``session.host`` must be one of ``hosts`` (default: this
    machine as ``local``), since a pid says nothing on another machine. Returns a
    short description of what was killed (e.g. ``"tmux:mysess"`` / ``"pid:1234"`` /
    ``"iterm:<session id>"``).
    """
    if session.state != "live":
        raise ValueError("session is not live — nothing to kill")
    h = _host_for(session, hosts)
    address = session.pane_address
    if (
        getattr(h, "kind", None) == "local"
        and address is not None
        and address.provider != DFLT_PROVIDER
    ):
        if getattr(h, "signals_claude", False):
            # This host also finds tabs it did not make (a claude typed into the
            # user's own shell), so only the claude is stopped, never the tab. A tab
            # xa made ran ``exec claude`` and ends with it.
            import os
            import signal

            if session.live_pid and ccli.pid_is_claude(session.live_pid):
                os.kill(session.live_pid, signal.SIGTERM)
                return f"pid:{session.live_pid}"
            raise ValueError("cannot kill safely: no verified claude pid in that tab")
        # A tab of another provider (iTerm) holds exactly the one claude it was made for:
        # there is no shared workspace to protect, so the provider closes it.
        panes = getattr(h, "panes", None)
        if getattr(panes, "name", None) != address.provider:
            panes = pane_provider(address.provider)
        panes.kill(address.ref)
        return str(address)
    if getattr(h, "kind", None) == "local":
        import os
        import signal

        tmux_bin = getattr(h, "tmux_bin", None) or "tmux"
        if session.tmux_name and ccli.tmux_session_dedicated_to(
            session.tmux_name, session.live_pid, tmux_bin=tmux_bin
        ):
            h.kill(session.tmux_name)
            return f"tmux:{session.tmux_name}"
        if session.live_pid and ccli.pid_is_claude(session.live_pid):
            os.kill(session.live_pid, signal.SIGTERM)
            return f"pid:{session.live_pid}"
        raise ValueError(
            "cannot kill safely: the session shares its tmux workspace and "
            "no verified claude pid is available"
        )
    if (kill_exactly := getattr(h, "kill_session", None)) is not None:
        return kill_exactly(session)
    if not session.tmux_name:
        raise ValueError("session has no tmux name — nothing to kill")
    h.kill(session.tmux_name)
    return f"tmux:{session.tmux_name}"


def resume(
    session: Session,
    *,
    cwd: Optional[str] = None,
    name: Optional[str] = None,
    hosts: Optional[Mapping[str, object]] = None,
    archive_store=None,
    pane_store=None,
    **opts,
) -> ccli.SpawnResult:
    """Resume a transcript / archived session on its originating host, as it was launched.

    Whatever the caller leaves unset comes from the transcript
    (:func:`launch_opts`): the cwd it was started in, its model when that differs
    from the account default's family, and its permission mode, so a session
    started with ``--dangerously-skip-permissions`` comes back with it.
    ``permission_mode=''`` asks for claude's default explicitly. When a launch
    fact had to be dropped (bypass refused to root), the result's ``warning``
    says so.

    Only for a local host: a remote one gets exactly what the caller set. Another xa
    server reads its own transcript the same way; an SSH host does not, so there the
    ``warning`` names what the transcript had and was not asked for. Local too are ``archive_store`` and
    ``pane_store``, where a resume on this machine is recorded (see
    :func:`xa.claude_cli.spawn_session`): only for a pane in tmux, the only one
    :func:`xa.archive.reconcile` can ask about.
    """
    if not session.claude_session_id:
        raise ValueError("session has no claude_session_id — cannot resume")
    h = _host_for(session, hosts)
    if opts.get("telemetry") is not None and getattr(h, "kind", None) != "local":
        raise ValueError(
            "telemetry applies to local sessions only: a remote host reads its own config"
        )
    if getattr(h, "kind", None) == "http" and cwd not in (None, session.cwd):
        raise ValueError(
            "another xa server resumes a session in its own folder: leave cwd out"
        )
    facts = None
    notes: list[str] = []
    if (
        getattr(h, "kind", None) == "local"
        and session.transcript_path is not None
        and Path(session.transcript_path).is_file()
    ):
        facts = cfs.launch_facts(Path(session.transcript_path))
        derived, note = launch_opts(
            facts,
            claude_home=opts.get("claude_home")
            or getattr(h, "claude_home", cfs.DEFAULT_CLAUDE_HOME),
        )
        given = {k: v for k, v in opts.items() if v is not None}
        opts = {**derived, **given}
        if note and "permission_mode" not in given:
            notes.append(note)
    pane_host = opts.get("panes") or getattr(h, "panes", None)
    in_tmux = getattr(pane_host, "name", DFLT_PROVIDER) == DFLT_PROVIDER
    if archive_store is not None and getattr(h, "kind", None) == "local" and in_tmux:
        opts = {**opts, "archive_store": archive_store, "pane_store": pane_store}
    if getattr(h, "kind", None) == "ssh":
        notes += _not_passed_on(session, opts)
    target_cwd = cwd or (facts.cwd if facts else None) or session.cwd
    if not target_cwd and getattr(h, "kind", None) != "http":  # which knows its folder
        raise ValueError("cannot infer cwd — pass cwd=...")
    result = h.resume(
        session.claude_session_id, cwd=target_cwd or "", name=name, **opts
    )
    if notes and isinstance(result, ccli.SpawnResult):
        import dataclasses

        warning = "; ".join([*notes, *([result.warning] if result.warning else [])])
        result = dataclasses.replace(result, warning=warning)
    return result


def _not_passed_on(session: Session, opts: Mapping) -> list[str]:
    """What the transcript says ``session`` was launched with and ``opts`` do not ask for."""
    path = session.transcript_path
    if path is None or not Path(path).is_file():
        return []
    facts = cfs.launch_facts(Path(path))
    mode = facts.permission_mode if facts.permission_mode != "default" else None
    had = {"model": facts.model, "permission_mode": mode}
    lost = [f"{k}={v}" for k, v in had.items() if v and opts.get(k) is None]
    asked = opts.get("permission_mode") is not None or opts.get("allow_bypass")
    if facts.bypass_seen and mode != "bypassPermissions" and not asked:
        lost.append("the bypass mode allowed")
    if not lost:
        return []
    return [f"resumed without what its transcript had: {', '.join(lost)}"]


def launch_opts(
    facts,
    *,
    claude_home: Path = cfs.DEFAULT_CLAUDE_HOME,
    permission_mode: Optional[str] = None,
    euid: Optional[int] = None,
    environ: Optional[dict] = None,
) -> tuple[dict, Optional[str]]:
    """``(resume kwargs, warning)`` that bring ``facts`` back as it was launched.

    Effort is deliberately not restored: the recorded per-turn value can sit
    below the account's ``effortLevel``, and the issue asked for the model.
    ``permission_mode`` (``''``: claude's default) replaces the recorded mode,
    bypass is then not allowed and there is no warning; ``euid`` stands in for
    the process's own, and ``environ`` (default ``os.environ``) for the environment
    claude will start in, when deciding whether bypass is refused.
    """
    from xa.claude_env import resume_permission

    if permission_mode is None:
        mode, allow, warning = resume_permission(
            facts.permission_mode,
            bypass_seen=facts.bypass_seen,
            euid=euid,
            environ=environ,
        )
    else:
        mode, allow, warning = permission_mode, False, None
    return {
        "model": cfs.resume_model(facts, claude_home=claude_home),
        "permission_mode": mode,
        "allow_bypass": allow,
    }, warning


def resume_shell_command(
    facts,
    *,
    claude_home: Path = cfs.DEFAULT_CLAUDE_HOME,
    claude_bin: str = ccli.DEFAULT_CLAUDE_BIN,
    cwd: Optional[str] = None,
    remote_control: bool = False,
    permission_mode: Optional[str] = None,
    euid: Optional[int] = None,
    for_person: bool = False,
) -> tuple[str, Optional[str]]:
    """``(shell command, warning)`` that resumes ``facts``' session as it was launched.

    The one place that assembles the line: ``cd`` into the cwd it was started in,
    the account's environment (``claude_home``), ``--resume <id>``, the permission
    flags and the model (:func:`launch_opts`), every token shell-quoted. The
    command is for a fresh shell and carries no secret. It never runs ``claude_bin``:
    every flag is written, so run it where that claude is new enough
    (:func:`xa.claude_cli.prepare_spawn` is what probes). ``warning`` is what had to
    be dropped (bypass refused to root) or looked at first, else ``None``.

    The line suits a pane by default. ``for_person`` makes it one a person pastes in a
    shell of theirs: short (only :data:`xa.claude_env.PASTE_MARKERS` unset, nothing copied
    from this process's environment) and without ``exec``, so quitting claude leaves their
    shell open, in the session's folder. Nothing of this process's environment is assumed
    of theirs either: a bypass root may only use under ``IS_SANDBOX`` is dropped, with a
    warning saying how to put it back. Whether that shell is root is still judged by this
    process's ``euid`` (or ``euid=``): a root shell pasted into from a user's line refuses
    the bypass flag at startup, visibly. A token in their shell is left alone, since it may
    be theirs for this very account; when *this* process holds one of another account,
    theirs may too, and the warning names the variable.

    >>> from xa.claude_fs import LaunchFacts
    >>> f = LaunchFacts('s1', Path('/t.jsonl'), '/w x', '', False, None, None, None, None, 0.0)
    >>> cmd, warning = resume_shell_command(f, claude_home=Path('/nonexistent/.claude'))
    >>> cmd.startswith("cd '/w x' && exec env"), '--resume s1' in cmd, warning
    (True, True, None)
    """
    environ = {} if for_person else None
    opts, warning = launch_opts(
        facts,
        claude_home=Path(claude_home),
        permission_mode=permission_mode,
        euid=euid,
        environ=environ,
    )
    if for_person and warning and cenv.BYPASS_FLAG in warning:
        warning = (
            f"{cenv.BYPASS_FLAG} left off: Claude Code refuses it to root unless "
            f"{cenv.SANDBOX_VAR}=1; if the shell you paste into has it, add the flag"
        )
    if for_person and (held := cenv.foreign_credentials(claude_home)):
        note = (
            "this process holds variables of another account than "
            f"{claude_home}, which may decide who claude signs in as or which gateway or cloud it uses: if the shell you "
            f"paste into has them too, claude may resume under that other account. Run `unset {' '.join(held)}` there first, unless "
            f"that shell's are {claude_home}'s own (it affects that whole shell)"
        )
        warning = f"{warning}; {note}" if warning else note
    target = cwd or facts.cwd
    if not target:
        raise ValueError("cannot infer cwd — pass cwd=...")
    argv, _ = ccli._claude_argv(
        claude_bin,
        supported=ccli.ALL_FLAGS,
        resume_id=facts.session_id,
        remote_control=remote_control,
        **opts,
    )
    line = ccli.launch_command(
        target,
        argv,
        claude_home=Path(claude_home),
        environ=environ,
        markers=cenv.PASTE_MARKERS if for_person else cenv.SESSION_VARS,
        exec_=not for_person,
    )
    return line, warning


def _host_for(session: Session, hosts: Optional[Mapping[str, object]]) -> object:
    """The host of ``hosts`` (default: this machine as ``local``) that ``session`` is on.
    ``ValueError`` when it is none of them: this machine must not stand in for another."""
    known = _default_hosts() if hosts is None else hosts
    if session.host not in known:
        raise ValueError(
            f"the session is on the host {session.host!r}, which is not one of "
            f"{list(known)}: pass hosts= with it"
        )
    return known[session.host]
