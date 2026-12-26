# xa.claude_env

The environment and flags a fresh `claude` process starts with: account and permissions.

No xa imports and no third-party ones: this is the lowest layer, so that any
launcher (xa’s tmux panes, crowsnest’s spawner, a future terminal-tab provider)
can import one copy of the rules instead of re-deriving them.

**Account.** Claude Code picks its account by `CLAUDE_CONFIG_DIR` (config,
credentials and transcripts all move with it), and reaches the *default* home
only by the variable’s absence. A command line handed to tmux runs in a shell
whose environment is the tmux *server’s*, which belongs to whoever started the
server: possibly another account, possibly a session long gone, whose identity
markers (`CLAUDECODE`, `CLAUDE_CODE_SESSION_ID`, its messaging socket, its
effort) would make the new process register as that dead session’s child.
[`env_prefix()`](#xa.claude_env.env_prefix) therefore states every variable it controls either way round:
set when the child should have it, unset (`env -u`) when not. `tmux -e` can
only set, so it cannot express the default home.

**Permissions.** [`permission_args()`](#xa.claude_env.permission_args) turns a mode into flags,
[`bypass_refused()`](#xa.claude_env.bypass_refused) says where claude would refuse the bypass flags (root,
unless `IS_SANDBOX=1`; the refusal is invisible behind tmux), and
[`resume_permission()`](#xa.claude_env.resume_permission) picks the mode a resumed session comes back in.

Moved here from `crowsnest.spawn` (thorwhalen/xa#23), whose tests and
derivation notes it keeps; crowsnest is to import it from here.

### Module Attributes

| [`HOME_ENV_VAR`](#xa.claude_env.HOME_ENV_VAR)     | Claude Code's account variable, and the home it means when unset.                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
|-------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`ACCOUNT_VARS`](#xa.claude_env.ACCOUNT_VARS)     | The variables that select which account a session runs under.                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |
| [`XA_HOME_VAR`](#xa.claude_env.XA_HOME_VAR)      | xa's own choice of home, which it reads before [`HOME_ENV_VAR`](#xa.claude_env.HOME_ENV_VAR).                                                                                                                                                                                                                                                                                                                                                                                                                  |
| [`DROPPED_VARS`](#xa.claude_env.DROPPED_VARS)     | they would override the account the home selects (an API key that bills elsewhere).                                                                                                                                                                                                                                                                                                                                                                                                                                            |
| [`CREDENTIAL_VARS`](#xa.claude_env.CREDENTIAL_VARS)  | tokens and keys, the scopes a refresh token is read with, `ANTHROPIC_PROFILE` (while it is set, Claude Code leaves its saved sign-in aside), `ANTHROPIC_CONFIG_DIR` (the folder of those profiles, whose active one may count too), and the identity token (or its file) and rule of a workload's federated sign-in (the rule names the account it acts as, and counts once the organization id is set too: [https://code.claude.com/docs/en/authentication](https://code.claude.com/docs/en/authentication)).                 |
| [`SESSION_VARS`](#xa.claude_env.SESSION_VARS)     | The `CLAUDE*` variables that identify *one running session* -- who it is, what started it, how to talk to it -- named so that [`env_prefix()`](#xa.claude_env.env_prefix) can unset them whether or not *this* process has them (a tmux server keeps the markers of the session that started it and hands them to every pane it opens afterwards).                                                                                                                                                           |
| [`PASTE_MARKERS`](#xa.claude_env.PASTE_MARKERS)    | every name of [`SESSION_VARS`](#xa.claude_env.SESSION_VARS) a shell of theirs can inherit from a session and that would make the resumed one run as another (its identity, sockets and tokens, its parent, the one that launched it, and its notes folder, its attendance, a background job's credentials and permission rules), and `CLAUDE_EFFORT`, which Claude Code only exports to its hooks and tools: a stale echo of the parent's effort (the setting a person exports is `CLAUDE_CODE_EFFORT_LEVEL`). |
| [`SANDBOX_VAR`](#xa.claude_env.SANDBOX_VAR)      | Under this variable (`"1"`) Claude Code accepts the bypass flag from root.                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| [`BYPASS_MODE`](#xa.claude_env.BYPASS_MODE)      | Claude Code's name for "skip every permission check", and its aliases.                                                                                                                                                                                                                                                                                                                                                                                                                                                         |
| [`KNOWN_MODES`](#xa.claude_env.KNOWN_MODES)      | The modes `claude --permission-mode` accepts (`default` is the older name of `manual`).                                                                                                                                                                                                                                                                                                                                                                                                                                        |
| [`OTLP_HEADERS_VAR`](#xa.claude_env.OTLP_HEADERS_VAR) | The variable that carries OTLP request headers (credentials).                                                                                                                                                                                                                                                                                                                                                                                                                                                                  |

### Functions

| [`account_env_tokens`](#xa.claude_env.account_env_tokens)(home, \*[, environ, ...])       | The `env` prefix that runs a command under `home`'s account, markers stripped.                                                                                                                         |
|-----------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`bypass_refused`](#xa.claude_env.bypass_refused)(\*[, euid, environ, ...])           | Would claude refuse the bypass flags here? Root, unsandboxed, not vouched for.                                                                                                                         |
| [`canonical_permission_mode`](#xa.claude_env.canonical_permission_mode)(mode)                    | `mode` spelled as claude spells it; `''` stays `''` (claude's own default).                                                                                                                            |
| [`child_env`](#xa.claude_env.child_env)([environ, home, drop])                   | `environ` (default `os.environ`) as a new session should inherit it.                                                                                                                                   |
| [`env_prefix`](#xa.claude_env.env_prefix)(env, \*[, environ, drop, markers, ...]) | The <br/><br/>```<br/>``<br/>```<br/><br/>env -u .                                                                                                                                                     |
| [`foreign_credentials`](#xa.claude_env.foreign_credentials)(home, \*[, environ])           | The names of [`CREDENTIAL_VARS`](#xa.claude_env.CREDENTIAL_VARS) that `environ` (default `os.environ`) holds for another account than `home`'s: none when `environ`'s own home is `home`. |
| [`permission_args`](#xa.claude_env.permission_args)(mode, \*[, allow_bypass])          | The flags that start claude in permission `mode` (`''`/`None`: none).                                                                                                                                  |
| [`resume_permission`](#xa.claude_env.resume_permission)(mode, \*, bypass_seen[, ...])    | `(mode, allow_bypass, warning)` for resuming a session last seen in `mode`.                                                                                                                            |
| [`same_home`](#xa.claude_env.same_home)(home, other)                             | Whether two paths name the home of one account: one folder, by whatever link, and once it is there, on a disk that does not tell letter case apart, in whatever case.                                  |

### Classes

| [`OtlpTraces`](#xa.claude_env.OtlpTraces)(endpoint[, protocol, headers, ...])   | An opt-in, per-launch OpenTelemetry trace export for one Claude Code session.   |
|---------------------------------------------------------------------------------------------------|---------------------------------------------------------------------------------|

### xa.claude_env.ACCOUNT_VARS *= ('CLAUDE_CONFIG_DIR', 'CLAUDE_PROFILE')*

The variables that select which account a session runs under. A shell profile
scheme commonly pairs `CLAUDE_CONFIG_DIR` with a `CLAUDE_PROFILE` label and
re-derives one from the other, so the two travel together or not at all.

### xa.claude_env.BYPASS_MODE *= 'bypassPermissions'*

Claude Code’s name for “skip every permission check”, and its aliases.

### xa.claude_env.CREDENTIAL_VARS *= ('CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_CODE_OAUTH_REFRESH_TOKEN', 'CLAUDE_CODE_OAUTH_SCOPES', 'ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_PROFILE', 'ANTHROPIC_CONFIG_DIR', 'ANTHROPIC_IDENTITY_TOKEN', 'ANTHROPIC_IDENTITY_TOKEN_FILE', 'ANTHROPIC_FEDERATION_RULE_ID', 'ANTHROPIC_FOUNDRY_AUTH_TOKEN', 'ANTHROPIC_FOUNDRY_API_KEY', 'ANTHROPIC_AWS_API_KEY', 'AWS_BEARER_TOKEN_BEDROCK', 'ANTHROPIC_CUSTOM_HEADERS', 'ANTHROPIC_BASE_URL', 'ANTHROPIC_UNIX_SOCKET', 'CLAUDE_CODE_USE_GATEWAY', 'CLAUDE_CODE_USE_BEDROCK', 'ANTHROPIC_BEDROCK_BASE_URL', 'CLAUDE_CODE_USE_MANTLE', 'ANTHROPIC_BEDROCK_MANTLE_BASE_URL', 'CLAUDE_CODE_USE_VERTEX', 'ANTHROPIC_VERTEX_BASE_URL', 'CLAUDE_CODE_USE_FOUNDRY', 'ANTHROPIC_FOUNDRY_BASE_URL', 'ANTHROPIC_FOUNDRY_RESOURCE', 'CLAUDE_CODE_USE_ANTHROPIC_AWS', 'ANTHROPIC_AWS_BASE_URL', 'CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD', 'ANTHROPIC_GOOGLE_CLOUD_BASE_URL')*

tokens and keys, the scopes a refresh
token is read with, `ANTHROPIC_PROFILE` (while it is set, Claude Code leaves its saved
sign-in aside), `ANTHROPIC_CONFIG_DIR` (the folder of those profiles, whose active one may
count too), and the identity token (or its file) and rule of a workload’s federated
sign-in (the rule names the account it acts as, and counts once the organization id is set
too: [https://code.claude.com/docs/en/authentication](https://code.claude.com/docs/en/authentication)). `ANTHROPIC_CUSTOM_HEADERS` is one
of them because it is sent with every request and may hold a gateway’s key, and
`ANTHROPIC_BASE_URL` because a gateway is part of how one account is set up: a home that
needs one has it in the `env` of its `settings.json`. `ANTHROPIC_UNIX_SOCKET` is
such an address too, and `CLAUDE_CODE_USE_GATEWAY` says how to treat one. A cloud is
part of an account’s setup in the same way, so the switch that turns one on
(`CLAUDE_CODE_USE_BEDROCK` and its like) and the address it is reached at
(`ANTHROPIC_FOUNDRY_RESOURCE` names one) are here, always both: with the switch
alone, a session set up for a gateway would go to that cloud directly, on the machine’s own
sign-in there, and be billed to it. The names are those of the 2.1.358 binary. Like
`CLAUDE_PROFILE` they travel only with the account they belong to: a line made from an environment
whose home is another than the line’s unsets them, so a token exported for one account
cannot run a session of another (#50). They are never written on a line (`ps` and
tmux would show them): kept, they are left to the shell.
The clouds’ general settings (`AWS_PROFILE`, `AWS_ACCESS_KEY_ID`) are left alone: a
session’s own tools use them. They may use `AWS_BEARER_TOKEN_BEDROCK` too, and lose it
with the account it belongs to.

* **Type:**
  What picks an account over the home’s own login

### xa.claude_env.DROPPED_VARS *= ('ANTHROPIC_API_KEY',)*

they would
override the account the home selects (an API key that bills elsewhere).

* **Type:**
  Variables a new session must not inherit whatever they are set to

### xa.claude_env.HOME_ENV_VAR *= 'CLAUDE_CONFIG_DIR'*

Claude Code’s account variable, and the home it means when unset.

### xa.claude_env.KNOWN_MODES *= frozenset({'acceptEdits', 'auto', 'bypassPermissions', 'default', 'dontAsk', 'manual', 'plan'})*

The modes `claude --permission-mode` accepts (`default` is the older name of
`manual`). A mode a newer claude adds goes here.

### xa.claude_env.OTLP_HEADERS_VAR *= 'OTEL_EXPORTER_OTLP_HEADERS'*

The variable that carries OTLP request headers (credentials). Never put on a command line.

### *class* xa.claude_env.OtlpTraces(endpoint, protocol='http/protobuf', headers=dict(), content=False, resource=dict(), export_interval_ms=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

An opt-in, per-launch OpenTelemetry trace export for one Claude Code session.

Pass it as `env_prefix(..., telemetry=OtlpTraces(endpoint=...))`. `headers`
(an OTLP backend’s credentials) are never part of the command line
[`env_prefix()`](#xa.claude_env.env_prefix) returns, and never in this object’s `repr`: they reach the
process only through [`env()`](#xa.claude_env.OtlpTraces.env), for a launcher that starts claude with a process
environment of its own (`subprocess.run(..., env=...)`). The prefix then leaves
the variable to the shell, as it does every other token.

```pycon
>>> t = OtlpTraces('http://127.0.0.1:4318/v1/traces', headers={'Authorization': 'x'})
>>> 'Authorization' in repr(t)
False
>>> t.env(with_headers=False)['OTEL_TRACES_EXPORTER']
'otlp'
```

#### env(`*`, with_headers=True)

The variables that turn trace export on; the headers one only when asked.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### xa.claude_env.PASTE_MARKERS *= ('CLAUDECODE', 'CLAUDE_BG_AUTH_SNAPSHOT_PATH', 'CLAUDE_BG_CLAIM_AUTH', 'CLAUDE_BG_PTY_AUTH', 'CLAUDE_BG_RENDEZVOUS_SOCK', 'CLAUDE_BG_RV_AUTH', 'CLAUDE_BG_SESSION_CREDENTIAL', 'CLAUDE_BG_SESSION_PERMISSION_RULES', 'CLAUDE_BG_SOCKET_TOKENS_PATH', 'CLAUDE_BRIDGE_REATTACH_SESSION', 'CLAUDE_CODE_BRIDGE_SESSION_ID', 'CLAUDE_CODE_CCR_WORKER_SOCKET', 'CLAUDE_CODE_CHILD_NOTES_DIR', 'CLAUDE_CODE_CHILD_SESSION', 'CLAUDE_CODE_CLOUD_SESSION_ID', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_EXECPATH', 'CLAUDE_CODE_HOST_SESSION_ID', 'CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS', 'CLAUDE_CODE_MESSAGING_SOCKET', 'CLAUDE_CODE_MESSAGING_TOKEN', 'CLAUDE_CODE_REMOTE_SESSION_ID', 'CLAUDE_CODE_RESUME_FROM_SESSION', 'CLAUDE_CODE_RESUME_TRANSCRIPT_PATH', 'CLAUDE_CODE_RUNNER_MODEL_SOCKET', 'CLAUDE_CODE_SESSION_ACCESS_TOKEN', 'CLAUDE_CODE_SESSION_ATTENDED', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_SESSION_IDENTITY_TOKEN', 'CLAUDE_CODE_SESSION_KIND', 'CLAUDE_CODE_SESSION_NAME', 'CLAUDE_CODE_SSE_PORT', 'CLAUDE_EFFORT', 'CLAUDE_INTERNAL_SESSION_TASK_LIST_ID', 'CLAUDE_PID', 'CLAUDE_PROJECT_DIR', 'CLAUDE_SESSION_ID', 'CLAUDE_SESSION_IDENTITY_TOKEN_FILE', 'CLAUDE_SESSION_INGRESS_TOKEN_FILE')*

every name of [`SESSION_VARS`](#xa.claude_env.SESSION_VARS) a
shell of theirs can inherit from a session and that would make the resumed one run as
another (its identity, sockets and tokens, its parent, the one that launched it, and its
notes folder, its attendance, a background job’s credentials and permission rules), and
`CLAUDE_EFFORT`, which Claude Code only exports to its hooks and tools: a stale echo
of the parent’s effort (the setting a person exports is `CLAUDE_CODE_EFFORT_LEVEL`). A
session exports these to its tools’ shells, and a tmux server or a terminal started from
one hands them on. Left off, to keep the line short, is the background dispatcher’s own
bookkeeping (timings, tiers, origins), the starter’s hand-off, the coredump filter, a
relaunch’s carried state, the resume and reattach bookkeeping (`RESUME_REASON`,
`RESUME_SOURCE_ALIVE`, the reattach `OWNER_*` and `SEQ`) and the `--tmux`
launcher’s markers, none of which changes who the session is.

* **Type:**
  The markers a line a *person* pastes still unsets

### xa.claude_env.SANDBOX_VAR *= 'IS_SANDBOX'*

Under this variable (`"1"`) Claude Code accepts the bypass flag from root.
[`env_prefix()`](#xa.claude_env.env_prefix) hands it on and never unsets it: a launcher may set it.

### xa.claude_env.SESSION_VARS *= ('CLAUDECODE', 'CLAUDE_AGENT_SDK_VERSION', 'CLAUDE_BG_AUTH_SNAPSHOT_PATH', 'CLAUDE_BG_AUTO_MEMORY_OFF', 'CLAUDE_BG_BACKEND', 'CLAUDE_BG_CARRIED_PROMPTS_SHA256', 'CLAUDE_BG_CLAIM_AUTH', 'CLAUDE_BG_DISPATCHER_RATE_LIMIT_TIER', 'CLAUDE_BG_DISPATCHER_SUBSCRIPTION_TYPE', 'CLAUDE_BG_DISPATCH_ENTRYPOINT', 'CLAUDE_BG_GATEWAY_WITHHELD', 'CLAUDE_BG_ISOLATION', 'CLAUDE_BG_LAUNCH_MODEL_REQUEST', 'CLAUDE_BG_LEAD_JOB_DIR', 'CLAUDE_BG_MEMORY_TOGGLED_OFF', 'CLAUDE_BG_POST_CLEAR_RESPAWN', 'CLAUDE_BG_PTY_AUTH', 'CLAUDE_BG_RELOAD_NETWORK_RULES', 'CLAUDE_BG_RENDEZVOUS_SOCK', 'CLAUDE_BG_RV_AUTH', 'CLAUDE_BG_SESSION_CREDENTIAL', 'CLAUDE_BG_SESSION_PERMISSION_RULES', 'CLAUDE_BG_SOCKET_TOKENS_PATH', 'CLAUDE_BG_SOURCE', 'CLAUDE_BG_STARTUP_WEDGE_MS', 'CLAUDE_BG_TCC_DISCLAIMED', 'CLAUDE_BG_WORKSPACE_TRUSTED', 'CLAUDE_BRIDGE_REATTACH_OWNER_ACCT', 'CLAUDE_BRIDGE_REATTACH_OWNER_ORG', 'CLAUDE_BRIDGE_REATTACH_SEQ', 'CLAUDE_BRIDGE_REATTACH_SESSION', 'CLAUDE_CODE_BRIDGE_SESSION_ID', 'CLAUDE_CODE_CCR_WORKER_SOCKET', 'CLAUDE_CODE_CHILD_NOTES_DIR', 'CLAUDE_CODE_CHILD_SESSION', 'CLAUDE_CODE_CLOUD_SESSION_ID', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_EXECPATH', 'CLAUDE_CODE_HOST_SESSION_ID', 'CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS', 'CLAUDE_CODE_MESSAGING_SOCKET', 'CLAUDE_CODE_MESSAGING_TOKEN', 'CLAUDE_CODE_PERSONS_COREDUMP_FILTER', 'CLAUDE_CODE_RELAUNCH_BYPASS_SWITCH', 'CLAUDE_CODE_RELAUNCH_FOLDERS_LEFT_OUT', 'CLAUDE_CODE_RELAUNCH_HOME_TRUST', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_BASELINE', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_DECIDED', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_EVER_ON', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_LEVEL', 'CLAUDE_CODE_RELAUNCH_RESUME_HINT_FLAGS', 'CLAUDE_CODE_RELAUNCH_SANDBOX_HOLD', 'CLAUDE_CODE_RELAUNCH_SEAT_LAUNCH', 'CLAUDE_CODE_RELAUNCH_TERMINAL_SIZE', 'CLAUDE_CODE_REMOTE_SESSION_ID', 'CLAUDE_CODE_REMOTE_SESSION_ORIGIN', 'CLAUDE_CODE_REMOTE_SESSION_UUID', 'CLAUDE_CODE_RESUME_FROM_SESSION', 'CLAUDE_CODE_RESUME_REASON', 'CLAUDE_CODE_RESUME_SOURCE_ALIVE', 'CLAUDE_CODE_RESUME_TRANSCRIPT_PATH', 'CLAUDE_CODE_RUNNER_MODEL_SOCKET', 'CLAUDE_CODE_SESSION_ACCESS_TOKEN', 'CLAUDE_CODE_SESSION_ATTENDED', 'CLAUDE_CODE_SESSION_BEGAN_AS_COPY', 'CLAUDE_CODE_SESSION_CREATED_AT_MS', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_SESSION_IDENTITY_TOKEN', 'CLAUDE_CODE_SESSION_KIND', 'CLAUDE_CODE_SESSION_LOG', 'CLAUDE_CODE_SESSION_NAME', 'CLAUDE_CODE_SESSION_NAMED_BY_PERSON', 'CLAUDE_CODE_SESSION_ORIGIN', 'CLAUDE_CODE_SESSION_OWNER', 'CLAUDE_CODE_SPAWN_TIMESTAMP_MS', 'CLAUDE_CODE_SSE_PORT', 'CLAUDE_CODE_STARTER_HOLDS_CHAT_TEXT', 'CLAUDE_CODE_STARTER_MAY_HOLD_CONNECTOR_FILE', 'CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS', 'CLAUDE_CODE_STARTER_RETRY_SAVINGS', 'CLAUDE_CODE_STARTER_SAVES_NOTHING', 'CLAUDE_CODE_TMUX_PREFIX', 'CLAUDE_CODE_TMUX_PREFIX_CONFLICTS', 'CLAUDE_CODE_TMUX_SESSION', 'CLAUDE_CODE_TRIGGER_ID', 'CLAUDE_CODE_WORKER_EPOCH', 'CLAUDE_EFFORT', 'CLAUDE_INTERNAL_SESSION_TASK_LIST_ID', 'CLAUDE_JOB_DIR', 'CLAUDE_PID', 'CLAUDE_PROJECT_DIR', 'CLAUDE_PROJECT_UUID', 'CLAUDE_RELAUNCH_SESSION_ADD_DIRS', 'CLAUDE_RUNNER_SESSION_ID', 'CLAUDE_RUNNER_SESSION_UUID', 'CLAUDE_SESSION_ID', 'CLAUDE_SESSION_IDENTITY_TOKEN_FILE', 'CLAUDE_SESSION_INGRESS_TOKEN_FILE')*

The `CLAUDE*` variables that identify *one running session* – who it is, what
started it, how to talk to it – named so that [`env_prefix()`](#xa.claude_env.env_prefix) can unset them
whether or not *this* process has them (a tmux server keeps the markers of the
session that started it and hands them to every pane it opens afterwards).

*Identity, not configuration.* Claude Code reads hundreds of `CLAUDE*`
variables, nearly all settings a person may deliberately export; those stay.
Derived by matching the identity families (session and background-job plumbing,
messaging and bridge sockets, job and project directories) against the name table
of the `claude` binary (`strings $(command -v claude) | grep -oE
'CLAUDE[A-Z0-9_]*'`), not typed out; last against 2.1.354, which added the starter’s
hand-off (`CLAUDE_CODE_STARTER_*`), what a session gives its children (its notes
folder, a coredump filter), more identity tokens, and what a session hands the one that
replaces it (a bridge reattach, a resume, a relaunch: `*_REATTACH_*`, `*_RESUME_FROM_*`,
`*_RELAUNCH_*`). Left out on purpose: `CLAUDE_CODE_TASK_LIST_ID` (a person shares one
task list across sessions with it; `CLAUDE_INTERNAL_SESSION_TASK_LIST_ID` is the marker),
`CLAUDE_SESSION_SURFACE` (a placeholder in prompt text, not a variable), the resume tuning
(`CLAUDE_CODE_RESUME_THRESHOLD_MINUTES`, `*_RESUME_TOKEN_THRESHOLD`, `*_TOLERATES_*`,
`*_CACHE_WARM`, `*_FILES_KEPT`, `*_HINT_COMMAND`, `*_SESSIONSTART_HOOKS_WAIT_MS`,
`*_SHOWS_CUT_OFF_CALLS`, `*_INTERRUPTED_TURN_MAX_AGE_MS`) and the reattach switches
(`*_REATTACH_NO_BACKFILL`, `*_REATTACH_OUTBOUND_ONLY`), which read as settings.
`CLAUDE_CODE_RESUME_INTERRUPTED_TURN` and `CLAUDE_CODE_RESUME_PROMPT` are left out too:
a program that starts claude asks for something with them, and no session resumed with
`--resume` had them in its environment (ten looked at, 2.1.351 to 2.1.358, #65). The three
`CLAUDE_CODE_TMUX_*` names are what `claude --worktree --tmux` gives the session it
opens, seen in a live one (2.1.358). Re-derive this list when Claude Code grows a new
family; `test_session_vars_covers_every_marker_this_live_session_carries` is the
tripwire. Account variables are deliberately absent: see [`ACCOUNT_VARS`](#xa.claude_env.ACCOUNT_VARS).

### xa.claude_env.XA_HOME_VAR *= 'XA_CLAUDE_HOME'*

xa’s own choice of home, which it reads before [`HOME_ENV_VAR`](#xa.claude_env.HOME_ENV_VAR). A line that xa
starts a session with unsets it, so an xa run inside finds the session’s own account.

### xa.claude_env.account_env_tokens(home, `*`, environ=None, markers=('CLAUDECODE', 'CLAUDE_AGENT_SDK_VERSION', 'CLAUDE_BG_AUTH_SNAPSHOT_PATH', 'CLAUDE_BG_AUTO_MEMORY_OFF', 'CLAUDE_BG_BACKEND', 'CLAUDE_BG_CARRIED_PROMPTS_SHA256', 'CLAUDE_BG_CLAIM_AUTH', 'CLAUDE_BG_DISPATCHER_RATE_LIMIT_TIER', 'CLAUDE_BG_DISPATCHER_SUBSCRIPTION_TYPE', 'CLAUDE_BG_DISPATCH_ENTRYPOINT', 'CLAUDE_BG_GATEWAY_WITHHELD', 'CLAUDE_BG_ISOLATION', 'CLAUDE_BG_LAUNCH_MODEL_REQUEST', 'CLAUDE_BG_LEAD_JOB_DIR', 'CLAUDE_BG_MEMORY_TOGGLED_OFF', 'CLAUDE_BG_POST_CLEAR_RESPAWN', 'CLAUDE_BG_PTY_AUTH', 'CLAUDE_BG_RELOAD_NETWORK_RULES', 'CLAUDE_BG_RENDEZVOUS_SOCK', 'CLAUDE_BG_RV_AUTH', 'CLAUDE_BG_SESSION_CREDENTIAL', 'CLAUDE_BG_SESSION_PERMISSION_RULES', 'CLAUDE_BG_SOCKET_TOKENS_PATH', 'CLAUDE_BG_SOURCE', 'CLAUDE_BG_STARTUP_WEDGE_MS', 'CLAUDE_BG_TCC_DISCLAIMED', 'CLAUDE_BG_WORKSPACE_TRUSTED', 'CLAUDE_BRIDGE_REATTACH_OWNER_ACCT', 'CLAUDE_BRIDGE_REATTACH_OWNER_ORG', 'CLAUDE_BRIDGE_REATTACH_SEQ', 'CLAUDE_BRIDGE_REATTACH_SESSION', 'CLAUDE_CODE_BRIDGE_SESSION_ID', 'CLAUDE_CODE_CCR_WORKER_SOCKET', 'CLAUDE_CODE_CHILD_NOTES_DIR', 'CLAUDE_CODE_CHILD_SESSION', 'CLAUDE_CODE_CLOUD_SESSION_ID', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_EXECPATH', 'CLAUDE_CODE_HOST_SESSION_ID', 'CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS', 'CLAUDE_CODE_MESSAGING_SOCKET', 'CLAUDE_CODE_MESSAGING_TOKEN', 'CLAUDE_CODE_PERSONS_COREDUMP_FILTER', 'CLAUDE_CODE_RELAUNCH_BYPASS_SWITCH', 'CLAUDE_CODE_RELAUNCH_FOLDERS_LEFT_OUT', 'CLAUDE_CODE_RELAUNCH_HOME_TRUST', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_BASELINE', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_DECIDED', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_EVER_ON', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_LEVEL', 'CLAUDE_CODE_RELAUNCH_RESUME_HINT_FLAGS', 'CLAUDE_CODE_RELAUNCH_SANDBOX_HOLD', 'CLAUDE_CODE_RELAUNCH_SEAT_LAUNCH', 'CLAUDE_CODE_RELAUNCH_TERMINAL_SIZE', 'CLAUDE_CODE_REMOTE_SESSION_ID', 'CLAUDE_CODE_REMOTE_SESSION_ORIGIN', 'CLAUDE_CODE_REMOTE_SESSION_UUID', 'CLAUDE_CODE_RESUME_FROM_SESSION', 'CLAUDE_CODE_RESUME_REASON', 'CLAUDE_CODE_RESUME_SOURCE_ALIVE', 'CLAUDE_CODE_RESUME_TRANSCRIPT_PATH', 'CLAUDE_CODE_RUNNER_MODEL_SOCKET', 'CLAUDE_CODE_SESSION_ACCESS_TOKEN', 'CLAUDE_CODE_SESSION_ATTENDED', 'CLAUDE_CODE_SESSION_BEGAN_AS_COPY', 'CLAUDE_CODE_SESSION_CREATED_AT_MS', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_SESSION_IDENTITY_TOKEN', 'CLAUDE_CODE_SESSION_KIND', 'CLAUDE_CODE_SESSION_LOG', 'CLAUDE_CODE_SESSION_NAME', 'CLAUDE_CODE_SESSION_NAMED_BY_PERSON', 'CLAUDE_CODE_SESSION_ORIGIN', 'CLAUDE_CODE_SESSION_OWNER', 'CLAUDE_CODE_SPAWN_TIMESTAMP_MS', 'CLAUDE_CODE_SSE_PORT', 'CLAUDE_CODE_STARTER_HOLDS_CHAT_TEXT', 'CLAUDE_CODE_STARTER_MAY_HOLD_CONNECTOR_FILE', 'CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS', 'CLAUDE_CODE_STARTER_RETRY_SAVINGS', 'CLAUDE_CODE_STARTER_SAVES_NOTHING', 'CLAUDE_CODE_TMUX_PREFIX', 'CLAUDE_CODE_TMUX_PREFIX_CONFLICTS', 'CLAUDE_CODE_TMUX_SESSION', 'CLAUDE_CODE_TRIGGER_ID', 'CLAUDE_CODE_WORKER_EPOCH', 'CLAUDE_EFFORT', 'CLAUDE_INTERNAL_SESSION_TASK_LIST_ID', 'CLAUDE_JOB_DIR', 'CLAUDE_PID', 'CLAUDE_PROJECT_DIR', 'CLAUDE_PROJECT_UUID', 'CLAUDE_RELAUNCH_SESSION_ADD_DIRS', 'CLAUDE_RUNNER_SESSION_ID', 'CLAUDE_RUNNER_SESSION_UUID', 'CLAUDE_SESSION_ID', 'CLAUDE_SESSION_IDENTITY_TOKEN_FILE', 'CLAUDE_SESSION_INGRESS_TOKEN_FILE'), telemetry=None)

The `env` prefix that runs a command under `home`’s account, markers stripped.

`environ` (default `os.environ`) is the environment the line is made from, and
`markers` the session markers it unsets ([`env_prefix()`](#xa.claude_env.env_prefix)): `environ={}` and
`markers=PASTE_MARKERS` give the short prefix for a line a person pastes in a shell
of theirs. Made from no environment, it cannot tell the person’s account label from
another’s, so it unsets `CLAUDE_PROFILE` too.

[`CREDENTIAL_VARS`](#xa.claude_env.CREDENTIAL_VARS) are unset when `environ`’s home is another than `home`:
the line switches accounts, and a token of the one it leaves must not decide (#50).
Made from no environment (`environ={}`), the line cannot tell whose a token in the
person’s shell is, so it leaves that to them: a token they exported for this very
account keeps working.

A line made from an environment also unsets [`XA_HOME_VAR`](#xa.claude_env.XA_HOME_VAR) and states this
process’s `HOME`, since the shell it runs in may have another: the default home is
found by it, and so are the Anthropic profiles.

```pycon
>>> mine = {'CLAUDE_CONFIG_DIR': '/h/a', 'CLAUDE_CODE_OAUTH_TOKEN': 't'}
>>> 'CLAUDE_CODE_OAUTH_TOKEN' in account_env_tokens('/h/b', environ=mine)
True
>>> 'CLAUDE_CODE_OAUTH_TOKEN' in account_env_tokens('/h/a', environ=mine)
False
```

```pycon
>>> toks = account_env_tokens('/h/b', environ={'CLAUDECODE': '1'})
>>> toks[-1], ('-u', 'CLAUDECODE') in zip(toks, toks[1:])
('CLAUDE_CONFIG_DIR=/h/b', True)
>>> account_env_tokens('/h/b', environ={}, markers=())
['env', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_API_KEY', 'CLAUDE_CONFIG_DIR=/h/b']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### xa.claude_env.bypass_refused(`*`, euid=None, environ=None, root_bypass_ok=False)

Would claude refuse the bypass flags here? Root, unsandboxed, not vouched for.

`root_bypass_ok` is for a launcher known to set `IS_SANDBOX` itself.

```pycon
>>> bypass_refused(euid=0, environ={}), bypass_refused(euid=0, environ={'IS_SANDBOX': '1'})
(True, False)
>>> bypass_refused(euid=501, environ={})
False
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### xa.claude_env.canonical_permission_mode(mode)

`mode` spelled as claude spells it; `''` stays `''` (claude’s own default).

Case-insensitive; every bypass alias is `'bypassPermissions'`. An unknown name
raises `ValueError` listing the known ones.

```pycon
>>> canonical_permission_mode('Bypass'), canonical_permission_mode('acceptedits')
('bypassPermissions', 'acceptEdits')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### xa.claude_env.child_env(environ=None, `*`, home=None, drop=('ANTHROPIC_API_KEY',))

`environ` (default `os.environ`) as a new session should inherit it.

The spawning session’s identity markers ([`SESSION_VARS`](#xa.claude_env.SESSION_VARS)) go; the account
and every `CLAUDE*` *setting* (`CLAUDE_CODE_EFFORT_LEVEL`, …) stay. With
`home` the child runs under that home instead: `CLAUDE_CONFIG_DIR` set to it,
or *unset* when it is the default home. The `CLAUDE_PROFILE` label and the
[`CREDENTIAL_VARS`](#xa.claude_env.CREDENTIAL_VARS) travel only with the account they belong to: they go when
`home` is another than `environ`’s. [`XA_HOME_VAR`](#xa.claude_env.XA_HOME_VAR) goes, since `home` says
it. `drop` goes too (pass `()` to keep it).

```pycon
>>> child_env({'CLAUDECODE': '1', 'CLAUDE_CONFIG_DIR': '/h/b', 'PATH': '/bin'})
{'CLAUDE_CONFIG_DIR': '/h/b', 'PATH': '/bin'}
>>> child_env({'ANTHROPIC_API_KEY': 'sk-x', 'PATH': '/bin'})
{'PATH': '/bin'}
>>> mine = {'CLAUDE_CONFIG_DIR': '/h/a', 'CLAUDE_CODE_OAUTH_TOKEN': 't'}
>>> 'CLAUDE_CODE_OAUTH_TOKEN' in child_env(mine, home='/h/a')
True
>>> 'CLAUDE_CODE_OAUTH_TOKEN' in child_env(mine, home='/h/b')
False
```

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)

### xa.claude_env.env_prefix(env, `*`, environ=None, drop=('ANTHROPIC_API_KEY',), markers=('CLAUDECODE', 'CLAUDE_AGENT_SDK_VERSION', 'CLAUDE_BG_AUTH_SNAPSHOT_PATH', 'CLAUDE_BG_AUTO_MEMORY_OFF', 'CLAUDE_BG_BACKEND', 'CLAUDE_BG_CARRIED_PROMPTS_SHA256', 'CLAUDE_BG_CLAIM_AUTH', 'CLAUDE_BG_DISPATCHER_RATE_LIMIT_TIER', 'CLAUDE_BG_DISPATCHER_SUBSCRIPTION_TYPE', 'CLAUDE_BG_DISPATCH_ENTRYPOINT', 'CLAUDE_BG_GATEWAY_WITHHELD', 'CLAUDE_BG_ISOLATION', 'CLAUDE_BG_LAUNCH_MODEL_REQUEST', 'CLAUDE_BG_LEAD_JOB_DIR', 'CLAUDE_BG_MEMORY_TOGGLED_OFF', 'CLAUDE_BG_POST_CLEAR_RESPAWN', 'CLAUDE_BG_PTY_AUTH', 'CLAUDE_BG_RELOAD_NETWORK_RULES', 'CLAUDE_BG_RENDEZVOUS_SOCK', 'CLAUDE_BG_RV_AUTH', 'CLAUDE_BG_SESSION_CREDENTIAL', 'CLAUDE_BG_SESSION_PERMISSION_RULES', 'CLAUDE_BG_SOCKET_TOKENS_PATH', 'CLAUDE_BG_SOURCE', 'CLAUDE_BG_STARTUP_WEDGE_MS', 'CLAUDE_BG_TCC_DISCLAIMED', 'CLAUDE_BG_WORKSPACE_TRUSTED', 'CLAUDE_BRIDGE_REATTACH_OWNER_ACCT', 'CLAUDE_BRIDGE_REATTACH_OWNER_ORG', 'CLAUDE_BRIDGE_REATTACH_SEQ', 'CLAUDE_BRIDGE_REATTACH_SESSION', 'CLAUDE_CODE_BRIDGE_SESSION_ID', 'CLAUDE_CODE_CCR_WORKER_SOCKET', 'CLAUDE_CODE_CHILD_NOTES_DIR', 'CLAUDE_CODE_CHILD_SESSION', 'CLAUDE_CODE_CLOUD_SESSION_ID', 'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_EXECPATH', 'CLAUDE_CODE_HOST_SESSION_ID', 'CLAUDE_CODE_LAUNCHED_BY_SESSION_IDS', 'CLAUDE_CODE_MESSAGING_SOCKET', 'CLAUDE_CODE_MESSAGING_TOKEN', 'CLAUDE_CODE_PERSONS_COREDUMP_FILTER', 'CLAUDE_CODE_RELAUNCH_BYPASS_SWITCH', 'CLAUDE_CODE_RELAUNCH_FOLDERS_LEFT_OUT', 'CLAUDE_CODE_RELAUNCH_HOME_TRUST', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_BASELINE', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_DECIDED', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_EVER_ON', 'CLAUDE_CODE_RELAUNCH_PROACTIVITY_LEVEL', 'CLAUDE_CODE_RELAUNCH_RESUME_HINT_FLAGS', 'CLAUDE_CODE_RELAUNCH_SANDBOX_HOLD', 'CLAUDE_CODE_RELAUNCH_SEAT_LAUNCH', 'CLAUDE_CODE_RELAUNCH_TERMINAL_SIZE', 'CLAUDE_CODE_REMOTE_SESSION_ID', 'CLAUDE_CODE_REMOTE_SESSION_ORIGIN', 'CLAUDE_CODE_REMOTE_SESSION_UUID', 'CLAUDE_CODE_RESUME_FROM_SESSION', 'CLAUDE_CODE_RESUME_REASON', 'CLAUDE_CODE_RESUME_SOURCE_ALIVE', 'CLAUDE_CODE_RESUME_TRANSCRIPT_PATH', 'CLAUDE_CODE_RUNNER_MODEL_SOCKET', 'CLAUDE_CODE_SESSION_ACCESS_TOKEN', 'CLAUDE_CODE_SESSION_ATTENDED', 'CLAUDE_CODE_SESSION_BEGAN_AS_COPY', 'CLAUDE_CODE_SESSION_CREATED_AT_MS', 'CLAUDE_CODE_SESSION_ID', 'CLAUDE_CODE_SESSION_IDENTITY_TOKEN', 'CLAUDE_CODE_SESSION_KIND', 'CLAUDE_CODE_SESSION_LOG', 'CLAUDE_CODE_SESSION_NAME', 'CLAUDE_CODE_SESSION_NAMED_BY_PERSON', 'CLAUDE_CODE_SESSION_ORIGIN', 'CLAUDE_CODE_SESSION_OWNER', 'CLAUDE_CODE_SPAWN_TIMESTAMP_MS', 'CLAUDE_CODE_SSE_PORT', 'CLAUDE_CODE_STARTER_HOLDS_CHAT_TEXT', 'CLAUDE_CODE_STARTER_MAY_HOLD_CONNECTOR_FILE', 'CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS', 'CLAUDE_CODE_STARTER_RETRY_SAVINGS', 'CLAUDE_CODE_STARTER_SAVES_NOTHING', 'CLAUDE_CODE_TMUX_PREFIX', 'CLAUDE_CODE_TMUX_PREFIX_CONFLICTS', 'CLAUDE_CODE_TMUX_SESSION', 'CLAUDE_CODE_TRIGGER_ID', 'CLAUDE_CODE_WORKER_EPOCH', 'CLAUDE_EFFORT', 'CLAUDE_INTERNAL_SESSION_TASK_LIST_ID', 'CLAUDE_JOB_DIR', 'CLAUDE_PID', 'CLAUDE_PROJECT_DIR', 'CLAUDE_PROJECT_UUID', 'CLAUDE_RELAUNCH_SESSION_ADD_DIRS', 'CLAUDE_RUNNER_SESSION_ID', 'CLAUDE_RUNNER_SESSION_UUID', 'CLAUDE_SESSION_ID', 'CLAUDE_SESSION_IDENTITY_TOKEN_FILE', 'CLAUDE_SESSION_INGRESS_TOKEN_FILE'), telemetry=None, credentials=())

The `env -u ... K=V ...` tokens that make a fresh shell run a command under `env`.

Each name this controls – `markers`, the `CLAUDE*` names of `environ`
that `env` lacks, [`ACCOUNT_VARS`](#xa.claude_env.ACCOUNT_VARS), `drop` and [`DROPPED_VARS`](#xa.claude_env.DROPPED_VARS) – is
stated either way round: set when `env` has it, unset when it does not, because
the shell’s environment is not this process’s. `credentials` (default none) are
unset when `env` lacks them. No name of [`CREDENTIAL_VARS`](#xa.claude_env.CREDENTIAL_VARS) or
[`DROPPED_VARS`](#xa.claude_env.DROPPED_VARS) is ever written: one that `env` has is unset when it is in
`drop`, else left to the shell.
Everything else (other settings, and so any token) is left to the shell rather than
written on a command line, where `ps` and tmux would show it.

```pycon
>>> env_prefix({'CLAUDE_CONFIG_DIR': '/h/b'}, environ={}, markers=('CLAUDECODE',))
['env', '-u', 'CLAUDECODE', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_API_KEY', 'CLAUDE_CONFIG_DIR=/h/b']
>>> env_prefix({}, environ={}, markers=('CLAUDECODE',), drop=())
['env', '-u', 'CLAUDECODE', '-u', 'CLAUDE_CONFIG_DIR', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_API_KEY']
>>> env_prefix({'ANTHROPIC_AUTH_TOKEN': 's'}, environ={}, markers=(), drop=(),
...            credentials=('ANTHROPIC_AUTH_TOKEN', 'ANTHROPIC_PROFILE'))
['env', '-u', 'CLAUDE_CONFIG_DIR', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_PROFILE', '-u', 'ANTHROPIC_API_KEY']
```

```pycon
>>> env_prefix({'ANTHROPIC_API_KEY': 'k'}, environ={}, markers=())
['env', '-u', 'CLAUDE_CONFIG_DIR', '-u', 'CLAUDE_PROFILE', '-u', 'ANTHROPIC_API_KEY']
>>> env_prefix({'ANTHROPIC_API_KEY': 'k'}, environ={}, markers=(), drop=())
['env', '-u', 'CLAUDE_CONFIG_DIR', '-u', 'CLAUDE_PROFILE']
```

`telemetry` (default `None`: nothing changes) adds [`OtlpTraces`](#xa.claude_env.OtlpTraces)’s variables,
without its headers:

```pycon
>>> toks = env_prefix({}, environ={}, markers=(), drop=(),
...     telemetry=OtlpTraces('http://h:4318/v1/traces', headers={'Authorization': 's3cret'}))
>>> 'OTEL_TRACES_EXPORTER=otlp' in toks, any('s3cret' in t for t in toks)
(True, False)
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### xa.claude_env.foreign_credentials(home, `*`, environ=None)

The names of [`CREDENTIAL_VARS`](#xa.claude_env.CREDENTIAL_VARS) that `environ` (default `os.environ`) holds
for another account than `home`’s: none when `environ`’s own home is `home`.
A home that names no folder is not known to be `home`, so its credentials count.

```pycon
>>> mine = {'CLAUDE_CONFIG_DIR': '/h/a', 'CLAUDE_CODE_OAUTH_TOKEN': 't'}
>>> foreign_credentials('/h/b', environ=mine), foreign_credentials('/h/a', environ=mine)
(['CLAUDE_CODE_OAUTH_TOKEN'], [])
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### xa.claude_env.permission_args(mode, `*`, allow_bypass=False)

The flags that start claude in permission `mode` (`''`/`None`: none).

`allow_bypass` keeps bypass *reachable* (shift-tab) for a session that starts
in another mode.

```pycon
>>> permission_args('bypass')
['--dangerously-skip-permissions']
>>> permission_args('auto', allow_bypass=True)
['--allow-dangerously-skip-permissions', '--permission-mode', 'auto']
>>> permission_args('')
[]
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### xa.claude_env.resume_permission(mode, `*`, bypass_seen, euid=None, environ=None)

`(mode, allow_bypass, warning)` for resuming a session last seen in `mode`.

The session comes back in the mode it was last in. If it ever reached bypass
(`bypass_seen`) it was started with the bypass flag, so bypass stays reachable
even when it was last in another mode. Where claude would refuse the bypass flags
([`bypass_refused()`](#xa.claude_env.bypass_refused)) they are dropped with a warning: the machine’s own
settings then decide, as they would for a person there. A mode this module does
not know (renamed in a newer claude) is dropped with a warning too, since claude
would refuse it at startup, invisibly, behind tmux.

```pycon
>>> resume_permission('auto', bypass_seen=True, euid=501)
('auto', True, None)
>>> resume_permission('bypassPermissions', bypass_seen=True, euid=0, environ={})[:2]
('', False)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`bool`](https://docs.python.org/3/builtins/functions.html#bool), [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### xa.claude_env.same_home(home, other)

Whether two paths name the home of one account: one folder, by whatever link, and
once it is there, on a disk that does not tell letter case apart, in whatever case.

```pycon
>>> same_home('/h/a', '/h/b/../a'), same_home('/h/a', '/h/b')
(True, False)
```

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)
