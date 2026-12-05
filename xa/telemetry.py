"""Named telemetry profiles: where a session's OTLP trace export goes, and where its credentials live.

A profile is a ``[telemetry.<name>]`` table of ``~/.config/xa/config.toml``; ``xa spawn
--telemetry <name>`` (and ``resume``) turns it into an :class:`xa.claude_env.OtlpTraces`.

.. code-block:: toml

    [telemetry.lab]
    endpoint = "https://otel.example.com/v1/traces"
    headers_file = "~/.config/xa/lab.keys"       # KEY=VALUE lines, mode 600, yours
    export_interval_ms = 5000
    content = false                              # prompts and tool output stay out
    [telemetry.lab.resource]
    team = "fleet"
    [telemetry.lab.headers]                      # header name = template over the file's keys
    Authorization = "Bearer ${LAB_TOKEN}"

**Credentials never leave their file.** The config holds key *names* only; the values are
read from ``headers_file`` at the moment a pane starts, by the pane's
own shell (``_xa_h="$(xa telemetry-headers lab)" && export OTEL_EXPORTER_OTLP_HEADERS="$_xa_h"``). So the
tmux command line, ``ps``, the archive and the logs carry the expression, never the value,
and xa writes no file of its own. A missing key is an error that names the key.
"""

from __future__ import annotations

import os
import re
import shlex
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from xa.claude_env import OTLP_HEADERS_VAR, OtlpTraces

_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
_KNOWN = {
    "endpoint",
    "protocol",
    "content",
    "resource",
    "export_interval_ms",
    "headers_file",
    "headers",
}


def read_keys_file(path: Path) -> dict[str, str]:
    """The ``KEY=VALUE`` lines of a keys file (``export`` prefix, quotes and whole-line ``#`` comments tolerated).

    >>> import tempfile
    >>> p = Path(tempfile.mkdtemp()) / 'k'
    >>> _ = p.write_text('# c\\nexport A="1"\\nB=two\\n')
    >>> read_keys_file(p)
    {'A': '1', 'B': 'two'}
    """
    out: dict[str, str] = {}
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.removeprefix("export ").partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        out[key.strip()] = value
    return out


@dataclass(frozen=True)
class TelemetryProfile:
    """One named export target: its non-secret settings plus *where* its headers come from."""

    name: str
    endpoint: str
    protocol: str = "http/protobuf"
    content: bool = False
    resource: Mapping[str, str] = field(default_factory=dict)
    export_interval_ms: Optional[int] = None
    headers_file: Optional[Path] = None
    headers: Mapping[str, str] = field(
        default_factory=dict
    )  # name -> "${KEY}" template

    def traces(self) -> OtlpTraces:
        """The :class:`OtlpTraces` for the command line: no headers, so no secret."""
        return OtlpTraces(
            endpoint=self.endpoint,
            protocol=self.protocol,
            content=self.content,
            resource=self.resource,
            export_interval_ms=self.export_interval_ms,
        )

    def resolve_headers(self) -> dict:
        """``{header: value}`` with each ``${KEY}`` read from ``headers_file``.

        The keys file is the only source: a pane's environment is the tmux server's, not
        the caller's, so an environment fallback would pass here and fail there.
        Raises ``ValueError`` naming the missing key (never a value).
        """
        keys: dict[str, str] = {}
        if self.headers_file is not None:
            try:
                keys = read_keys_file(self.headers_file)
            except OSError as e:
                raise ValueError(
                    f"telemetry profile {self.name!r}: cannot read headers_file "
                    f"{str(self.headers_file)!r}: {e.strerror}"
                ) from None

        def sub(m: re.Match) -> str:
            key = m.group(1)
            if key in keys:
                return keys[key]
            raise ValueError(
                f"telemetry profile {self.name!r}: key {key!r} is not in headers_file"
            )

        return {h: _REF.sub(sub, tpl) for h, tpl in self.headers.items()}

    def headers_env_value(self) -> str:
        """The value of ``OTEL_EXPORTER_OTLP_HEADERS`` (empty when the profile has no headers)."""
        headers = self.resolve_headers()
        if not headers:
            return ""
        return OtlpTraces(self.endpoint, headers=headers).env()[OTLP_HEADERS_VAR]

    def shell_export(self, *, xa_command: Optional[list[str]] = None) -> str:
        """The shell fragment that exports the headers in the pane, or ``''`` without headers.

        It holds a command substitution, never the value.

        >>> p = TelemetryProfile('lab', 'http://h/v1/traces', headers={'A': '${K}'})
        >>> export = p.shell_export(xa_command=['xa'])
        >>> export.startswith('_xa_h="$(XA_CONFIG='), 'telemetry-headers lab' in export
        (True, True)
        """
        if not self.headers:
            return ""
        from xa import config

        cmd = xa_command or [sys.executable, "-m", "xa"]
        # the pane's shell has the tmux server's environment: name the config explicitly
        where = f"XA_CONFIG={shlex.quote(str(config.default_config_path().resolve()))} "
        inner = " ".join(shlex.quote(a) for a in (*cmd, "telemetry-headers", self.name))
        # a bare assignment keeps the substitution's exit status (``export X=$(..)`` hides it),
        # so a pane that cannot read its keys stops before claude runs without them
        return f'_xa_h="$({where}{inner})" && export {OTLP_HEADERS_VAR}="$_xa_h" && unset _xa_h'


def profile_from_table(name: str, raw: Mapping) -> TelemetryProfile:
    """Build a profile from its ``[telemetry.<name>]`` table; unknown keys are an error (typos)."""
    if not _NAME.fullmatch(name):
        raise ValueError(
            f"telemetry profile name {name!r} must match [A-Za-z0-9_][A-Za-z0-9_.-]*"
        )
    unknown = set(raw) - _KNOWN
    if unknown:
        raise ValueError(
            f"[telemetry.{name}]: unknown key(s) {sorted(unknown)}; known: {sorted(_KNOWN)}"
        )
    if "endpoint" not in raw:
        raise ValueError(f"[telemetry.{name}] missing required key 'endpoint'")
    headers_file = raw.get("headers_file")
    interval = raw.get("export_interval_ms")
    return TelemetryProfile(
        name=name,
        endpoint=raw["endpoint"],
        protocol=raw.get("protocol", "http/protobuf"),
        content=bool(raw.get("content", False)),
        resource={str(k): str(v) for k, v in (raw.get("resource") or {}).items()},
        export_interval_ms=int(interval) if interval is not None else None,
        headers_file=Path(
            os.path.expanduser(os.path.expandvars(headers_file))
        ).resolve()
        if headers_file
        else None,
        headers={str(k): str(v) for k, v in (raw.get("headers") or {}).items()},
    )


def load_telemetry_profiles(path: Optional[Path] = None) -> dict[str, TelemetryProfile]:
    """Every ``[telemetry.*]`` profile of the config file (empty when there is none)."""
    from xa import config

    raw = config._read_toml(path or config.default_config_path()).get("telemetry") or {}
    return {n: profile_from_table(n, t) for n, t in raw.items()}


def get_telemetry_profile(name: str, path: Optional[Path] = None) -> TelemetryProfile:
    """The profile called ``name``; an unknown name lists the known ones. Headers are checked now.

    Resolving them here means a missing key fails the ``xa spawn`` that asked, in the
    caller's terminal, rather than silently in a pane that exits on start.
    """
    profiles = load_telemetry_profiles(path)
    if name not in profiles:
        known = ", ".join(sorted(profiles)) or "none defined"
        raise ValueError(
            f"unknown telemetry profile {name!r} (known: {known}); "
            f"define [telemetry.{name}] in the xa config"
        )
    profile = profiles[name]
    profile.resolve_headers()
    return profile
