"""Fork a session: start one new session per group of a triage session's items.

A triage or planning session often ends with items that belong in separate sessions.
``xa fork <session> --split <spec>`` starts one session per group of the spec, like
``xa spawn`` (this machine, the account given or the default one), and gives each a short
brief as its first message: the source session, the group's items, and how to read or
resume the source for details. The brief is generated from the spec; the transcript is
never copied.

The split spec, inline or in a file:

- inline, groups separated by ``;``, each ``name=item, item``:
  ``"parser=addaix/xa#12, addaix/xa#14; docs=rewrite the README"``. A whole item in
  double quotes keeps its ``;`` and ``,`` (a URL with a query): ``a="https://x?q=1,2"``;
  a quote anywhere else is just a character (``a=the 12" screen``). A quoted item cannot
  hold a double quote itself, nor begin with another group's ``; name=``:
  ``a=12" pipe,"; b=3"`` or ``a=x; c="; b=3"`` reads two ways (two groups, or a quoted
  ``; b=3``), so it is refused (write the groups in a split file). One that holds
  ``; name=`` further in is taken whole: ``a="x; b=1"`` is the one item ``x; b=1``, as a
  URL's ``;jsessionid=`` is (the other reading, items ``"x`` and ``1"``, has a stray quote
  at each end).
- a file, one group per ``## name`` heading, its items as ``- `` lines, and optionally a
  ``cwd: <dir>`` line for that group (a relative one is read from the file's folder)::

      ## parser
      cwd: /work/xa
      - addaix/xa#12
      - addaix/xa#14

  A file item is taken as written, quotes included: it may hold ``;`` and ``,`` as it is.

>>> [(g.name, g.items) for g in parse_split("a=one, two; b=three")]
[('a', ('one', 'two')), ('b', ('three',))]
>>> parse_split('a="https://x.org/?q=1,2;3", two')[0].items
('https://x.org/?q=1,2;3', 'two')
>>> [g.items for g in parse_split('a=the 12" screen; b=the 6" pipe')]
[('the 12" screen',), ('the 6" pipe',)]
>>> parse_split('a=set FOO="bar", "x"')[0].items
('set FOO="bar"', 'x')
"""

from __future__ import annotations

import errno
import os
import re
import shlex
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable, Optional

from xa.tmux import NAME_MAX_CHARS as MAX_SESSION_NAME_CHARS

#: the longest brief sent as a first message: a brief points, it never carries the work
MAX_BRIEF_CHARS = 4000
#: a group name becomes part of a tmux session name: letters, digits, ``-`` and ``_``
_GROUP_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
#: a whole item in double quotes: right after its group's ``name=`` or a ``,``, and up to
#: the next ``,`` or ``;`` (a quote after another ``=``, as in ``FOO="bar"``, is text)
_QUOTED_ITEM = re.compile(r'((?:^|;)[^;=,"]*=|,)(\s*)"([^"]*)"(?=\s*(?:[,;]|$))')
#: what a quoted item must not begin with: another group's ``; name=``
_STARTS_A_GROUP = re.compile(r"\s*;\s*[A-Za-z0-9][A-Za-z0-9_-]*\s*=")
#: where the characters that stand for a quoted item while the spec is split are taken from
#: (the first two the spec does not hold): the private-use areas, the plane-15 and plane-16
#: ones after the first, so a spec holds them all only if it is millions of characters long
_HOLD_RANGES = (
    range(0xE000, 0xF900),
    range(0xF0000, 0xFFFFE),
    range(0x100000, 0x10FFFE),
)
#: what a lookup may say of a spec that is not a file's path (anything else is raised)
#: (pathlib's own list, as ``Path.is_file`` read it before 3.14, plus a name too long; on
#: Windows: a drive not ready, an invalid name such as one holding ``"``, a name it cannot
#: resolve, a name too long)
_NOT_A_FILE = frozenset(
    {errno.ENOENT, errno.ENOTDIR, errno.ELOOP, errno.ENAMETOOLONG, errno.EBADF}
)
_NOT_A_FILE_WINERRORS = frozenset({21, 123, 206, 1921})
#: what makes a spec look like a file's path rather than the inline form
_PATH_LIKE = re.compile(r"^[~./]|[/\\]|\.(md|txt)$")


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


def _hold_quoted(spec: str) -> tuple[str, list[str], tuple[str, str]]:
    """``spec`` with each quoted item replaced by a placeholder, the items, and the two
    characters the placeholders are made of (characters the spec does not hold).

    A quoted item that would begin with another group (``; name=``) is refused:
    ``a=12" pipe,"; b=3"`` may be two groups or one quoted ``; b=3``, and either guess starts a
    wrong session for the other reading. A spec with no ``"`` is returned as it is, with no
    placeholder characters.
    """
    if '"' not in spec:
        return spec, [], ("", "")
    present = set(spec)
    free = (chr(c) for r in _HOLD_RANGES for c in r if chr(c) not in present)
    hold = (next(free, None), next(free, None))
    if None in hold:
        raise ValueError(
            "split spec: it uses every private-use character; write a split file"
        )
    kept: list[str] = []
    out: list[str] = []
    pos = 0
    for m in _QUOTED_ITEM.finditer(spec):
        if _STARTS_A_GROUP.match(m[3]):
            raise ValueError(
                f"split spec: {m[0].lstrip(',;').strip()!r} reads two ways: a quoted item, "
                "or a quote then another group; write the groups in a split file"
            )
        out.append(spec[pos : m.start()])
        out.append(f"{m[1]}{m[2]}{hold[0]}{len(kept)}{hold[1]}")
        kept.append(m[3])
        pos = m.end()
    out.append(spec[pos:])
    return "".join(out), kept, hold


def _parse_inline(spec: str) -> list[Group]:
    held, kept, hold = _hold_quoted(spec)

    def back(text: str, *, quoted: bool = False) -> str:
        if not kept:  # nothing held (and no placeholder characters to look for)
            return text
        q = '"' if quoted else ""
        pattern = re.escape(hold[0]) + r"(\d+)" + re.escape(hold[1])
        return re.sub(pattern, lambda m: q + kept[int(m[1])] + q, text)

    groups = []
    for part in (p for p in held.split(";") if p.strip()):
        name, sep, items = part.partition("=")
        if not sep:
            raise ValueError(
                f"split group {back(part, quoted=True).strip()!r}: write name=item, item "
                "(or give the path of a split file)"
            )
        # a quoted item in the name part keeps its quotes, so the error shows the spec as written
        groups.append(
            _group(back(name, quoted=True), (back(i) for i in items.split(",")))
        )
    return groups


def _parse_file(text: str, *, folder: Optional[Path] = None) -> list[Group]:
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
            cwd = os.path.expanduser(stripped[4:].strip()) or None
            if cwd and folder is not None and not os.path.isabs(cwd):
                cwd = os.path.normpath(os.path.join(folder, cwd))
        else:
            raise ValueError(f"split file: {stripped!r} is not '- item' or 'cwd: dir'")
    close()
    return groups


def _is_file(path: Path) -> bool:
    """Whether ``path`` is a file; a name too long to look up is not one, so a long inline
    spec is read inline rather than refused. Any other failure to look (no permission)
    raises: a split file read as an inline spec would start a wrong session. (``stat``
    itself, as ``Path.is_file`` swallows every ``OSError`` from Python 3.14 on.)"""
    try:
        return stat.S_ISREG(path.stat().st_mode)
    except ValueError:  # a NUL in the name: no file has one
        return False
    except OSError as e:
        if (
            e.errno in _NOT_A_FILE
            or getattr(e, "winerror", None) in _NOT_A_FILE_WINERRORS
        ):
            return False
        raise


def _from(here: Path, relative: Path) -> Path:
    """``relative`` named from the folder ``here``, its leading ``..`` taken as the folders
    above ``here``. ``here`` is ``Path.cwd()``: a real path on Linux and macOS, so no link
    can send them elsewhere; on Windows it keeps a junction as named, and Windows reads
    ``..`` by the name too, so the folder named is still the one meant.

    >>> _from(Path("/p/c"), Path("../c/sub")).as_posix(), _from(Path("/p/c"), Path(".")).as_posix()
    ('/p/c/sub', '/p/c')
    """
    parts = relative.parts
    up = next((i for i, part in enumerate(parts) if part != ".."), len(parts))
    base = here
    for _ in range(up):
        base = base.parent
    return base.joinpath(*parts[up:])


def _unsearchable(path: Path) -> Path:
    """What a ``PermissionError`` looking for ``path`` is about: the first folder on the way
    to it that this process cannot search, else the deepest folder on the way that is there.

    The way starts at the root for an absolute path, and at the current folder for a
    relative one: a relative lookup never passes through the folders above it (#60). The
    effective user is asked, not the real one, where the system can tell them apart (a
    setuid or ``setpriv`` start). A relative folder is named from the current one, its
    leading ``..`` taken as the folders above it (``x/..`` is left as written: past a link,
    only the system knows where it goes). A Windows path on a drive but from no root
    (``C:x``) is taken from that drive's current folder.

    >>> str(_unsearchable(Path("/no/such/folder/x.md"))) == Path("/no").anchor
    True
    """
    asks_effective = os.access in os.supports_effective_ids
    effective = {"effective_ids": True} if asks_effective else {}
    if path.drive and not path.root:  # ``C:x``: from that drive's current folder (#62)
        path = Path(os.path.abspath(path))
    if path.anchor:  # from a root (Windows: ``\\x`` has one and no drive)
        way = list(reversed(path.parents))
        named = way
    else:  # asked relatively, so a current folder below one we cannot search still answers
        way = [Path("."), *(p for p in reversed(path.parents) if p != Path("."))]
        try:
            here = Path.cwd()
        except (
            OSError
        ):  # gone, or not ours to name (macOS: EPERM in a protected folder)
            named = (
                way  # as written: ``..`` taken lexically from ``.`` would lose a level
            )
        else:
            named = [_from(here, p) for p in way]
    deepest = named[0]
    for folder, name in zip(way, named):
        if not os.path.isdir(folder):
            break
        if not os.access(folder, os.X_OK, **effective):
            return name
        deepest = name
    return deepest


def parse_split(spec: str) -> list[Group]:
    """The groups of a split spec: a path to a spec file, else the inline form.

    >>> parse_split("x=")
    Traceback (most recent call last):
    ...
    ValueError: group 'x' has no items
    """
    try:
        path = Path(spec).expanduser()
    # ``~nosuchuser...``: no home to look in, so no file there either
    except RuntimeError:
        path = Path(spec)
    one_line = "\n" not in spec
    try:
        a_file = one_line and _is_file(path)
    # the folder xa runs from (or the file's) cannot be searched
    except PermissionError as e:
        raise PermissionError(
            e.errno,
            f"cannot tell whether {spec.strip()!r} names a split file ({e.strerror}): "
            f"check that you can search {_unsearchable(path)}",
        ) from e  # the name looked up stays on the cause: the message holds the spec
    if a_file:
        groups = _parse_file(path.read_text("utf-8"), folder=path.absolute().parent)
    elif one_line and "=" not in spec and _PATH_LIKE.search(spec.strip()):
        raise ValueError(f"no split file {spec.strip()!r}")
    else:
        groups = _parse_inline(spec)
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
    transcript_path: Optional[str] = None,
    source_home: Optional[str] = None,
) -> str:
    """The first message of the session that takes *group*: what it was given, by whom,
    and where to look for details. Short by design (at most :data:`MAX_BRIEF_CHARS`, not
    counting the line that says how to ask the source, which is the same for every group).

    The source is read, never resumed: ``claude -p --resume <id> --fork-session`` asks a
    copy under a new id, where a plain resume would run a second process on the source's
    own transcript. The copy is asked with ``-p``, which an agent can run from its shell,
    from the source's folder and under the source's account (``source_home``), since a
    session is found only there.

    >>> print(mk_brief(Group('docs', ('rewrite the README',)), source_name='triage',
    ...                source_id='0b5e7c1a', claude_session_id='0b5e7c1a',
    ...                source_cwd='/w', others=['parser'],
    ...                transcript_path='/h/projects/-w/0b5e7c1a.jsonl', source_home='/h'))
    ... # doctest: +ELLIPSIS
    Forked from session triage (0b5e7c1a) by xa fork, as group 'docs'. Your item:
    - rewrite the README
    <BLANKLINE>
    The other groups (parser) went to sessions of their own: leave their items alone.
    For the context behind an item, read the source session (`xa info 0b5e7c1a`) or its transcript (/h/projects/-w/0b5e7c1a.jsonl). To ask it a question, ask a copy: `cd /w && env -u CLAUDECODE ... -u ANTHROPIC_API_KEY CLAUDE_CONFIG_DIR=/h claude -p --resume 0b5e7c1a --fork-session "<question>"`. Do not wait on it or write to it.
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
    ask = ""
    if claude_session_id:
        from xa.claude_env import PASTE_MARKERS, account_env_tokens

        # the source's account as xa runs it (the default home unsets CLAUDE_CONFIG_DIR),
        # and without the asking session's own markers, which would make the copy run as it
        account = (
            account_env_tokens(source_home, environ={}, markers=PASTE_MARKERS)
            if source_home
            else []
        )
        command = (
            (f"cd {shlex.quote(source_cwd)} && " if source_cwd else "")
            + "".join(f"{shlex.quote(t)} " for t in account)
            + f'claude -p --resume {shlex.quote(claude_session_id)} --fork-session "<question>"'
        )
        ask = f" To ask it a question, ask a copy: `{command}`."
    transcript = f" or its transcript ({transcript_path})" if transcript_path else ""
    lines.append(
        f"For the context behind an item, read the source session (`xa info {source_id}`)"
        f"{transcript}.{ask} Do not wait on it or write to it."
    )
    brief = "\n".join(lines)
    # the items' room: the ask line is the same for every group, and not counted
    counted = len(brief) - len(ask)
    if counted > MAX_BRIEF_CHARS:
        raise ValueError(
            f"the brief for group {group.name!r} is {counted} characters (not counting the "
            f"sentence on asking the source), over {MAX_BRIEF_CHARS}: put long items in an issue "
            "and name the issue"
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
    transcript_path: Optional[str] = None,
    source_home: Optional[str] = None,
) -> list[ForkPlan]:
    """One :class:`ForkPlan` per group. A group's cwd is its own, else *cwd*, else the
    source session's. Session names are ``<prefix>-<group>`` (prefix: the source's name);
    a name in *taken* (live sessions), or longer than :data:`MAX_SESSION_NAME_CHARS`, is
    refused rather than reused or cut.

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
        if len(session_name) > MAX_SESSION_NAME_CHARS:
            raise ValueError(
                f"session name {session_name!r} is over {MAX_SESSION_NAME_CHARS} "
                "characters: give a shorter --prefix or group name"
            )
        if session_name in taken:
            raise ValueError(f"a session named {session_name!r} is already live")
        brief = mk_brief(
            g,
            source_name=source_name,
            source_id=source_id,
            source_cwd=source_cwd,
            claude_session_id=claude_session_id,
            others=names,
            transcript_path=transcript_path,
            source_home=source_home,
        )
        plans.append(ForkPlan(g, session_name, os.path.expanduser(target), brief))
    return plans


def fork(
    plans: Iterable[ForkPlan],
    *,
    spawn: Callable[..., object],
    on_start: Optional[Callable[[ForkPlan, object], None]] = None,
    **spawn_opts,
) -> list[tuple[ForkPlan, object]]:
    """Start one session per plan with ``spawn(name, cwd=..., prompt=brief, **spawn_opts)``
    (:func:`xa.claude_cli.spawn_session` by default in the CLI): ``(plan, result)`` pairs,
    in order. ``on_start(plan, result)`` is called as each one starts, so a caller can say
    what started before a spawn that raises stops the fork (those sessions stay).
    """
    started = []
    for p in plans:
        result = spawn(p.session_name, cwd=p.cwd, prompt=p.brief, **spawn_opts)
        started.append((p, result))
        if on_start is not None:
            on_start(p, result)
    return started
