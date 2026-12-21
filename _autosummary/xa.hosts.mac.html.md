# xa.hosts.mac

The local machine, when it is a Mac: new sessions open in iTerm2 tabs.

[`MacHost`](#xa.hosts.mac.MacHost) is a [`LocalHost`](xa.hosts.local.html.md#xa.hosts.local.LocalHost) with another pane provider.
`spawn` and `resume` open a tab, a listed session that runs in a tab carries its
iTerm address (so it can be captured, typed into and closed), and sessions that run in
tmux on the same Mac keep working as on any local host.

An iTerm tab lives as long as iTerm does, unlike a tmux pane. Driving iTerm needs a
GUI login on the Mac, and macOS asks once for Automation permission for the calling
program; over SSH that prompt cannot be shown (see [`xa.panes.osascript_runner()`](xa.panes.html.md#xa.panes.osascript_runner)).

### Functions

| [`iterm_panes`](#xa.hosts.mac.iterm_panes)([profile])   | An [`ITermPanes`](xa.panes.html.md#xa.panes.ITermPanes) that refuses a profile name this Mac lacks.   |
|---------------------------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------|

### Classes

| [`MacHost`](#xa.hosts.mac.MacHost)([name, profile, panes])   | This Mac, spawning into iTerm2.   |
|------------------------------------------------------------------------------------|-----------------------------------|

### *class* xa.hosts.mac.MacHost(name='local', `*`, profile=None, panes=None, \*\*local_options)

Bases: [`LocalHost`](xa.hosts.local.html.md#xa.hosts.local.LocalHost)

This Mac, spawning into iTerm2. `panes` is the tab provider (default:
[`iterm_panes()`](#xa.hosts.mac.iterm_panes) with `profile`); other arguments are `LocalHost`’s.

#### capture_pane(name, `*`, lines=200)

`name` as in [`kill()`](#xa.hosts.mac.MacHost.kill); “” when there is no such pane.

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

#### kill(name)

Close the tmux session called `name`, else the iTerm tab with that id.

* **Return type:**
  [`None`](https://docs.python.org/3/builtins/constants.html#None)

#### signals_claude *= True*

`xa.sessions.kill_session` stops the claude process rather than closing its tab

### xa.hosts.mac.iterm_panes(profile=None)

An [`ITermPanes`](xa.panes.html.md#xa.panes.ITermPanes) that refuses a profile name this Mac lacks.

* **Return type:**
  [`ITermPanes`](xa.panes.html.md#xa.panes.ITermPanes)
