# xa.sessions

The unified `Session` domain model and multi-host discovery.

This layer is the single thing CLI / HTTP / UI renderers iterate over.
Discovery and actions are delegated to [`xa.hosts`](xa.hosts.html.md#module-xa.hosts); this module
composes them into a host-agnostic API.

### Module Attributes

| [`SHORT_ID_CHARS`](#xa.sessions.SHORT_ID_CHARS)   | How much of a session id the tables show, and so what a person types back.   |
|-------------------------------------------------------------------|------------------------------------------------------------------------------|

### Functions

| [`find_session`](#xa.sessions.find_session)(session_id, hosts, \*[, live, ...])   | The session of `hosts` with this id, or whose id alone starts so.                                |
|-----------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------|
| [`get_session`](#xa.sessions.get_session)(session_id, \*[, hosts, ...])          | Find one session by full ID or unique prefix.                                                    |
| [`is_local_host`](#xa.sessions.is_local_host)(host)                                | Whether `host` is this machine.                                                                  |
| [`iter_local_sessions`](#xa.sessions.iter_local_sessions)(\*[, claude_home, ...])        | Legacy local-only iterator.                                                                      |
| [`kill_session`](#xa.sessions.kill_session)(session, \*[, hosts])                 | Kill a live `Session`, scoped to what actually belongs to it.                                    |
| [`launch_opts`](#xa.sessions.launch_opts)(facts, \*[, claude_home, ...])         | `(resume kwargs, warning)` that bring `facts` back as it was launched.                           |
| [`list_sessions`](#xa.sessions.list_sessions)(\*[, hosts, project, ...])           | Return sessions sorted by recency (live first, then newest-modified).                            |
| [`resume`](#xa.sessions.resume)(session, \*[, cwd, name, hosts, ...])       | Resume a transcript / archived session on its originating host, as it was launched.              |
| [`resume_shell_command`](#xa.sessions.resume_shell_command)(facts, \*[, ...])             | `(shell command, warning)` that resumes `facts`' session as it was launched.                     |
| [`with_pane_fields`](#xa.sessions.with_pane_fields)(session)                          | The session with `pane_provider` / `pane_ref` filled from `tmux_pane` / `tmux_name` when absent. |

### Classes

| [`Session`](#xa.sessions.Session)(id, claude_session_id, ...[, ...])   | Canonical session record — valid across hosts and states.   |
|-----------------------------------------------------------------------------------------------|-------------------------------------------------------------|

### Exceptions

| [`AmbiguousSession`](#xa.sessions.AmbiguousSession)   | The start of an id that several sessions have.   |
|---------------------------------------------------------------------|--------------------------------------------------|

### *exception* xa.sessions.AmbiguousSession

Bases: [`LookupError`](https://docs.python.org/3/builtins/exceptions.html#LookupError)

The start of an id that several sessions have.

### xa.sessions.SHORT_ID_CHARS *= 8*

How much of a session id the tables show, and so what a person types back.

### *class* xa.sessions.Session(id, claude_session_id, bridge_session_id, host, cwd, project_slug, state, live_pid, tmux_name, name, summary, first_user_message, turn_count, forked_from, created, modified, url, url_source, transcript_path, pre_first_turn=False, attention=None, attention_hint=None, tmux_pane=None, pane_provider=None, pane_ref=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Canonical session record — valid across hosts and states.

Fields that don’t apply to a given state are `None`. Discovery
functions return fresh instances; callers should treat it as
immutable.

#### *property* pane_address *: [Optional](https://docs.python.org/3/library/typing.html#typing.Optional)[[PaneAddress](xa.panes.html.md#xa.panes.PaneAddress)]*

Where this session’s pane is, or `None` (a session with no terminal).

### xa.sessions.find_session(session_id, hosts, \*, live=False, listed=None, warn=<function <lambda>>)

The session of `hosts` with this id, or whose id alone starts so.

This machine is looked at first, and a match there of at least the characters the
tables show ([`SHORT_ID_CHARS`](#xa.sessions.SHORT_ID_CHARS)) is the answer: another machine may take a minute,
or be off. A shorter start is compared with every host’s sessions. With `live`, one
that has ended here is looked for on the others. `warn` is told of a host that cannot
be asked; what is known of it is its last copy, if any. When this machine has none, a
live one goes first. `LookupError` when several sessions fit, or when (`live`) one
runs on several hosts as different processes.

`listed` keeps what each host answered: give one dict to the searches of one command,
and each host is asked, and warned of, once.

* **Return type:**
  [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`Session`](#xa.sessions.Session)]

### xa.sessions.get_session(session_id, `*`, hosts=None, claude_home=None, listed=None)

Find one session by full ID or unique prefix.

Raises [`AmbiguousSession`](#xa.sessions.AmbiguousSession) (a `LookupError`) if several have the prefix.
`listed` keeps what the `hosts` answered: give one dict to several searches and
the same hosts are listed once.

* **Return type:**
  [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`Session`](#xa.sessions.Session)]

### xa.sessions.is_local_host(host)

Whether `host` is this machine.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### xa.sessions.iter_local_sessions(`*`, claude_home=PosixPath('/home/runner/.claude'), project_slug=None, include_live=True, tmux_bin=None)

Legacy local-only iterator.

Retained for backward compatibility and because some tests construct
sessions directly from a fake `~/.claude/`. Wraps a fresh
`LocalHost`.

* **Return type:**
  [`Iterator`](https://docs.python.org/3/library/typing.html#typing.Iterator)[[`Session`](#xa.sessions.Session)]

### xa.sessions.kill_session(session, `*`, hosts=None)

Kill a live `Session`, scoped to what actually belongs to it.

Kills the backing tmux session only when it is *dedicated* to this
claude (single pane, claude verified in it) — a claude living in one
window of a shared multi-window workspace must not take the whole
workspace down, so there we SIGTERM the identity-verified pid
instead. A remote host is given the session itself (its `kill_session`)
and ends that one alone; a host of your own that only has `kill(name)` is
given the tmux name. `session.host` must be one of `hosts` (default: this
machine as `local`), since a pid says nothing on another machine. Returns a
short description of what was killed (e.g. `"tmux:mysess"` / `"pid:1234"` /
`"iterm:<session id>"`).

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### xa.sessions.launch_opts(facts, `*`, claude_home=PosixPath('/home/runner/.claude'), permission_mode=None, euid=None, environ=None)

`(resume kwargs, warning)` that bring `facts` back as it was launched.

Effort is deliberately not restored: the recorded per-turn value can sit
below the account’s `effortLevel`, and the issue asked for the model.
`permission_mode` (`''`: claude’s default) replaces the recorded mode,
bypass is then not allowed and there is no warning; `euid` stands in for
the process’s own, and `environ` (default `os.environ`) for the environment
claude will start in, when deciding whether bypass is refused.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict), [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### xa.sessions.list_sessions(`*`, hosts=None, project=None, include_forks=True, include_live=True, state=None, limit=None, claude_home=None, tmux_bin=None)

Return sessions sorted by recency (live first, then newest-modified).

When `hosts` is `None` we default to a single `LocalHost`.
If `claude_home` or `tmux_bin` are given, they’re forwarded into
that default `LocalHost` — handy for fixture-based tests.

Filters:

- `project` — substring match against `cwd` (case-insensitive)
- `include_forks=False` — drop sessions with a `forked_from`
- `include_live=False` — skip live discovery (per host)
- `state` — one of `"live"` / `"archived"` / `"transcript_only"`

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Session`](#xa.sessions.Session)]

### xa.sessions.resume(session, `*`, cwd=None, name=None, hosts=None, archive_store=None, pane_store=None, \*\*opts)

Resume a transcript / archived session on its originating host, as it was launched.

Whatever the caller leaves unset comes from the transcript
([`launch_opts()`](#xa.sessions.launch_opts)): the cwd it was started in, its model when that differs
from the account default’s family, and its permission mode, so a session
started with `--dangerously-skip-permissions` comes back with it.
`permission_mode=''` asks for claude’s default explicitly. When a launch
fact had to be dropped (bypass refused to root), the result’s `warning`
says so.

Only for a local host: a remote one gets exactly what the caller set. Another xa
server reads its own transcript the same way; an SSH host does not, so there the
`warning` names what the transcript had and was not asked for. Local too are `archive_store` and
`pane_store`, where a resume on this machine is recorded (see
[`xa.claude_cli.spawn_session()`](xa.claude_cli.html.md#xa.claude_cli.spawn_session)): only for a pane in tmux, the only one
[`xa.archive.reconcile()`](xa.archive.html.md#xa.archive.reconcile) can ask about.

* **Return type:**
  [`SpawnResult`](xa.claude_cli.html.md#xa.claude_cli.SpawnResult)

### xa.sessions.resume_shell_command(facts, `*`, claude_home=PosixPath('/home/runner/.claude'), claude_bin='claude', cwd=None, remote_control=False, permission_mode=None, euid=None, for_person=False)

`(shell command, warning)` that resumes `facts`’ session as it was launched.

The one place that assembles the line: `cd` into the cwd it was started in,
the account’s environment (`claude_home`), `--resume <id>`, the permission
flags and the model ([`launch_opts()`](#xa.sessions.launch_opts)), every token shell-quoted. The
command is for a fresh shell and carries no secret. It never runs `claude_bin`:
every flag is written, so run it where that claude is new enough
([`xa.claude_cli.prepare_spawn()`](xa.claude_cli.html.md#xa.claude_cli.prepare_spawn) is what probes). `warning` is what had to
be dropped (bypass refused to root) or looked at first, else `None`.

The line suits a pane by default. `for_person` makes it one a person pastes in a
shell of theirs: short (only [`xa.claude_env.PASTE_MARKERS`](xa.claude_env.html.md#xa.claude_env.PASTE_MARKERS) unset, nothing copied
from this process’s environment) and without `exec`, so quitting claude leaves their
shell open, in the session’s folder. Nothing of this process’s environment is assumed
of theirs either: a bypass root may only use under `IS_SANDBOX` is dropped, with a
warning saying how to put it back. Whether that shell is root is still judged by this
process’s `euid` (or `euid=`): a root shell pasted into from a user’s line refuses
the bypass flag at startup, visibly. A token in their shell is left alone, since it may
be theirs for this very account; when *this* process holds one of another account,
theirs may too, and the warning names the variable.

```pycon
>>> from xa.claude_fs import LaunchFacts
>>> f = LaunchFacts('s1', Path('/t.jsonl'), '/w x', '', False, None, None, None, None, 0.0)
>>> cmd, warning = resume_shell_command(f, claude_home=Path('/nonexistent/.claude'))
>>> cmd.startswith("cd '/w x' && exec env"), '--resume s1' in cmd, warning
(True, True, None)
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### xa.sessions.with_pane_fields(session)

The session with `pane_provider` / `pane_ref` filled from `tmux_pane` / `tmux_name` when absent.

The *migrate* step of the pane-address change (#19): rows from an older server or an
older session file carry only the tmux-shaped fields, and a host that builds a session
from tmux facts (ssh) may not fill the new ones. Idempotent; a session that already has
`pane_ref`, or no terminal at all, is returned as it is.

* **Return type:**
  [`Session`](#xa.sessions.Session)
