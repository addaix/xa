"""Fork a session: start one new session per group of a triage session's items.

A triage or planning session often ends with items that belong in separate sessions.
``xa fork <session> --split <spec>`` starts one session per group of the spec, like
``xa spawn`` (this machine, the account given or the default one), and gives each a short
brief as its first message: the source session, the group's items, and how to read or
resume the source for details. The brief is generated from the spec; the transcript is
never copied.

The split spec, inline or in a file:

- inline, groups separated by ``;``, each ``name=item, item``:
  ``"parser=addaix/xa#12, addaix/xa#14; docs=rewrite the README"``
- a file, one group per ``## name`` heading, its items as ``- `` lines, and optionally a
  ``cwd: <dir>`` line for that group::

      ## parser
      cwd: /work/xa
      - addaix/xa#12
      - addaix/xa#14

>>> [(g.name, g.items) for g in parse_split("a=one, two; b=three")]
[('a', ('one', 'two')), ('b', ('three',))]
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

#: the longest brief sent as a first message: a brief points, it never carries the work
MAX_BRIEF_CHARS = 4000
#: a group name becomes part of a tmux session name: letters, digits, ``-`` and ``_``
_GROUP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")


@dataclass(frozen=True)
class Group:
    """One new session's share of the items."""

    name: str
    items: tuple[str, ...]
    cwd: Optional[str] = None


@dataclass(frozen=True)
class ForkPlan:
    """What :func:`fork` starts for one group: the session name, its cwd and its brief."""

    group: Group
    session_name: str
    cwd: str
    brief: str


def _group(name: str, items: Iterable[str], *, cwd: Optional[str] = None) -> Group:
    name = name.strip()
    if not _GROUP_NAME.fullmatch(name):
        raise ValueError(
            f"group name {name!r}: use letters, digits, '-' and '_' (it names a session)"
        )
    items = tuple(i.strip() for i in items if i.strip())
    if not items:
        raise ValueError(f"group {name!r} has no items")
    return Group(name, items, cwd)


def _parse_inline(spec: str) -> list[Group]:
    groups = []
    for part in (p for p in spec.split(";") if p.strip()):
        name, sep, items = part.partition("=")
        if not sep:
            raise ValueError(f"split group {part.strip()!r}: write name=item, item")
        groups.append(_group(name, items.split(",")))
    return groups


def _parse_file(text: str) -> list[Group]:
    groups: list[Group] = []
    name: Optional[str] = None
    items: list[str] = []
    cwd: Optional[str] = None

    def close():
        if name is not None:
            groups.append(_group(name, items, cwd=cwd))

    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            close()
            name, items, cwd = stripped[3:], [], None
        elif not stripped or stripped.startswith("#"):
            continue
        elif name is None:
            raise ValueError(
                f"split file: {stripped!r} comes before any '## name' heading"
            )
        elif stripped.startswith(("- ", "* ")):
            items.append(stripped[2:])
        elif stripped.startswith("cwd:"):
            cwd = stripped[4:].strip() or None
        else:
            raise ValueError(f"split file: {stripped!r} is not '- item' or 'cwd: dir'")
    close()
    return groups


def parse_split(spec: str) -> list[Group]:
    """The groups of a split spec: a path to a spec file, else the inline form.

    >>> parse_split("x=")
    Traceback (most recent call last):
    ...
    ValueError: group 'x' has no items
    """
    path = Path(spec).expanduser()
    groups = (
        _parse_file(path.read_text("utf-8"))
        if "\n" not in spec and path.is_file()
        else _parse_inline(spec)
    )
    if not groups:
        raise ValueError("the split spec names no group")
    names = [g.name for g in groups]
    if len(set(names)) != len(names):
        raise ValueError(f"group names repeat: {names}")
    return groups


def mk_brief(
    group: Group,
    *,
    source_name: str,
    source_id: str,
    source_cwd: Optional[str] = None,
    claude_session_id: Optional[str] = None,
    others: Iterable[str] = (),
) -> str:
    """The first message of the session that takes *group*: what it was given, by whom,
    and where to look for details. Short by design (at most :data:`MAX_BRIEF_CHARS`).

    The source is read, never resumed: ``claude --resume <id> --fork-session`` opens a copy
    under a new id, where a plain resume would run a second process on the source's own
    transcript.

    >>> print(mk_brief(Group('docs', ('rewrite the README',)), source_name='triage',
    ...                source_id='0b5e7c1a', claude_session_id='0b5e7c1a',
    ...                source_cwd='/w', others=['parser']))
    Forked from session triage (0b5e7c1a) by xa fork, as group 'docs'. Your item:
    - rewrite the README
    <BLANKLINE>
    The other groups (parser) went to sessions of their own: leave their items alone.
    For the context behind an item, read the source session (`xa info 0b5e7c1a`), or open a copy of it in /w with `claude --resume 0b5e7c1a --fork-session`. Do not wait on it or write to it.
    """
    lines = [
        f"Forked from session {source_name} ({source_id}) by xa fork, as group "
        f"'{group.name}'. Your item{'s' if len(group.items) > 1 else ''}:",
        *(f"- {item}" for item in group.items),
        "",
    ]
    others = [o for o in others if o != group.name]
    if others:
        lines.append(
            f"The other groups ({', '.join(others)}) went to sessions of their own: "
            "leave their items alone."
        )
    copy = (
        f", or open a copy of it{f' in {source_cwd}' if source_cwd else ''} with "
        f"`claude --resume {claude_session_id} --fork-session`"
        if claude_session_id
        else ""
    )
    lines.append(
        f"For the context behind an item, read the source session (`xa info {source_id}`)"
        f"{copy}. Do not wait on it or write to it."
    )
    brief = "\n".join(lines)
    if len(brief) > MAX_BRIEF_CHARS:
        raise ValueError(
            f"the brief for group {group.name!r} is {len(brief)} characters, over "
            f"{MAX_BRIEF_CHARS}: put long items in an issue and name the issue"
        )
    return brief


def plan_fork(
    groups: Iterable[Group],
    *,
    source_name: str,
    source_id: str,
    source_cwd: Optional[str] = None,
    claude_session_id: Optional[str] = None,
    cwd: Optional[str] = None,
    prefix: Optional[str] = None,
    taken: Iterable[str] = (),
) -> list[ForkPlan]:
    """One :class:`ForkPlan` per group. A group's cwd is its own, else *cwd*, else the
    source session's. Session names are ``<prefix>-<group>`` (prefix: the source's name);
    a name in *taken* (live sessions) is refused rather than reused.

    >>> [p.session_name for p in plan_fork([Group('a', ('x',))], source_name='tri',
    ...                                     source_id='s1', source_cwd='/w')]
    ['tri-a']
    """
    groups = list(groups)
    stem = re.sub(r"[^A-Za-z0-9_-]+", "-", prefix or source_name).strip("-") or "fork"
    names = [g.name for g in groups]
    taken = set(taken)
    plans = []
    for g in groups:
        target = g.cwd or cwd or source_cwd
        if not target:
            raise ValueError(
                f"group {g.name!r}: no cwd (the source has none): pass --cwd"
            )
        session_name = f"{stem}-{g.name}"
        if session_name in taken:
            raise ValueError(f"a session named {session_name!r} is already live")
        brief = mk_brief(
            g,
            source_name=source_name,
            source_id=source_id,
            source_cwd=source_cwd,
            claude_session_id=claude_session_id,
            others=names,
        )
        plans.append(ForkPlan(g, session_name, os.path.expanduser(target), brief))
    return plans


def fork(
    plans: Iterable[ForkPlan],
    *,
    spawn: Callable[..., object],
    **spawn_opts,
) -> list[tuple[ForkPlan, object]]:
    """Start one session per plan with ``spawn(name, cwd=..., prompt=brief, **spawn_opts)``
    (:func:`xa.claude_cli.spawn_session` by default in the CLI): ``(plan, result)`` pairs,
    in order. A spawn that raises stops the fork; the sessions already started stay.
    """
    return [
        (p, spawn(p.session_name, cwd=p.cwd, prompt=p.brief, **spawn_opts))
        for p in plans
    ]
