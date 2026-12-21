# xa.fork

Fork a session: start one new session per group of a triage session’s items.

A triage or planning session often ends with items that belong in separate sessions.
`xa fork <session> --split <spec>` starts one session per group of the spec, like
`xa spawn` (this machine, the account given or the default one), and gives each a short
brief as its first message: the source session, the group’s items, and how to read or
resume the source for details. The brief is generated from the spec; the transcript is
never copied.

The split spec, inline or in a file:

- inline, groups separated by `;`, each `name=item, item`:
  `"parser=addaix/xa#12, addaix/xa#14; docs=rewrite the README"`. A whole item in
  double quotes keeps its `;` and `,` (a URL with a query): `a="https://x?q=1,2"`;
  a quote anywhere else is just a character (`a=the 12" screen`). A quoted item cannot
  hold a double quote itself, nor begin with another group’s `; name=`:
  `a=12" pipe,"; b=3"` or `a=x; c="; b=3"` reads two ways (two groups, or a quoted
  `; b=3`), so it is refused (write the groups in a split file). One that holds
  `; name=` further in is taken whole: `a="x; b=1"` is the one item `x; b=1`, as a
  URL’s `;jsessionid=` is (the other reading, items `"x` and `1"`, has a stray quote
  at each end).
- a file, one group per `## name` heading, its items as `- `` lines, and optionally a
  ``cwd: <dir>` line for that group (a relative one is read from the file’s folder):
  ```default
  ## parser
  cwd: /work/xa
  - addaix/xa#12
  - addaix/xa#14
  ```

  A file item is taken as written, quotes included: it may hold `;` and `,` as it is.

```pycon
>>> [(g.name, g.items) for g in parse_split("a=one, two; b=three")]
[('a', ('one', 'two')), ('b', ('three',))]
>>> parse_split('a="https://x.org/?q=1,2;3", two')[0].items
('https://x.org/?q=1,2;3', 'two')
>>> [g.items for g in parse_split('a=the 12" screen; b=the 6" pipe')]
[('the 12" screen',), ('the 6" pipe',)]
>>> parse_split('a=set FOO="bar", "x"')[0].items
('set FOO="bar"', 'x')
```

### Module Attributes

| [`MAX_BRIEF_CHARS`](#xa.fork.MAX_BRIEF_CHARS)   | a brief points, it never carries the work   |
|--------------------------------------------------------------------|---------------------------------------------|

### Functions

| [`fork`](#xa.fork.fork)(plans, \*, spawn[, on_start])                 | Start one session per plan with `spawn(name, cwd=..., prompt=brief, **spawn_opts)` ([`xa.claude_cli.spawn_session()`](xa.claude_cli.html.md#xa.claude_cli.spawn_session) by default in the CLI): `(plan, result)` pairs, in order.   |
|-----------------------------------------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| [`mk_brief`](#xa.fork.mk_brief)(group, \*, source_name, source_id[, ...]) | The first message of the session that takes *group*: what it was given, by whom, and where to look for details.                                                                                                                                            |
| [`parse_split`](#xa.fork.parse_split)(spec)                                  | The groups of a split spec: a path to a spec file, else the inline form.                                                                                                                                                                                   |
| [`plan_fork`](#xa.fork.plan_fork)(groups, \*, source_name, source_id)      | One [`ForkPlan`](#xa.fork.ForkPlan) per group.                                                                                                                                                                                   |

### Classes

| [`ForkPlan`](#xa.fork.ForkPlan)(group, session_name, cwd, brief)   | What [`fork()`](#xa.fork.fork) starts for one group: the session name, its cwd and its brief.   |
|----------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------|
| [`Group`](#xa.fork.Group)(name, items[, cwd])                   | One new session's share of the items.                                                                                         |

### *class* xa.fork.ForkPlan(group, session_name, cwd, brief)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

What [`fork()`](#xa.fork.fork) starts for one group: the session name, its cwd and its brief.

### *class* xa.fork.Group(name, items, cwd=None)

Bases: [`object`](https://docs.python.org/3/builtins/functions.html#object)

One new session’s share of the items.

### xa.fork.MAX_BRIEF_CHARS *= 4000*

a brief points, it never carries the work

* **Type:**
  the longest brief sent as a first message

### xa.fork.fork(plans, `*`, spawn, on_start=None, \*\*spawn_opts)

Start one session per plan with `spawn(name, cwd=..., prompt=brief, **spawn_opts)`
([`xa.claude_cli.spawn_session()`](xa.claude_cli.html.md#xa.claude_cli.spawn_session) by default in the CLI): `(plan, result)` pairs,
in order. `on_start(plan, result)` is called as each one starts, so a caller can say
what started before a spawn that raises stops the fork (those sessions stay).

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`tuple`](https://docs.python.org/3/builtins/stdtypes.html#tuple)[[`ForkPlan`](#xa.fork.ForkPlan), [`object`](https://docs.python.org/3/builtins/functions.html#object)]]

### xa.fork.mk_brief(group, `*`, source_name, source_id, source_cwd=None, claude_session_id=None, others=(), transcript_path=None, source_home=None)

The first message of the session that takes *group*: what it was given, by whom,
and where to look for details. Short by design (at most [`MAX_BRIEF_CHARS`](#xa.fork.MAX_BRIEF_CHARS), not
counting the line that says how to ask the source, which is the same for every group).

The source is read, never resumed: `claude -p --resume <id> --fork-session` asks a
copy under a new id, where a plain resume would run a second process on the source’s
own transcript. The copy is asked with `-p`, which an agent can run from its shell,
from the source’s folder and under the source’s account (`source_home`), since a
session is found only there.

```pycon
>>> print(mk_brief(Group('docs', ('rewrite the README',)), source_name='triage',
...                source_id='0b5e7c1a', claude_session_id='0b5e7c1a',
...                source_cwd='/w', others=['parser'],
...                transcript_path='/h/projects/-w/0b5e7c1a.jsonl', source_home='/h'))
...
Forked from session triage (0b5e7c1a) by xa fork, as group 'docs'. Your item:
- rewrite the README

The other groups (parser) went to sessions of their own: leave their items alone.
For the context behind an item, read the source session (`xa info 0b5e7c1a`) or its transcript (/h/projects/-w/0b5e7c1a.jsonl). To ask it a question, ask a copy: `cd /w && env -u CLAUDECODE ... -u ANTHROPIC_API_KEY CLAUDE_CONFIG_DIR=/h claude -p --resume 0b5e7c1a --fork-session "<question>"`. Do not wait on it or write to it.
```

* **Return type:**
  [`str`](https://docs.python.org/3/builtins/stdtypes.html#str)

### xa.fork.parse_split(spec)

The groups of a split spec: a path to a spec file, else the inline form.

```pycon
>>> parse_split("x=")
Traceback (most recent call last):
...
ValueError: group 'x' has no items
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`Group`](#xa.fork.Group)]

### xa.fork.plan_fork(groups, `*`, source_name, source_id, source_cwd=None, claude_session_id=None, cwd=None, prefix=None, taken=(), transcript_path=None, source_home=None)

One [`ForkPlan`](#xa.fork.ForkPlan) per group. A group’s cwd is its own, else *cwd*, else the
source session’s. Session names are `<prefix>-<group>` (prefix: the source’s name);
a name in *taken* (live sessions), or longer than `MAX_SESSION_NAME_CHARS`, is
refused rather than reused or cut.

```pycon
>>> [p.session_name for p in plan_fork([Group('a', ('x',))], source_name='tri',
...                                     source_id='s1', source_cwd='/w')]
['tri-a']
```

* **Return type:**
  [`list`](https://docs.python.org/3/builtins/stdtypes.html#list)[[`ForkPlan`](#xa.fork.ForkPlan)]
