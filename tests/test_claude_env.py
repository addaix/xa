"""Tests for ``xa.claude_env``: the env and permission rules a fresh claude starts with."""

from __future__ import annotations

import os

import pytest

from xa import claude_env as cenv


def _unset(tokens: list[str]) -> list[str]:
    return [b for a, b in zip(tokens, tokens[1:]) if a == "-u"]


def test_session_vars_covers_every_marker_this_live_session_carries() -> None:
    """The tripwire for drift: inside a real session the environment is the oracle.

    ``SESSION_VARS`` is derived from one version of the claude binary, so the
    failure mode is a family it grew later going quietly un-unset.
    """
    uncovered = (
        {k for k in os.environ if k.startswith("CLAUDE")}
        - set(cenv.SESSION_VARS)
        - set(cenv.ACCOUNT_VARS)
    )
    assert not uncovered, (
        f"this session carries {sorted(uncovered)}, which SESSION_VARS does not name. "
        "If they identify the session, add them (see SESSION_VARS for the derivation)."
    )


def test_env_prefix_unsets_markers_this_process_does_not_have() -> None:
    tokens = cenv.env_prefix({"PATH": "/b"}, environ={"PATH": "/b"})
    assert set(cenv.SESSION_VARS) <= set(_unset(tokens))


def test_env_prefix_hands_on_is_sandbox() -> None:
    tokens = cenv.env_prefix({"IS_SANDBOX": "1"}, environ={})
    assert "IS_SANDBOX=1" in tokens and "IS_SANDBOX" not in _unset(tokens)


def test_permission_args_refuses_an_unknown_mode() -> None:
    """Claude would refuse it at startup, invisibly behind tmux; refuse it here."""
    assert cenv.permission_args("default") == ["--permission-mode", "default"]
    with pytest.raises(ValueError):
        cenv.permission_args("someFutureMode")


def test_same_rules_as_crowsnest_while_it_still_has_its_own_copy() -> None:
    """crowsnest is to import these from xa; until it does, the two must not drift."""
    cn = pytest.importorskip("crowsnest.spawn")
    assert set(cenv.SESSION_VARS) >= set(cn.SESSION_VARS)
    assert tuple(cenv.ACCOUNT_VARS) == tuple(cn.ACCOUNT_VARS)
    assert set(cenv.KNOWN_MODES) == set(cn.KNOWN_MODES)


# --------------------------------------------------------------------------- #
# telemetry= (#31)
# --------------------------------------------------------------------------- #


def test_env_prefix_without_telemetry_is_unchanged():
    from xa.claude_env import env_prefix

    args = ({"CLAUDE_CONFIG_DIR": "/h/b"},)
    kw = dict(environ={}, markers=("CLAUDECODE",))
    assert env_prefix(*args, **kw) == env_prefix(*args, telemetry=None, **kw)


def test_telemetry_adds_its_variables_and_never_the_headers():
    from xa.claude_env import OtlpTraces, env_prefix

    t = OtlpTraces(
        "http://127.0.0.1:4318/v1/traces",
        headers={"Authorization": "Basic c2VjcmV0"},
        content=True,
        resource={"fleet.corpus": "g ai", "k": "a,b"},
        export_interval_ms=2000,
    )
    toks = env_prefix({}, environ={}, markers=(), drop=(), telemetry=t)
    joined = " ".join(toks)
    assert "c2VjcmV0" not in joined and "OTEL_EXPORTER_OTLP_HEADERS" not in joined
    assert "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:4318/v1/traces" in toks
    assert "CLAUDE_CODE_ENABLE_TELEMETRY=1" in toks  # stated, not unset as an inherited CLAUDE* name
    assert "OTEL_LOG_TOOL_CONTENT=1" in toks
    assert "OTEL_RESOURCE_ATTRIBUTES=fleet.corpus=g%20ai,k=a%2Cb" in toks
    assert "OTEL_TRACES_EXPORT_INTERVAL=2000" in toks
    assert "c2VjcmV0" not in repr(t)


def test_telemetry_env_with_headers_is_for_process_environments():
    from xa.claude_env import OTLP_HEADERS_VAR, OtlpTraces

    t = OtlpTraces("http://h/v1/traces", headers={"Authorization": "Basic a b"})
    assert t.env()[OTLP_HEADERS_VAR] == "Authorization=Basic%20a%20b"
    assert OTLP_HEADERS_VAR not in t.env(with_headers=False)


@pytest.mark.parametrize("bad", ["not a url", "http://u:p@h/v1/traces"])
def test_telemetry_endpoint_must_be_a_url_without_credentials(bad):
    from xa.claude_env import OtlpTraces

    with pytest.raises(ValueError):
        OtlpTraces(bad)


def test_another_accounts_token_does_not_override_the_home_a_line_names() -> None:
    """#50: a shell holding account A's token runs a line for home B under B, not A."""
    a = {
        "CLAUDE_CONFIG_DIR": "/h/a",
        "CLAUDE_CODE_OAUTH_TOKEN": "tok-a",
        "ANTHROPIC_AUTH_TOKEN": "tok-a2",
    }
    tokens = cenv.account_env_tokens("/h/b", environ=a)
    assert set(cenv.CREDENTIAL_VARS) <= set(_unset(tokens))
    assert not any("tok-a" in t for t in tokens)


def test_a_token_for_the_same_account_is_left_to_the_shell() -> None:
    """#50: the token a person exported for this very account keeps working, unwritten."""
    a = {"CLAUDE_CONFIG_DIR": "/h/a", "CLAUDE_CODE_OAUTH_TOKEN": "tok-a"}
    tokens = cenv.account_env_tokens("/h/a", environ=a)
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in _unset(tokens)
    assert not any("tok-a" in t for t in tokens)


def test_a_pasted_line_leaves_a_token_to_the_person() -> None:
    """#50 review: made from no environment, the line cannot tell whose a token is."""
    tokens = cenv.account_env_tokens("/h/b", environ={}, markers=cenv.PASTE_MARKERS)
    assert not set(cenv.CREDENTIAL_VARS) & set(_unset(tokens))


def test_another_accounts_ant_profile_does_not_follow_a_switch() -> None:
    """#50 review: while ANTHROPIC_PROFILE is set, claude leaves the saved sign-in aside."""
    a = {"CLAUDE_CONFIG_DIR": "/h/a", "ANTHROPIC_PROFILE": "acct-a"}
    tokens = cenv.account_env_tokens("/h/b", environ=a)
    assert "ANTHROPIC_PROFILE" in _unset(tokens)
    assert "ANTHROPIC_PROFILE" not in _unset(cenv.account_env_tokens("/h/a", environ=a))


@pytest.mark.parametrize(
    "name",
    [
        "CLAUDE_CODE_OAUTH_SCOPES",
        "ANTHROPIC_FOUNDRY_AUTH_TOKEN",
        "ANTHROPIC_FOUNDRY_API_KEY",
        "ANTHROPIC_IDENTITY_TOKEN",
        "ANTHROPIC_IDENTITY_TOKEN_FILE",
        "ANTHROPIC_FEDERATION_RULE_ID",
        "ANTHROPIC_AWS_API_KEY",
        "AWS_BEARER_TOKEN_BEDROCK",
        "ANTHROPIC_CUSTOM_HEADERS",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_UNIX_SOCKET",
        "ANTHROPIC_BEDROCK_BASE_URL",
        "ANTHROPIC_BEDROCK_MANTLE_BASE_URL",
        "ANTHROPIC_VERTEX_BASE_URL",
        "ANTHROPIC_FOUNDRY_BASE_URL",
        "ANTHROPIC_FOUNDRY_RESOURCE",
        "ANTHROPIC_AWS_BASE_URL",
        "ANTHROPIC_GOOGLE_CLOUD_BASE_URL",
        "CLAUDE_CODE_USE_GATEWAY",
        "CLAUDE_CODE_USE_BEDROCK",
        "CLAUDE_CODE_USE_MANTLE",
        "CLAUDE_CODE_USE_VERTEX",
        "CLAUDE_CODE_USE_FOUNDRY",
        "CLAUDE_CODE_USE_ANTHROPIC_AWS",
        "CLAUDE_CODE_USE_ANTHROPIC_GOOGLE_CLOUD",
    ],
)
def test_a_name_that_says_whose_a_session_is_goes_on_a_switch_only(name) -> None:
    """#67: unset for another account's home, left to the shell for the same one."""
    a = {"CLAUDE_CONFIG_DIR": "/h/a", name: "value-a"}
    switched = cenv.account_env_tokens("/h/b", environ=a)
    same = cenv.account_env_tokens("/h/a", environ=a)
    assert name in _unset(switched) and name not in _unset(same)
    assert not any("value-a" in t for t in (*switched, *same))
    assert name not in cenv.child_env(a, home="/h/b")
    assert cenv.child_env(a, home="/h/a")[name] == "value-a"


@pytest.mark.parametrize("name", [*cenv.CREDENTIAL_VARS, *cenv.DROPPED_VARS])
@pytest.mark.parametrize("drop", [(), cenv.DROPPED_VARS])
def test_no_credential_is_ever_written_on_a_line(name, drop) -> None:
    """#67: whatever asks for the name, a line may unset it and never gives its value."""
    asked = {"markers": (name,), "credentials": (name,)}
    for more in ({}, asked):
        line = cenv.env_prefix({name: "value-a"}, environ={}, drop=drop, **more)
        assert not any("value-a" in t for t in line)


def test_a_dropped_name_is_unset_unless_it_is_inherited_after_all() -> None:
    """#67: with ``drop=()`` the shell keeps the key it has; by default it goes."""
    env = {"ANTHROPIC_API_KEY": "value-a"}
    assert "ANTHROPIC_API_KEY" in _unset(cenv.env_prefix(env, environ={}))
    assert "ANTHROPIC_API_KEY" not in _unset(cenv.env_prefix(env, environ={}, drop=()))
    assert "ANTHROPIC_API_KEY" in _unset(cenv.env_prefix({}, environ={}, drop=()))


@pytest.mark.parametrize("name", [*cenv.CREDENTIAL_VARS, *cenv.DROPPED_VARS])
def test_a_credential_named_in_drop_is_unset(name) -> None:
    """#67: ``drop`` means the shell's own copy goes too, whichever list names it."""
    assert name in _unset(cenv.env_prefix({name: "value-a"}, environ={}, drop=(name,)))


def test_what_the_tmux_launcher_gives_its_session_does_not_reach_another() -> None:
    """#65: the names a live ``claude --worktree --tmux`` session had, all of them."""
    given = {
        "CLAUDE_CODE_TMUX_PREFIX": "C-b",
        "CLAUDE_CODE_TMUX_PREFIX_CONFLICTS": "1",
        "CLAUDE_CODE_TMUX_SESSION": "w",
    }
    assert cenv.child_env({**given, "PATH": "/bin"}) == {"PATH": "/bin"}
    # a tmux server keeps them for its later panes, whatever this process has
    assert set(given) <= set(_unset(cenv.account_env_tokens("/h/b", environ={})))


@pytest.mark.parametrize(
    "home, environ, held",
    [
        ("~/.claude", {"CLAUDE_CODE_OAUTH_TOKEN": "t"}, []),  # no home set: the default
        ("/h/b", {"CLAUDE_CODE_OAUTH_TOKEN": "t"}, ["CLAUDE_CODE_OAUTH_TOKEN"]),
        ("/h/b", {"CLAUDE_CODE_OAUTH_TOKEN": ""}, []),
        ("/h/a", {"CLAUDE_CONFIG_DIR": "/h/x/../a/", "ANTHROPIC_PROFILE": "p"}, []),
        ("/h/b", {"CLAUDE_CONFIG_DIR": "~no-such-user-here/c"}, []),  # nothing to compare
        (
            "/h/b",
            {"CLAUDE_CONFIG_DIR": "~no-such-user-here/c", "ANTHROPIC_PROFILE": "p"},
            ["ANTHROPIC_PROFILE"],
        ),
    ],
)
def test_credentials_are_foreign_only_to_another_home(home, environ, held) -> None:
    assert cenv.foreign_credentials(home, environ=environ) == held


def test_every_foreign_credential_is_named() -> None:
    environ = {k: "t" for k in cenv.CREDENTIAL_VARS}
    names = cenv.foreign_credentials("/h/b", environ=environ)
    assert names == list(cenv.CREDENTIAL_VARS) and len(names) > 1
