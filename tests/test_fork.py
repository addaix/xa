"""``xa fork``: a split spec becomes one briefed session per group (addaix/xa#46)."""

import errno
import os
import shlex
import sys

import pytest

from xa import claude_cli as ccli
from xa import fork as fk
from xa.panes import PaneAddress


def test_inline_and_file_specs_give_the_same_groups(tmp_path):
    spec = tmp_path / "split.md"
    spec.write_text(
        "# triage of 2026-12-20\n\n## parser\ncwd: /work/p\n- addaix/xa#12\n- addaix/xa#14\n\n"
        "## docs\n* rewrite the README, with examples\n"
    )
    from_file = fk.parse_split(str(spec))
    assert from_file == [
        fk.Group("parser", ("addaix/xa#12", "addaix/xa#14"), "/work/p"),
        fk.Group("docs", ("rewrite the README, with examples",)),
    ]
    inline = fk.parse_split(
        "parser=addaix/xa#12, addaix/xa#14; docs=rewrite the README"
    )
    assert [g.items for g in inline][0] == from_file[0].items


@pytest.mark.parametrize(
    "spec, message",
    [
        ("", "names no group"),
        ("a=x; a=y", "repeat"),
        ("just some words", "name=item"),
        ("a b=x", "group name"),
        ("a=, ,", "no items"),
    ],
)
def test_a_bad_spec_says_what_is_wrong(spec, message):
    with pytest.raises(ValueError, match=message):
        fk.parse_split(spec)


def test_a_spec_file_line_outside_a_group_is_refused(tmp_path):
    spec = tmp_path / "s.md"
    spec.write_text("- orphan item\n## a\n- x\n")
    with pytest.raises(ValueError, match="before any"):
        fk.parse_split(str(spec))


def test_the_brief_points_at_the_source_and_never_resumes_it_in_place():
    brief = fk.mk_brief(
        fk.Group("docs", ("a", "b")),
        source_name="triage",
        source_id="sid-1",
        claude_session_id="sid-1",
        source_cwd="/w",
        others=["docs", "parser"],
    )
    assert "- a\n- b" in brief and "Your items:" in brief
    assert "(parser)" in brief and "docs)" not in brief
    assert "`xa info sid-1`" in brief
    assert "--resume sid-1 --fork-session" in brief  # a copy: never the source's own id
    assert "xa resume" not in brief


def test_a_brief_too_long_is_refused_not_cut():
    with pytest.raises(ValueError, match="over"):
        fk.mk_brief(
            fk.Group("g", ("x" * (fk.MAX_BRIEF_CHARS + 1),)),
            source_name="s",
            source_id="i",
        )


def test_plan_cwd_precedence_names_and_collisions():
    groups = [fk.Group("a", ("x",), "/own"), fk.Group("b", ("y",))]
    plans = fk.plan_fork(
        groups, source_name="my triage!", source_id="i", source_cwd="/src", cwd="/given"
    )
    assert [(p.session_name, p.cwd) for p in plans] == [
        ("my-triage-a", "/own"),
        ("my-triage-b", "/given"),
    ]
    assert (
        fk.plan_fork(groups[1:], source_name="t", source_id="i", source_cwd="/src")[
            0
        ].cwd
        == "/src"
    )
    with pytest.raises(ValueError, match="already live"):
        fk.plan_fork(groups, source_name="t", source_id="i", taken={"t-a"})
    with pytest.raises(ValueError, match="no cwd"):
        fk.plan_fork(groups[1:], source_name="t", source_id="i")


def test_fork_spawns_each_plan_with_its_brief_as_first_message():
    calls = []

    def spawn(name, **kw):
        calls.append((name, kw))
        return name

    plans = fk.plan_fork(
        [fk.Group("a", ("x",)), fk.Group("b", ("y",))],
        source_name="t",
        source_id="i",
        source_cwd="/w",
    )
    out = fk.fork(plans, spawn=spawn, model="opus")
    assert [r for _, r in out] == ["t-a", "t-b"]
    assert calls[0] == ("t-a", {"cwd": "/w", "prompt": plans[0].brief, "model": "opus"})


def test_the_prompt_reaches_claude_after_the_end_of_options(tmp_path, monkeypatch):
    monkeypatch.setattr(
        ccli, "supported_cli_flags", lambda *a, **k: frozenset({"--remote-control"})
    )
    commands = []

    class Panes:
        name = "fake"

        def create(self, name, *, command, cwd=None):
            commands.append(command)
            return PaneAddress("iterm", "SID")

        def stream_to_file(self, ref, path):
            pass

    work = tmp_path / "w"
    work.mkdir()
    prompt = "-x first line\nsecond 'quoted' $(not run)"
    ccli.prepare_spawn(
        "n1",
        cwd=str(work),
        claude_bin="claude",
        claude_home=tmp_path / ".claude",
        pane_log_path=tmp_path / "pane.log",
        panes=Panes(),
        prompt=prompt,
    )
    tokens = shlex.split(commands[0])
    assert tokens[-3:] == ["--remote-control", "--", prompt]


def test_dry_run_prints_briefs_and_runnable_commands_and_starts_nothing(
    monkeypatch, capsys
):
    from xa import cli
    from xa import sessions as sess
    from xa import tmux as tm

    source = sess.Session(
        id="sid-9", claude_session_id="sid-9", bridge_session_id=None, host="local",
        cwd="/w", project_slug="/w", state="live", live_pid=None, tmux_name=None,
        name="triage", summary=None, first_user_message=None, turn_count=0,
        forked_from=None, created=None, modified=None, url=None, url_source=None,
        transcript_path=None,
    )  # fmt: skip
    monkeypatch.setattr(sess, "get_session", lambda ref: None)
    monkeypatch.setattr(sess, "list_sessions", lambda **kw: [source])
    monkeypatch.setattr(tm, "list_sessions", lambda: [])

    def no_spawn(*a, **k):
        raise AssertionError("a dry run started a session")

    monkeypatch.setattr(ccli, "spawn_session", no_spawn)
    cli.fork_cmd(
        "triage", split="a=addaix/xa#1; b=addaix/xa#2", dry_run=True, model="opus"
    )
    out = capsys.readouterr().out
    commands = [line for line in out.splitlines() if line.startswith("xa spawn")]
    assert len(commands) == 2
    whole = out.split("# triage-a: the command\n")[1].split("\n# triage-b")[0]
    argv = shlex.split(whole)
    assert argv[:5] == ["xa", "spawn", "/w", "--name", "triage-a"]
    assert "--model" in argv and argv[-2] == "--prompt"
    assert "addaix/xa#1" in argv[-1] and "addaix/xa#2" not in argv[-1]


def test_a_missing_split_is_an_error(capsys):
    from xa import cli

    with pytest.raises(SystemExit):
        cli.fork_cmd("anything")
    assert "--split is required" in capsys.readouterr().err


# --- #49: rough edges ------------------------------------------------------------------


def test_an_item_in_double_quotes_keeps_its_semicolons_and_commas():
    (a, b) = fk.parse_split('a="https://x.org/?q=1,2;3", two; b=three')
    assert a.items == ("https://x.org/?q=1,2;3", "two") and b.items == ("three",)
    assert fk.parse_split('a=x, "y, z"')[0].items == ("x", "y, z")


@pytest.mark.parametrize(
    "spec, items",
    [
        ('a=mount the 12" screen; b=order the 6" pipe', [('mount the 12" screen',), ('order the 6" pipe',)]),
        ('a=fix the 3" gap, check 2" bolt', [('fix the 3" gap', 'check 2" bolt')]),
        ('a=5" screen, b', [('5" screen', "b")]),
        ('a="open, b', [('"open', "b")]),
        ('a=say "hi", x', [('say "hi"', "x")]),
        ('a=set FOO="bar"', [('set FOO="bar"',)]),
        ('a=use --flag="p,q"', [('use --flag="p', 'q"')]),
    ],
)  # fmt: skip
def test_a_quote_that_is_not_around_a_whole_item_is_a_character(spec, items):
    """#49 review: a quote anywhere began quoting, so two inch marks joined two groups."""
    assert [g.items for g in fk.parse_split(spec)] == items


def test_a_spec_file_that_is_not_there_is_named_as_such():
    with pytest.raises(ValueError, match="no split file 'plans/split.md'"):
        fk.parse_split("plans/split.md")


def test_a_relative_cwd_in_a_spec_file_is_read_from_the_file_s_folder(tmp_path):
    spec = tmp_path / "plans" / "split.md"
    spec.parent.mkdir()
    spec.write_text("## a\ncwd: ../work\n- x\n## b\ncwd: /abs\n- y\n")
    (a, b) = fk.parse_split(str(spec))
    assert a.cwd == str(tmp_path / "work") and b.cwd == "/abs"


def test_a_session_name_over_the_limit_is_refused():
    group = fk.Group("g" * fk.MAX_SESSION_NAME_CHARS, ("x",))
    with pytest.raises(ValueError, match="shorter --prefix"):
        fk.plan_fork([group], source_name="t", source_id="i", source_cwd="/w")


def test_the_brief_says_how_an_agent_asks_a_copy_from_its_shell():
    brief = fk.mk_brief(
        fk.Group("docs", ("a",)),
        source_name="t",
        source_id="sid-1",
        claude_session_id="sid-1",
        source_cwd="/w x",
        transcript_path="/h/projects/-w/sid-1.jsonl",
        source_home="/h",
    )
    assert "(/h/projects/-w/sid-1.jsonl)" in brief
    command = brief.split("ask a copy: `")[1].split("`")[0]
    argv = shlex.split(command)
    from xa import claude_env as cenv

    # the account prefix is xa's own (the home resolved: a drive letter on Windows)
    account = cenv.account_env_tokens("/h", environ={}, markers=cenv.PASTE_MARKERS)
    assert argv[:3] == ["cd", "/w x", "&&"] and argv[3 : 3 + len(account)] == account
    assert any(a.startswith("CLAUDE_CONFIG_DIR=") for a in account)
    assert argv[argv.index("claude") :] == [
        "claude", "-p", "--resume", "sid-1", "--fork-session", "<question>",
    ]  # fmt: skip


def test_a_source_on_the_default_account_is_asked_without_a_config_dir(monkeypatch):
    """#49 review: CLAUDE_CONFIG_DIR=<the default home> reads another .claude.json."""
    from xa import claude_fs as cfs

    home = str(cfs.DEFAULT_CLAUDE_HOME)
    brief = fk.mk_brief(
        fk.Group("docs", ("a",)), source_name="t", source_id="sid-1",
        claude_session_id="sid-1", source_cwd="/w", source_home=home,
    )  # fmt: skip
    argv = shlex.split(brief.split("ask a copy: `")[1].split("`")[0])
    assert not any(a.startswith("CLAUDE_CONFIG_DIR=") for a in argv)
    assert ("-u", "CLAUDE_CONFIG_DIR") in zip(argv, argv[1:])


def _session(id, name):
    from xa import sessions as sess

    return sess.Session(
        id=id, claude_session_id=id, bridge_session_id=None, host="local", cwd="/w",
        project_slug="/w", state="live", live_pid=None, tmux_name=None, name=name,
        summary=None, first_user_message=None, turn_count=0, forked_from=None,
        created=None, modified=None, url=None, url_source=None, transcript_path=None,
    )  # fmt: skip


def test_a_name_made_of_hex_letters_is_a_name_before_an_id_prefix(monkeypatch):
    from xa import cli
    from xa import sessions as sess

    rows = [_session("cafe0001", "other"), _session("12345678", "cafe")]
    monkeypatch.setattr(sess, "list_sessions", lambda **kw: rows)
    assert cli._session_by_id_or_name("cafe").id == "12345678"
    assert cli._session_by_id_or_name("cafe0001").id == "cafe0001"
    assert cli._session_by_id_or_name("1234").id == "12345678"
    rows.append(_session("12349999", None))
    with pytest.raises(LookupError, match="several"):
        cli._session_by_id_or_name("1234")


def test_a_failed_spawn_says_which_sessions_already_started(monkeypatch, capsys):
    from xa import cli
    from xa import sessions as sess
    from xa import tmux as tm

    monkeypatch.setattr(sess, "list_sessions", lambda **kw: [_session("sid-9", "tri")])
    monkeypatch.setattr(tm, "list_sessions", lambda: [])

    def spawn(name, **kw):
        if name == "tri-b":
            raise RuntimeError("tmux is gone")
        return name

    monkeypatch.setattr(ccli, "spawn_session", spawn)
    with pytest.raises(SystemExit):
        cli.fork_cmd("tri", split="a=x; b=y; c=z")
    out, err = capsys.readouterr()
    assert "tri-a" in out
    assert "started (still running): tri-a" in err and "not started: tri-b, tri-c" in err


def test_the_dry_run_command_keeps_the_timeout(monkeypatch, capsys):
    from xa import cli
    from xa import sessions as sess
    from xa import tmux as tm

    monkeypatch.setattr(sess, "list_sessions", lambda **kw: [_session("sid-9", "tri")])
    monkeypatch.setattr(tm, "list_sessions", lambda: [])
    cli.fork_cmd("tri", split="a=x", dry_run=True, timeout=30)
    argv = shlex.split(capsys.readouterr().out.split("# tri-a: the command\n")[1])
    assert argv[argv.index("--timeout") + 1] == "30"


def test_a_prompt_that_is_a_claude_command_name_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(ccli, "cli_subcommands", lambda *a, **k: frozenset({"update"}))
    trusted = []
    monkeypatch.setattr("xa.trust.preseed_trust", lambda *a, **k: trusted.append(a))
    work = tmp_path / "w"
    work.mkdir()
    with pytest.raises(ValueError, match="name of a claude command"):
        ccli.prepare_spawn(
            "n1", cwd=str(work), claude_bin="claude", claude_home=tmp_path / ".claude",
            prompt=" update ", trust_folder=True,
        )  # fmt: skip
    assert trusted == []  # refused before the folder was trusted


def test_the_subcommands_are_read_from_the_help(monkeypatch):
    import subprocess

    help_text = (
        "Usage: claude [options] [command] [prompt]\n\nOptions:\n  -p, --print  print\n\n"
        "Commands:\n  doctor                 Check health\n  update|upgrade         Update\n"
        "  mcp [options]          Manage MCP\n"
    )
    monkeypatch.setattr(ccli, "_commands_cache", {})
    monkeypatch.setattr(ccli, "_flags_cache", {})
    runs = []

    def run(*a, **k):
        runs.append(a)
        return subprocess.CompletedProcess(a, 0, stdout=help_text, stderr="")

    monkeypatch.setattr(subprocess, "run", run)
    assert ccli.cli_subcommands("claude-x") == {"doctor", "update", "upgrade", "mcp"}
    assert "--print" in ccli.supported_cli_flags("claude-x")
    assert len(runs) == 1  # one --help serves both


def test_an_error_shows_a_quoted_item_with_its_quotes():
    with pytest.raises(ValueError, match="split group 'c, \"q;r\"'"):
        fk.parse_split('a=x; c, "q;r"')


def test_private_use_characters_in_a_spec_are_kept():
    """#54: they were refused, as the placeholders were made of two of them."""
    (a,) = fk.parse_split('a=x\ue0000\ue001, "y;z"')
    assert a.items == ("x\ue0000\ue001", "y;z")


@pytest.mark.parametrize(
    "spec",
    [
        'a=12" pipe,"; b=3"', 'a=x, "; b=1"', 'a=x, ";k=v"', 'a=5" and 6" pipe,"; b=3"', 'a=x, " ; b-c = 1"',
        'a=x; c="; b=1"', 'a="; b=1"', 'a = " ;b=1"',
    ],
)  # fmt: skip
def test_a_quoted_item_that_may_be_another_group_is_refused(spec):
    """#54 and its review: ``,"; b=`` reads two ways, and either guess starts a wrong session;
    #56: so does ``c="; b=`` (``c="`` then ``b=``), right after a name too."""
    with pytest.raises(ValueError, match="reads two ways"):
        fk.parse_split(spec)


def test_quoted_items_that_do_not_begin_a_group_are_kept():
    assert fk.parse_split('a=one, "x;y"; b=two')[0].items == ("one", "x;y")
    assert fk.parse_split('a="u;v=w", "x,y"')[0].items == ("u;v=w", "x,y")
    assert fk.parse_split('a="b; c"')[0].items == ("b; c",)  # no name= after the ;


@pytest.mark.parametrize(
    "spec, items",
    [
        ('a=the 12" screen, "https://x.org/?q=1;r=2"', [('the 12" screen', "https://x.org/?q=1;r=2")]),
        ('a=12", "x;y"; b=z', [('12"', "x;y"), ("z",)]),
        ('a=b"c, "d;e"', [('b"c', "d;e")]),
        ('a=12" pipe, x, "y;z"', [('12" pipe', "x", "y;z")]),
        ('a="1;2", 12" thing, "x;y"', [("1;2", '12" thing', "x;y")]),
    ],
)  # fmt: skip
def test_an_inch_mark_leaves_later_quoted_items_quoted(spec, items):
    """#55 review: counting quotes turned quoting off for the rest of a group."""
    assert [g.items for g in fk.parse_split(spec)] == items


def test_a_quoted_item_in_a_group_name_keeps_its_quotes_in_the_error():
    with pytest.raises(ValueError, match='x,"y",z'):
        fk.parse_split('x,"y",z=w')


def test_a_long_inline_spec_is_read_inline():
    """#56: a spec too long to be a file name made the file check raise OSError."""
    (a,) = fk.parse_split("a=" + "x" * 300)
    assert a.items == ("x" * 300,)
    (b,) = fk.parse_split("b=" + "y" * 300 + ', "p;q"')
    assert b.items == ("y" * 300, "p;q")


def test_a_split_file_that_cannot_be_looked_at_is_not_read_inline(monkeypatch):
    """#57 review: a file named ``split=a.md`` behind a permission error was read as the
    inline group ``split``; only a name that is no file is taken as inline."""
    real = fk.Path.stat

    def stat_with(code):
        def stat(self, *a, **kw):
            if str(self).endswith("a.md"):
                raise OSError(code, os.strerror(code))
            return real(self, *a, **kw)

        return stat

    monkeypatch.setattr(fk.Path, "stat", stat_with(errno.EACCES))
    with pytest.raises(PermissionError):
        fk.parse_split("split=a.md")
    monkeypatch.setattr(fk.Path, "stat", stat_with(errno.ENOENT))
    assert fk.parse_split("split=a.md")[0].items == ("a.md",)


def test_a_name_windows_cannot_hold_is_not_a_file(monkeypatch):
    """#57 CI: on Windows a spec holding ``"`` is an invalid name (winerror 123), which
    ``Path.is_file`` took as "not a file"; it is read inline."""

    def invalid(self, *a, **kw):
        e = OSError(errno.EINVAL, "The filename syntax is incorrect", None, 123)
        if getattr(e, "winerror", None) is None:  # off Windows the fourth argument is ignored
            e.winerror = 123
        raise e

    monkeypatch.setattr(fk.Path, "stat", invalid)
    assert fk.parse_split('a="x;y"')[0].items == ("x;y",)


def test_a_spec_holding_every_first_private_use_character_is_read():
    """#56: one holding all of U+E000 to U+F8FF was refused, needlessly without a quote, and
    wrongly with one (the higher planes have more)."""
    every = "".join(chr(c) for c in range(0xE000, 0xF900))
    assert fk.parse_split("a=" + every)[0].items == (every,)
    assert fk.parse_split("a=" + every + ', "x;y"')[0].items == (every, "x;y")


def test_a_long_brief_reports_the_length_it_checked():
    item = "x" * (fk.MAX_BRIEF_CHARS + 1)
    with pytest.raises(ValueError) as err:
        fk.mk_brief(
            fk.Group("g", (item,)), source_name="t", source_id="s", claude_session_id="s",
            source_cwd="/w", source_home="/h",
        )  # fmt: skip
    counted = int(str(err.value).split(" is ")[1].split()[0])
    assert fk.MAX_BRIEF_CHARS < counted < fk.MAX_BRIEF_CHARS + 300


def test_the_ask_line_does_not_take_the_items_room():
    item = "x" * (fk.MAX_BRIEF_CHARS - 500)
    brief = fk.mk_brief(
        fk.Group("g", (item,)), source_name="t", source_id="s", claude_session_id="s",
        source_cwd="/w", source_home="/h",
    )  # fmt: skip
    assert len(brief) > fk.MAX_BRIEF_CHARS and item in brief


def test_an_unknown_users_home_is_read_inline_not_a_traceback():
    """#58: ``~nosuchuser`` made ``expanduser`` raise RuntimeError, which the CLI did not catch."""
    with pytest.raises(ValueError):  # read inline: not a group name, said plainly
        fk.parse_split("~nosuchuser-xa58=one, two")
    with pytest.raises(ValueError, match="no split file"):
        fk.parse_split("~nosuchuser-xa58/split.md")


def test_a_quoted_item_holding_a_group_further_in_is_one_item():
    """#58: only a quoted item that begins with ``; name=`` reads two ways."""
    assert fk.parse_split('a="x; b=1"')[0].items == ("x; b=1",)
    assert fk.parse_split('a=x, "https://h/p;jsessionid=1"')[0].items == (
        "x",
        "https://h/p;jsessionid=1",
    )


def test_a_folder_that_cannot_be_searched_says_so(monkeypatch, tmp_path):
    """#58: run from a folder the user cannot search, the file check's PermissionError
    reached the user as a bare errno; it now says what to do. With no folder refused on
    the way, the deepest one there is named, never one that is not (#60)."""

    def refused(self, *a, **k):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(fk.Path, "stat", refused)
    with pytest.raises(PermissionError, match="run xa|you can search") as inline:
        fk.parse_split("a=one; b=two")
    assert str(inline.value).endswith(f"check that you can search {fk.Path.cwd()}")
    with pytest.raises(PermissionError) as a_path:
        fk.parse_split(str(tmp_path / "private-xa58" / "split.md"))
    assert str(a_path.value).endswith(f"check that you can search {tmp_path}")
    # a drive letter in front on Windows
    private = fk.Path("/srv/private-xa58").absolute()
    monkeypatch.setattr(fk.os, "access", lambda p, mode, **k: p != private.parent)
    monkeypatch.setattr(fk.os.path, "isdir", lambda p: True)
    with pytest.raises(PermissionError) as above:
        fk.parse_split(str(private / "split.md"))
    # the first refused on the way
    assert str(above.value).endswith(f"check that you can search {private.parent}")


@pytest.mark.parametrize("spec", ["a=one; b=two", "x.md", "sub/x.md"])
def test_a_relative_spec_names_the_current_folder_not_one_above_it(monkeypatch, spec):
    """#60: a relative lookup starts in the current folder and never passes through the
    folders above it, so a refused folder above it is not the cause."""
    here = fk.Path.cwd()

    def refused(self, *a, **k):
        raise PermissionError(13, "Permission denied", str(self))

    # the current folder, asked relatively, and the one above it
    refuse = {fk.Path("."), here.parent}
    monkeypatch.setattr(fk.Path, "stat", refused)
    monkeypatch.setattr(fk.os, "access", lambda p, mode, **k: fk.Path(p) not in refuse)
    monkeypatch.setattr(fk.os.path, "isdir", lambda p: True)
    with pytest.raises(PermissionError) as err:
        fk.parse_split(spec)
    assert str(err.value).endswith(f"check that you can search {here}")
    refuse = {fk.Path("sub")}
    with pytest.raises(PermissionError) as below:
        fk.parse_split("sub/x.md")
    assert str(below.value).endswith(f"check that you can search {here / 'sub'}")


def test_the_effective_user_is_asked(monkeypatch):
    """#60: started setuid (real and effective users differ), os.access asked the real one."""
    asked = []
    monkeypatch.setattr(fk.os, "access", lambda p, mode, **k: asked.append(k) or True)
    monkeypatch.setattr(fk.os, "supports_effective_ids", {fk.os.access})
    fk._unsearchable(fk.Path("x.md"))
    assert asked == [{"effective_ids": True}]
    asked.clear()
    monkeypatch.setattr(fk.os, "supports_effective_ids", set())  # Windows
    fk._unsearchable(fk.Path("x.md"))
    assert asked == [{}]


@pytest.mark.parametrize(
    ("spec", "refused", "named"),
    [
        ("../x.md", "..", ".."),
        ("../c/sub/x.md", "../c/sub", "../c/sub"),
    ],
)
def test_a_folder_above_the_current_one_is_named_plainly(
    monkeypatch, tmp_path, spec, refused, named
):
    """#62: ``../x.md`` named ``…/p/c/..``: the right folder, awkward to read."""
    here = tmp_path / "p" / "c"
    (here / "sub").mkdir(parents=True)
    monkeypatch.chdir(here)

    def refused_stat(self, *a, **k):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(fk.Path, "stat", refused_stat)
    monkeypatch.setattr(fk.os, "access", lambda p, mode, **k: fk.Path(p) != fk.Path(refused))
    with pytest.raises(PermissionError) as err:
        fk.parse_split(spec)
    want = fk.Path(os.path.normpath(fk.Path.cwd() / named))
    assert str(err.value).endswith(f"check that you can search {want}")


@pytest.mark.skipif(sys.platform != "win32", reason="a drive-relative path is Windows' own")
def test_a_drive_relative_path_is_named_from_that_drives_current_folder(monkeypatch):
    """#62: ``C:x`` took the rooted branch and named ``C:`` and ``C:x``, relative names."""
    drive = fk.Path.cwd().drive
    monkeypatch.setattr(fk.os, "access", lambda p, mode, **k: True)
    assert fk._unsearchable(fk.Path(f"{drive}x/y.md")).is_absolute()


def test_a_folder_above_an_unnamed_current_one_is_named_as_written(monkeypatch):
    """#63 review: with the current folder unnameable, ``..`` was taken from ``.`` and lost."""

    def unnamed():
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(fk.Path, "cwd", staticmethod(unnamed))
    monkeypatch.setattr(fk.os, "access", lambda p, mode, **k: fk.Path(p) != fk.Path(".."))
    monkeypatch.setattr(fk.os.path, "isdir", lambda p: True)
    assert fk._unsearchable(fk.Path("../x.md")) == fk.Path("..")
