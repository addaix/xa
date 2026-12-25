"""Command-line interface for ``xa``.

Exposes subcommands via ``cw``: ``list``, ``info``, ``history``, ``spawn``,
``resume``, ``kill``, ``serve``, ``sync``, ``pick``, ``gen-secret``, ``revive``, ``revive-check``,
and the ``archive`` group (``list``, ``log``, ``forensics``).

Entry point: ``xa`` (see ``[project.scripts]`` in ``pyproject.toml``).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from xa import claude_fs as cfs
from xa import sessions as sess


# --------------------------------------------------------------------------- #
# formatting helpers
# --------------------------------------------------------------------------- #


def _fmt_duration(sec: Optional[float]) -> str:
    if sec is None:
        return "?"
    sec = int(sec)
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m"
    if sec < 86400:
        return f"{sec // 3600}h"
    return f"{sec // 86400}d"


def _fmt_mtime(ts: Optional[float]) -> str:
    if not ts:
        return "?"
    delta = time.time() - ts
    return _fmt_duration(delta) + " ago"


#: How much of a session id the tables show, and so what a person types back.
_SHORT_ID_CHARS = 8


def _short_id(session_id: str) -> str:
    return session_id[:_SHORT_ID_CHARS]


def _truncate(text: Optional[str], width: int) -> str:
    if not text:
        return ""
    text = text.replace("\n", " ").replace("\r", " ").strip()
    if len(text) <= width:
        return text
    return text[: width - 1] + "…"


def _render_table(rows: list[list[str]], headers: list[str], *, out=sys.stdout) -> None:
    """Emit a plain two-space-separated column table.

    Widths are computed per-column; the last column soaks up any overflow
    so we never truncate silently.
    """
    if not rows:
        print("(no rows)", file=out)
        return
    all_rows = [headers, *rows]
    widths = [max(len(r[i]) for r in all_rows) for i in range(len(headers))]
    fmt = "  ".join(
        f"{{:<{w}}}" if i < len(headers) - 1 else "{}" for i, w in enumerate(widths)
    )
    print(fmt.format(*headers), file=out)
    print(fmt.format(*["-" * w for w in widths]), file=out)
    for r in rows:
        print(fmt.format(*r), file=out)


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #


def _configured_hosts() -> "dict":
    """Load hosts from the user's config file, falling back to a LocalHost."""
    try:
        from xa import config as cfg

        return cfg.load_hosts()
    except Exception as e:
        print(f"warn: failed to load xa config: {e}", file=sys.stderr)
        from xa.hosts import default_hosts

        return default_hosts()


def _is_local(host) -> bool:
    return getattr(host, "kind", None) == "local"


def _local_host(hosts: "dict"):
    """This machine's entry of the config, ``None`` when it names only others."""
    return next((h for h in hosts.values() if _is_local(h)), None)


def _find_session(
    session_id: str, hosts: "dict", *, live: bool = False
) -> "Optional[sess.Session]":
    """The session of ``hosts`` with this id, or whose id alone starts so.

    This machine is looked at first, and a match there of at least the characters the
    tables show is the answer: another machine may take a minute, or be off. A shorter
    start is compared with every host's sessions. With ``live``, one that has ended here
    is looked for on the others. A host that cannot be asked is named on stderr; what is
    known of it is its last copy, if any. When this machine has none, a live one goes
    first. ``LookupError`` when several sessions fit, or when (``live``) one runs on
    several hosts as different processes.
    """
    here = [h for h in hosts.values() if _is_local(h)]
    s = sess.get_session(session_id, hosts=here) if here else None
    enough = len(session_id) >= _SHORT_ID_CHARS
    if s is not None and enough and (s.state == "live" or not live):
        return s
    found = [s] if s is not None else []
    ambiguous = None
    for host in hosts.values():
        if _is_local(host):
            continue
        try:
            s = sess.get_session(session_id, hosts=[host])
        except sess.AmbiguousSession as e:  # another host may have one of that very id
            ambiguous = ambiguous or e
            continue
        except Exception as e:  # whatever another machine answers
            print(f"warn: host '{host.name}' left out: {e!r}", file=sys.stderr)
            continue
        if (err := getattr(host, "_last_sync_error", None)) is not None:
            print(
                f"warn: host '{host.name}' could not be read now, only its last copy, "
                f"if there is one: {err or 'no reason given'}",
                file=sys.stderr,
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
        return (
            found[0] if _is_local(hosts.get(found[0].host)) else [*running, *found][0]
        )
    # one process may be seen through two hosts, and one of them not know its link yet
    links = {s.bridge_session_id for s in running if s.bridge_session_id}
    if len({s.live_pid for s in running}) > 1 or len(links) > 1:
        where = ", ".join(s.host for s in running)
        raise LookupError(
            f"session '{session_id}' runs on several hosts: {where} "
            "(`xa pick --host <name>` acts on the one you pick)"
        )
    return next(iter(running), found[0])


def list_cmd(
    project: "Optional[str]" = None,
    limit: int = 30,
    include_forks: bool = True,
    no_live: bool = False,
    state: "Optional[str]" = None,
    host: "Optional[str]" = None,
    json_out: bool = False,
) -> None:
    """List Claude Code sessions across configured hosts, newest first.

    :param project: Substring match against session cwd (case-insensitive).
    :param limit: Maximum rows to show (0 = unlimited).
    :param include_forks: Include sessions spawned with ``claude --resume``.
    :param no_live: Skip the tmux/ephemeral scan (archive-only view).
    :param state: Restrict to 'live', 'archived', or 'transcript_only'.
    :param host: Restrict to a single configured host by name.
    :param json_out: Emit one JSON object per line instead of a table.
    """
    from typing import cast

    all_hosts = _configured_hosts()
    if host is not None:
        if host not in all_hosts:
            print(
                f"error: host '{host}' not in config; available: {list(all_hosts)}",
                file=sys.stderr,
            )
            sys.exit(1)
        hosts = [all_hosts[host]]
    else:
        hosts = list(all_hosts.values())
    sessions = sess.list_sessions(
        hosts=hosts,
        project=project,
        include_forks=include_forks,
        include_live=not no_live,
        state=cast("Optional[sess.SessionState]", state),
        limit=limit or None,
    )
    if json_out:
        for s in sessions:
            d = asdict(s)
            d["transcript_path"] = (
                str(d["transcript_path"]) if d["transcript_path"] else None
            )
            print(json.dumps(d))
        return

    rows = [
        [
            _short_id(s.id),
            s.host,
            s.state,
            _fmt_mtime(s.modified or s.created),
            str(s.turn_count),
            _truncate(s.cwd or s.project_slug, 30),
            _truncate(s.url or s.first_user_message or s.summary or "", 60),
        ]
        for s in sessions
    ]
    _render_table(
        rows, ["ID", "HOST", "STATE", "MOD", "TURNS", "CWD", "URL / FIRST_MSG"]
    )


def info_cmd(session_id: str, json_out: bool = False) -> None:
    """Show full metadata + forensics for one session.

    :param session_id: Full UUID or unique prefix (e.g. first 8 chars).
    :param json_out: Emit a single JSON object.
    """
    try:
        s = _find_session(session_id, _configured_hosts())
    except LookupError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(2)
    if s is None:
        print(f"error: no session matching '{session_id}'", file=sys.stderr)
        sys.exit(1)
    _show(s, json_out=json_out)


def _show(s: "sess.Session", *, json_out: bool = False) -> None:
    """Print one session's metadata and forensics."""
    forensics = (
        cfs.transcript_forensics(s.transcript_path) if s.transcript_path else None
    )

    if json_out:
        out = asdict(s)
        out["transcript_path"] = (
            str(out["transcript_path"]) if out["transcript_path"] else None
        )
        if forensics is not None:
            f = asdict(forensics)
            f["transcript_path"] = (
                str(f["transcript_path"]) if f["transcript_path"] else None
            )
            out["forensics"] = f
        print(json.dumps(out, indent=2))
        return

    print(f"id:              {s.id}")
    print(f"state:           {s.state}")
    print(f"host:            {s.host}")
    print(f"cwd:             {s.cwd}")
    print(f"project_slug:    {s.project_slug}")
    print(f"turns:           {s.turn_count}")
    if s.name:
        print(f"name:            {s.name}")
    if s.summary:
        print(f"summary:         {s.summary}")
    if s.forked_from:
        print(f"forked_from:     {s.forked_from}")
    print(f"modified:        {_fmt_mtime(s.modified)}")
    print(f"created:         {_fmt_mtime(s.created)}")
    if s.first_user_message:
        print(f"first_user:      {_truncate(s.first_user_message, 200)}")
    print(f"transcript:      {s.transcript_path}")

    if forensics is not None and forensics.last_tool_name:
        print()
        print("--- forensics (last tool use in transcript) ---")
        print(f"tool:            {forensics.last_tool_name}")
        if forensics.last_tool_command:
            print(f"command:         {_truncate(forensics.last_tool_command, 200)}")
        if forensics.last_tool_exit_code is not None:
            print(f"exit_code:       {forensics.last_tool_exit_code}")
        if forensics.user_interrupted:
            print(
                "user_interrupted: yes  (marker is ambiguous — also fires on bridge drops)"
            )
        if forensics.final_assistant_text:
            print(f"final_msg:       {_truncate(forensics.final_assistant_text, 200)}")


def history_cmd(
    search: "Optional[str]" = None, limit: int = 20, json_out: bool = False
) -> None:
    """Grep over ``~/.claude/history.jsonl``.

    :param search: Case-insensitive substring to filter on (display field).
    :param limit: Maximum rows to emit (0 = unlimited).
    :param json_out: Emit one JSON object per line.
    """
    needle = search.lower() if search else None
    matched = []
    for entry in cfs.history_iter():
        if needle is not None:
            hay = (entry.display or "").lower()
            if needle not in hay:
                continue
        matched.append(entry)

    # Reverse so newest first (history.jsonl is append-only).
    matched.reverse()
    if limit:
        matched = matched[:limit]

    if json_out:
        for e in matched:
            print(
                json.dumps(
                    {
                        "cwd": e.cwd,
                        "project": e.project,
                        "display": e.display,
                    }
                )
            )
        return

    rows = [
        [_truncate(e.cwd or e.project or "?", 30), _truncate(e.display or "", 80)]
        for e in matched
    ]
    _render_table(rows, ["CWD", "DISPLAY"])


# --------------------------------------------------------------------------- #
# dispatch
# --------------------------------------------------------------------------- #


# --------------------------------------------------------------------------- #
# Phase 3: live session commands (spawn / resume / kill)
# --------------------------------------------------------------------------- #


def _home_path(home: "Optional[str]") -> Path:
    """The Claude home a command works on: ``--home``, else xa's default."""
    return Path(home).expanduser() if home else cfs.DEFAULT_CLAUDE_HOME


def _bypass_refusal(mode: "Optional[str]") -> "Optional[str]":
    """Why claude would refuse ``mode`` on this machine (a bypass, to root), else ``None``."""
    from xa import claude_env as cenv

    if mode != cenv.BYPASS_MODE or not cenv.bypass_refused():
        return None
    return (
        f"Claude Code refuses {cenv.BYPASS_FLAG} to root; set "
        f"{cenv.SANDBOX_VAR}=1 where the session starts, or pick another mode."
    )


def _explicit_permission_mode(
    mode: "Optional[str]", *, here: bool = True
) -> "Optional[str]":
    """``--permission-mode`` in claude's spelling, refused early where claude would refuse
    it when the session starts ``here``."""
    if mode is None:
        return None
    from xa import claude_env as cenv

    try:
        picked = cenv.canonical_permission_mode(mode)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(2)
    if here and (why := _bypass_refusal(picked)):
        print(f"error: {why}", file=sys.stderr)
        sys.exit(2)
    return picked


def _telemetry_profile(name: "Optional[str]"):
    """The named telemetry profile (``None`` for no name); a bad name or a missing key exits 2."""
    if name is None:
        return None
    from xa import telemetry as tel

    try:
        return tel.get_telemetry_profile(name)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(2)


def telemetry_headers_cmd(profile: str) -> None:
    """Print a telemetry profile's ``OTEL_EXPORTER_OTLP_HEADERS`` value (a credential).

    Run by a launched pane's own shell, inside ``$(...)``, so the value reaches claude's
    environment and never a command line. Not for typing at a terminal.

    :param profile: Name of a ``[telemetry.<name>]`` profile.
    """
    p = _telemetry_profile(profile)
    sys.stdout.write(p.headers_env_value())


def _iterm_panes(profile: "Optional[str]"):
    """The iTerm pane provider of ``xa spawn --iterm``."""
    from xa.hosts.mac import iterm_panes

    return iterm_panes(profile)


def _archive_stores() -> dict:
    """Where a session this command starts in tmux is recorded, for ``xa archive``."""
    from xa import store as st

    return {
        "archive_store": st.default_events_store(),
        "pane_store": st.default_pane_store(),
    }


def spawn_cmd(
    cwd: str,
    name: "Optional[str]" = None,
    timeout: float = 120.0,
    no_remote_control: bool = False,
    model: "Optional[str]" = None,
    effort: "Optional[str]" = None,
    home: "Optional[str]" = None,
    permission_mode: "Optional[str]" = None,
    telemetry: "Optional[str]" = None,
    trust: bool = False,
    iterm: bool = False,
    iterm_profile: "Optional[str]" = None,
    prompt: "Optional[str]" = None,
) -> None:
    """Spawn a claude session (detached tmux, or an iTerm tab) and print its remote URL.

    :param cwd: Working directory to start claude in.
    :param name: Session name — tmux session and claude display name (auto if omitted).
    :param timeout: Seconds to wait for the bridge URL.
    :param no_remote_control: Turn Remote Control off for this session, also where the user's settings turn it on at startup. Managed settings may turn it on all the same: a link that shows within seconds is reported.
    :param model: Per-session ``claude --model`` (omitted → claude's default).
    :param effort: Per-session ``claude --effort`` (omitted → claude's default).
    :param home: Claude home (account) to run under (default: $XA_CLAUDE_HOME, $CLAUDE_CONFIG_DIR, ~/.claude).
    :param permission_mode: ``claude --permission-mode`` (``bypass`` → ``--dangerously-skip-permissions``).
    :param telemetry: Name of a ``[telemetry.<name>]`` profile in the xa config: export this session's OTLP traces there (off by default).
    :param trust: Pre-accept the workspace-trust prompt for ``cwd`` (off by default: a trusted folder may run its own hooks).
    :param iterm: Open the session in an iTerm2 tab on this Mac instead of tmux.
    :param iterm_profile: iTerm profile for that tab (implies ``--iterm``).
    :param prompt: The session's first message (``xa fork`` writes one per group).
    """
    import secrets
    from xa import claude_cli as ccli
    from xa import tmux as tm

    mode = _explicit_permission_mode(permission_mode)
    profile = _telemetry_profile(telemetry)
    if name is None:
        existing = {s.name for s in tm.list_sessions()}
        for _ in range(50):
            candidate = f"xa-{secrets.token_hex(3)}"
            if candidate not in existing:
                name = candidate
                break
        else:
            print("error: could not generate a unique session name", file=sys.stderr)
            sys.exit(1)

    in_iterm = iterm or iterm_profile
    # the archive asks tmux which sessions still live, so it cannot follow a tab
    recorded = {} if in_iterm else _archive_stores()
    try:
        result = ccli.spawn_session(
            name,
            cwd=cwd,
            claude_home=_home_path(home),
            url_timeout_sec=timeout,
            auto_remote_control=not no_remote_control,
            model=model,
            effort=effort,
            permission_mode=mode,
            telemetry=profile,
            trust_folder=trust,
            panes=_iterm_panes(iterm_profile) if in_iterm else None,
            prompt=prompt,
            **recorded,
        )
    except (FileNotFoundError, RuntimeError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)

    print(f"name:            {result.name}")
    print(f"cwd:             {result.cwd}")
    if result.claude_pid is not None:
        print(f"claude_pid:      {result.claude_pid}")
    if result.claude_session_id:
        print(f"session_id:      {result.claude_session_id}")
    if result.url:
        print(f"url:             {result.url}")
        print(f"url_source:      {result.url_source}")
    if result.warning:
        print(f"warning:         {result.warning}")


def fork_cmd(
    session: str,
    split: "Optional[str]" = None,
    dry_run: bool = False,
    cwd: "Optional[str]" = None,
    prefix: "Optional[str]" = None,
    timeout: float = 120.0,
    no_remote_control: bool = False,
    model: "Optional[str]" = None,
    effort: "Optional[str]" = None,
    home: "Optional[str]" = None,
    permission_mode: "Optional[str]" = None,
    trust: bool = False,
) -> None:
    """Start one new session per group of a split spec, each briefed with its items.

    The brief names the source session, the group's items and how to read or resume the
    source; it never copies the transcript. Sessions start on this machine, as with
    ``xa spawn``.

    :param session: The source session: full UUID, unique prefix, or its exact name.
    :param split: Inline ``"name=item, item; name2=item"`` (an item holding ``;`` or ``,`` in double quotes), or a file of ``## name`` headings with ``- item`` lines (and an optional ``cwd:`` line, relative to the file).
    :param dry_run: Print the briefs and the spawn commands; start nothing.
    :param cwd: Working directory for groups that name none (default: the source's).
    :param prefix: Session names are ``<prefix>-<group>`` (default: the source's name).
    :param timeout: Seconds to wait for each bridge URL.
    :param no_remote_control: Turn Remote Control off for each session, as ``xa spawn`` does.
    :param model: Per-session ``claude --model`` (omitted → claude's default).
    :param effort: Per-session ``claude --effort`` (omitted → claude's default).
    :param home: Claude home (account) to run under (default: $XA_CLAUDE_HOME, $CLAUDE_CONFIG_DIR, ~/.claude).
    :param permission_mode: ``claude --permission-mode`` (``bypass`` → ``--dangerously-skip-permissions``).
    :param trust: Pre-accept the workspace-trust prompt for each cwd.
    """
    import shlex

    from xa import claude_cli as ccli
    from xa import fork as fk
    from xa import tmux as tm

    if not split:
        print(
            "error: --split is required (e.g. --split 'a=item, item; b=item')",
            file=sys.stderr,
        )
        sys.exit(2)
    try:
        source = _session_by_id_or_name(session)
        groups = fk.parse_split(split)
        transcript = source.transcript_path
        plans = fk.plan_fork(
            groups,
            source_name=source.name or source.id[:8],
            source_id=source.id,
            source_cwd=source.cwd,
            claude_session_id=source.claude_session_id,
            cwd=cwd,
            prefix=prefix,
            taken={t.name for t in tm.list_sessions()},
            transcript_path=str(transcript) if transcript else None,
            # <home>/projects/<project>/<id>.jsonl: the account the source is found under
            source_home=str(Path(transcript).parents[2]) if transcript else None,
        )
    except (LookupError, ValueError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(2)
    mode = _explicit_permission_mode(permission_mode)
    if dry_run:
        for p in plans:
            argv = ["xa", "spawn", p.cwd, "--name", p.session_name]
            argv += ["--timeout", f"{timeout:g}"]
            for flag, value in (
                ("--model", model),
                ("--effort", effort),
                ("--home", home),
                ("--permission-mode", permission_mode),
            ):
                if value is not None:
                    argv += [flag, value]
            argv += ["--no-remote-control"] if no_remote_control else []
            argv += ["--trust"] if trust else []
            argv += ["--prompt", p.brief]
            print(f"# {p.session_name}: its first message")
            print(p.brief)
            print(f"# {p.session_name}: the command")
            print(" ".join(shlex.quote(a) for a in argv))
            print()
        return
    started: list[str] = []

    def show(p, result) -> None:  # as each starts: a later failure must not hide it
        started.append(p.session_name)
        url = getattr(result, "url", None)
        none = "(no URL)" if no_remote_control else "(no URL yet)"
        print(f"{p.session_name:<24} {p.cwd}  {url or none}", flush=True)
        if getattr(result, "warning", None):
            print(f"  warning: {result.warning}", flush=True)

    try:
        fk.fork(
            plans,
            spawn=ccli.spawn_session,
            on_start=show,
            claude_home=_home_path(home),
            url_timeout_sec=timeout,
            auto_remote_control=not no_remote_control,
            model=model,
            effort=effort,
            permission_mode=mode,
            trust_folder=trust,
            **_archive_stores(),
        )
    except (FileNotFoundError, RuntimeError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        rest = [p.session_name for p in plans if p.session_name not in started]
        if started:
            print(f"started (still running): {', '.join(started)}", file=sys.stderr)
        print(f"not started: {', '.join(rest)}", file=sys.stderr)
        sys.exit(1)


def _session_by_id_or_name(ref: str):
    """The session *ref* names: a full id, else an exact session name, else a unique id
    prefix (a name made of hex letters, such as ``cafe``, is a name first)."""
    rows = sess.list_sessions(limit=None)
    exact = [r for r in rows if r.id == ref]
    if exact:
        return exact[0]
    named = [r for r in rows if r.name == ref]
    if len({r.id for r in named}) > 1:
        raise LookupError(f"several sessions are named {ref!r}: give its id")
    if named:
        return named[0]
    prefixed = {r.id: r for r in rows if r.id.startswith(ref)}
    if len(prefixed) > 1:
        shown = ", ".join(i[:12] for i in list(prefixed)[:5])
        raise LookupError(f"session id prefix {ref!r} matches several: {shown}")
    if not prefixed:
        raise LookupError(f"no session matching {ref!r}")
    return next(iter(prefixed.values()))


def resume_cmd(
    *session_ids: str,
    name: "Optional[str]" = None,
    cwd: "Optional[str]" = None,
    timeout: float = 120.0,
    model: "Optional[str]" = None,
    effort: "Optional[str]" = None,
    home: "Optional[str]" = None,
    permission_mode: "Optional[str]" = None,
    since_shutdown: bool = False,
    apply: bool = False,
    window: float = 120.0,
    json_out: bool = False,
    telemetry: "Optional[str]" = None,
) -> None:
    """Resume past sessions (``claude --resume``) in new tmux panes, as they were launched.

    Each comes back in its original cwd, under its account, with its model
    (when its family differs from the account default) and permission mode
    (``--dangerously-skip-permissions`` included) read from its transcript;
    any of these flags overrides the transcript. On an SSH host only the flags you
    give are passed on, and a warning names what the transcript had.

    ``--since-shutdown`` finds the sessions that were alive at the last
    shutdown and lists them (a dry run); add ``--apply`` to resume them all.

    :param session_ids: Full UUIDs or unique prefixes (omit with --since-shutdown).
    :param name: Session name — tmux session and claude display name (one session only).
    :param cwd: Override cwd (defaults to the session's original cwd).
    :param timeout: Seconds to wait for each bridge URL.
    :param model: Per-session ``claude --model`` (omitted → the transcript's model).
    :param effort: Per-session ``claude --effort`` (omitted → the account's default).
    :param home: Claude home (account) to resume from and run under (default: $XA_CLAUDE_HOME, $CLAUDE_CONFIG_DIR, ~/.claude).
    :param permission_mode: Override the transcript's permission mode (``bypass``, ``auto``, ``default``...).
    :param since_shutdown: Select the sessions alive at the last shutdown instead of ids.
    :param apply: With --since-shutdown, actually resume them (default: list only).
    :param window: With --since-shutdown, seconds before the shutdown record a last write may land.
    :param json_out: Emit one JSON object per session instead of text.
    :param telemetry: Name of a ``[telemetry.<name>]`` profile in the xa config: export the resumed sessions' OTLP traces there (off by default; local sessions only).
    """
    claude_home = _home_path(home)
    # of a session given by its id, the machine is not known yet (_resume)
    mode = _explicit_permission_mode(permission_mode, here=since_shutdown)
    profile = _telemetry_profile(telemetry)
    if since_shutdown:
        if profile is not None:
            print(
                "error: --telemetry applies to the sessions you name, not to "
                "--since-shutdown",
                file=sys.stderr,
            )
            sys.exit(2)
        if session_ids:
            print(
                "error: give session ids or --since-shutdown, not both", file=sys.stderr
            )
            sys.exit(2)
        per_session = {
            "--name": name,
            "--cwd": cwd,
            "--model": model,
            "--effort": effort,
        }
        given = [flag for flag, v in per_session.items() if v is not None]
        if given:
            print(
                f"error: {', '.join(given)} name one session; with --since-shutdown "
                "each session comes back as its transcript says (only "
                "--permission-mode applies to all)",
                file=sys.stderr,
            )
            sys.exit(2)
        _resume_since_shutdown(
            claude_home=claude_home,
            apply=apply,
            window=window,
            timeout=timeout,
            json_out=json_out,
            permission_mode=mode,
        )
        return
    if not session_ids:
        print("error: give a session id, or --since-shutdown", file=sys.stderr)
        sys.exit(2)
    if name is not None and len(session_ids) > 1:
        print("error: --name applies to one session only", file=sys.stderr)
        sys.exit(2)

    hosts = _configured_hosts()
    if home:
        import copy

        from xa.hosts import LocalHost

        # this machine as the config has it (its programs, a Mac's tabs), in that home
        here = copy.copy(_local_host(hosts) or LocalHost())
        here.claude_home = claude_home
        hosts = {here.name: here}
    opts = {"model": model, "effort": effort}
    if mode is not None:
        opts.update(permission_mode=mode, allow_bypass=False)
    if profile is not None:
        opts["telemetry"] = profile
    opts["url_timeout_sec"] = timeout
    _resume(session_ids, hosts, json_out=json_out, cwd=cwd, name=name, **opts)


def _resume(session_ids, hosts: "dict", *, json_out: bool = False, **opts) -> None:
    """Resume each of these sessions of ``hosts`` with ``opts`` (:func:`xa.sessions.resume`)
    and print what came of it; exit 1 when one could not be."""
    failed = False
    for session_id in session_ids:
        try:
            s = _find_session(session_id, hosts)
        except LookupError as e:
            print(f"error: {e}", file=sys.stderr)
            sys.exit(2)
        if s is None:
            print(f"error: no session matching '{session_id}'", file=sys.stderr)
            failed = True
            continue
        why = _bypass_refusal(opts.get("permission_mode"))
        if why and _is_local(hosts.get(s.host)):
            print(f"error: {why}", file=sys.stderr)
            failed = True
            continue
        try:
            result = sess.resume(s, hosts=hosts, **_archive_stores(), **opts)
        except (ValueError, FileNotFoundError, RuntimeError) as e:
            print(f"error: {e}", file=sys.stderr)
            failed = True
            continue
        if json_out:
            print(json.dumps({**asdict(result), "host": s.host}, default=str))
            continue
        print(f"name:            {result.name}")
        if not _is_local(hosts.get(s.host)):
            print(f"host:            {s.host}")
        print(f"cwd:             {result.cwd}")
        if result.claude_session_id:
            print(f"session_id:      {result.claude_session_id}")
        if result.url:
            print(f"url:             {result.url}")
        if result.attention:
            print(f"attention:       {result.attention}")
        if result.warning:
            print(f"warning:         {result.warning}")
    if failed:
        sys.exit(1)


def _fmt_clock(ts: "Optional[float]") -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "?"


def _resume_since_shutdown(
    *,
    claude_home: Path,
    apply: bool,
    window: float,
    timeout: float,
    json_out: bool,
    permission_mode: "Optional[str]" = None,
) -> None:
    """The ``--since-shutdown`` half of :func:`resume_cmd`: list, or resume with ``apply``."""
    from xa import recovery

    local = _local_host(_configured_hosts())
    claude_bin = getattr(local, "claude_bin", None)
    tmux_bin = getattr(local, "tmux_bin", None)
    scan = recovery.sessions_alive_at_shutdown(
        claude_home=claude_home, window_sec=window, tmux_bin=tmux_bin
    )
    if not json_out:
        anchor = {
            "last": "shutdown record (`last`)",
            "latest-write": "latest transcript write before boot (no shutdown record for this boot: check the list before --apply)",
            "none": "nothing to anchor on",
        }[scan.anchor_source]
        print(f"home:      {claude_home}")
        print(f"shutdown:  {_fmt_clock(scan.shutdown)}")
        print(f"boot:      {_fmt_clock(scan.boot)}")
        print(f"anchor:    {anchor}")
        print(f"window:    {_fmt_clock(scan.lo)} .. {_fmt_clock(scan.hi)}")
        print(f"sessions:  {len(scan.candidates)}")
        print()

    from xa import sessions as _sessions

    def _opts(f) -> dict:
        return _sessions.launch_opts(
            f, claude_home=claude_home, permission_mode=permission_mode
        )[0]

    def _mode(f) -> str:
        opts = _opts(f)
        return (opts["permission_mode"] or "-") + (
            "+allow-bypass" if opts["allow_bypass"] else ""
        )

    def _model(f) -> str:
        return _opts(f)["model"] or "(account default)"

    if not apply:
        if json_out:
            for f in scan.candidates:
                row = {**asdict(f), "resume_mode": _mode(f), "resume_model": _model(f)}
                print(json.dumps(row, default=str))
            return
        rows = [
            [
                _short_id(f.session_id),
                _truncate(f.name or "", 24),
                _model(f),
                _mode(f),
                f.last_type or "?",
                _truncate(f.cwd or "?", 60),
            ]
            for f in scan.candidates
        ]
        _render_table(rows, ["ID", "NAME", "MODEL", "MODE", "LAST", "CWD"])
        if scan.candidates:
            print("\ndry run: nothing was started. Add --apply to resume these.")
        return

    done = recovery.resume_all(
        scan.candidates,
        claude_home=claude_home,
        claude_bin=claude_bin,
        tmux_bin=tmux_bin,
        url_timeout_sec=timeout,
        permission_mode=permission_mode,
        **_archive_stores(),
    )
    rows = []
    for r in done:
        res = r.result
        if json_out:
            print(
                json.dumps(
                    {
                        "session_id": r.facts.session_id,
                        "skipped": r.skipped,
                        "warning": r.warning,
                        "result": asdict(res) if res is not None else None,
                    },
                    default=str,
                )
            )
            continue
        if res is None:
            verdict, detail = "skipped", r.skipped or ""
        elif res.url:
            verdict, detail = "connected", res.url
        else:
            verdict, detail = res.attention or "no_url", res.warning or ""
        rows.append(
            [_short_id(r.facts.session_id), getattr(res, "name", "-"), verdict, detail]
        )
    if not json_out:
        _render_table(rows, ["ID", "TMUX", "VERDICT", "URL / HINT"])
        warned = {r.warning for r in done if r.warning}
        for w in sorted(warned):
            print(f"warning: {w}")


def kill_cmd(session_id: str) -> None:
    """End one live Claude Code session, on whichever configured host it runs.

    Its tmux session closes with it when it ran nothing else.

    :param session_id: Full UUID or unique prefix, or the name of a tmux session of this machine.
    """
    from xa import tmux as tm

    hosts = _configured_hosts()
    # Try as a tmux session name first (direct short-circuit).
    tmux_bin = getattr(_local_host(hosts), "tmux_bin", None) or tm.DEFAULT_TMUX_BIN
    live_names = {t.name for t in tm.list_sessions(binary=tmux_bin)}
    if session_id in live_names:
        tm.kill_session(session_id, binary=tmux_bin)
        print(f"killed: {session_id}")
        return
    _kill(session_id, hosts)


def _kill(session_id: str, hosts: "dict") -> None:
    """End the one live session of ``hosts`` that ``session_id`` names."""
    try:
        s = _find_session(session_id, hosts, live=True)
    except LookupError as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(2)
    if s is None or s.state != "live":
        copied = any(getattr(h, "kind", None) == "ssh" for h in hosts.values())
        again = " (`xa sync --force` reads the SSH hosts again)" if copied else ""
        print(
            f"error: no live session matching '{session_id}'{again}",
            file=sys.stderr,
        )
        sys.exit(1)
    try:
        what = sess.kill_session(s, hosts=hosts)
    except (ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        sys.exit(1)
    print(f"killed: {what} (session {s.id[:8]})")


# --------------------------------------------------------------------------- #
# Phase 4: archive (postmortem)
# --------------------------------------------------------------------------- #


def archive_list_cmd(limit: int = 30, json_out: bool = False) -> None:
    """List archived sessions (``created`` events, newest first).

    :param limit: Maximum rows (0 = unlimited).
    :param json_out: One JSON object per line.
    """
    from xa import archive as arch
    from xa import store as st
    from xa import tmux as tm

    events = st.default_events_store()
    panes = st.default_pane_store()
    # Freshen the archive before reading so dead sessions show up.
    try:
        arch.reconcile(events, panes, tm.known_sessions)
    except Exception:
        pass
    recs = arch.records(events, panes)
    if limit:
        recs = recs[:limit]

    if json_out:
        for r in recs:
            print(
                json.dumps(
                    {
                        "id": r.id,
                        "name": r.name,
                        "cwd": r.cwd,
                        "created": r.created,
                        "gone": r.gone,
                        "gone_reason": r.gone_reason,
                        "url": r.url,
                        "pane_log_bytes": r.pane_log_bytes,
                        "claude_session_id": r.claude_session_id,
                        "forensics": r.forensics,
                    }
                )
            )
        return

    rows = [
        [
            r.id[:12],
            _truncate(r.name or "", 20),
            r.gone_reason or "alive",
            _fmt_mtime(r.created),
            _fmt_mtime(r.gone) if r.gone else "",
            str(r.pane_log_bytes),
            _truncate(r.cwd or "", 40),
        ]
        for r in recs
    ]
    _render_table(rows, ["ID", "NAME", "REASON", "CREATED", "GONE", "LOG_B", "CWD"])


def archive_log_cmd(archive_id: str, tail_kb: int = 64) -> None:
    """Print the pane log for an archived session.

    :param archive_id: The archive id (first column of ``xa archive list``).
    :param tail_kb: Only print the last N KB (0 = full log).
    """
    from xa import store as st

    panes = st.default_pane_store()
    if archive_id not in panes:
        print(f"error: no pane log for id '{archive_id}'", file=sys.stderr)
        sys.exit(1)
    data = panes[archive_id]
    if tail_kb and len(data) > tail_kb * 1024:
        data = data[-tail_kb * 1024 :]
    sys.stdout.buffer.write(data)


def sync_cmd(host: "Optional[str]" = None, force: bool = False) -> None:
    """Refresh remote-host caches (SSH hosts; HTTP is always fresh).

    :param host: Only sync this one host (default: all configured).
    :param force: Sync even if the cache isn't stale yet.
    """
    hosts = _configured_hosts()
    targets = [hosts[host]] if host else list(hosts.values())
    if host and host not in hosts:
        print(
            f"error: host '{host}' not in config; available: {list(hosts)}",
            file=sys.stderr,
        )
        sys.exit(1)
    for h in targets:
        if getattr(h, "kind", None) == "local":
            continue
        print(f"syncing {h.name} ({h.kind})...")
        try:
            h.sync(force=force)
        except Exception as e:
            print(f"  error: {e}", file=sys.stderr)
            continue
        err = getattr(h, "_last_sync_error", None)
        if err:
            print(f"  warn: {err}", file=sys.stderr)


def push_cmd(
    host: str,
    as_name: "Optional[str]" = None,
    home: str = "~/.claude",
    keep_days: int = 7,
) -> None:
    """Mirror this machine's live sessions into ``host``'s xa cache (the reverse of sync).

    For a machine the hub cannot reach (a laptop behind NAT): the hub reads the mirror as a
    crowsnest home with ``liveness = "mirror"``. Run it every minute from a scheduler.

    :param host: A configured SSH host, or any ssh target (``~/.ssh/config`` alias, ``user@host``).
    :param as_name: The name this machine has on the hub (default: this host's short name).
    :param home: The Claude home to mirror.
    :param keep_days: Prune ended sessions' transcripts on the hub once their last write is at least this many days + 1 old; a live session's always stays.
    """
    import socket

    from xa.push import push

    from xa.hosts.ssh import SSHHost

    hosts = _configured_hosts()
    if host in hosts and getattr(hosts[host], "kind", None) != "ssh":
        print(
            f"error: '{host}' is a {hosts[host].kind} host; push needs ssh",
            file=sys.stderr,
        )
        sys.exit(1)
    # A configured host, else a plain ssh target (an alias in ~/.ssh/config, user@host):
    # pushing should not need a host entry that `xa list` would then start querying.
    target = hosts.get(host) or SSHHost(name=host, host=host)
    name = as_name or socket.gethostname().split(".")[0].lower()
    try:
        n = push(target, as_name=name, home=home, keep_days=keep_days)
    except Exception as e:
        print(f"error: push to {host} failed: {e}", file=sys.stderr)
        sys.exit(1)
    print(f"pushed {n} live session(s) to {host} as {name}")


def pick_cmd(
    project: "Optional[str]" = None,
    limit: int = 30,
    host: "Optional[str]" = None,
) -> None:
    """Interactive session picker — pick a row by number, then choose an action.

    A pragmatic v1 picker without a TUI framework. Use :command:`xa list`
    for scripting; use :command:`xa pick` when a human is at the keyboard.
    """
    from typing import cast

    all_hosts = _configured_hosts()
    if host is not None and host not in all_hosts:
        print(
            f"error: host '{host}' not in config; available: {list(all_hosts)}",
            file=sys.stderr,
        )
        sys.exit(1)
    hosts = [all_hosts[host]] if host else list(all_hosts.values())
    rows = sess.list_sessions(hosts=hosts, project=project, limit=limit or None)
    if not rows:
        print("no sessions.")
        return

    for i, s in enumerate(rows, 1):
        live = "●" if s.state == "live" else "·"
        print(
            f"{i:>3}  {live} {_short_id(s.id)}  {s.host:<10}  "
            f"{_fmt_mtime(s.modified or s.created):>8}  "
            f"turns={s.turn_count:<4}  {_truncate(s.cwd or '', 35):<35}  "
            f"{_truncate(s.first_user_message or s.summary or s.url or '', 40)}"
        )
    print()
    try:
        pick = input("pick # (or q to quit): ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if not pick or pick.lower() == "q":
        return
    try:
        idx = int(pick)
    except ValueError:
        print("not a number.", file=sys.stderr)
        sys.exit(1)
    if not (1 <= idx <= len(rows)):
        print("out of range.", file=sys.stderr)
        sys.exit(1)

    chosen = rows[idx - 1]
    print(f"\nselected: {chosen.id}  ({chosen.state})  cwd={chosen.cwd}")
    if chosen.url:
        print(f"url: {chosen.url}")
    print()
    actions = (
        ["info", "resume", "kill"] if chosen.state == "live" else ["info", "resume"]
    )
    print(f"actions: {', '.join(actions)}  (or q)")
    try:
        action = input("action: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return
    if not action or action == "q":
        return
    its_host = {chosen.host: all_hosts[chosen.host]}
    if action == "info":
        _show(chosen)
    elif action == "resume":
        _resume([chosen.id], its_host)
    elif action == "kill" and chosen.state == "live":
        _kill(chosen.id, its_host)
    else:
        print(f"unknown action: {action!r}", file=sys.stderr)
        sys.exit(1)


_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def serve_cmd(
    host: str = "127.0.0.1",
    port: int = 8010,
    mount: str = "",
    username: "Optional[str]" = None,
    password: "Optional[str]" = None,
    password_env: "Optional[str]" = None,
    captcha: bool = False,
    webui: bool = True,
    default_folder: "Optional[str]" = None,
    i_know_its_insecure: bool = False,
) -> None:
    """Run the xa HTTP service (requires the ``xa[service]`` extra).

    **Secure by default.** Refuses to bind to a non-loopback interface
    without HTTP Basic credentials. Override this guardrail with
    ``--i-know-its-insecure`` only in locked-down deployments (e.g.
    behind an mTLS-terminating proxy).

    :param host: Bind host. ``127.0.0.1`` by default — only this machine.
    :param port: Bind port.
    :param mount: Optional mount prefix (e.g. ``/api/xa``).
    :param username: HTTP Basic username.
    :param password: HTTP Basic password. Prefer ``--password-env``.
    :param password_env: Name of env var to read the password from (recommended).
    :param captcha: Enable captcha-gated deletes. Strongly recommended for
        any non-loopback deployment.
    :param webui: Serve the bundled web UI at the mount root (default on).
        Pass ``--no-webui`` to run API-only.
    :param default_folder: Default working directory the webui prefills into
        the "new session" dialog and the folder chooser opens at. Falls back
        to ``$XA_DEFAULT_FOLDER`` or ``$HOME`` if unset.
    :param i_know_its_insecure: Skip the public-bind-without-auth safety check.
    """
    try:
        import uvicorn
        from fastapi import FastAPI
    except ImportError:
        print(
            "error: xa[service] extra not installed. Run: pip install 'xa[service]'",
            file=sys.stderr,
        )
        sys.exit(1)

    from xa import config
    from xa import service as svc

    # Resolve password: env var > --password.
    if password_env and not password:
        password = os.environ.get(password_env)
        if not password:
            print(
                f"error: --password-env {password_env!r} is unset in env",
                file=sys.stderr,
            )
            sys.exit(1)

    is_public = host not in _LOOPBACK_HOSTS

    # Safety: refuse to bind publicly without auth.
    if is_public and not username and not i_know_its_insecure:
        print(
            "error: refusing to bind to a non-loopback interface "
            f"({host!r}) without --username/--password.\n"
            "       Anyone who can reach this port could spawn arbitrary\n"
            "       shell commands via Claude Code sessions on this host.\n"
            "\n"
            "       Fix (recommended): add credentials + captcha.\n"
            "         xa gen-secret                  # use for password + XA_CAPTCHA_KEY\n"
            "         export XA_PASSWORD='<paste>'\n"
            "         export XA_CAPTCHA_KEY='<paste>'\n"
            "         xa serve --host 0.0.0.0 --port 8010 \\\n"
            "           --username me --password-env XA_PASSWORD --captcha\n"
            "\n"
            "       Put a TLS-terminating reverse proxy (Caddy / nginx) in\n"
            "       front of this port — HTTP Basic without TLS is a password\n"
            "       sent in plaintext on every request.\n"
            "\n"
            "       Bypass (only when an outer layer already gates access,\n"
            "       e.g. mTLS in the reverse proxy): --i-know-its-insecure",
            file=sys.stderr,
        )
        sys.exit(2)

    if is_public and not captcha:
        print(
            "warn: binding publicly without --captcha. Destructive endpoints\n"
            "      (DELETE /sessions/{name}) will not be captcha-gated. Add\n"
            "      --captcha unless you really don't need it.",
            file=sys.stderr,
        )

    if username and not password:
        print(
            "error: --password (or --password-env) required when --username is given",
            file=sys.stderr,
        )
        sys.exit(1)

    auth_dep = svc.allow_all
    if username:
        auth_dep = svc.make_basic_auth(username, password)

    captcha_obj = None
    if captcha:
        key = os.environ.get("XA_CAPTCHA_KEY")
        if not key:
            import secrets

            key = secrets.token_hex(32)
            print(
                "warn: XA_CAPTCHA_KEY not set; using an ephemeral key.\n"
                "      Outstanding captcha tokens will invalidate on restart.\n"
                "      For persistent tokens: export XA_CAPTCHA_KEY=$(xa gen-secret)",
                file=sys.stderr,
            )
        captcha_obj = svc.Captcha(key=key)

    default_folder = default_folder or os.environ.get("XA_DEFAULT_FOLDER")
    api = svc.build_api(
        auth=auth_dep,
        captcha=captcha_obj,
        include_webui=webui,
        default_folder=Path(default_folder) if default_folder else None,
        nav=config.load_nav(),
    )

    if mount:
        outer = FastAPI()
        outer.mount(mount, api)
        app = outer
    else:
        app = api

    uvicorn.run(app, host=host, port=port)


def gen_secret_cmd(length: int = 32) -> None:
    """Print a cryptographically strong random hex secret.

    Useful for ``XA_PASSWORD``, ``XA_CAPTCHA_KEY``, bearer tokens. Output
    is to stdout with a trailing newline; pipe it into anything.

    :param length: Byte length of the secret (hex output is 2x this).
    """
    import secrets

    print(secrets.token_hex(length))


def archive_forensics_cmd(archive_id: str) -> None:
    """Print rich forensics for an archived session as JSON.

    :param archive_id: Archive id from ``xa archive list``.
    """
    from dataclasses import asdict as _asdict
    from xa import archive as arch
    from xa import claude_fs as cfs
    from xa import store as st

    events = st.default_events_store()
    panes = st.default_pane_store()
    rec = next((r for r in arch.records(events, panes) if r.id == archive_id), None)
    if rec is None:
        print(f"error: no archive record for id '{archive_id}'", file=sys.stderr)
        sys.exit(1)

    out = {
        "id": rec.id,
        "name": rec.name,
        "cwd": rec.cwd,
        "created": rec.created,
        "gone": rec.gone,
        "gone_reason": rec.gone_reason,
        "url": rec.url,
        "claude_session_id": rec.claude_session_id,
        "forensics": rec.forensics,
    }
    if rec.cwd and rec.claude_session_id:
        home = Path(rec.claude_home or cfs.DEFAULT_CLAUDE_HOME)
        path = cfs.transcript_path(rec.cwd, rec.claude_session_id, claude_home=home)
        if path is not None:
            out["transcript_forensics"] = _asdict(cfs.transcript_forensics(path))
            out["transcript_forensics"]["transcript_path"] = str(
                out["transcript_forensics"].get("transcript_path") or ""
            )
    print(json.dumps(out, indent=2, default=str))


# --------------------------------------------------------------------------- #
# revive (Remote Control reconnection)
# --------------------------------------------------------------------------- #


def revive_cmd(
    apply: bool = False,
    include_held_elsewhere: bool = False,
    server_mode: bool = False,
    min_interval: float = 0.0,
    json_out: bool = False,
) -> None:
    """Report — and optionally reconnect — panes whose Remote Control dropped.

    Prints one line per live claude pane with its verdict, so "nothing to do"
    is legible next to how much was looked at. Sends nothing without
    ``--apply``.

    :param apply: Actually send ``/remote-control``. Off by default.
    :param include_held_elsewhere: Also reconnect sessions taken over from
        another device. This steals them back — deliberate keystroke only.
    :param server_mode: Also restart died ``claude remote-control`` servers.
    :param min_interval: Seconds before the same pane may be touched again
        (0 uses the default guard interval).
    :param json_out: Emit JSON instead of the table.
    """
    from dataclasses import asdict

    from xa import revive as rv

    guard = (
        rv.RateGuard(min_interval_sec=min_interval) if min_interval else rv.RateGuard()
    )
    panes = rv.SessionPanes()
    actions = rv.revive(
        panes=panes,
        apply=apply,
        include_held_elsewhere=include_held_elsewhere,
        rate_guard=guard,
    )
    if server_mode:
        actions = [a for a in actions if a.verdict != rv.SERVER_MODE] + [
            rv.restart_server_mode(panes[a.target], apply=apply, rate_guard=guard)
            for a in actions
            if a.verdict == rv.SERVER_MODE
        ]
    if json_out:
        print(json.dumps([asdict(a) for a in actions], indent=2, default=str))
        return
    if not actions:
        print("no live claude panes found (nothing under tmux on this host)")
        return
    print(rv.format_actions(actions))
    if not apply and any(a.would_send for a in actions):
        print("\n(dry run — re-run with --apply to send)", file=sys.stderr)


def revive_check_cmd(ticks: int = 2, json_out: bool = False) -> None:
    """Report-only revive check for a timer: silent when quiet, exit 1 when a pane needs eyes.

    Sends nothing, ever. Counts consecutive ticks each pane stays reconnectable and
    reports (and exits 1) only for panes at or past ``--ticks``.

    :param ticks: Consecutive reconnectable ticks before a pane is reported.
    :param json_out: Emit JSON for the escalated panes instead of the table.
    """
    from dataclasses import asdict

    from xa import revive as rv

    result = rv.check(ticks=ticks)
    if result.quiet:
        return
    if json_out:
        print(json.dumps([asdict(a) for a in result.escalate], indent=2, default=str))
    else:
        print(f"Remote Control dropped for {ticks}+ ticks (nothing was sent):")
        print(rv.format_actions(result.escalate))
    raise SystemExit(1)


# The subcommand name is the mapping key, so the handlers keep their own
# ``_cmd``-suffixed names (which is what the tests and the rest of the package
# call them) and the command line reads the way a user types it. That includes
# ``gen-secret``, which is not a Python identifier at all, and ``archive list``,
# whose leaf name collides with the top-level ``list``.
TOP_COMMANDS = {
    "list": list_cmd,
    "info": info_cmd,
    "history": history_cmd,
    "spawn": spawn_cmd,
    "fork": fork_cmd,
    "resume": resume_cmd,
    "kill": kill_cmd,
    "serve": serve_cmd,
    "sync": sync_cmd,
    "push": push_cmd,
    "pick": pick_cmd,
    "gen-secret": gen_secret_cmd,
    "revive": revive_cmd,
    "revive-check": revive_check_cmd,
    "telemetry-headers": telemetry_headers_cmd,
}

ARCHIVE_COMMANDS = {
    "list": archive_list_cmd,
    "log": archive_log_cmd,
    "forensics": archive_forensics_cmd,
}

# ``title``, not ``help``: the row a group gets in the *parent's* --help comes
# from ``add_parser(help=...)``, which cw feeds from ``title``. The same string
# also reaches ``add_subparsers()``, where it retitles the section heading inside
# ``xa archive --help``. See issue #13.
ARCHIVE_GROUP_KWARGS = {"title": "Postmortem archive (list, log, forensics)."}


def mk_parser() -> argparse.ArgumentParser:
    """The ``xa`` parser -- a plain :class:`argparse.ArgumentParser`, built, not run.

    Two calls rather than one ``cw.dispatch(...)`` because the ``archive`` group
    carries ``group_kwargs`` (its one-line help in the top-level listing), and a
    single mapping has nowhere to put those.
    """
    import cw

    parser = cw.mk_parser(TOP_COMMANDS, prog="xa")
    cw.add_commands(
        parser,
        ARCHIVE_COMMANDS,
        group_name="archive",
        group_kwargs=ARCHIVE_GROUP_KWARGS,
    )
    return parser


def main() -> None:
    """Entry point referenced by ``pyproject.toml``'s ``[project.scripts]``."""
    import cw

    raise SystemExit(cw.run(mk_parser()))


if __name__ == "__main__":
    main()
