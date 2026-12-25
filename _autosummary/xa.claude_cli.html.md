# xa.claude_cli

Spawn, resume, and URL-resolve Claude Code sessions.

Ties `xa.tmux` (pane / process control), `xa.claude_fs` (read the
ephemeral `~/.claude/sessions/<pid>.json` file) and the `claude` CLI
binary together. Everything here targets the *local* machine; remote-host
dispatch lives in `xa.hosts` (Phase 6+).

Bridge URL format: `https://claude.ai/code/<bridgeSessionId>`. The
`bridgeSessionId` already starts with `session_` — do not prepend
anything.

### Module Attributes

| [`ALL_FLAGS`](#xa.claude_cli.ALL_FLAGS)         | Every flag `_claude_argv()` can write, for a command composed without probing a binary.                  |
|--------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------|
| [`NO_REMOTE_CONTROL`](#xa.claude_cli.NO_REMOTE_CONTROL) | it stands above the user's own settings, for this one session, and below an organisation's managed ones. |
| [`UNASKED_LINK_SEC`](#xa.claude_cli.UNASKED_LINK_SEC)  | How long, once claude has said which session it is, one that is to have no link is watched for one.      |

### Functions

| [`cli_subcommands`](#xa.claude_cli.cli_subcommands)([claude_bin, ttl_sec])             | The subcommands `<claude_bin> --help` lists under `Commands:`, cached like [`supported_cli_flags()`](#xa.claude_cli.supported_cli_flags); empty when the binary cannot be run.   |
|-----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`complete_spawn`](#xa.claude_cli.complete_spawn)(pending)                            | Blocking half of the spawn: wait for the URL, then report.                                                                                                                                |
| [`diagnose_bridgeless`](#xa.claude_cli.diagnose_bridgeless)(session_name, \*[, ...])       | Why has this session no bridge URL? Returns `(verdict, hint)`.                                                                                                                            |
| [`find_claude_pid`](#xa.claude_cli.find_claude_pid)(session_name, \*[, tmux_bin, ...]) | Return the PID of the claude process living in the pane (`session_name` is the pane provider's own reference: a tmux session name, an iTerm session id).                                  |
| [`launch_command`](#xa.claude_cli.launch_command)(cwd, argv, \*, claude_home[, ...])  | The shell line that runs `argv` (claude) in `cwd` under `claude_home`'s account.                                                                                                          |
| [`new_archive_id`](#xa.claude_cli.new_archive_id)()                                   | Fresh 12-char hex id used as the key for pane logs + archive events.                                                                                                                      |
| [`pid_is_claude`](#xa.claude_cli.pid_is_claude)(pid)                                 | Portable positive identity check — used before ever signaling a pid.                                                                                                                      |
| [`prepare_spawn`](#xa.claude_cli.prepare_spawn)(name, \*, cwd[, resume_id, ...])     | Launch the session's pane and return without waiting for the URL.                                                                                                                         |
| [`refuse_subcommand_prompt`](#xa.claude_cli.refuse_subcommand_prompt)(prompt, \*, commands)     | Refuse a first message that is only a claude subcommand's name (`update`, `doctor`): claude may run that command instead of taking it as a message.                                       |
| [`resolve_bridge_url`](#xa.claude_cli.resolve_bridge_url)(session_name, \*[, ...])        | Return `(url, source)` for a live claude session hosted in a pane.                                                                                                                        |
| [`resume_session`](#xa.claude_cli.resume_session)(claude_session_id, \*, cwd[, ...])  | Launch `claude --resume <id>` in a new detached tmux session (or in a pane of `panes`, see [`prepare_spawn()`](#xa.claude_cli.prepare_spawn)).                             |
| [`spawn_session`](#xa.claude_cli.spawn_session)(name, \*, cwd[, claude_bin, ...])    | Create a detached tmux session running `claude` in `cwd`.                                                                                                                                 |
| [`supported_cli_flags`](#xa.claude_cli.supported_cli_flags)([claude_bin, ttl_sec])         | Long-form flags advertised by `<claude_bin> --help`, cached per binary.                                                                                                                   |
| [`tmux_session_dedicated_to`](#xa.claude_cli.tmux_session_dedicated_to)(session_name, ...)       | Is killing this whole tmux session equivalent to killing this claude?                                                                                                                     |
| [`wait_for_bridge_url`](#xa.claude_cli.wait_for_bridge_url)(session_name, \*, ...[, ...])  | Poll the ephemeral session file until a bridge URL appears or the deadline passes.                                                                                                        |
| [`without_remote_control`](#xa.claude_cli.without_remote_control)(pid)                        | Whether the claude `pid` was started with [`NO_REMOTE_CONTROL`](#xa.claude_cli.NO_REMOTE_CONTROL).                                                                             |

### Classes

| [`PendingSpawn`](#xa.claude_cli.PendingSpawn)(name, cwd, claude_home, ...[, ...])   | A launched tmux session whose bridge-URL handshake hasn't finished.   |
|-----------------------------------------------------------------------------------------------------|-----------------------------------------------------------------------|
| [`SpawnResult`](#xa.claude_cli.SpawnResult)(name, cwd, claude_pid, ...[, ...])     | What `spawn_session` / `resume_session` return to the caller.         |

### xa.claude_cli.ALL_FLAGS *= frozenset({'--allow-dangerously-skip-permissions', '--dangerously-skip-permissions', '--effort', '--model', '--name', '--permission-mode', '--remote-control', '--settings'})*

Every flag `_claude_argv()` can write, for a command composed without probing a binary.

### xa.claude_cli.NO_REMOTE_CONTROL *= '{"remoteControlAtStartup": false}'*

it stands above
the user’s own settings, for this one session, and below an organisation’s managed ones.

* **Type:**
  What a session is started with that is to have no remote-control link

### *class* xa.claude_cli.PendingSpawn(name, cwd, claude_home, tmux_bin, deadline, warning, archive_ctx, address=None, panes=None, remote_control=True)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

A launched tmux session whose bridge-URL handshake hasn’t finished.

Returned by [`prepare_spawn()`](#xa.claude_cli.prepare_spawn) — the fast, synchronous part (tmux
session exists, pane log piping, `created` archive event emitted).
Pass it to [`complete_spawn()`](#xa.claude_cli.complete_spawn) to run the slow part (URL wait,
prompt dismissal); services may do that from a background thread so
the caller gets an immediate acknowledgment.

### *class* xa.claude_cli.SpawnResult(name, cwd, claude_pid, claude_session_id, bridge_session_id, url, url_source, warning, attention=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What `spawn_session` / `resume_session` return to the caller.

### xa.claude_cli.UNASKED_LINK_SEC *= 5.0*

How long, once claude has said which session it is, one that is to have no link is
watched for one.

### xa.claude_cli.cli_subcommands(claude_bin='claude', `*`, ttl_sec=900.0)

The subcommands `<claude_bin> --help` lists under `Commands:`, cached like
[`supported_cli_flags()`](#xa.claude_cli.supported_cli_flags); empty when the binary cannot be run.

* **Return type:**
  [`frozenset`](https://docs.python.org/3/builtins/stdtypes.html#frozenset)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### xa.claude_cli.complete_spawn(pending)

Blocking half of the spawn: wait for the URL, then report.

Safe to call from a background thread — all state it touches (tmux,
`~/.claude/sessions/`, the append-only events log) is shared
machine-wide, not per-process.

The URL wait, the pid walk and the failure diagnosis read the pane through the
provider that made it (`pending.panes`; tmux when absent), by the address’s own
reference: a tmux session name, an iTerm session id.

A session that is to have no link is waited for until claude has said which session
it is, and [`UNASKED_LINK_SEC`](#xa.claude_cli.UNASKED_LINK_SEC) more. What shows by then is reported: a link all
the same, a prompt it is stuck at, its end. What comes later is not seen.

* **Return type:**
  [`SpawnResult`](#xa.claude_cli.SpawnResult)

### xa.claude_cli.diagnose_bridgeless(session_name, `*`, claude_pid=None, tmux_bin='tmux', panes=None)

Why has this session no bridge URL? Returns `(verdict, hint)`.

One pane capture, classified by [`xa.revive.classify()`](xa.revive.html.md#xa.revive.classify) — the single
rule engine for reading a claude pane. Only meaningful for a session
with no bridge id: a connected session’s pane renders conversation text,
which may legitimately quote `/login`.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### xa.claude_cli.find_claude_pid(session_name, `*`, tmux_bin='tmux', panes=None)

Return the PID of the claude process living in the pane (`session_name` is the
pane provider’s own reference: a tmux session name, an iTerm session id).

Walks **every** pane’s process tree (a claude can live in any window
of a multi-window session, not just the first pane). Recognizes both
the native binary (`comm == "claude"`) and npm/bun installs.

* **Return type:**
  [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`int`](https://docs.python.org/3/builtins/functions.html#int)]

### xa.claude_cli.launch_command(cwd, argv, `*`, claude_home, telemetry=None, environ=None, markers=('CLAUDECODE', 'CLAUDE_AGENT_SDK_VERSION', 'CLAUDE_BG_AUTH_SNAPSHOT_PATH', 'CLAUDE_BG_AUTO_MEMORY_OFF', 'CLAUDE_BG_BACKEND', 'CLAUDE_BG_CARRIED_PROMPTS_SHA256', 'CLAUDE_BG_CLAIM_AUTH', 'CLAUDE_BG_DISPATCHER_RATE_LIMIT_TIER', 'CLAUDE_BG_DISPATCHER_SUBSCRIPTION_TYPE', 'CLAUDE_BG_DISPATCH_ENTRYPOINT', 'CLAUDE_BG_GATEWAY_WITHHELD', 'CLAUDE_BG_ISOLATION', 'CLAUDE_BG_LAUNCH_MODEL_REQUEST', 'CLAUDE_BG_LEAD_JOB_DIR', 'CLAUDE_BG_MEMORY_TOGGLED_OFF', 'CLAUDE_BG_POST_CLEAR_RESPAWN', 'CLAUDE_BG_PTY_AUTH', 'CLAUDE_BG_RELOAD_NETWORK_RULES', 'CLAUDE_BG_RENDEZVOUS_SOCK', 'CLAUDE_BG_RV_AUTH', 'CLAUDE_BG_SESSION_CREDENTIAL', 'CLAUDE_BG_SESSION_PERMISSION_RULES', 'CLAUDE_BG_SOCKET_TOKENS_PATH', 'CLAUDE_BG_SOURCE', 'CLAUDE_BG_STARTUP_WEDGE_MS', 'CLAUDE_BG_TCC_DISCLAIMED', 'CLAUDE_BG_WORKSPACE_TRUSTED', 'CLAUDE_BRIDGE_REATTACH_OWNER_ACCT', 'CLAUDE_BRIDGE_REATTACH_OWNER_ORG', 'CLAUDE_BRIDGE_REATTACH_SEQ', 'CLAUDE_BRIDGE_REATTACH_SESSION', 'CLAUDE_CODE_BRIDGE_SESSION_ID', 'CLAUDE_CODE_CCR_WORKER_SOCKET', 'CLAUDE_CODE_CHILD_NOTES_DIR', 'CLAUDE_CODE_CHILD_SESSION', 'CLAUDE_CODE_CLOUD_SESSION_ID', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_EXECPATH', 'CLAUDE_CODE_HOST_SESSION_ID', 'CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS', 'CLAUDE_CODE_MESSAGING_SOCKET', 'CLAUDE_CODE_MESSAGING_TOKEN', 'CLAUDE_CODE_PERSONS_COREDUMP_FILTER', 'CLAUDE_CODE_RELAUNCH_BYPASS_SWITCH', 'CLAUDE_CODE_RELAUNCH_FOLDERS_LEFT_OUT', 'CLAUDE_CODE_RELAUNCH_HOME_TRUST', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_BASELINE', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_DECIDED', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_EVER_ON', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_LEVEL', 'CLAUDE_CODE_RELAUNCH_RESUME_HINT_FLAGS', 'CLAUDE_CODE_RELAUNCH_SANDBOX_HOLD', 'CLAUDE_CODE_RELAUNCH_SEAT_LAUNCH', 'CLAUDE_CODE_RELAUNCH_TERMINAL_SIZE', 'CLAUDE_CODE_REMOTE_SESSION_ID', 'CLAUDE_CODE_REMOTE_SESSION_ORIGIN', 'CLAUDE_CODE_REMOTE_SESSION_UUID', 'CLAUDE_CODE_RESUME_FROM_SESSION', 'CLAUDE_CODE_RESUME_REASON', 'CLAUDE_CODE_RESUME_SOURCE_ALIVE', 'CLAUDE_CODE_RESUME_TRANSCRIPT_PATH', 'CLAUDE_CODE_RUNNER_MODEL_SOCKET', 'CLAUDE_CODE_SESSION_ACCESS_TOKEN', 'CLAUDE_CODE_SESSION_ATTENDED', 'CLAUDE_CODE_SESSION_BEGAN_AS_COPY', 'CLAUDE_CODE_SESSION_CREATED_AT_MS', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_SESSION_IDENTITY_TOKEN', 'CLAUDE_CODE_SESSION_KIND', 'CLAUDE_CODE_SESSION_LOG', 'CLAUDE_CODE_SESSION_NAME', 'CLAUDE_CODE_SESSION_NAMED_BY_PERSON', 'CLAUDE_CODE_SESSION_ORIGIN', 'CLAUDE_CODE_SESSION_OWNER', 'CLAUDE_CODE_SPAWN_TIMESTAMP_MS', 'CLAUDE_CODE_SSE_PORT', 'CLAUDE_CODE_STARTER_HOLDS_CHAT_TEXT', 'CLAUDE_CODE_STARTER_MAY_HOLD_CONNECTOR_FILE', 'CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS', 'CLAUDE_CODE_STARTER_RETRY_SAVINGS', 'CLAUDE_CODE_STARTER_SAVES_NOTHING', 'CLAUDE_CODE_TMUX_PREFIX', 'CLAUDE_CODE_TMUX_PREFIX_CONFLICTS', 'CLAUDE_CODE_TMUX_SESSION', 'CLAUDE_CODE_TRIGGER_ID', 'CLAUDE_CODE_WORKER_EPOCH', 'CLAUDE_EFFORT', 'CLAUDE_INTERNAL_SESSION_TASK_LIST_ID', 'CLAUDE_JOB_DIR', 'CLAUDE_PID', 'CLAUDE_PROJECT_DIR', 'CLAUDE_PROJECT_UUID', 'CLAUDE_RELAUNCH_SESSION_ADD_DIRS', 'CLAUDE_RUNNER_SESSION_ID', 'CLAUDE_RUNNER_SESSION_UUID', 'CLAUDE_SESSION_ID', 'CLAUDE_SESSION_IDENTITY_TOKEN_FILE', 'CLAUDE_SESSION_INGRESS_TOKEN_FILE'), exec_=True)

The shell line that runs `argv` (claude) in `cwd` under `claude_home`’s account.

`cd <cwd> && exec env -u ... K=V ... claude ...`, each token quoted. Only the
account’s own variables go on the line ([`xa.claude_env.account_env_tokens()`](xa.claude_env.html.md#xa.claude_env.account_env_tokens)),
never a secret.

The defaults suit a pane this process spawns: every session marker unset, the
`CLAUDE*` names of this process’s environment (`environ`, default `os.environ`)
stated, and `exec`, so the pane ends with claude. A line a person pastes wants
`environ={}, markers=cenv.PASTE_MARKERS, exec_=False`: a short `env` list, and
quitting claude leaves their shell (a terminal tab, an ssh connection) open. Without
`exec` a telemetry export would outlive claude in that shell, so the line then runs in
a subshell.

```pycon
>>> launch_command('/w', ['claude'], claude_home=Path('/h/.claude'), environ={},
...                markers=(), exec_=False)
'cd /w && env -u CLAUDE_PROFILE -u ANTHROPIC_API_KEY CLAUDE_CONFIG_DIR=/h/.claude claude'
```

`telemetry` (a [`xa.telemetry.TelemetryProfile`](xa.telemetry.html.md#xa.telemetry.TelemetryProfile), default `None`) adds its
trace-export variables and, when it has headers, a pane-side `export` that reads
them from their file when the pane starts: the line holds the expression, not the value.

```pycon
>>> launch_command('/w', ['claude', '--resume', 'x'], claude_home=Path('/h/.claude'))[:12]
'cd /w && exe'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### xa.claude_cli.new_archive_id()

Fresh 12-char hex id used as the key for pane logs + archive events.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### xa.claude_cli.pid_is_claude(pid)

Portable positive identity check — used before ever signaling a pid.

Liveness ([`xa.claude_fs.ephemeral_session_alive()`](xa.claude_fs.html.md#xa.claude_fs.ephemeral_session_alive)) proves a
process exists; this proves it is actually a claude, so a stale
ephemeral file whose pid got recycled can never direct a kill at an
unrelated process. The same check as [`find_claude_pid()`](#xa.claude_cli.find_claude_pid)’s: `/proc` where
available, `ps` otherwise.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### xa.claude_cli.prepare_spawn(name, `*`, cwd, resume_id=None, claude_bin='claude', claude_home=PosixPath('/home/runner/.claude'), tmux_bin='tmux', url_timeout_sec=120.0, auto_remote_control=True, claude_name=None, model=None, effort=None, permission_mode=None, allow_bypass=False, pane_log_path=None, archive_store=None, pane_store=None, archive_id=None, telemetry=None, panes=None, trust_folder=False, prompt=None)

Launch the session’s pane and return without waiting for the URL.

`panes` is the [`xa.panes.PaneProvider`](xa.panes.html.md#xa.panes.PaneProvider) that hosts the pane (default:
tmux, with `tmux_bin`).

Composes per-session claude flags (`--name` / `--model` /
`--effort` / `--remote-control`) when the installed binary
supports them; requested-but-unsupported flags are reported in
`PendingSpawn.warning` rather than failing the spawn.

`auto_remote_control` passes `--remote-control`, which is how xa
asks for Remote Control now — a documented CLI flag, not a keystroke
sent at a TUI. On a claude too old to advertise it, the host’s
`remoteControlAtStartup` setting is the remaining path, so the
warning says so rather than falling back to typing. `False` turns Remote
Control off for this session, whatever the user’s settings say
([`NO_REMOTE_CONTROL`](#xa.claude_cli.NO_REMOTE_CONTROL)). Whether a resumed session that had a link then stays
without one is not in Claude Code’s docs.

`claude_home` is also the session’s *account*: the pane runs claude
under it (`account_env_tokens()`), whatever the tmux server’s own
environment says. `permission_mode` / `allow_bypass` are passed to
`_claude_argv()`. `telemetry` is a [`xa.telemetry.TelemetryProfile`](xa.telemetry.html.md#xa.telemetry.TelemetryProfile)
(opt-in OTLP trace export; see [`launch_command()`](#xa.claude_cli.launch_command)). `trust_folder` pre-accepts the
workspace-trust prompt for `cwd` ([`xa.trust.preseed_trust()`](xa.trust.html.md#xa.trust.preseed_trust)) so a headless pane is not
left waiting on it; off by default, since trusting a folder lets it run its hooks.
`prompt` is the session’s first message (see `_claude_argv()`).

* **Return type:**
  [`PendingSpawn`](#xa.claude_cli.PendingSpawn)

### xa.claude_cli.refuse_subcommand_prompt(prompt, `*`, commands)

Refuse a first message that is only a claude subcommand’s name (`update`,
`doctor`): claude may run that command instead of taking it as a message.

```pycon
>>> refuse_subcommand_prompt("update", commands={"update", "doctor"})
Traceback (most recent call last):
...
ValueError: the prompt 'update' is the name of a claude command, which claude may run instead: say more ('please update ...')
>>> refuse_subcommand_prompt("update the README", commands={"update"})
```

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### xa.claude_cli.resolve_bridge_url(session_name, `*`, claude_home=PosixPath('/home/runner/.claude'), tmux_bin='tmux', scrape_lines=400, panes=None)

Return `(url, source)` for a live claude session hosted in a pane.

Primary path: find the claude descendant pid → read
`~/.claude/sessions/<pid>.json` → take `bridgeSessionId`.
Fallback: regex-scrape `capture-pane` output for the full URL.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`Literal`](https://docs.python.org/3/library/typing.html#typing.Literal)[`'session_file'`, `'pane_capture'`]]]

### xa.claude_cli.resume_session(claude_session_id, `*`, cwd, name=None, claude_bin='claude', claude_home=PosixPath('/home/runner/.claude'), tmux_bin='tmux', url_timeout_sec=120.0, auto_remote_control=True, model=None, effort=None, permission_mode=None, allow_bypass=False, pane_log_path=None, archive_store=None, pane_store=None, archive_id=None, telemetry=None, panes=None)

Launch `claude --resume <id>` in a new detached tmux session (or in a pane of
`panes`, see [`prepare_spawn()`](#xa.claude_cli.prepare_spawn)).

A user-supplied `name` is also passed to `claude --name` (renaming
the resumed session’s display name); the auto-generated fallback name
is tmux-only so a resume never clobbers the session’s existing name.

* **Return type:**
  [`SpawnResult`](#xa.claude_cli.SpawnResult)

### xa.claude_cli.spawn_session(name, `*`, cwd, claude_bin='claude', claude_home=PosixPath('/home/runner/.claude'), tmux_bin='tmux', url_timeout_sec=120.0, auto_remote_control=True, model=None, effort=None, permission_mode=None, pane_log_path=None, archive_store=None, pane_store=None, archive_id=None, telemetry=None, trust_folder=False, panes=None, prompt=None)

Create a detached tmux session running `claude` in `cwd`.

`trust_folder`, `panes` (a pane provider other than tmux, e.g. iTerm on a
Mac) and `prompt` (the first message) are passed to [`prepare_spawn()`](#xa.claude_cli.prepare_spawn).

Waits up to `url_timeout_sec` for the bridge URL to appear, dismissing
the “trust this folder” prompt and enabling remote control (via the
`--remote-control` flag on modern claude binaries, or the TUI
handshake on older ones). The session name is also passed to
`claude --name` so the Claude-side display name matches; `model`
and `effort` become per-session `--model` / `--effort` flags.

If `archive_store` (and optionally `pane_store`) are given, emits
`created` + `url_acquired` events to the archive and pipes the pane
output to a file under `pane_store`.

Services that want an immediate return should call
[`prepare_spawn()`](#xa.claude_cli.prepare_spawn) and run [`complete_spawn()`](#xa.claude_cli.complete_spawn) in the background
instead — this function is simply the composition of the two.

* **Return type:**
  [`SpawnResult`](#xa.claude_cli.SpawnResult)

### xa.claude_cli.supported_cli_flags(claude_bin='claude', `*`, ttl_sec=900.0)

Long-form flags advertised by `<claude_bin> --help`, cached per binary.

Lets spawn compose modern per-session flags (`--remote-control`,
`--name`, `--model`, `--effort`) while degrading gracefully on
older installs. Empty set when the binary can’t be executed — callers
then omit every optional flag, matching pre-flag behavior. Only
successful probes are cached (for `ttl_sec`); failures are retried.

* **Return type:**
  [`frozenset`](https://docs.python.org/3/builtins/stdtypes.html#frozenset)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### xa.claude_cli.tmux_session_dedicated_to(session_name, claude_pid, `*`, tmux_bin='tmux')

Is killing this whole tmux session equivalent to killing this claude?

True iff the session consists of a single pane whose claude is
`claude_pid`. xa-spawned sessions always qualify; a claude living in
one window of a user’s multi-window workspace never does — killing
the session there would destroy unrelated panes, so callers must fall
back to signaling the pid instead.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### xa.claude_cli.wait_for_bridge_url(session_name, `*`, claude_home, tmux_bin, deadline, poll_sec=0.5, panes=None, locate=None, give_up=None)

Poll the ephemeral session file until a bridge URL appears or the deadline passes.

`locate` is asked before each look what reaches the pane now (default:
`session_name` throughout); its `None`, the session is over, ends the wait.
`give_up` is asked after each look that found no URL; `True` ends the wait too.

Nothing is typed into the pane. Claude Code connects Remote Control by
itself — from the `--remote-control` flag `_claude_argv()` passes,
or from the host’s `remoteControlAtStartup` setting — and records the
`bridgeSessionId` when it does. This function’s whole job is to wait
for that write.

Until 0.1.10 this drove the TUI instead: dismissing the workspace-trust
prompt with a blind Enter and sending `/remote-control` once a prompt
glyph appeared. That emulated, by scraping and typing, what the flag and
the setting do properly — and every upstream redraw was a chance for it
to type into the wrong thing. See [`xa.revive`](xa.revive.html.md#module-xa.revive) for the pane reading
that *is* still warranted: reconnecting a session whose Remote Control
dropped is a gap Claude Code genuinely leaves open.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)], [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`Literal`](https://docs.python.org/3/library/typing.html#typing.Literal)[`'session_file'`, `'pane_capture'`]]]

### xa.claude_cli.without_remote_control(pid)

Whether the claude `pid` was started with [`NO_REMOTE_CONTROL`](#xa.claude_cli.NO_REMOTE_CONTROL). `False`
also when its command line cannot be read.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)
