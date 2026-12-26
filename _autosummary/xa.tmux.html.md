# xa.tmux

Pure tmux wrappers.

No Claude Code knowledge lives here. Every public function takes a
`binary` keyword so callers can override the tmux executable (tests,
cross-platform installs, remote-host bridges).

Key gotchas encoded below:

- `session_target(name)` returns `f"={name}:"` — both ends are essential.
  Without the `=`, tmux takes a session whose name only begins with `name`
  when none has that name; without the colon, a bare session name can be
  silently resolved as a window or pane spec.
- `list_sessions` returns an empty list (not raises) when the tmux
  server isn’t running; tmux exits non-zero in that case and we absorb it.

### Module Attributes

| [`NAME_MAX_CHARS`](#xa.tmux.NAME_MAX_CHARS)   | its names match `[A-Za-z0-9_.-]{1,48}`   |
|-------------------------------------------------------------------|------------------------------------------|

### Functions

| [`attach_command`](#xa.tmux.attach_command)(name)                             | The command a person types to open the session called `name`.                                                                                                                                                                                                     |
|---------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`capture_pane`](#xa.tmux.capture_pane)(name, \*[, lines, binary])          | Return the last `lines` of the targeted pane, or '' on failure.                                                                                                                                                                                                   |
| [`descendants`](#xa.tmux.descendants)(pid)                                 | All transitive descendant PIDs of `pid`.                                                                                                                                                                                                                          |
| [`empty_server_pid`](#xa.tmux.empty_server_pid)(\*[, binary])                   | The pid of the tmux server that answers and says it has no session, else `None`.                                                                                                                                                                                  |
| [`find_session`](#xa.tmux.find_session)(name, \*[, binary])                 | The live session called `name`, or the one this tmux made of that name.                                                                                                                                                                                           |
| [`kill_pane`](#xa.tmux.kill_pane)(ref, \*[, binary])                     | Close exactly one pane (`session:@window.%pane`), leaving its session and the other windows of a shared workspace alone.                                                                                                                                          |
| `kill_session`(name, \*[, binary])                                                                |                                                                                                                                                                                                                                                                   |
| [`known_sessions`](#xa.tmux.known_sessions)(\*[, binary])                     | All live tmux sessions, or `None` when tmux could not be asked (it timed out, it is not installed, it refused): then nothing is known of any session, which is not the same as there being none.                                                                  |
| [`list_panes`](#xa.tmux.list_panes)(\*[, binary])                         | Every pane on the server, or `[]` when no server is running.                                                                                                                                                                                                      |
| [`list_sessions`](#xa.tmux.list_sessions)(\*[, binary])                      | Return all live tmux sessions; empty list if the server isn't running or did not answer ([`known_sessions()`](#xa.tmux.known_sessions) tells the two apart).                                                                                  |
| [`names_for`](#xa.tmux.names_for)(name)                                  | What tmux may call a session that was to be called `name`: that, or, as versions 3.2 to 3.6 write it, with `_` for each `.` and `:`.                                                                                                                              |
| [`new_session`](#xa.tmux.new_session)(name, \*, command[, binary])         | Create a detached tmux session running `command` as its pane's program.                                                                                                                                                                                           |
| [`pane_count`](#xa.tmux.pane_count)(name, \*[, binary])                   | Number of panes (across all windows) in the session; 0 if gone.                                                                                                                                                                                                   |
| [`pane_current_path`](#xa.tmux.pane_current_path)(name, \*[, binary])            | Working directory of the targeted pane's program, or None.                                                                                                                                                                                                        |
| [`pane_finder`](#xa.tmux.pane_finder)(\*[, binary])                        | `find(pid, recorded)`: the full ref of the pane the program `pid` runs in now.                                                                                                                                                                                    |
| [`pane_pid`](#xa.tmux.pane_pid)(name, \*[, binary])                     | Return the pid of the first pane's program, or None if the session is gone.                                                                                                                                                                                       |
| [`pane_pids`](#xa.tmux.pane_pids)(name, \*[, binary])                    | PIDs of every pane program in the session (all windows, all panes).                                                                                                                                                                                               |
| [`pane_target`](#xa.tmux.pane_target)(ref)                                 | Target string for pane-scoped commands (capture, send-keys).                                                                                                                                                                                                      |
| [`pipe_made_to_file`](#xa.tmux.pipe_made_to_file)(made, \*, path[, binary])      | [`pipe_pane_to_file()`](#xa.tmux.pipe_pane_to_file) for the session tmux `made` ([`new_session()`](#xa.tmux.new_session)), whatever its name.                                                                             |
| [`pipe_pane_to_file`](#xa.tmux.pipe_pane_to_file)(name, \*, path[, binary])      | Start streaming the pane's output to `path` (append mode).                                                                                                                                                                                                        |
| [`proc_comm`](#xa.tmux.proc_comm)(pid)                                   | Return the `comm` name of a pid (kernel-level process name), '' if unreadable.                                                                                                                                                                                    |
| [`quoted_target`](#xa.tmux.quoted_target)(name)                              | [`session_target()`](#xa.tmux.session_target) as a word of a shell command.                                                                                                                                                                   |
| [`ref_of`](#xa.tmux.ref_of)(name, session_id)                         | What reaches the live session called `name`: that, or tmux's own id for it when a target cannot say the name (from 3.7a on tmux keeps a `:`, where a window begins).                                                                                              |
| [`rename_session`](#xa.tmux.rename_session)(old_name, new_name, \*[, binary]) | Rename a live tmux session.                                                                                                                                                                                                                                       |
| [`rewrites_names`](#xa.tmux.rewrites_names)(\*[, binary])                     | Whether the tmux that answers writes `_` for `.` and `:` in a session's name (up to 3.6 it does): only then is `api_v1` the session that `api.v1` names, and not another one.                                                                                     |
| [`send_keys`](#xa.tmux.send_keys)(name, \*keys[, binary])                | Send one or more keys/strings to the targeted pane.                                                                                                                                                                                                               |
| [`session_made`](#xa.tmux.session_made)(made, \*[, binary])                 | `(answered, ref)` of the session tmux `made` ([`new_session()`](#xa.tmux.new_session)): whether tmux answers, and what reaches the session now ([`ref_of()`](#xa.tmux.ref_of)), `None` when it has it no more. |
| [`session_target`](#xa.tmux.session_target)(name)                             | Return the canonical target string for the session called `name`, whole.                                                                                                                                                                                          |

### Classes

| [`TmuxPane`](#xa.tmux.TmuxPane)(target, pid, current_command, ...)    | Minimal view of one tmux pane, from `list-panes -a`.    |
|-------------------------------------------------------------------------------------------------|---------------------------------------------------------|
| [`TmuxSession`](#xa.tmux.TmuxSession)(name, created, activity, attached) | Minimal view of one tmux session, from `list-sessions`. |

### xa.tmux.NAME_MAX_CHARS *= 48*

its names match `[A-Za-z0-9_.-]{1,48}`

* **Type:**
  the longest session name xa accepts

### *class* xa.tmux.TmuxPane(target, pid, current_command, current_path)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Minimal view of one tmux pane, from `list-panes -a`.

### *class* xa.tmux.TmuxSession(name, created, activity, attached, server_pid=0, session_id='')

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

Minimal view of one tmux session, from `list-sessions`.

#### server_pid *: [int](https://docs.python.org/3/builtins/functions.html#int)* *= 0*

tmux’s own id (`$3`), never given twice by
one server, and that server’s pid. `0` and `""` when not known.

* **Type:**
  Which session it is, whatever its name

### xa.tmux.attach_command(name)

The command a person types to open the session called `name`.

```pycon
>>> print(attach_command('foo'))
tmux attach -t '=foo:'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### xa.tmux.capture_pane(name, `*`, lines=200, binary='tmux')

Return the last `lines` of the targeted pane, or ‘’ on failure.

`name` may be a session name (targets its active pane) or a full
pane ref (`session:@w.%p`) for an exact pane.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### xa.tmux.descendants(pid)

All transitive descendant PIDs of `pid`.

Uses `/proc/*/status` where available and `ps` elsewhere (macOS),
so the process-tree walk behaves the same on every platform xa runs
on. Silently tolerates races (processes dying mid-scan) and returns
`[]` when neither source can be read.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`int`](https://docs.python.org/3/builtins/functions.html#int)]

### xa.tmux.empty_server_pid(`*`, binary='tmux')

The pid of the tmux server that answers and says it has no session, else `None`.

An empty [`known_sessions()`](#xa.tmux.known_sessions) does not say as much: no server may have answered it,
and another one, with sessions, may answer the next question. A server kept running
without sessions (`exit-empty off`) is the one case this names.

* **Return type:**
  [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`int`](https://docs.python.org/3/builtins/functions.html#int)]

### xa.tmux.find_session(name, `*`, binary='tmux')

The live session called `name`, or the one this tmux made of that name.

* **Return type:**
  [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`TmuxSession`](#xa.tmux.TmuxSession)]

### xa.tmux.kill_pane(ref, `*`, binary='tmux')

Close exactly one pane (`session:@window.%pane`), leaving its session and the
other windows of a shared workspace alone.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### xa.tmux.known_sessions(`*`, binary='tmux')

All live tmux sessions, or `None` when tmux could not be asked (it timed out,
it is not installed, it refused): then nothing is known of any session, which is not
the same as there being none.

* **Return type:**
  [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`TmuxSession`](#xa.tmux.TmuxSession)]]

### xa.tmux.list_panes(`*`, binary='tmux')

Every pane on the server, or `[]` when no server is running.

`target` is the full pane ref, the same shape claude records in its
ephemeral session file, so the two views join without parsing. A session whose name no
target can say has tmux’s own id there ([`ref_of()`](#xa.tmux.ref_of)).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`TmuxPane`](#xa.tmux.TmuxPane)]

### xa.tmux.list_sessions(`*`, binary='tmux')

Return all live tmux sessions; empty list if the server isn’t running or did not
answer ([`known_sessions()`](#xa.tmux.known_sessions) tells the two apart).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`TmuxSession`](#xa.tmux.TmuxSession)]

### xa.tmux.names_for(name)

What tmux may call a session that was to be called `name`: that, or, as
versions 3.2 to 3.6 write it, with `_` for each `.` and `:`.

```pycon
>>> names_for('api.v1'), names_for('api')
(('api.v1', 'api_v1'), ('api',))
```

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str), [`...`](https://docs.python.org/3/builtins/constants.html#Ellipsis)]

### xa.tmux.new_session(name, `*`, command, binary='tmux')

Create a detached tmux session running `command` as its pane’s program.

`command` is passed to a shell: the caller is responsible for quoting.
Use `shlex.quote` for untrusted parts.

Returns which session tmux made, whatever it is called now or later: the server’s pid
and tmux’s own id ([`TmuxSession`](#xa.tmux.TmuxSession)), `None` when tmux does not say.

A server that is just ending, its last session killed, may still take the request and
end with it (`_SERVER_ENDED`): the request is then made once more, of a new server.

* **Return type:**
  [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`int`](https://docs.python.org/3/builtins/functions.html#int), [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### xa.tmux.pane_count(name, `*`, binary='tmux')

Number of panes (across all windows) in the session; 0 if gone.

* **Return type:**
  [`int`](https://docs.python.org/3/builtins/functions.html#int)

### xa.tmux.pane_current_path(name, `*`, binary='tmux')

Working directory of the targeted pane’s program, or None.

This is where a pane’s shell would run a command, which is what
`claude remote-control -c` keys its per-directory record on.

* **Return type:**
  [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]

### xa.tmux.pane_finder(`*`, binary='tmux')

`find(pid, recorded)`: the full ref of the pane the program `pid` runs in now.

A ref `recorded` earlier goes stale when its session is renamed or its pane moved,
and another tmux server may have a pane of that very ref: so the pane is the one whose
program is `pid` or started it. When no listed pane is, `find` gives `recorded`
back, or `None` if that is a listed pane, since it is then taken for another
program’s. A `pid` the process table does not have tells nothing: `recorded`.

tmux and the process table are read once, here.

* **Return type:**
  [`Callable`](https://docs.python.org/3/library/typing.html#typing.Callable)[[[`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`int`](https://docs.python.org/3/builtins/functions.html#int)], [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]], [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### xa.tmux.pane_pid(name, `*`, binary='tmux')

Return the pid of the first pane’s program, or None if the session is gone.

* **Return type:**
  [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`int`](https://docs.python.org/3/builtins/functions.html#int)]

### xa.tmux.pane_pids(name, `*`, binary='tmux')

PIDs of every pane program in the session (all windows, all panes).

Empty list when the session is gone. `name` may be a session name
or a full pane ref — `-s` scopes to the containing session either way.

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`int`](https://docs.python.org/3/builtins/functions.html#int)]

### xa.tmux.pane_target(ref)

Target string for pane-scoped commands (capture, send-keys).

Accepts either a bare session name or a full tmux pane ref
(`session:@window.%pane` — the shape claude records in its ephemeral
session file). A bare name targets the session’s *active* pane, which
may not be the claude pane in a multi-window session — pass the full
ref whenever you have one. Session names in xa match
`[A-Za-z0-9_.-]` so they can never contain a `:`.

```pycon
>>> pane_target('foo')
'=foo:'
>>> pane_target('foo:@1.%2')
'=foo:@1.%2'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### xa.tmux.pipe_made_to_file(made, `*`, path, binary='tmux')

[`pipe_pane_to_file()`](#xa.tmux.pipe_pane_to_file) for the session tmux `made` ([`new_session()`](#xa.tmux.new_session)), whatever
its name. tmux checks its own pid in the same command: a server started since numbers
its sessions from `$0` again.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### xa.tmux.pipe_pane_to_file(name, `*`, path, binary='tmux')

Start streaming the pane’s output to `path` (append mode).

Uses `-o` so a duplicate call toggles the pipe off, matching edualc’s
behavior. tmux stops piping automatically when the pane dies.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### xa.tmux.proc_comm(pid)

Return the `comm` name of a pid (kernel-level process name), ‘’ if unreadable.

Linux reads `/proc/<pid>/comm`, which is a bare name (`claude`).
`ps -o comm=` on macOS reports a *path* (`/usr/local/bin/claude`),
so the fallback takes the basename — callers compare against bare
names (see `xa.claude_fs._looks_like_claude()`) and must not have
to care which platform answered.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### xa.tmux.quoted_target(name)

[`session_target()`](#xa.tmux.session_target) as a word of a shell command. Always in quotes: zsh reads a
bare word that starts with `=` as the path of a command.

```pycon
>>> print(quoted_target('foo'))
'=foo:'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### xa.tmux.ref_of(name, session_id)

What reaches the live session called `name`: that, or tmux’s own id for it when a
target cannot say the name (from 3.7a on tmux keeps a `:`, where a window begins).

```pycon
>>> ref_of('api.v1', '$3'), ref_of('fix: login', '$3'), ref_of('$0', '$3')
('api.v1', '$3', '$3')
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### xa.tmux.rename_session(old_name, new_name, `*`, binary='tmux')

Rename a live tmux session.

Both names must match the strict `[A-Za-z0-9_.-]{1,48}` pattern
used elsewhere in `xa`; callers should validate before calling.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### xa.tmux.rewrites_names(`*`, binary='tmux')

Whether the tmux that answers writes `_` for `.` and `:` in a session’s name
(up to 3.6 it does): only then is `api_v1` the session that `api.v1` names, and not
another one. `False` when it does not say a version.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)

### xa.tmux.send_keys(name, \*keys, binary='tmux')

Send one or more keys/strings to the targeted pane.

Always pass `"Enter"` for newline. `name` may be a session name
(targets its active pane) or a full pane ref for an exact pane.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

### xa.tmux.session_made(made, `*`, binary='tmux')

`(answered, ref)` of the session tmux `made` ([`new_session()`](#xa.tmux.new_session)): whether tmux
answers, and what reaches the session now ([`ref_of()`](#xa.tmux.ref_of)), `None` when it has it no
more.

* **Return type:**
  [`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`bool`](https://docs.python.org/3/builtins/functions.html#bool), [`Optional`](https://docs.python.org/3/library/typing.html#typing.Optional)[[`str`](https://docs.python.org/3/builtins/stdtypes.html#str)]]

### xa.tmux.session_target(name)

Return the canonical target string for the session called `name`, whole.

```pycon
>>> session_target('foo')
'=foo:'
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)
