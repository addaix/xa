# xa.hosts

Host abstraction — local, SSH, HTTP backends.

A `Host` is anything that can enumerate Claude Code sessions and
perform lifecycle actions on them (spawn / resume / kill). All transports
return the same [`xa.sessions.Session`](xa.sessions.html.md#xa.sessions.Session) shape so higher layers
don’t care whether sessions live on this machine, on another machine
over SSH, or behind another `xa` server over HTTPS.

The protocol is duck-typed (`runtime_checkable`), so user extensions
only need to implement the methods they actually use — unused methods
can raise `NotImplementedError`.

One method is optional, and a host should have it: `kill_session(session) -> str` ends
that session alone and says what was ended. [`xa.sessions.kill_session()`](xa.sessions.html.md#xa.sessions.kill_session) gives it the
session; a host without it gets `kill(tmux_name)`, which ends all that runs in that
tmux session.

### Functions

| [`default_hosts`](#xa.hosts.default_hosts)()   | The out-of-the-box registry: one local host, nothing else.   |
|--------------------------------------------------------------------|--------------------------------------------------------------|

### Classes

| [`Host`](#xa.hosts.Host)(\*args, \*\*kwargs)                        | Duck-typed interface every transport satisfies.   |
|--------------------------------------------------------------------------------------------------|---------------------------------------------------|
| [`LocalHost`](#xa.hosts.LocalHost)([name, claude_home, claude_bin, ...]) | The machine `xa` is running on.                   |
| [`MacHost`](#xa.hosts.MacHost)([name, profile, panes])                 | This Mac, spawning into iTerm2.                   |
| [`SSHHost`](#xa.hosts.SSHHost)(name, \*, host[, user, ...])            | Transcripts via rsync; actions via ssh exec.      |
| [`HTTPHost`](#xa.hosts.HTTPHost)(name, \*, base_url[, auth, ...])       | Client for a remote `xa serve` instance.          |

### *class* xa.hosts.HTTPHost(name, `*`, base_url, auth=None, username=None, password=None, token=None, timeout=30.0)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Client for a remote `xa serve` instance.

#### kill_session(session)

End `session`, named by its own id: the server then ends what belongs to it
alone, and leaves a tmux workspace it shares with others. Returns what the server
says it ended.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### sync(`*`, force=False)

HTTP sessions are fetched fresh on each listing — no separate sync.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### *class* xa.hosts.Host(\*args, \*\*kwargs)

Bases: [`Protocol`](https://docs.python.org/3/library/typing.html#typing.Protocol)

Duck-typed interface every transport satisfies.

### *class* xa.hosts.LocalHost(name='local', `*`, claude_home=PosixPath('/home/runner/.claude'), claude_bin='claude', tmux_bin='tmux', alive_predicate=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

The machine `xa` is running on.

#### sync(`*`, force=False)

No-op — local has nothing to sync.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### *class* xa.hosts.MacHost(name='local', `*`, profile=None, panes=None, \*\*local_options)

Bases: [`LocalHost`](xa.hosts.local.html.md#xa.hosts.local.LocalHost)

This Mac, spawning into iTerm2. `panes` is the tab provider (default:
`iterm_panes()` with `profile`); other arguments are [`LocalHost`](#xa.hosts.LocalHost)’s.

#### capture_pane(name, `*`, lines=200)

`name` as in [`kill()`](#xa.hosts.MacHost.kill); “” when there is no such pane.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### kill(name)

Close the tmux session called `name`, else the iTerm tab with that id.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### signals_claude *= True*

`xa.sessions.kill_session` stops the claude process rather than closing its tab

### *class* xa.hosts.SSHHost(name, `*`, host, user=None, remote_claude_home='~/.claude', cache_dir=PosixPath('/home/runner/.cache/xa/remotes'), stale_threshold_sec=3600, claude_bin='claude', tmux_bin='tmux', ssh_bin='ssh', rsync_bin='rsync')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Transcripts via rsync; actions via ssh exec.

* **Parameters:**
  * **name** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – Logical name used in `Session.host` and elsewhere.
  * **host** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – SSH hostname / alias. Matches cc-sessions: either an
    `~/.ssh/config` alias (`devbox`) or a raw host (`1.2.3.4`).
  * **user** ([`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]) – Optional SSH user for raw hosts.
  * **remote_claude_home** ([`str`](https://docs.python.org/3/builtins/stdtypes.html#str)) – The remote account’s home: where [`sync()`](#xa.hosts.SSHHost.sync) reads, and what the
    sessions started there run under. Defaults to `~/.claude` which
    resolves relative to the SSH user’s home on the remote side. To
    start sessions, a whole path or one that starts with `~/`.
  * **cache_dir** ([`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)) – Where to stage the rsync’d tree locally.
  * **stale_threshold_sec** ([`int`](https://docs.python.org/3/builtins/functions.html#int)) – Re-sync when the cached copy is older than this. `0` means
    always sync.

#### kill_session(session)

End the claude of `session` and nothing else: a tmux pane that ran only it
closes, one where a person started it in their shell stays.

The listing comes from a copy that may be an hour old, so the machine is asked
first whether the pid is still that session’s claude. If not, nothing is ended and
`RuntimeError` says why. That claude is asked to stop; this does not wait for it.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### resume(claude_session_id, `*`, cwd, \*\*opts)

Resume a session there, with the options of [`spawn()`](#xa.hosts.SSHHost.spawn).

* **Return type:**
  [`SpawnResult`](xa.claude_cli.html.md#xa.claude_cli.SpawnResult)

#### spawn(name, `*`, cwd, \*\*opts)

Start `claude` in `cwd`, in a tmux session called `name`, over SSH
(`_start()`).

URL detection is left to the caller’s next [`sync()`](#xa.hosts.SSHHost.sync) + listing —
we don’t round-trip waiting for the bridge URL here (that would
hold an SSH connection open for up to 2 minutes).

`model`, `effort`, `permission_mode`, `allow_bypass` and
`auto_remote_control=False` go to that claude, which must know the flags
they need.

* **Return type:**
  [`SpawnResult`](xa.claude_cli.html.md#xa.claude_cli.SpawnResult)

#### sync(`*`, force=False)

Pull `<remote_claude_home>/projects/` and `/sessions/` into the cache.

Non-existent remote directories are tolerated (rsync returns 23).

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### xa.hosts.default_hosts()

The out-of-the-box registry: one local host, nothing else.

* **Return type:**
  [`dict`](https://docs.python.org/3/builtins/stdtypes.html#dict)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`Host`](#xa.hosts.Host)]

### Modules

| [`http`](xa.hosts.http.html.md#module-xa.hosts.http)   | HTTP host — a remote `xa serve` instance.                              |
|------------------------------------------------------------------------------|------------------------------------------------------------------------|
| [`local`](xa.hosts.local.html.md#module-xa.hosts.local) | Local in-process host.                                                 |
| [`mac`](xa.hosts.mac.html.md#module-xa.hosts.mac)     | The local machine, when it is a Mac: new sessions open in iTerm2 tabs. |
| [`ssh`](xa.hosts.ssh.html.md#module-xa.hosts.ssh)     | SSH-backed host.                                                       |
