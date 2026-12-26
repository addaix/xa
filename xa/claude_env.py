"""The environment and flags a fresh ``claude`` process starts with: account and permissions.

No xa imports and no third-party ones: this is the lowest layer, so that any
launcher (xa's tmux panes, crowsnest's spawner, a future terminal-tab provider)
can import one copy of the rules instead of re-deriving them.

**Account.** Claude Code picks its account by ``CLAUDE_CONFIG_DIR`` (config,
credentials and transcripts all move with it), and reaches the *default* home
only by the variable's absence. A command line handed to tmux runs in a shell
whose environment is the tmux *server's*, which belongs to whoever started the
server: possibly another account, possibly a session long gone, whose identity
markers (``CLAUDECODE``, ``CLAUDE_CODE_SESSION_ID``, its messaging socket, its
effort) would make the new process register as that dead session's child.
:func:`env_prefix` therefore states every variable it controls either way round:
set when the child should have it, unset (``env -u``) when not. ``tmux -e`` can
only set, so it cannot express the default home.

**Permissions.** :func:`permission_args` turns a mode into flags,
:func:`bypass_refused` says where claude would refuse the bypass flags (root,
unless ``IS_SANDBOX=1``; the refusal is invisible behind tmux), and
:func:`resume_permission` picks the mode a resumed session comes back in.

Moved here from ``crowsnest.spawn`` (thorwhalen/xa#23), whose tests and
derivation notes it keeps; crowsnest is to import it from here.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlsplit


#: Claude Code's account variable, and the home it means when unset.
HOME_ENV_VAR = "CLAUDE_CONFIG_DIR"
DFLT_HOME = "~/.claude"

#: The variables that select which account a session runs under. A shell profile
#: scheme commonly pairs ``CLAUDE_CONFIG_DIR`` with a ``CLAUDE_PROFILE`` label and
#: re-derives one from the other, so the two travel together or not at all.
ACCOUNT_VARS = (HOME_ENV_VAR, "CLAUDE_PROFILE")
_PROFILE_VAR = "CLAUDE_PROFILE"

#: xa's own choice of home, which it reads before :data:`HOME_ENV_VAR`. A line that xa
#: starts a session with unsets it, so an xa run inside finds the session's own account.
XA_HOME_VAR = "XA_CLAUDE_HOME"

#: Variables a new session must not inherit whatever they are set to: they would
#: override the account the home selects (an API key that bills elsewhere).
DROPPED_VARS = ("ANTHROPIC_API_KEY",)

#: What picks an account over the home's own login: tokens and keys, the scopes a refresh
#: token is read with, ``ANTHROPIC_PROFILE`` (while it is set, Claude Code leaves its saved
#: sign-in aside), ``ANTHROPIC_CONFIG_DIR`` (the folder of those profiles, whose active one may
#: count too), and the identity token (or its file) and rule of a workload's federated
#: sign-in (the rule names the account it acts as, and counts once the organization id is set
#: too: https://code.claude.com/docs/en/authentication). ``ANTHROPIC_CUSTOM_HEADERS`` is one
#: of them because it is sent with every request and may hold a gateway's key, and
#: ``ANTHROPIC_BASE_URL`` because a gateway is part of how one account is set up: a home that
#: needs one has it in the ``env`` of its ``settings.json``. ``ANTHROPIC_UNIX_SOCKET`` is
#: such an address too, and ``CLAUDE_CODE_USE_GATEWAY`` says how to treat one. A cloud is
#: part of an account's setup in the same way, so the switch that turns one on
#: (``CLAUDE_CODE_USE_BEDROCK`` and its like) and the address it is reached at
#: (``ANTHROPIC_FOUNDRY_RESOURCE`` names one) are here, always both: with the switch
#: alone, a session set up for a gateway would go to that cloud directly, on the machine's own
#: sign-in there, and be billed to it. The names are those of the 2.1.358 binary. Like
#: ``CLAUDE_PROFILE`` they travel only with the account they belong to: a line made from an environment
#: whose home is another than the line's unsets them, so a token exported for one account
#: cannot run a session of another (#50). They are never written on a line (``ps`` and
#: tmux would show them): kept, they are left to the shell.
#: The clouds' general settings (``AWS_PROFILE``, ``AWS_ACCESS_KEY_ID``) are left alone: a
#: session's own tools use them. They may use ``AWS_BEARER_TOKEN_BEDROCK`` too, and lose it
#: with the account it belongs to.
CREDENTIAL_VARS = (
    "CLAUDE_CODE_OAUTH_TOKEN",
    "CLAUDE_CODE_OAUTH_REFRESH_TOKEN",
    "CLAUDE_CODE_OAUTH_SCOPES",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_PROFILE",
    "ANTHROPIC_CONFIG_DIR",
    "ANTHROPIC_IDENTITY_TOKEN",
    "ANTHROPIC_IDENTITY_TOKEN_FILE",
    "ANTHROPIC_FEDERATION_RULE_ID",
    "ANTHROPIC_FOUNDRY_AUTH_TOKEN",
    "ANTHROPIC_FOUNDRY_API_KEY",
    "ANTHROPIC_AWS_API_KEY",
    "AWS_BEARER_TOKEN_BEDROCK",
    "ANTHROPIC_CUSTOM_HEADERS",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_UNIX_SOCKET",
    "CLAUDE_CODE_USE_GATEWAY",
    "CLAUDE_CODE_USE_BEDROCK",
    "ANTHROPIC_BEDROCK_BASE_URL",
    "CLAUDE_CODE_USE_MANTLE",
    "ANTHROPIC_BEDROCK_MANTLE_BASE_URL",
    "CLAUDE_CODE_USE_VERTEX",
    "ANTHROPIC_VERTEX_BASE_URL",
    "CLAUDE_CODE_USE_FOUNDRY",
    "ANTHROPIC_FOUNDRY_BASE_URL",
    "ANTHROPIC_FOUNDRY_RESOURCE",
    "CLAUDE_CODE_USE_ANTHROPIC_AWS",
    "ANTHROPIC_AWS_BASE_URL",
    "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
    "ANTHROPIC_GOOGLE_CLOUD_BASE_URL",
)

#: The ``CLAUDE*`` variables that identify *one running session* -- who it is, what
#: started it, how to talk to it -- named so that :func:`env_prefix` can unset them
#: whether or not *this* process has them (a tmux server keeps the markers of the
#: session that started it and hands them to every pane it opens afterwards).
#:
#: *Identity, not configuration.* Claude Code reads hundreds of ``CLAUDE*``
#: variables, nearly all settings a person may deliberately export; those stay.
#: Derived by matching the identity families (session and background-job plumbing,
#: messaging and bridge sockets, job and project directories) against the name table
#: of the ``claude`` binary (``strings $(command -v claude) | grep -oE
#: 'CLAUDE[A-Z0-9_]*'``), not typed out; last against 2.1.354, which added the starter's
#: hand-off (``CLAUDE_CODE_STARTER_*``), what a session gives its children (its notes
#: folder, a coredump filter), more identity tokens, and what a session hands the one that
#: replaces it (a bridge reattach, a resume, a relaunch: ``*_REATTACH_*``, ``*_RESUME_FROM_*``,
#: ``*_RELAUNCH_*``). Left out on purpose: ``CLAUDE_CODE_TASK_LIST_ID`` (a person shares one
#: task list across sessions with it; ``CLAUDE_INTERNAL_SESSION_TASK_LIST_ID`` is the marker),
#: ``CLAUDE_SESSION_SURFACE`` (a placeholder in prompt text, not a variable), the resume tuning
#: (``CLAUDE_CODE_RESUME_THRESHOLD_MINUTES``, ``*_RESUME_TOKEN_THRESHOLD``, ``*_TOLERATES_*``,
#: ``*_CACHE_WARM``, ``*_FILES_KEPT``, ``*_HINT_COMMAND``, ``*_SESSIONSTART_HOOKS_WAIT_MS``,
#: ``*_SHOWS_CUT_OFF_CALLS``, ``*_INTERRUPTED_TURN_MAX_AGE_MS``) and the reattach switches
#: (``*_REATTACH_NO_BACKFILL``, ``*_REATTACH_OUTBOUND_ONLY``), which read as settings.
#: ``CLAUDE_CODE_RESUME_INTERRUPTED_TURN`` and ``CLAUDE_CODE_RESUME_PROMPT`` are left out too:
#: a program that starts claude asks for something with them, and no session resumed with
#: ``--resume`` had them in its environment (ten looked at, 2.1.351 to 2.1.358, #65). The three
#: ``CLAUDE_CODE_TMUX_*`` names are what ``claude --worktree --tmux`` gives the session it
#: opens, seen in a live one (2.1.358). Re-derive this list when Claude Code grows a new
#: family; ``test_session_vars_covers_every_marker_this_live_session_carries`` is the
#: tripwire. Account variables are deliberately absent: see :data:`ACCOUNT_VARS`.
SESSION_VARS = (
    "CLAUDECODE",
    "CLAUDE_AGENT_SDK_VERSION",
    "CLAUDE_BG_AUTH_SNAPSHOT_PATH",
    "CLAUDE_BG_AUTO_MEMORY_OFF",
    "CLAUDE_BG_BACKEND",
    "CLAUDE_BG_CARRIED_PROMPTS_SHA256",
    "CLAUDE_BG_CLAIM_AUTH",
    "CLAUDE_BG_DISPATCHER_RATE_LIMIT_TIER",
    "CLAUDE_BG_DISPATCHER_SUBSCRIPTION_TYPE",
    "CLAUDE_BG_DISPATCH_ENTRYPOINT",
    "CLAUDE_BG_GATEWAY_WITHHELD",
    "CLAUDE_BG_ISOLATION",
    "CLAUDE_BG_LAUNCH_MODEL_REQUEST",
    "CLAUDE_BG_LEAD_JOB_DIR",
    "CLAUDE_BG_MEMORY_TOGGLED_OFF",
    "CLAUDE_BG_POST_CLEAR_RESPAWN",
    "CLAUDE_BG_PTY_AUTH",
    "CLAUDE_BG_RELOAD_NETWORK_RULES",
    "CLAUDE_BG_RENDEZVOUS_SOCK",
    "CLAUDE_BG_RV_AUTH",
    "CLAUDE_BG_SESSION_CREDENTIAL",
    "CLAUDE_BG_SESSION_PERMISSION_RULES",
    "CLAUDE_BG_SOCKET_TOKENS_PATH",
    "CLAUDE_BG_SOURCE",
    "CLAUDE_BG_STARTUP_WEDGE_MS",
    "CLAUDE_BG_TCC_DISCLAIMED",
    "CLAUDE_BG_WORKSPACE_TRUSTED",
    "CLAUDE_BRIDGE_REATTACH_OWNER_ACCT",
    "CLAUDE_BRIDGE_REATTACH_OWNER_ORG",
    "CLAUDE_BRIDGE_REATTACH_SEQ",
    "CLAUDE_BRIDGE_REATTACH_SESSION",
    "CLAUDE_CODE_BRIDGE_SESSION_ID",
    "CLAUDE_CODE_CCR_WORKER_SOCKET",
    "CLAUDE_CODE_CHILD_NOTES_DIR",
    "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_CLOUD_SESSION_ID",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_HOST_SESSION_ID",
    "CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_PERSONS_COREDUMP_FILTER",
    "CLAUDE_CODE_RELAUNCH_BYPASS_SWITCH",
    "CLAUDE_CODE_RELAUNCH_FOLDERS_LEFT_OUT",
    "CLAUDE_CODE_RELAUNCH_HOME_TRUST",
    "CLAUDE_CODE_RELAUNCH_PROACTIVITY_BASELINE",
    "CLAUDE_CODE_RELAUNCH_PROACTIVITY_DECIDED",
    "CLAUDE_CODE_RELAUNCH_PROACTIVITY_EVER_ON",
    "CLAUDE_CODE_RELAUNCH_PROACTIVITY_LEVEL",
    "CLAUDE_CODE_RELAUNCH_RESUME_HINT_FLAGS",
    "CLAUDE_CODE_RELAUNCH_SANDBOX_HOLD",
    "CLAUDE_CODE_RELAUNCH_SEAT_LAUNCH",
    "CLAUDE_CODE_RELAUNCH_TERMINAL_SIZE",
    "CLAUDE_CODE_REMOTE_SESSION_ID",
    "CLAUDE_CODE_REMOTE_SESSION_ORIGIN",
    "CLAUDE_CODE_REMOTE_SESSION_UUID",
    "CLAUDE_CODE_RESUME_FROM_SESSION",
    "CLAUDE_CODE_RESUME_REASON",
    "CLAUDE_CODE_RESUME_SOURCE_ALIVE",
    "CLAUDE_CODE_RESUME_TRANSCRIPT_PATH",
    "CLAUDE_CODE_RUNNER_MODEL_SOCKET",
    "CLAUDE_CODE_SESSION_ACCESS_TOKEN",
    "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_SESSION_BEGAN_AS_COPY",
    "CLAUDE_CODE_SESSION_CREATED_AT_MS",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_SESSION_IDENTITY_TOKEN",
    "CLAUDE_CODE_SESSION_KIND",
    "CLAUDE_CODE_SESSION_LOG",
    "CLAUDE_CODE_SESSION_NAME",
    "CLAUDE_CODE_SESSION_NAMED_BY_PERSON",
    "CLAUDE_CODE_SESSION_ORIGIN",
    "CLAUDE_CODE_SESSION_OWNER",
    "CLAUDE_CODE_SPAWN_TIMESTAMP_MS",
    "CLAUDE_CODE_SSE_PORT",
    "CLAUDE_CODE_STARTER_HOLDS_CHAT_TEXT",
    "CLAUDE_CODE_STARTER_MAY_HOLD_CONNECTOR_FILE",
    "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS",
    "CLAUDE_CODE_STARTER_RETRY_SAVINGS",
    "CLAUDE_CODE_STARTER_SAVES_NOTHING",
    "CLAUDE_CODE_TMUX_PREFIX",
    "CLAUDE_CODE_TMUX_PREFIX_CONFLICTS",
    "CLAUDE_CODE_TMUX_SESSION",
    "CLAUDE_CODE_TRIGGER_ID",
    "CLAUDE_CODE_WORKER_EPOCH",
    "CLAUDE_EFFORT",
    "CLAUDE_INTERNAL_SESSION_TASK_LIST_ID",
    "CLAUDE_JOB_DIR",
    "CLAUDE_PID",
    "CLAUDE_PROJECT_DIR",
    "CLAUDE_PROJECT_UUID",
    "CLAUDE_RELAUNCH_SESSION_ADD_DIRS",
    "CLAUDE_RUNNER_SESSION_ID",
    "CLAUDE_RUNNER_SESSION_UUID",
    "CLAUDE_SESSION_ID",
    "CLAUDE_SESSION_IDENTITY_TOKEN_FILE",
    "CLAUDE_SESSION_INGRESS_TOKEN_FILE",
)

#: The markers a line a *person* pastes still unsets: every name of :data:`SESSION_VARS` a
#: shell of theirs can inherit from a session and that would make the resumed one run as
#: another (its identity, sockets and tokens, its parent, the one that launched it, and its
#: notes folder, its attendance, a background job's credentials and permission rules), and
#: ``CLAUDE_EFFORT``, which Claude Code only exports to its hooks and tools: a stale echo
#: of the parent's effort (the setting a person exports is ``CLAUDE_CODE_EFFORT_LEVEL``). A
#: session exports these to its tools' shells, and a tmux server or a terminal started from
#: one hands them on. Left off, to keep the line short, is the background dispatcher's own
#: bookkeeping (timings, tiers, origins), the starter's hand-off, the coredump filter, a
#: relaunch's carried state, the resume and reattach bookkeeping (``RESUME_REASON``,
#: ``RESUME_SOURCE_ALIVE``, the reattach ``OWNER_*`` and ``SEQ``) and the ``--tmux``
#: launcher's markers, none of which changes who the session is.
PASTE_MARKERS = (
    "CLAUDECODE",
    "CLAUDE_BG_AUTH_SNAPSHOT_PATH",
    "CLAUDE_BG_CLAIM_AUTH",
    "CLAUDE_BG_PTY_AUTH",
    "CLAUDE_BG_RENDEZVOUS_SOCK",
    "CLAUDE_BG_RV_AUTH",
    "CLAUDE_BG_SESSION_CREDENTIAL",
    "CLAUDE_BG_SESSION_PERMISSION_RULES",
    "CLAUDE_BG_SOCKET_TOKENS_PATH",
    "CLAUDE_BRIDGE_REATTACH_SESSION",
    "CLAUDE_CODE_BRIDGE_SESSION_ID",
    "CLAUDE_CODE_CCR_WORKER_SOCKET",
    "CLAUDE_CODE_CHILD_NOTES_DIR",
    "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_CLOUD_SESSION_ID",
    "CLAUDE_CODE_ENTRYPOINT",
    "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_HOST_SESSION_ID",
    "CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS",
    "CLAUDE_CODE_MESSAGING_SOCKET",
    "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_REMOTE_SESSION_ID",
    "CLAUDE_CODE_RESUME_FROM_SESSION",
    "CLAUDE_CODE_RESUME_TRANSCRIPT_PATH",
    "CLAUDE_CODE_RUNNER_MODEL_SOCKET",
    "CLAUDE_CODE_SESSION_ACCESS_TOKEN",
    "CLAUDE_CODE_SESSION_ATTENDED",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_SESSION_IDENTITY_TOKEN",
    "CLAUDE_CODE_SESSION_KIND",
    "CLAUDE_CODE_SESSION_NAME",
    "CLAUDE_CODE_SSE_PORT",
    "CLAUDE_EFFORT",
    "CLAUDE_INTERNAL_SESSION_TASK_LIST_ID",
    "CLAUDE_PID",
    "CLAUDE_PROJECT_DIR",
    "CLAUDE_SESSION_ID",
    "CLAUDE_SESSION_IDENTITY_TOKEN_FILE",
    "CLAUDE_SESSION_INGRESS_TOKEN_FILE",
)

#: Under this variable (``"1"``) Claude Code accepts the bypass flag from root.
#: :func:`env_prefix` hands it on and never unsets it: a launcher may set it.
SANDBOX_VAR = "IS_SANDBOX"

#: Claude Code's name for "skip every permission check", and its aliases.
BYPASS_MODE = "bypassPermissions"
BYPASS_MODES = frozenset({"bypass", BYPASS_MODE, "dangerously-skip-permissions"})
BYPASS_FLAG = "--dangerously-skip-permissions"
ALLOW_BYPASS_FLAG = "--allow-dangerously-skip-permissions"
MODE_FLAG = "--permission-mode"

#: The modes ``claude --permission-mode`` accepts (``default`` is the older name of
#: ``manual``). A mode a newer claude adds goes here.
KNOWN_MODES = frozenset(
    {"acceptEdits", "auto", BYPASS_MODE, "default", "dontAsk", "manual", "plan"}
)


# --------------------------------------------------------------------------- #
# permissions
# --------------------------------------------------------------------------- #


def canonical_permission_mode(mode: Optional[str]) -> str:
    """``mode`` spelled as claude spells it; ``''`` stays ``''`` (claude's own default).

    Case-insensitive; every bypass alias is ``'bypassPermissions'``. An unknown name
    raises ``ValueError`` listing the known ones.

    >>> canonical_permission_mode('Bypass'), canonical_permission_mode('acceptedits')
    ('bypassPermissions', 'acceptEdits')
    """
    mode = (mode or "").strip()
    if not mode:
        return ""
    folded = mode.lower()
    if folded in {m.lower() for m in BYPASS_MODES}:
        return BYPASS_MODE
    for known in KNOWN_MODES:
        if known.lower() == folded:
            return known
    raise ValueError(
        f"not a permission mode: {mode!r}; use one of {sorted(KNOWN_MODES)} or 'bypass'"
    )


def permission_args(mode: Optional[str], *, allow_bypass: bool = False) -> list[str]:
    """The flags that start claude in permission ``mode`` (``''``/``None``: none).

    ``allow_bypass`` keeps bypass *reachable* (shift-tab) for a session that starts
    in another mode.

    >>> permission_args('bypass')
    ['--dangerously-skip-permissions']
    >>> permission_args('auto', allow_bypass=True)
    ['--allow-dangerously-skip-permissions', '--permission-mode', 'auto']
    >>> permission_args('')
    []
    """
    mode = canonical_permission_mode(mode)
    if mode == BYPASS_MODE:
        return [BYPASS_FLAG]
    args = [ALLOW_BYPASS_FLAG] if allow_bypass else []
    if mode:
        args += [MODE_FLAG, mode]
    return args


def bypass_refused(
    *,
    euid: Optional[int] = None,
    environ: Optional[dict] = None,
    root_bypass_ok: bool = False,
) -> bool:
    """Would claude refuse the bypass flags here? Root, unsandboxed, not vouched for.

    ``root_bypass_ok`` is for a launcher known to set ``IS_SANDBOX`` itself.

    >>> bypass_refused(euid=0, environ={}), bypass_refused(euid=0, environ={'IS_SANDBOX': '1'})
    (True, False)
    >>> bypass_refused(euid=501, environ={})
    False
    """
    if euid is None:
        euid = os.geteuid() if hasattr(os, "geteuid") else -1
    env = os.environ if environ is None else environ
    return euid == 0 and env.get(SANDBOX_VAR) != "1" and not root_bypass_ok


def resume_permission(
    mode: str,
    *,
    bypass_seen: bool,
    euid: Optional[int] = None,
    environ: Optional[dict] = None,
) -> tuple[str, bool, Optional[str]]:
    """``(mode, allow_bypass, warning)`` for resuming a session last seen in ``mode``.

    The session comes back in the mode it was last in. If it ever reached bypass
    (``bypass_seen``) it was started with the bypass flag, so bypass stays reachable
    even when it was last in another mode. Where claude would refuse the bypass flags
    (:func:`bypass_refused`) they are dropped with a warning: the machine's own
    settings then decide, as they would for a person there. A mode this module does
    not know (renamed in a newer claude) is dropped with a warning too, since claude
    would refuse it at startup, invisibly, behind tmux.

    >>> resume_permission('auto', bypass_seen=True, euid=501)
    ('auto', True, None)
    >>> resume_permission('bypassPermissions', bypass_seen=True, euid=0, environ={})[:2]
    ('', False)
    """
    try:
        mode = canonical_permission_mode(mode)
    except ValueError:
        return (
            "",
            False,
            f"unknown permission mode {mode!r} in the transcript; resuming in the account default",
        )
    allow = bypass_seen and mode != BYPASS_MODE
    if (mode == BYPASS_MODE or allow) and bypass_refused(euid=euid, environ=environ):
        kept = "" if mode == BYPASS_MODE else mode
        return (
            kept,
            False,
            (
                f"Claude Code refuses {BYPASS_FLAG} to root; resuming without it "
                f"(set {SANDBOX_VAR}=1 where the session starts to keep it)"
            ),
        )
    return mode, allow, None


# --------------------------------------------------------------------------- #
# account
# --------------------------------------------------------------------------- #


def _resolved(home) -> Path:
    """One spelling per home, so a relative path or a symlink still names the same account."""
    return Path(home).expanduser().resolve()


#: What Windows gives as the number of a folder that it may not open, or that has none of
#: its own (64 and 128 bits): two such folders are not one.
_NO_INODE = (0, 2**64 - 1, 2**128 - 1)


def same_home(home, other) -> bool:
    """Whether two paths name the home of one account: one folder, by whatever link, and
    once it is there, on a disk that does not tell letter case apart, in whatever case.

    >>> same_home('/h/a', '/h/b/../a'), same_home('/h/a', '/h/b')
    (True, False)
    """
    home, other = _resolved(home), _resolved(other)
    if home == other:
        return True
    try:
        a, b = os.stat(home), os.stat(other)
    except OSError:  # one is not there yet
        return False
    return a.st_ino not in _NO_INODE and os.path.samestat(a, b)


def foreign_credentials(home, *, environ: Optional[dict] = None) -> list[str]:
    """The names of :data:`CREDENTIAL_VARS` that ``environ`` (default ``os.environ``) holds
    for another account than ``home``'s: none when ``environ``'s own home is ``home``.
    A home that names no folder is not known to be ``home``, so its credentials count.

    >>> mine = {'CLAUDE_CONFIG_DIR': '/h/a', 'CLAUDE_CODE_OAUTH_TOKEN': 't'}
    >>> foreign_credentials('/h/b', environ=mine), foreign_credentials('/h/a', environ=mine)
    (['CLAUDE_CODE_OAUTH_TOKEN'], [])
    """
    environ = os.environ if environ is None else environ
    held = [k for k in CREDENTIAL_VARS if environ.get(k)]
    if not held:
        return []
    try:
        same = same_home(home, environ.get(HOME_ENV_VAR) or DFLT_HOME)
    except (RuntimeError, OSError):  # a "~name" nobody has, links in a circle
        same = False
    return [] if same else held


def child_env(
    environ: Optional[dict] = None,
    *,
    home=None,
    drop: Sequence[str] = DROPPED_VARS,
) -> dict:
    """``environ`` (default ``os.environ``) as a new session should inherit it.

    The spawning session's identity markers (:data:`SESSION_VARS`) go; the account
    and every ``CLAUDE*`` *setting* (``CLAUDE_CODE_EFFORT_LEVEL``, ...) stay. With
    ``home`` the child runs under that home instead: ``CLAUDE_CONFIG_DIR`` set to it,
    or *unset* when it is the default home. The ``CLAUDE_PROFILE`` label and the
    :data:`CREDENTIAL_VARS` travel only with the account they belong to: they go when
    ``home`` is another than ``environ``'s. :data:`XA_HOME_VAR` goes, since ``home`` says
    it. ``drop`` goes too (pass ``()`` to keep it).

    >>> child_env({'CLAUDECODE': '1', 'CLAUDE_CONFIG_DIR': '/h/b', 'PATH': '/bin'})
    {'CLAUDE_CONFIG_DIR': '/h/b', 'PATH': '/bin'}
    >>> child_env({'ANTHROPIC_API_KEY': 'sk-x', 'PATH': '/bin'})
    {'PATH': '/bin'}
    >>> mine = {'CLAUDE_CONFIG_DIR': '/h/a', 'CLAUDE_CODE_OAUTH_TOKEN': 't'}
    >>> 'CLAUDE_CODE_OAUTH_TOKEN' in child_env(mine, home='/h/a')
    True
    >>> 'CLAUDE_CODE_OAUTH_TOKEN' in child_env(mine, home='/h/b')
    False
    """
    environ = os.environ if environ is None else environ
    dropped = {*drop, *SESSION_VARS}
    env = {k: v for k, v in environ.items() if k not in dropped}
    if home is None:
        return env
    env.pop(XA_HOME_VAR, None)
    if not same_home(home, environ.get(HOME_ENV_VAR) or DFLT_HOME):
        for k in (_PROFILE_VAR, *CREDENTIAL_VARS):
            env.pop(k, None)
    if same_home(home, DFLT_HOME):
        env.pop(HOME_ENV_VAR, None)
    else:
        env[HOME_ENV_VAR] = str(_resolved(home))
    return env


#: The variable that carries OTLP request headers (credentials). Never put on a command line.
OTLP_HEADERS_VAR = "OTEL_EXPORTER_OTLP_HEADERS"


@dataclass(frozen=True)
class OtlpTraces:
    """An opt-in, per-launch OpenTelemetry trace export for one Claude Code session.

    Pass it as ``env_prefix(..., telemetry=OtlpTraces(endpoint=...))``. ``headers``
    (an OTLP backend's credentials) are never part of the command line
    :func:`env_prefix` returns, and never in this object's ``repr``: they reach the
    process only through :meth:`env`, for a launcher that starts claude with a process
    environment of its own (``subprocess.run(..., env=...)``). The prefix then leaves
    the variable to the shell, as it does every other token.

    >>> t = OtlpTraces('http://127.0.0.1:4318/v1/traces', headers={'Authorization': 'x'})
    >>> 'Authorization' in repr(t)
    False
    >>> t.env(with_headers=False)['OTEL_TRACES_EXPORTER']
    'otlp'
    """

    endpoint: str
    protocol: str = "http/protobuf"
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    content: bool = False  # also export prompts and tool inputs/outputs
    resource: Mapping[str, str] = field(default_factory=dict)
    export_interval_ms: Optional[int] = None

    def __post_init__(self):
        parts = urlsplit(self.endpoint)
        if not parts.scheme or not parts.netloc:
            raise ValueError(f"telemetry endpoint is not a URL: {self.endpoint!r}")
        if parts.username or parts.password:
            raise ValueError(
                "put credentials in `headers`, not in the endpoint URL "
                "(the endpoint is written on a command line)"
            )

    def env(self, *, with_headers: bool = True) -> dict[str, str]:
        """The variables that turn trace export on; the headers one only when asked."""
        env = {
            "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
            "CLAUDE_CODE_ENHANCED_TELEMETRY_BETA": "1",
            "OTEL_TRACES_EXPORTER": "otlp",
            "OTEL_METRICS_EXPORTER": "none",
            "OTEL_LOGS_EXPORTER": "none",
            "OTEL_EXPORTER_OTLP_PROTOCOL": self.protocol,
            "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": self.endpoint,
        }
        if self.content:
            for name in (
                "OTEL_LOG_USER_PROMPTS",
                "OTEL_LOG_TOOL_DETAILS",
                "OTEL_LOG_TOOL_CONTENT",
            ):
                env[name] = "1"
        if self.resource:
            env["OTEL_RESOURCE_ATTRIBUTES"] = ",".join(
                f"{quote(str(k), safe='')}={quote(str(v), safe='')}"
                for k, v in self.resource.items()
            )
        if self.export_interval_ms is not None:
            env["OTEL_TRACES_EXPORT_INTERVAL"] = str(int(self.export_interval_ms))
        if with_headers and self.headers:
            env[OTLP_HEADERS_VAR] = ",".join(
                f"{k}={quote(str(v), safe='')}" for k, v in self.headers.items()
            )
        return env


def env_prefix(
    env: dict,
    *,
    environ: Optional[dict] = None,
    drop: Sequence[str] = DROPPED_VARS,
    markers: Sequence[str] = SESSION_VARS,
    telemetry: Optional[OtlpTraces] = None,
    credentials: Sequence[str] = (),
) -> list[str]:
    """The ``env -u ... K=V ...`` tokens that make a fresh shell run a command under ``env``.

    Each name this controls -- ``markers``, the ``CLAUDE*`` names of ``environ``
    that ``env`` lacks, :data:`ACCOUNT_VARS`, ``drop`` and :data:`DROPPED_VARS` -- is
    stated either way round: set when ``env`` has it, unset when it does not, because
    the shell's environment is not this process's. ``credentials`` (default none) are
    unset when ``env`` lacks them. No name of :data:`CREDENTIAL_VARS` or
    :data:`DROPPED_VARS` is ever written: one that ``env`` has is unset when it is in
    ``drop``, else left to the shell.
    Everything else (other settings, and so any token) is left to the shell rather than
    written on a command line, where ``ps`` and tmux would show it.

    >>> env_prefix({'CLAUDE_CONFIG_DIR': '/h/b'}, environ={}, markers=('CLAUDECODE',))
    ['env', '-u', 'CLAUDECODE', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_API_KEY', 'CLAUDE_CONFIG_DIR=/h/b']
    >>> env_prefix({}, environ={}, markers=('CLAUDECODE',), drop=())
    ['env', '-u', 'CLAUDECODE', '-u', 'CLAUDE_CONFIG_DIR', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_API_KEY']
    >>> env_prefix({'ANTHROPIC_AUTH_TOKEN': 's'}, environ={}, markers=(), drop=(),
    ...            credentials=('ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_PROFILE'))
    ['env', '-u', 'CLAUDE_CONFIG_DIR', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_PROFILE', '-u', 'ANTHROPIC_API_KEY']

    >>> env_prefix({'ANTHROPIC_API_KEY': 'k'}, environ={}, markers=())
    ['env', '-u', 'CLAUDE_CONFIG_DIR', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_API_KEY']
    >>> env_prefix({'ANTHROPIC_API_KEY': 'k'}, environ={}, markers=(), drop=())
    ['env', '-u', 'CLAUDE_CONFIG_DIR', '-u', 'CLAUDE_PROFILE']

    ``telemetry`` (default ``None``: nothing changes) adds :class:`OtlpTraces`'s variables,
    without its headers:

    >>> toks = env_prefix({}, environ={}, markers=(), drop=(),
    ...     telemetry=OtlpTraces('http://h:4318/v1/traces', headers={'Authorization': 's3cret'}))
    >>> 'OTEL_TRACES_EXPORTER=otlp' in toks, any('s3cret' in t for t in toks)
    (True, False)
    """
    environ = os.environ if environ is None else environ
    telemetry_vars = telemetry.env(with_headers=False) if telemetry else {}
    env = {**env, **telemetry_vars}
    seen = [k for k in environ if k.startswith("CLAUDE") and k not in env]
    controlled: list[str] = []
    for k in (*markers, *seen, *ACCOUNT_VARS, *credentials, *drop, *DROPPED_VARS):
        if k not in controlled:
            controlled.append(k)
    never_written = {*CREDENTIAL_VARS, *DROPPED_VARS}
    dropped = {*drop} & never_written
    unset = [k for k in controlled if k not in env or k in dropped]
    stated = {*controlled, SANDBOX_VAR, *telemetry_vars} - never_written
    assignments = [f"{k}={v}" for k, v in env.items() if k in stated]
    if not unset and not assignments:
        return []
    tokens = ["env"]
    for k in unset:
        tokens += ["-u", k]
    return tokens + assignments


def account_env_tokens(
    home,
    *,
    environ: Optional[dict] = None,
    markers: Sequence[str] = SESSION_VARS,
    telemetry: Optional[OtlpTraces] = None,
) -> list[str]:
    """The ``env`` prefix that runs a command under ``home``'s account, markers stripped.

    ``environ`` (default ``os.environ``) is the environment the line is made from, and
    ``markers`` the session markers it unsets (:func:`env_prefix`): ``environ={}`` and
    ``markers=PASTE_MARKERS`` give the short prefix for a line a person pastes in a shell
    of theirs. Made from no environment, it cannot tell the person's account label from
    another's, so it unsets ``CLAUDE_PROFILE`` too.

    :data:`CREDENTIAL_VARS` are unset when ``environ``'s home is another than ``home``:
    the line switches accounts, and a token of the one it leaves must not decide (#50).
    Made from no environment (``environ={}``), the line cannot tell whose a token in the
    person's shell is, so it leaves that to them: a token they exported for this very
    account keeps working.

    A line made from an environment also unsets :data:`XA_HOME_VAR` and states this
    process's ``HOME``, since the shell it runs in may have another: the default home is
    found by it, and so are the Anthropic profiles.

    >>> mine = {'CLAUDE_CONFIG_DIR': '/h/a', 'CLAUDE_CODE_OAUTH_TOKEN': 't'}
    >>> 'CLAUDE_CODE_OAUTH_TOKEN' in account_env_tokens('/h/b', environ=mine)
    True
    >>> 'CLAUDE_CODE_OAUTH_TOKEN' in account_env_tokens('/h/a', environ=mine)
    False

    >>> toks = account_env_tokens('/h/b', environ={'CLAUDECODE': '1'})
    >>> toks[-1], ('-u', 'CLAUDECODE') in zip(toks, toks[1:])
    ('CLAUDE_CONFIG_DIR=/h/b', True)
    >>> account_env_tokens('/h/b', environ={}, markers=())
    ['env', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_API_KEY', 'CLAUDE_CONFIG_DIR=/h/b']
    """
    known = os.environ if environ is None else environ
    switch = bool(known) and not same_home(home, known.get(HOME_ENV_VAR) or DFLT_HOME)
    tokens = env_prefix(
        child_env(environ, home=home),
        environ=environ,
        markers=(*markers, XA_HOME_VAR) if known else markers,
        telemetry=telemetry,
        credentials=CREDENTIAL_VARS if switch else (),
    )
    if known:
        first = next((i for i, t in enumerate(tokens) if "=" in t), len(tokens))
        tokens.insert(first, f"HOME={Path.home()}")
    return tokens
