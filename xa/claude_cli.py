"""Spawn, resume, and URL-resolve Claude Code sessions.

Ties ``xa.tmux`` (pane / process control), ``xa.claude_fs`` (read the
ephemeral ``~/.claude/sessions/<pid>.json`` file) and the ``claude`` CLI
binary together. Everything here targets the *local* machine; remote-host
dispatch lives in ``xa.hosts`` (Phase 6+).

Bridge URL format: ``https://claude.ai/code/<bridgeSessionId>``. The
``bridgeSessionId`` already starts with ``session_`` — do not prepend
anything.
"""

from __future__ import annotations

import contextlib
import json
import re
import secrets
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Literal, Optional, Sequence

from xa import claude_env as cenv
from xa import claude_fs as cfs
from xa import panes as pn
from xa import tmux as tm
from xa.claude_env import account_env_tokens  # noqa: F401  (re-export)


DEFAULT_CLAUDE_BIN = "claude"
CLAUDE_WEB_BASE = "https://claude.ai/code"

_URL_RE = re.compile(r"https://claude\.ai/code/session_[A-Za-z0-9_-]+")

UrlSource = Literal["session_file", "pane_capture"]


@dataclass(frozen=True)
class SpawnResult:
    """What ``spawn_session`` / ``resume_session`` return to the caller."""

    name: str
    cwd: str
    claude_pid: Optional[int]
    claude_session_id: Optional[str]
    bridge_session_id: Optional[str]
    url: Optional[str]
    url_source: Optional[UrlSource]
    warning: Optional[str]
    # When no URL turned up: the :mod:`xa.revive` verdict explaining why
    # (``needs_login``, ``needs_trust``, ...). ``None`` when a URL came
    # back, since a bridged session's pane says nothing useful.
    attention: Optional[str] = None


# --------------------------------------------------------------------------- #
# claude CLI capability detection
# --------------------------------------------------------------------------- #


# Successful --help probes are cached per binary with a TTL: claude
# self-updates while long-lived servers run, so "forever" is wrong, and
# transient probe failures (binary mid-update, box under load) must NOT
# be latched — a failure is simply retried on the next call.
_FLAGS_TTL_SEC = 900.0
_flags_cache: dict[str, tuple[float, frozenset[str]]] = {}


#: Every flag :func:`_claude_argv` can write, for a command composed without probing a binary.
ALL_FLAGS = frozenset(
    {
        cenv.BYPASS_FLAG,
        cenv.ALLOW_BYPASS_FLAG,
        cenv.MODE_FLAG,
        "--name",
        "--model",
        "--effort",
        "--remote-control",
        "--settings",
    }
)

#: What a session is started with that is to have no remote-control link: it stands above
#: the user's own settings, for this one session, and below an organisation's managed ones.
NO_REMOTE_CONTROL = json.dumps({"remoteControlAtStartup": False})

#: How long, once claude has said which session it is, one that is to have no link is
#: watched for one.
UNASKED_LINK_SEC = 5.0


def supported_cli_flags(
    claude_bin: str = DEFAULT_CLAUDE_BIN, *, ttl_sec: float = _FLAGS_TTL_SEC
) -> frozenset[str]:
    """Long-form flags advertised by ``<claude_bin> --help``, cached per binary.

    Lets spawn compose modern per-session flags (``--remote-control``,
    ``--name``, ``--model``, ``--effort``) while degrading gracefully on
    older installs. Empty set when the binary can't be executed — callers
    then omit every optional flag, matching pre-flag behavior. Only
    successful probes are cached (for ``ttl_sec``); failures are retried.
    """
    cached = _flags_cache.get(claude_bin)
    if cached is not None and time.time() - cached[0] < ttl_sec:
        return cached[1]
    text = _help_text(claude_bin)
    if text is None:
        return frozenset()
    _remember_help(claude_bin, text)
    return _flags_cache[claude_bin][1]


def _help_text(claude_bin: str) -> Optional[str]:
    """What ``<claude_bin> --help`` prints, or ``None`` when it cannot be run."""
    try:
        out = subprocess.run(
            [claude_bin, "--help"],
            capture_output=True,
            text=True,
            timeout=15.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired, ValueError):
        return None
    return out.stdout + out.stderr


def _remember_help(claude_bin: str, text: str) -> None:
    """Cache the flags and the subcommands of one ``--help``: one probe serves both."""
    now = time.time()
    _flags_cache[claude_bin] = (now, frozenset(re.findall(r"--[a-z][a-z0-9-]*", text)))
    section = text.partition("\nCommands:")[2]
    listed = re.findall(
        r"^  ([a-z][a-z0-9-]*(?:\|[a-z][a-z0-9-]*)*)", section, re.MULTILINE
    )
    names = frozenset(n for entry in listed for n in entry.split("|"))  # an alias too
    _commands_cache[claude_bin] = (now, names)


_commands_cache: dict[str, tuple[float, frozenset[str]]] = {}


def cli_subcommands(
    claude_bin: str = DEFAULT_CLAUDE_BIN, *, ttl_sec: float = _FLAGS_TTL_SEC
) -> frozenset[str]:
    """The subcommands ``<claude_bin> --help`` lists under ``Commands:``, cached like
    :func:`supported_cli_flags`; empty when the binary cannot be run."""
    cached = _commands_cache.get(claude_bin)
    if cached is not None and time.time() - cached[0] < ttl_sec:
        return cached[1]
    text = _help_text(claude_bin)
    if text is None:
        return frozenset()
    _remember_help(claude_bin, text)
    return _commands_cache[claude_bin][1]


def refuse_subcommand_prompt(prompt: Optional[str], *, commands: Iterable[str]) -> None:
    """Refuse a first message that is only a claude subcommand's name (``update``,
    ``doctor``): claude may run that command instead of taking it as a message.

    >>> refuse_subcommand_prompt("update", commands={"update", "doctor"})
    Traceback (most recent call last):
    ...
    ValueError: the prompt 'update' is the name of a claude command, which claude may run instead: say more ('please update ...')
    >>> refuse_subcommand_prompt("update the README", commands={"update"})
    """
    word = (prompt or "").strip()
    if word and word in set(commands):
        raise ValueError(
            f"the prompt {word!r} is the name of a claude command, which claude may run "
            f"instead: say more ('please {word} ...')"
        )


def without_remote_control(pid: Optional[int]) -> bool:
    """Whether the claude ``pid`` was started with :data:`NO_REMOTE_CONTROL`. ``False``
    also when its command line cannot be read."""
    if not isinstance(pid, int):
        return False
    options = cfs.process_command(pid).partition(" -- ")[0]  # then comes the prompt
    return f"--settings {NO_REMOTE_CONTROL}" in options


def _claude_argv(
    claude_bin: str,
    *,
    supported: frozenset[str],
    resume_id: Optional[str] = None,
    claude_name: Optional[str] = None,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    permission_mode: Optional[str] = None,
    allow_bypass: bool = False,
    remote_control: bool = False,
    no_remote_control: bool = False,
    prompt: Optional[str] = None,
) -> tuple[list[str], list[str]]:
    """Compose the claude invocation from what the binary supports.

    Returns ``(argv, skipped)`` where ``skipped`` lists requested flags the
    binary does not advertise. ``--remote-control`` goes last and bare so
    its optional value can never swallow a following argument. ``no_remote_control``
    turns it off for this session (:data:`NO_REMOTE_CONTROL`); with neither, the host's
    own setting decides.

    ``permission_mode`` / ``allow_bypass`` become
    :func:`xa.claude_env.permission_args` (``'bypassPermissions'`` is
    ``--dangerously-skip-permissions``; ``None``/``''`` adds nothing).

    ``prompt`` is the session's first message: it comes after ``--``, which ends the
    options, so neither a bare ``--remote-control`` nor a prompt starting with ``-`` can
    take it for a flag value.

    >>> _claude_argv('claude', supported=frozenset({'--remote-control'}),
    ...              remote_control=True, prompt='-n is a flag')[0]
    ['claude', '--remote-control', '--', '-n is a flag']

    >>> _claude_argv('claude', supported=frozenset({'--dangerously-skip-permissions'}),
    ...              resume_id='abc', permission_mode='bypassPermissions')[0]
    ['claude', '--resume', 'abc', '--dangerously-skip-permissions']
    """
    argv = [claude_bin]
    skipped: list[str] = []
    if resume_id:
        argv += ["--resume", resume_id]
    perm = cenv.permission_args(permission_mode, allow_bypass=allow_bypass)
    for i, tok in enumerate(perm):
        if not tok.startswith("--"):
            continue  # the mode value, kept or dropped with its flag
        takes_value = i + 1 < len(perm) and not perm[i + 1].startswith("--")
        if tok in supported:
            argv += perm[i : i + 2] if takes_value else [tok]
        else:
            skipped.append(tok)
    for flag, value in (
        ("--name", claude_name),
        ("--model", model),
        ("--effort", effort),
    ):
        if value is None:
            continue
        if flag in supported:
            argv += [flag, value]
        else:
            skipped.append(flag)
    if remote_control:
        if "--remote-control" in supported:
            argv.append("--remote-control")
        else:
            skipped.append("--remote-control")
    elif no_remote_control:
        if "--settings" in supported:
            argv += ["--settings", NO_REMOTE_CONTROL]
        else:
            skipped.append("--settings")
    if prompt:
        argv += ["--", prompt]
    return argv, skipped


# --------------------------------------------------------------------------- #
# URL resolution
# --------------------------------------------------------------------------- #


def _provider(panes: Optional["pn.PaneProvider"], tmux_bin: str) -> "pn.PaneProvider":
    """``panes``, else tmux (what every caller meant before pane providers existed)."""
    return panes or pn.TmuxPanes(binary=tmux_bin)


def _with(panes: Optional["pn.PaneProvider"]) -> dict:
    """``{"panes": panes}`` for a provider other than the default, else nothing: tmux
    callers (and the fakes that stand in for these functions) never see the keyword."""
    return {} if panes is None else {"panes": panes}


def find_claude_pid(
    session_name: str,
    *,
    tmux_bin: str = tm.DEFAULT_TMUX_BIN,
    panes: Optional["pn.PaneProvider"] = None,
) -> Optional[int]:
    """Return the PID of the claude process living in the pane (``session_name`` is the
    pane provider's own reference: a tmux session name, an iTerm session id).

    Walks **every** pane's process tree (a claude can live in any window
    of a multi-window session, not just the first pane). Recognizes both
    the native binary (``comm == "claude"``) and npm/bun installs.
    """
    for root in _provider(panes, tmux_bin).pane_pids(session_name):
        for pid in (root, *tm.descendants(root)):
            if cfs._looks_like_claude(pid):
                return pid
    return None


def pid_is_claude(pid: int) -> bool:
    """Portable positive identity check — used before ever signaling a pid.

    Liveness (:func:`xa.claude_fs.ephemeral_session_alive`) proves a
    process exists; this proves it is actually a claude, so a stale
    ephemeral file whose pid got recycled can never direct a kill at an
    unrelated process. The same check as :func:`find_claude_pid`'s: ``/proc`` where
    available, ``ps`` otherwise.
    """
    return cfs._looks_like_claude(pid)


def tmux_session_dedicated_to(
    session_name: str,
    claude_pid: Optional[int],
    *,
    tmux_bin: str = tm.DEFAULT_TMUX_BIN,
) -> bool:
    """Is killing this whole tmux session equivalent to killing this claude?

    True iff the session consists of a single pane whose claude is
    ``claude_pid``. xa-spawned sessions always qualify; a claude living in
    one window of a user's multi-window workspace never does — killing
    the session there would destroy unrelated panes, so callers must fall
    back to signaling the pid instead.
    """
    if claude_pid is None:
        return False
    if len(tm.pane_pids(session_name, binary=tmux_bin)) != 1:
        return False
    return find_claude_pid(session_name, tmux_bin=tmux_bin) == claude_pid


def _extract_url_from_text(text: str) -> Optional[str]:
    m = _URL_RE.search(text)
    return m.group(0) if m else None


def resolve_bridge_url(
    session_name: str,
    *,
    claude_home: Path = cfs.DEFAULT_CLAUDE_HOME,
    tmux_bin: str = tm.DEFAULT_TMUX_BIN,
    scrape_lines: int = 400,
    panes: Optional["pn.PaneProvider"] = None,
) -> tuple[Optional[str], Optional[UrlSource]]:
    """Return ``(url, source)`` for a live claude session hosted in a pane.

    Primary path: find the claude descendant pid → read
    ``~/.claude/sessions/<pid>.json`` → take ``bridgeSessionId``.
    Fallback: regex-scrape ``capture-pane`` output for the full URL.
    """
    provider = _provider(panes, tmux_bin)
    pid = find_claude_pid(session_name, tmux_bin=tmux_bin, **_with(panes))
    if pid is not None:
        data = cfs.read_ephemeral_session(pid, claude_home=claude_home)
        if data and (bridge := data.get("bridgeSessionId")):
            return f"{CLAUDE_WEB_BASE}/{bridge}", "session_file"
    pane = provider.capture(session_name, lines=scrape_lines)
    url = _extract_url_from_text(pane)
    if url:
        return url, "pane_capture"
    return None, None


# --------------------------------------------------------------------------- #
# readiness handshake
# --------------------------------------------------------------------------- #


def wait_for_bridge_url(
    session_name: str,
    *,
    claude_home: Path,
    tmux_bin: str,
    deadline: float,
    poll_sec: float = 0.5,
    panes: Optional["pn.PaneProvider"] = None,
    locate: Optional[Callable[[], Optional[str]]] = None,
    give_up: Optional[Callable[[], bool]] = None,
) -> tuple[Optional[str], Optional[UrlSource]]:
    """Poll the ephemeral session file until a bridge URL appears or the deadline passes.

    ``locate`` is asked before each look what reaches the pane now (default:
    ``session_name`` throughout); its ``None``, the session is over, ends the wait.
    ``give_up`` is asked after each look that found no URL; ``True`` ends the wait too.

    Nothing is typed into the pane. Claude Code connects Remote Control by
    itself — from the ``--remote-control`` flag :func:`_claude_argv` passes,
    or from the host's ``remoteControlAtStartup`` setting — and records the
    ``bridgeSessionId`` when it does. This function's whole job is to wait
    for that write.

    Until 0.1.10 this drove the TUI instead: dismissing the workspace-trust
    prompt with a blind Enter and sending ``/remote-control`` once a prompt
    glyph appeared. That emulated, by scraping and typing, what the flag and
    the setting do properly — and every upstream redraw was a chance for it
    to type into the wrong thing. See :mod:`xa.revive` for the pane reading
    that *is* still warranted: reconnecting a session whose Remote Control
    dropped is a gap Claude Code genuinely leaves open.
    """
    while True:
        ref = locate() if locate else session_name
        if ref is None:
            return None, None
        url, src = resolve_bridge_url(
            ref, claude_home=claude_home, tmux_bin=tmux_bin, **_with(panes)
        )
        if url:
            return url, src
        if time.time() >= deadline or (give_up and give_up()):
            return None, None
        time.sleep(poll_sec)


def diagnose_bridgeless(
    session_name: str,
    *,
    claude_pid: Optional[int] = None,
    tmux_bin: str = tm.DEFAULT_TMUX_BIN,
    panes: Optional["pn.PaneProvider"] = None,
) -> tuple[Optional[str], Optional[str]]:
    """Why has this session no bridge URL? Returns ``(verdict, hint)``.

    One pane capture, classified by :func:`xa.revive.classify` — the single
    rule engine for reading a claude pane. Only meaningful for a session
    with no bridge id: a connected session's pane renders conversation text,
    which may legitimately quote ``/login``.
    """
    from xa import revive as rv  # local import: revive imports this module

    pane = _provider(panes, tmux_bin).capture(session_name, lines=60)
    ref = rv.PaneRef(
        target=session_name,
        claude_pid=claude_pid,
        no_remote_control=without_remote_control(claude_pid),
    )
    verdict = rv.classify(rv.Probe(text=pane.lower(), ref=ref))
    return verdict, rv.hint_for(verdict, tmux_name=session_name)


# --------------------------------------------------------------------------- #
# spawn / resume
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class PendingSpawn:
    """A launched tmux session whose bridge-URL handshake hasn't finished.

    Returned by :func:`prepare_spawn` — the fast, synchronous part (tmux
    session exists, pane log piping, ``created`` archive event emitted).
    Pass it to :func:`complete_spawn` to run the slow part (URL wait,
    prompt dismissal); services may do that from a background thread so
    the caller gets an immediate acknowledgment.
    """

    name: str
    cwd: str
    claude_home: Path
    tmux_bin: str
    deadline: float
    warning: Optional[str]
    archive_ctx: Optional["_ArchiveCtx"]
    # Where the pane lives (``None`` reads as tmux, which every caller made before
    # pane providers existed).
    address: Optional[pn.PaneAddress] = None
    # The provider that made the pane, so the handshake reads it the same way
    # (``None``: tmux).
    panes: Optional["pn.PaneProvider"] = None
    # Whether a link is asked for. ``False``: Remote Control is off for this session, so
    # there is little to wait for; ``None``: none is asked for, but one may come.
    remote_control: Optional[bool] = True


def launch_command(
    cwd: str,
    argv: list[str],
    *,
    claude_home: Path,
    telemetry=None,
    environ: Optional[dict] = None,
    markers: Sequence[str] = cenv.SESSION_VARS,
    exec_: bool = True,
) -> str:
    """The shell line that runs ``argv`` (claude) in ``cwd`` under ``claude_home``'s account.

    ``cd <cwd> && exec env -u ... K=V ... claude ...``, each token quoted. Only the
    account's own variables go on the line (:func:`xa.claude_env.account_env_tokens`),
    never a secret.

    The defaults suit a pane this process spawns: every session marker unset, the
    ``CLAUDE*`` names of this process's environment (``environ``, default ``os.environ``)
    stated, and ``exec``, so the pane ends with claude. A line a person pastes wants
    ``environ={}, markers=cenv.PASTE_MARKERS, exec_=False``: a short ``env`` list, and
    quitting claude leaves their shell (a terminal tab, an ssh connection) open. Without
    ``exec`` a telemetry export would outlive claude in that shell, so the line then runs in
    a subshell.

    >>> launch_command('/w', ['claude'], claude_home=Path('/h/.claude'), environ={},
    ...                markers=(), exec_=False)
    'cd /w && env -u CLAUDE_PROFILE -u ANTHROPIC_API_KEY CLAUDE_CONFIG_DIR=/h/.claude claude'

    ``telemetry`` (a :class:`xa.telemetry.TelemetryProfile`, default ``None``) adds its
    trace-export variables and, when it has headers, a pane-side ``export`` that reads
    them from their file when the pane starts: the line holds the expression, not the value.

    >>> launch_command('/w', ['claude', '--resume', 'x'], claude_home=Path('/h/.claude'))[:12]
    'cd /w && exe'
    """
    traces = telemetry.traces() if telemetry else None
    tokens = cenv.account_env_tokens(
        Path(claude_home), environ=environ, markers=markers, telemetry=traces
    ) + list(argv)
    export = telemetry.shell_export() if telemetry else ""
    # the export runs before the cd: ``python -m xa`` puts the cwd on sys.path, and the
    # session's folder is not trusted code
    head = (f"{export} && " if export else "") + f"cd {shlex.quote(cwd)} && "
    line = head + ("exec " if exec_ else "") + " ".join(shlex.quote(a) for a in tokens)
    return f"( {line} )" if export and not exec_ else line


def prepare_spawn(
    name: str,
    *,
    cwd: str,
    resume_id: Optional[str] = None,
    claude_bin: str = DEFAULT_CLAUDE_BIN,
    claude_home: Path = cfs.DEFAULT_CLAUDE_HOME,
    tmux_bin: str = tm.DEFAULT_TMUX_BIN,
    url_timeout_sec: float = 120.0,
    auto_remote_control: bool = True,
    claude_name: Optional[str] = None,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    permission_mode: Optional[str] = None,
    allow_bypass: bool = False,
    pane_log_path: Optional[Path] = None,
    archive_store=None,
    pane_store=None,
    archive_id: Optional[str] = None,
    telemetry=None,
    panes: Optional["pn.PaneProvider"] = None,
    trust_folder: bool = False,
    prompt: Optional[str] = None,
) -> PendingSpawn:
    """Launch the session's pane and return without waiting for the URL.

    ``panes`` is the :class:`xa.panes.PaneProvider` that hosts the pane (default:
    tmux, with ``tmux_bin``).

    Composes per-session claude flags (``--name`` / ``--model`` /
    ``--effort`` / ``--remote-control``) when the installed binary
    supports them; requested-but-unsupported flags are reported in
    ``PendingSpawn.warning`` rather than failing the spawn.

    ``auto_remote_control`` passes ``--remote-control``, which is how xa
    asks for Remote Control now — a documented CLI flag, not a keystroke
    sent at a TUI. On a claude too old to advertise it, the host's
    ``remoteControlAtStartup`` setting is the remaining path, so the
    warning says so rather than falling back to typing. ``False`` turns Remote
    Control off for this session, whatever the user's settings say
    (:data:`NO_REMOTE_CONTROL`). Whether a resumed session that had a link then stays
    without one is not in Claude Code's docs.

    ``claude_home`` is also the session's *account*: the pane runs claude
    under it (:func:`account_env_tokens`), whatever the tmux server's own
    environment says. ``permission_mode`` / ``allow_bypass`` are passed to
    :func:`_claude_argv`. ``telemetry`` is a :class:`xa.telemetry.TelemetryProfile`
    (opt-in OTLP trace export; see :func:`launch_command`). ``trust_folder`` pre-accepts the
    workspace-trust prompt for ``cwd`` (:func:`xa.trust.preseed_trust`) so a headless pane is not
    left waiting on it; off by default, since trusting a folder lets it run its hooks.
    ``prompt`` is the session's first message (see :func:`_claude_argv`).
    """
    if prompt:  # before anything is changed for a spawn it refuses (the folder's trust)
        refuse_subcommand_prompt(prompt, commands=cli_subcommands(claude_bin))
    if not Path(cwd).is_dir():
        raise FileNotFoundError(f"cwd does not exist: {cwd}")
    if trust_folder:
        from xa.trust import preseed_trust

        preseed_trust(cwd, claude_home=Path(claude_home))
    supported = supported_cli_flags(claude_bin)
    argv, skipped = _claude_argv(
        claude_bin,
        supported=supported,
        resume_id=resume_id,
        claude_name=claude_name,
        model=model,
        effort=effort,
        permission_mode=permission_mode,
        allow_bypass=allow_bypass,
        remote_control=auto_remote_control,
        no_remote_control=not auto_remote_control,
        prompt=prompt,
    )
    shell_cmd = launch_command(
        cwd, argv, claude_home=Path(claude_home), telemetry=telemetry
    )

    ctx, ctx_pane_log, _sid = _build_archive_ctx(
        archive_store=archive_store, pane_store=pane_store, archive_id=archive_id
    )
    explicit_panes = (
        panes  # None: the default tmux, which the handshake reads as before
    )
    panes = panes or pn.TmuxPanes(binary=tmux_bin)
    address = panes.create(name, command=shell_cmd)
    pane_log = pane_log_path or ctx_pane_log
    made = getattr(address, "made", None)
    if pane_log is not None:
        # what was made, not its name: that may be written otherwise, or be another target
        stream_made = getattr(panes, "stream_made", None) if made else None
        try:
            pane_log.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if stream_made:
                stream_made(made, pane_log)
            else:
                panes.stream_to_file(address.ref, pane_log)
        except (pn.PaneUnsupported, OSError, RuntimeError):
            # the provider cannot stream, the folder cannot be made, or the pane is
            # gone or did not answer: the session was started all the same
            pane_log = None
    if ctx is not None:
        # the session runs by now: a log that cannot be written must not lose it
        with contextlib.suppress(OSError):
            ctx.emit_created(
                name=name,
                cwd=cwd,
                pane_log=pane_log,
                tmux_bin=tmux_bin,
                claude_home=claude_home,
                made=made,
            )
        if pane_store is not None:  # a listing does this too, where there is one
            from xa.archive import limit_pane_logs  # local import to avoid cycle

            with contextlib.suppress(
                Exception
            ):  # the session runs: nothing here may fail it
                limit_pane_logs(archive_store, pane_store)

    warnings = []
    hard_skips = [
        f
        for f in skipped
        if f
        in (
            "--model",
            "--effort",
            cenv.BYPASS_FLAG,
            cenv.ALLOW_BYPASS_FLAG,
            cenv.MODE_FLAG,
        )
    ]
    if hard_skips:
        warnings.append(
            "Installed claude does not support "
            + ", ".join(hard_skips)
            + " — spawned without."
        )
    if "--remote-control" in skipped:
        # The flag is xa's primary path. When the binary is too old for it,
        # the host's own auto-connect setting is the only one left, so say
        # which of the two fixes this host actually needs.
        if cfs.remote_control_at_startup(claude_home=claude_home):
            warnings.append(
                "Installed claude does not support --remote-control; relying "
                'on this host\'s "remoteControlAtStartup" setting instead.'
            )
        else:
            warnings.append(
                "Installed claude does not support --remote-control, and this "
                'host does not set "remoteControlAtStartup": true in '
                "~/.claude/settings.json — the session will not be reachable "
                "from claude.ai. Update claude, or turn that setting on."
            )
    remote_control: Optional[bool] = auto_remote_control
    if "--settings" in skipped:
        at_startup = cfs.remote_control_at_startup(claude_home=claude_home)
        if at_startup is not False:
            remote_control = None
            warnings.append(
                "Installed claude is not seen to take --settings, so xa cannot turn Remote "
                "Control off for this session: "
                + (
                    'this host\'s "remoteControlAtStartup" setting turns it on.'
                    if at_startup
                    else "it gets a link if this host turns it on at startup."
                )
            )
    warning = " ".join(warnings) if warnings else None
    return PendingSpawn(
        name=name,
        cwd=cwd,
        claude_home=claude_home,
        tmux_bin=tmux_bin,
        deadline=time.time() + url_timeout_sec,
        warning=warning,
        archive_ctx=ctx,
        address=address,
        panes=explicit_panes,
        remote_control=remote_control,
    )


def complete_spawn(pending: PendingSpawn) -> SpawnResult:
    """Blocking half of the spawn: wait for the URL, then report.

    Safe to call from a background thread — all state it touches (tmux,
    ``~/.claude/sessions/``, the append-only events log) is shared
    machine-wide, not per-process.

    The URL wait, the pid walk and the failure diagnosis read the pane through the
    provider that made it (``pending.panes``; tmux when absent), by the address's own
    reference: a tmux session name, an iTerm session id.

    A session that is to have no link is waited for until claude has said which session
    it is, and :data:`UNASKED_LINK_SEC` more. What shows by then is reported: a link all
    the same, a prompt it is stuck at, its end. What comes later is not seen.
    """
    panes = pending.panes
    ref = pending.address.ref if pending.address is not None else pending.name

    ask = getattr(_provider(panes, pending.tmux_bin), "locate", None)

    def locate() -> Optional[str]:
        return ask(pending.address) if ask and pending.address is not None else ref

    def look() -> tuple[Optional[str], Optional[int], dict]:
        now = locate()
        pid = (
            find_claude_pid(now, tmux_bin=pending.tmux_bin, **_with(panes))
            if now
            else None
        )
        data = (
            cfs.read_ephemeral_session(pid, claude_home=pending.claude_home)
            if pid is not None
            else None
        )
        return now, pid, data or {}

    seen: dict = {}
    until: Optional[float] = None

    def no_link_to_expect() -> bool:
        nonlocal seen, until
        if until is None:
            _, _, seen = look()
            if seen.get("sessionId"):
                until = time.time() + UNASKED_LINK_SEC
        return until is not None and time.time() >= until

    asked = bool(pending.remote_control)
    url, src = wait_for_bridge_url(
        ref,
        claude_home=pending.claude_home,
        tmux_bin=pending.tmux_bin,
        deadline=pending.deadline,
        locate=locate,
        **({"give_up": no_link_to_expect} if pending.remote_control is False else {}),
        **_with(panes),
    )
    now, claude_pid, data = look()
    data = data or seen
    running = bool(data.get("sessionId"))
    warnings = [pending.warning] if pending.warning else []
    attention: Optional[str] = None
    if url and not asked:
        if pending.remote_control is False:  # else the first warning says it
            warnings.append(
                "There is a remote-control URL though none was asked for: the settings of "
                "this host may turn Remote Control on (managed ones outrank what xa passes)."
            )
    elif not url and now is None:
        before = "remote-control URL" if asked else None if running else "session id"
        warnings.append(
            f"The session {pending.name!r} ended"
            + (f" before it had a {before}" if before else "")
            + ": run claude in that folder to see what it says."
        )
    elif not url:
        from xa import revive as rv  # local import: revive imports this module

        # One capture, once the wait is over — not a scrape every poll.
        attention, hint = diagnose_bridgeless(
            now, claude_pid=claude_pid, tmux_bin=pending.tmux_bin, **_with(panes)
        )
        # a first message may quote what the other verdicts go by
        if asked or attention in rv.BLOCKED_ON_HUMAN | {rv.NO_CLAUDE}:
            warnings.append(
                hint
                or "Session created but no remote-control URL detected yet — try refreshing."
            )
        else:  # only that it has no link, as was asked
            attention = None
            if not running:
                warnings.append(
                    "Session created, but claude has not said yet which session it is."
                )
    result = SpawnResult(
        name=pending.name,
        cwd=pending.cwd,
        claude_pid=claude_pid,
        claude_session_id=(data or {}).get("sessionId"),
        bridge_session_id=(data or {}).get("bridgeSessionId"),
        url=url,
        url_source=src,
        warning="; ".join(warnings) if warnings else None,
        attention=attention,
    )
    if pending.archive_ctx is not None and (url or result.claude_session_id):
        with contextlib.suppress(OSError):
            pending.archive_ctx.emit_url_acquired(
                name=pending.name,
                url=url,
                claude_session_id=result.claude_session_id,
                claude_pid=claude_pid,
            )
    return result


@dataclass
class _ArchiveCtx:
    """Internal adapter passed to ``_run_spawn`` for event emission.

    Kept private so ``xa.archive`` owns the schema end-to-end. Callers
    use :func:`spawn_session` / :func:`resume_session` with the public
    ``archive_store`` / ``pane_store`` / ``archive_id`` kwargs instead.
    """

    events_store: object
    archive_id: str

    def emit_created(
        self,
        *,
        name: str,
        cwd: str,
        pane_log: Optional[Path],
        tmux_bin: str,
        claude_home: Optional[Path] = None,
        made: Optional[tuple[int, str]] = None,
    ) -> None:
        """``made`` is which session tmux made (:func:`xa.tmux.new_session`), else the
        one that has the name is taken."""
        from xa import archive as arch  # local import to avoid cycle

        live = tm.list_sessions(binary=tmux_bin)
        if made:
            found = (t for t in live if (t.server_pid, t.session_id) == made)
        else:  # tmux did not say which one it made
            found = (t for n in tm.names_for(name) for t in live if t.name == n)
        pane = next(found, None)
        server, session_id = made or (
            (pane.server_pid, pane.session_id) if pane else (0, None)
        )
        arch.append_created(
            self.events_store,
            id=self.archive_id,
            name=name,
            cwd=cwd,
            claude_bin=DEFAULT_CLAUDE_BIN,
            tmux_created_ts=pane.created if pane else None,
            pane_log=str(pane_log) if pane_log else None,
            tmux_server_pid=server or None,
            tmux_session_id=session_id,
            tmux_program=cfs.process_name(server) if server else None,
            claude_home=claude_home,
        )

    def emit_url_acquired(
        self, *, name: str, url: Optional[str], claude_session_id, claude_pid
    ) -> None:
        from xa import archive as arch

        arch.append_url_acquired(
            self.events_store,
            id=self.archive_id,
            name=name,
            url=url,
            claude_session_id=claude_session_id,
            claude_pid=claude_pid,
        )


def new_archive_id() -> str:
    """Fresh 12-char hex id used as the key for pane logs + archive events."""
    return secrets.token_hex(6)


def _build_archive_ctx(
    *, archive_store, pane_store, archive_id: Optional[str]
) -> tuple[Optional[_ArchiveCtx], Optional[Path], Optional[str]]:
    if archive_store is None:
        return None, None, None
    sid = archive_id or new_archive_id()
    pane_log = pane_store.path_for(sid) if pane_store is not None else None
    return _ArchiveCtx(events_store=archive_store, archive_id=sid), pane_log, sid


def spawn_session(
    name: str,
    *,
    cwd: str,
    claude_bin: str = DEFAULT_CLAUDE_BIN,
    claude_home: Path = cfs.DEFAULT_CLAUDE_HOME,
    tmux_bin: str = tm.DEFAULT_TMUX_BIN,
    url_timeout_sec: float = 120.0,
    auto_remote_control: bool = True,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    permission_mode: Optional[str] = None,
    pane_log_path: Optional[Path] = None,
    archive_store=None,
    pane_store=None,
    archive_id: Optional[str] = None,
    telemetry=None,
    trust_folder: bool = False,
    panes: Optional["pn.PaneProvider"] = None,
    prompt: Optional[str] = None,
) -> SpawnResult:
    """Create a detached tmux session running ``claude`` in ``cwd``.

    ``trust_folder``, ``panes`` (a pane provider other than tmux, e.g. iTerm on a
    Mac) and ``prompt`` (the first message) are passed to :func:`prepare_spawn`.

    Waits up to ``url_timeout_sec`` for the bridge URL to appear, dismissing
    the "trust this folder" prompt and enabling remote control (via the
    ``--remote-control`` flag on modern claude binaries, or the TUI
    handshake on older ones). The session name is also passed to
    ``claude --name`` so the Claude-side display name matches; ``model``
    and ``effort`` become per-session ``--model`` / ``--effort`` flags.

    If ``archive_store`` (and optionally ``pane_store``) are given, emits
    ``created`` + ``url_acquired`` events to the archive and pipes the pane
    output to a file under ``pane_store``.

    Services that want an immediate return should call
    :func:`prepare_spawn` and run :func:`complete_spawn` in the background
    instead — this function is simply the composition of the two.
    """
    pending = prepare_spawn(
        name,
        cwd=cwd,
        claude_bin=claude_bin,
        claude_home=claude_home,
        tmux_bin=tmux_bin,
        url_timeout_sec=url_timeout_sec,
        auto_remote_control=auto_remote_control,
        claude_name=name,
        model=model,
        effort=effort,
        permission_mode=permission_mode,
        pane_log_path=pane_log_path,
        archive_store=archive_store,
        pane_store=pane_store,
        archive_id=archive_id,
        telemetry=telemetry,
        trust_folder=trust_folder,
        panes=panes,
        prompt=prompt,
    )
    return complete_spawn(pending)


def resume_session(
    claude_session_id: str,
    *,
    cwd: str,
    name: Optional[str] = None,
    claude_bin: str = DEFAULT_CLAUDE_BIN,
    claude_home: Path = cfs.DEFAULT_CLAUDE_HOME,
    tmux_bin: str = tm.DEFAULT_TMUX_BIN,
    url_timeout_sec: float = 120.0,
    auto_remote_control: bool = True,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    permission_mode: Optional[str] = None,
    allow_bypass: bool = False,
    pane_log_path: Optional[Path] = None,
    archive_store=None,
    pane_store=None,
    archive_id: Optional[str] = None,
    telemetry=None,
    panes: Optional["pn.PaneProvider"] = None,
) -> SpawnResult:
    """Launch ``claude --resume <id>`` in a new detached tmux session (or in a pane of
    ``panes``, see :func:`prepare_spawn`).

    A user-supplied ``name`` is also passed to ``claude --name`` (renaming
    the resumed session's display name); the auto-generated fallback name
    is tmux-only so a resume never clobbers the session's existing name.
    """
    # Only an explicit caller-chosen name becomes the claude display name.
    claude_name = name
    if name is None:
        # Auto-name: <claude_session_id-short>-r{n}.
        live = {s.name for s in tm.list_sessions(binary=tmux_bin)}
        base = f"resumed-{claude_session_id[:8]}"
        name = next(
            (f"{base}-r{i}" for i in range(1, 100) if f"{base}-r{i}" not in live),
            base,
        )
    pending = prepare_spawn(
        name,
        cwd=cwd,
        resume_id=claude_session_id,
        claude_bin=claude_bin,
        claude_home=claude_home,
        tmux_bin=tmux_bin,
        url_timeout_sec=url_timeout_sec,
        auto_remote_control=auto_remote_control,
        claude_name=claude_name,
        model=model,
        effort=effort,
        permission_mode=permission_mode,
        allow_bypass=allow_bypass,
        pane_log_path=pane_log_path,
        archive_store=archive_store,
        pane_store=pane_store,
        archive_id=archive_id,
        telemetry=telemetry,
        panes=panes,
    )
    return complete_spawn(pending)
