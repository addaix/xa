"""SSH-backed host.

Mirrors the cc-sessions transport pattern: pull the remote's
``~/.claude/`` tree into a local cache via ``rsync -az --delete -e ssh``,
then read the cache with the same ``claude_fs`` code paths we use for
local discovery. Actions (``spawn`` / ``resume`` / ``kill`` / tmux queries)
dispatch to the remote via ``ssh <host> <cmd>``.

No Python SSH library is pulled in: we shell out to the system ``ssh`` /
``rsync`` binaries, which means the user's ``~/.ssh/config``, agent, and
host keys Just Work. Install overhead: zero.
"""

from __future__ import annotations

import json
import re
import shlex
import subprocess
import time
from dataclasses import replace
from pathlib import Path
from typing import Iterator, Optional, Sequence

from xa import claude_cli as ccli
from xa import claude_env as cenv
from xa import claude_fs as cfs
from xa import tmux as tm


#: Written into the cache dir after a successful sync; staleness reads its mtime.
SYNC_MARKER = ".xa-synced-at"

DEFAULT_CACHE_DIR = Path.home() / ".cache" / "xa" / "remotes"


#: Runs its arguments with ``CLAUDE_CONFIG_DIR`` as given, or unset when it is the default
#: home, by whatever path leads to it.
_EXEC_UNDER_HOME = (
    f'{{ [ "${cenv.HOME_ENV_VAR}" = "$HOME/.claude" ] || '
    f'[ "${cenv.HOME_ENV_VAR}" -ef "$HOME/.claude" ]; }} 2>/dev/null '
    f'&& unset {cenv.HOME_ENV_VAR}; exec "$@"'
)


#: Ends the claude of one session: ``$1`` is its account's home, ``$2`` the pid and ``$3`` the
#: session id. The record that claude keeps there must still name that session, and be the
#: record of the process that has the pid now: by when it started (as ``/proc``, or ``ps`` on
#: a Mac, says it), or by its name when the record does not say when. It is asked to stop
#: (TERM), as a local kill does: the script does not wait until it has.
_KILL_SESSION = """
refuse() { echo "$1" >&2; exit 3; };
record="$1/sessions/$2.json";
says() { grep -Eq "$1" "$record"; };
[ -f "$record" ] || refuse "the process $2 has ended";
says '"sessionId": *"'"$3"'"' || refuse "the record of the process $2 does not name this session";
kill -0 "$2" 2>/dev/null || ps -p "$2" >/dev/null 2>&1 || refuse "the process $2 has ended";
if says '"procStart": *[^ n]'; then
same=;
for start in
"$(sed "s/.*) //" "/proc/$2/stat" 2>/dev/null | cut -d " " -f 20)"
"$(LC_ALL=C ps -p "$2" -o lstart= 2>/dev/null | sed "s/ *$//")"
"$(LC_ALL=C TZ=UTC ps -p "$2" -o lstart= 2>/dev/null | sed "s/ *$//")";
do [ -n "$start" ] && says '"procStart": *"?'"$start"'(["},]|$)' && same=1; done;
[ "$same" ] || refuse "nothing shows that the process $2 is still the recorded one";
else
name="$(ps -p "$2" -o comm= 2>/dev/null)";
case "${name##*/}" in claude|claude.exe) ;;
*) refuse "nothing shows that the process $2 is still a claude";; esac;
fi;
kill "$2"
""".strip().replace("\n", " ")
#: What that script exits with when it ended nothing.
_REFUSED = 3


def _quoted(value: str, *, what: str) -> str:
    """``value`` as one word for the login shell of a remote machine, whichever that is:
    fish reads a backslash between quotes in its own way, so there may be none."""
    if "\\" in value:
        raise ValueError(f"{what} with a backslash cannot be sent over ssh: {value!r}")
    return shlex.quote(value)


def _started(eph: dict) -> float:
    """When the claude of the record ``eph`` started; 0 when that is not said."""
    at = eph.get("startedAt")
    return at if isinstance(at, (int, float)) else 0


def _remote_path(path: str, *, what: str) -> str:
    """The folder ``path`` as one word of a remote command. It is a whole path, or starts
    with ``~``, the ``HOME`` there: any other would depend on where the command runs.

    >>> _remote_path('~/.claude/', what='x'), _remote_path('/h/my home', what='x')
    ('"$HOME"/.claude', "'/h/my home'")
    >>> _remote_path('.claude', what='remote_claude_home')
    Traceback (most recent call last):
    ...
    ValueError: remote_claude_home must be a whole path or start with ~/, not '.claude'
    """
    head, _, rest = path.partition("/")
    rest = rest.strip("/")
    if head == "~":
        return f'"$HOME"/{_quoted(rest, what=what)}' if rest else '"$HOME"'
    if head or not path:
        raise ValueError(f"{what} must be a whole path or start with ~/, not {path!r}")
    return _quoted(f"/{rest}", what=what)


class SSHHost:
    """Transcripts via rsync; actions via ssh exec.

    Parameters
    ----------
    name:
        Logical name used in ``Session.host`` and elsewhere.
    host:
        SSH hostname / alias. Matches cc-sessions: either an
        ``~/.ssh/config`` alias (``devbox``) or a raw host (``1.2.3.4``).
    user:
        Optional SSH user for raw hosts.
    remote_claude_home:
        The remote account's home: where :meth:`sync` reads, and what the
        sessions started there run under. Defaults to ``~/.claude`` which
        resolves relative to the SSH user's home on the remote side. To
        start sessions, a whole path or one that starts with ``~/``.
    cache_dir:
        Where to stage the rsync'd tree locally.
    stale_threshold_sec:
        Re-sync when the cached copy is older than this. ``0`` means
        always sync.
    """

    kind = "ssh"

    def __init__(
        self,
        name: str,
        *,
        host: str,
        user: Optional[str] = None,
        remote_claude_home: str = "~/.claude",
        cache_dir: Path = DEFAULT_CACHE_DIR,
        stale_threshold_sec: int = 3600,
        claude_bin: str = ccli.DEFAULT_CLAUDE_BIN,
        tmux_bin: str = tm.DEFAULT_TMUX_BIN,
        ssh_bin: str = "ssh",
        rsync_bin: str = "rsync",
    ) -> None:
        self.name = name
        self.host = host
        self.user = user
        self.remote_claude_home = remote_claude_home
        self.cache_dir = Path(cache_dir) / name
        self.stale_threshold_sec = stale_threshold_sec
        self.claude_bin = claude_bin
        self.tmux_bin = tmux_bin
        self.ssh_bin = ssh_bin
        self.rsync_bin = rsync_bin

    # ------------------------------------------------------------------ #
    # internal helpers
    # ------------------------------------------------------------------ #

    @property
    def _target(self) -> str:
        """``user@host`` or ``host`` for the rsync/ssh source spec."""
        return f"{self.user}@{self.host}" if self.user else self.host

    def _remote_path(self, rel: str) -> str:
        """Build a remote path spec for ``rsync``/``ssh``."""
        return f"{self._target}:{self.remote_claude_home}/{rel}"

    def _rsync_cmd(self, rel_src: str, dest: Path) -> list[str]:
        """Build the rsync argv for a directory pull.

        The trailing slash on the source is significant — it copies
        *contents*, not the directory itself, matching cc-sessions'
        convention.
        """
        return [
            self.rsync_bin,
            "-a",
            "-z",
            "--delete",
            "-e",
            self.ssh_bin,
            f"{self._remote_path(rel_src)}/",
            f"{dest}/",
        ]

    def _ssh_cmd(self, remote_cmd: str) -> list[str]:
        return [self.ssh_bin, self._target, remote_cmd]

    @property
    def _sync_marker(self) -> Path:
        """The file whose mtime says when the last *successful* sync finished.

        Not the mirror's ``projects/`` mtime: ``rsync -a`` copies the remote directory's
        mtime onto it, so that one can be days old on a mirror synced a minute ago.
        """
        return self.cache_dir / SYNC_MARKER

    def _is_stale(self) -> bool:
        """True when no successful sync is recorded within ``stale_threshold_sec``."""
        if self.stale_threshold_sec <= 0:
            return True
        try:
            age = time.time() - self._sync_marker.stat().st_mtime
        except OSError:
            return True
        return age > self.stale_threshold_sec

    def _run(
        self, argv: list[str], *, timeout: float = 60.0
    ) -> subprocess.CompletedProcess:
        return subprocess.run(
            argv, capture_output=True, text=True, timeout=timeout, check=False
        )

    # ------------------------------------------------------------------ #
    # sync
    # ------------------------------------------------------------------ #

    def sync(self, *, force: bool = False) -> None:
        """Pull ``<remote_claude_home>/projects/`` and ``/sessions/`` into the cache.

        Non-existent remote directories are tolerated (rsync returns 23).
        """
        projects_dest = self.cache_dir / "projects"
        sessions_dest = self.cache_dir / "sessions"
        if not force and not self._is_stale():
            return

        projects_dest.mkdir(parents=True, exist_ok=True)
        sessions_dest.mkdir(parents=True, exist_ok=True)

        # Best-effort — don't blow up when the remote tree is partly empty.
        ok = True
        self._last_sync_error = None
        for rel, dest in [("projects", projects_dest), ("sessions", sessions_dest)]:
            try:
                result = self._run(self._rsync_cmd(rel, dest), timeout=120.0)
                # rsync exit 23 = "partial transfer due to vanished files" —
                # happens on active trees, tolerable.
                if result.returncode not in (0, 23):
                    # Don't silence completely — attach for debugging.
                    self._last_sync_error = result.stderr.strip()
                    ok = False
            except (FileNotFoundError, subprocess.TimeoutExpired) as e:
                self._last_sync_error = str(e)
                ok = False
        if ok:
            self._sync_marker.touch()

    # ------------------------------------------------------------------ #
    # remote queries
    # ------------------------------------------------------------------ #

    def _remote_tmux_list(self) -> list[tm.TmuxSession]:
        """Run ``tmux list-sessions`` over SSH and parse the output."""
        fmt = (
            "#{session_name}|#{session_created}|#{session_activity}|#{session_attached}"
        )
        cmd = f"{shlex.quote(self.tmux_bin)} list-sessions -F {shlex.quote(fmt)}"
        try:
            result = self._run(self._ssh_cmd(cmd))
        except (FileNotFoundError, subprocess.TimeoutExpired):
            return []
        if result.returncode != 0:
            return []
        rows: list[tm.TmuxSession] = []
        for line in result.stdout.splitlines():
            parts = line.split("|")
            if len(parts) < 4:
                continue
            name, created, activity, attached = parts
            try:
                rows.append(
                    tm.TmuxSession(
                        name=name,
                        created=int(created),
                        activity=int(activity),
                        attached=attached == "1",
                    )
                )
            except ValueError:
                continue
        return rows

    # ------------------------------------------------------------------ #
    # discovery
    # ------------------------------------------------------------------ #

    def iter_sessions(
        self,
        *,
        project_slug: Optional[str] = None,
        include_live: bool = True,
    ) -> Iterator["Session"]:  # noqa: F821
        from xa.sessions import Session, _session_from_transcript_meta

        self.sync()

        cached_home = self.cache_dir

        live_by_cs_id: dict[str, dict] = {}
        live_tmux_rows: list[tm.TmuxSession] = []
        if include_live:
            for eph in cfs.iter_ephemeral_sessions(claude_home=cached_home):
                cs = eph.get("sessionId")
                # a claude that crashed leaves its record: the later start is the live one
                if cs and _started(eph) >= _started(live_by_cs_id.get(cs, {})):
                    live_by_cs_id[cs] = eph
            live_tmux_rows = self._remote_tmux_list()

        tmux_names = {row.name for row in live_tmux_rows}

        def _tmux_name(eph: dict) -> Optional[str]:
            """The tmux session that ``eph``'s claude recorded it runs in, if the machine
            still has one of that name. An older claude records none, and then none is
            named: another session's would be a guess."""
            ref = eph.get("tmux")
            name = ref.rpartition(":")[0] if isinstance(ref, str) else ""
            return name if name in tmux_names else None

        emitted: set[str] = set()
        for path in cfs.iter_transcript_files(
            claude_home=cached_home, project_slug=project_slug
        ):
            meta = cfs.transcript_metadata(path)
            base = _session_from_transcript_meta(meta, host=self.name)
            cs_id = base.claude_session_id
            if cs_id and cs_id in live_by_cs_id:
                eph = live_by_cs_id[cs_id]
                bridge = eph.get("bridgeSessionId")
                yield replace(
                    base,
                    state="live",
                    live_pid=eph.get("pid")
                    if isinstance(eph.get("pid"), int)
                    else None,
                    tmux_name=_tmux_name(eph),
                    bridge_session_id=bridge,
                    url=f"{ccli.CLAUDE_WEB_BASE}/{bridge}" if bridge else None,
                    url_source="session_file" if bridge else None,
                )
                emitted.add(cs_id)
            else:
                yield base

        for cs_id, eph in live_by_cs_id.items():
            if cs_id in emitted:
                continue
            bridge = eph.get("bridgeSessionId")
            cwd = eph.get("cwd")
            yield Session(
                id=cs_id,
                claude_session_id=cs_id,
                bridge_session_id=bridge,
                host=self.name,
                cwd=cwd,
                project_slug=cfs.encode_project_slug(cwd) if cwd else "",
                state="live",
                live_pid=eph.get("pid") if isinstance(eph.get("pid"), int) else None,
                tmux_name=_tmux_name(eph),
                name=None,
                summary=None,
                first_user_message=None,
                turn_count=0,
                forked_from=None,
                created=(
                    eph.get("startedAt") / 1000
                    if isinstance(eph.get("startedAt"), (int, float))
                    else None
                ),
                modified=None,
                url=f"{ccli.CLAUDE_WEB_BASE}/{bridge}" if bridge else None,
                url_source="session_file" if bridge else None,
                transcript_path=None,
            )

    # ------------------------------------------------------------------ #
    # actions (SSH-dispatched)
    # ------------------------------------------------------------------ #

    def _start(self, name: str, *, cwd: str, claude_args: Sequence[str] = ()) -> None:
        """Run claude in ``cwd``, in a new tmux session of the remote machine, under
        ``remote_claude_home``'s account.

        What the session starts with is stated, whatever the environment of the tmux
        server there: ``HOME`` is the login's, the account's home is
        ``remote_claude_home``, and every session marker and credential variable is unset
        (:mod:`xa.claude_env`), so claude has that home's own sign-in. The default
        home is reached by leaving ``CLAUDE_CONFIG_DIR`` unset, which only the remote side
        can decide.
        """
        if not re.match(r"^[A-Za-z0-9_.-]{1,48}$", name):
            raise ValueError("invalid tmux session name")
        unset = cenv.env_prefix(
            {},
            environ={},
            markers=(*cenv.SESSION_VARS, cenv.XA_HOME_VAR),
            credentials=cenv.CREDENTIAL_VARS,
        )
        home = _remote_path(self.remote_claude_home, what="remote_claude_home")
        claude = " ".join(
            _quoted(arg, what="an argument") for arg in (self.claude_bin, *claude_args)
        )
        line = (
            f"cd {_remote_path(cwd, what='cwd')} && exec {shlex.join(unset)} "
            f"{cenv.HOME_ENV_VAR}={home} sh -c {shlex.quote(_EXEC_UNDER_HOME)} sh {claude}"
        )
        # run by the shell tmux gives its panes, which it names in SHELL: one set in the
        # person's tmux.conf may be what knows where claude is
        remote_cmd = (
            f"{shlex.quote(self.tmux_bin)} new-session -d -s {shlex.quote(name)} "
            f'env HOME="$HOME" sh -c \'exec "$SHELL" -c "$1"\' sh {shlex.quote(line)}'
        )
        try:
            result = self._run(self._ssh_cmd(remote_cmd))
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(
                f"no answer in {e.timeout:g} s; the session may or may not have started"
            ) from None
        except OSError as e:
            raise RuntimeError(str(e)) from None
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip())

    def _claude_args(self, *, resume_id: Optional[str] = None, **opts) -> list[str]:
        """What claude is given, of the options of a start that it can be told."""
        told = ("model", "effort", "permission_mode", "allow_bypass")
        argv, _ = ccli._claude_argv(
            self.claude_bin,
            supported=ccli.ALL_FLAGS,
            resume_id=resume_id,
            no_remote_control=opts.get("auto_remote_control") is False,
            **{k: opts[k] for k in told if k in opts},
        )
        return argv[1:]

    def spawn(self, name: str, *, cwd: str, **opts) -> ccli.SpawnResult:
        """Start ``claude`` in ``cwd``, in a tmux session called ``name``, over SSH
        (:meth:`_start`).

        URL detection is left to the caller's next :meth:`sync` + listing —
        we don't round-trip waiting for the bridge URL here (that would
        hold an SSH connection open for up to 2 minutes).

        ``model``, ``effort``, ``permission_mode``, ``allow_bypass`` and
        ``auto_remote_control=False`` go to that claude, which must know the flags
        they need.
        """
        args = self._claude_args(**opts)
        try:
            self._start(name, cwd=cwd, claude_args=args)
        except RuntimeError as e:
            raise RuntimeError(f"ssh spawn failed: {e}") from None
        return ccli.SpawnResult(
            name=name,
            cwd=cwd,
            claude_pid=None,
            claude_session_id=None,
            bridge_session_id=None,
            url=None,
            url_source=None,
            warning="SSH spawn initiated — run `xa sync` then `xa list` to see the URL.",
        )

    def resume(self, claude_session_id: str, *, cwd: str, **opts) -> ccli.SpawnResult:
        """Resume a session there, with the options of :meth:`spawn`."""
        name = opts.get("name") or f"resumed-{claude_session_id[:8]}"
        args = self._claude_args(resume_id=claude_session_id, **opts)
        try:
            self._start(name, cwd=cwd, claude_args=args)
        except RuntimeError as e:
            raise RuntimeError(f"ssh resume failed: {e}") from None
        return ccli.SpawnResult(
            name=name,
            cwd=cwd,
            claude_pid=None,
            claude_session_id=claude_session_id,
            bridge_session_id=None,
            url=None,
            url_source=None,
            warning="SSH resume initiated — run `xa sync` then `xa list` to see the URL.",
        )

    def kill(self, name: str) -> None:
        if not re.match(r"^[A-Za-z0-9_.-]{1,48}$", name):
            raise ValueError("invalid tmux session name")
        remote_cmd = (
            f"{shlex.quote(self.tmux_bin)} kill-session -t {tm.quoted_target(name)}"
        )
        result = self._run(self._ssh_cmd(remote_cmd))
        if result.returncode != 0:
            raise RuntimeError(f"ssh kill failed: {result.stderr.strip()}")

    def kill_session(self, session: "Session") -> str:  # noqa: F821
        """End the claude of ``session`` and nothing else: a tmux pane that ran only it
        closes, one where a person started it in their shell stays.

        The listing comes from a copy that may be an hour old, so the machine is asked
        first whether the pid is still that session's claude. If not, nothing is ended and
        ``RuntimeError`` says why. That claude is asked to stop; this does not wait for it.
        """
        pid, sid = session.live_pid, session.id
        if not (
            isinstance(pid, int) and pid > 1 and re.fullmatch(r"[0-9A-Za-z-]+", sid)
        ):
            raise ValueError("the session's record names no process that can be ended")
        home = _remote_path(self.remote_claude_home, what="remote_claude_home")
        script = _quoted(_KILL_SESSION, what="the script")
        try:
            result = self._run(self._ssh_cmd(f"sh -c {script} sh {home} {pid} {sid}"))
        except subprocess.TimeoutExpired as e:
            raise RuntimeError(
                f"ssh kill on {self.name}: no answer in {e.timeout:g} s; "
                "the session may or may not have ended"
            ) from None
        except OSError as e:
            raise RuntimeError(f"ssh kill on {self.name} failed: {e}") from None
        why = result.stderr.strip() or f"exit {result.returncode}"
        if result.returncode == _REFUSED:
            raise RuntimeError(
                f"nothing was ended on {self.name}: {why} "
                "(`xa sync --force` reads its sessions again)"
            )
        if result.returncode != 0:
            raise RuntimeError(f"ssh kill on {self.name} failed: {why}")
        return f"{self.name} pid:{pid}"

    def capture_pane(self, name: str, *, lines: int = 200) -> str:
        if not re.match(r"^[A-Za-z0-9_.-]{1,48}$", name):
            raise ValueError("invalid tmux session name")
        remote_cmd = (
            f"{shlex.quote(self.tmux_bin)} capture-pane -t "
            f"{tm.quoted_target(name)} -p -S -{int(lines)}"
        )
        result = self._run(self._ssh_cmd(remote_cmd))
        return result.stdout if result.returncode == 0 else ""
