# xa.trust

Pre-accept Claude Code’s workspace-trust prompt for a folder, safely.

A first `claude` launch in a folder the account has not trusted waits on “do you trust the
files in this folder?” until a human answers. From a phone that is a dead pane. Claude Code
records the answer as `projects["<abs path>"].hasTrustDialogAccepted` in its global config
file, so [`preseed_trust()`](#xa.trust.preseed_trust) sets that one key before the launch.

That file is large, live and shared with every running `claude` of the account, so the write is
a read-modify-write that touches one key, keeps the file’s mode, and lands by atomic replace; a
file that is not a JSON object is refused, never overwritten. Pre-accepting trust is a security
decision (a trusted folder may run its hooks and project settings), so nothing here is on by
default: [`xa.claude_cli.prepare_spawn()`](xa.claude_cli.html.md#xa.claude_cli.prepare_spawn) calls it only for `trust_folder=True`.

```pycon
>>> import json, tempfile, pathlib
>>> d = pathlib.Path(tempfile.mkdtemp()); cfg = d / ".claude.json"
>>> _ = cfg.write_text(json.dumps({"numStartups": 3}))
>>> preseed_trust(d, config_path=cfg)
True
>>> json.loads(cfg.read_text())["projects"][str(d)]["hasTrustDialogAccepted"]
True
>>> preseed_trust(d, config_path=cfg)  # already trusted: nothing to write
False
```

### Functions

| [`claude_config_path`](#xa.trust.claude_config_path)([claude_home, default_home])    | Where Claude Code keeps its global config for the account at `claude_home`.   |
|-----------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------|
| [`preseed_trust`](#xa.trust.preseed_trust)(cwd, \*[, claude_home, config_path]) | Mark `cwd` trusted in the account's config.                                   |

### Exceptions

| [`TrustConfigError`](#xa.trust.TrustConfigError)   | The account's config file cannot be edited safely (not a JSON object, unreadable), or cannot be written.   |
|---------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------|

### *exception* xa.trust.TrustConfigError

Bases: [`RuntimeError`](https://docs.python.org/3/builtins/exceptions.html#RuntimeError)

The account’s config file cannot be edited safely (not a JSON object, unreadable), or
cannot be written.

### xa.trust.claude_config_path(claude_home=None, `*`, default_home=None)

Where Claude Code keeps its global config for the account at `claude_home`.

The default account’s file is `~/.claude.json` (beside `~/.claude`); any other
`CLAUDE_CONFIG_DIR` holds it inside (`<dir>/.claude.json`). The default home is
the default one by whatever path it is given ([`xa.claude_env.same_home()`](xa.claude_env.html.md#xa.claude_env.same_home)), as it
is for the session that reads the file. Raises `RuntimeError` or `ValueError` for a
path that names no folder (“~name” nobody has).

```pycon
>>> from pathlib import Path
>>> claude_config_path(Path('/h/.claude'), default_home=Path('/h/.claude'))
PosixPath('/h/.claude.json')
>>> claude_config_path(Path('/h/second'), default_home=Path('/h/.claude'))
PosixPath('/h/second/.claude.json')
```

* **Return type:**
  [`Path`](https://docs.python.org/3/library/pathlib.html#pathlib.Path)

### xa.trust.preseed_trust(cwd, `*`, claude_home=None, config_path=None)

Mark `cwd` trusted in the account’s config. `True` if the file changed.

`config_path` overrides the file (tests, a non-standard install); otherwise it is
derived from `claude_home` by [`claude_config_path()`](#xa.trust.claude_config_path). A missing file is created
holding just the one key. Raises [`TrustConfigError`](#xa.trust.TrustConfigError) for a file that is not a JSON
object, and leaves it untouched.

* **Return type:**
  [`bool`](https://docs.python.org/3/builtins/functions.html#bool)
