"""Usage-limit refusals that Claude Code sessions have already received.

The usage endpoint lags the limit Anthropic enforces, and polling it is
budgeted, so the active account can read under the threshold for minutes
after every session on it stopped. Measured 10-22: hello@ (a Team seat) read
98% from 21:01 to 21:08 ET while every session had been refused since 21:03,
and the engine switched only when the reading reached 100% at 21:09.

Claude Code writes each refusal into its session transcript as a synthetic
assistant message carrying ``apiError: "usage_limit_reached"`` and the
refusing window (``rateLimitType`` and ``resetsAt``). That is the first and
exact evidence that the live account is out, so the engine reads it next to
the usage poll.

The same transcripts record every other refusal too. A refusal that is about
the login itself (not a limit, not the network) and shows up in several
sessions right after the login changed means the switch stopped the fleet:
``recent_session_stops`` reads those for the engine's stall watch.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from claude_swap import paths

# Only refusals this recent describe the live account now; older ones belong
# to a window that has since been switched away from or reset.
LOOKBACK_S = 600.0

# A stopped session writes almost nothing after its refusal, so the tail of a
# recently written transcript always holds it. Bounded so one huge transcript
# cannot stall a tick.
TAIL_BYTES = 128 * 1024

# Directories under a project that never hold session transcripts; tool
# output alone is about half of all directories.
_SKIP_DIRS = frozenset({"tool-results", "memory"})

# Cheap prefilter before parsing a line as JSON.
_MARKERS = ("usage_limit_reached", "isApiErrorMessage")

# The visible text of a refusal, for transcripts without the structured field.
_LIMIT_TEXT = re.compile(r"hit your [\w ]{0,40}limit", re.IGNORECASE)

# How far back a stop still belongs to the login change being watched.
STOP_LOOKBACK_S = 900.0

_STOP_MARKERS = ("isApiErrorMessage",)

# Refusal classes that say nothing about the login: limits are the switch
# engine's own trigger and server errors are the network's.
_NOT_LOGIN_ERRORS = frozenset({"rate_limit", "server_error"})

# Enough of a refusal's text to recognise it in a log line or an alert.
_STOP_TEXT_CHARS = 160


@dataclass(frozen=True)
class LimitHit:
    """One refusal: when it happened and which window refused it."""

    at: float
    resets_at: float | None
    limit_type: str | None
    path: str


@dataclass(frozen=True)
class SessionStop:
    """One refusal that is neither a usage limit nor a server error."""

    at: float
    kind: str
    text: str
    path: str

    @property
    def session(self) -> str:
        """The session it stopped; a subagent counts as its parent session."""
        path = Path(self.path)
        if path.parent.name == "subagents":
            return str(path.parent.parent)
        return str(path.with_suffix(""))


def projects_dir() -> Path:
    """Where Claude Code keeps session transcripts for the default profile."""
    return paths.get_claude_config_home() / "projects"


def recent_limit_hits(
    since: float, now: float, root: Path | None = None
) -> list[LimitHit]:
    """Every refusal recorded at or after ``since`` (epoch seconds)."""
    root = projects_dir() if root is None else root
    since = max(since, now - LOOKBACK_S)
    hits: list[LimitHit] = []
    for path in _recent_transcripts(root, since):
        hits.extend(_hits_in(path, since))
    return hits


def recent_session_stops(
    since: float, now: float, root: Path | None = None
) -> list[SessionStop]:
    """Every login-related refusal recorded at or after ``since``.

    Measured 12-08: Claude Code 2.1.339 began refusing to send from a session
    whose login had changed (``apiError: "stored_login_refused"``). Each
    switch stopped 2 to 18 sessions within two minutes, 84 stops in 20 hours,
    and nothing reported it.
    """
    root = projects_dir() if root is None else root
    since = max(since, now - STOP_LOOKBACK_S)
    stops: list[SessionStop] = []
    for path in _recent_transcripts(root, since):
        for line in _tail_lines(path, _STOP_MARKERS):
            stop = _parse_stop(line, str(path))
            if stop is not None and stop.at >= since:
                stops.append(stop)
    return stops


def _recent_transcripts(root: Path, since: float) -> list[Path]:
    found: list[Path] = []
    pending = [str(root)]
    while pending:
        try:
            entries = list(os.scandir(pending.pop()))
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in _SKIP_DIRS:
                        pending.append(entry.path)
                elif (
                    entry.name.endswith(".jsonl")
                    and entry.stat().st_mtime >= since
                ):
                    found.append(Path(entry.path))
            except OSError:
                continue
    return found


def _tail_lines(path: Path, markers: tuple[str, ...]) -> list[str]:
    """Lines in the tail of a transcript that carry any of ``markers``."""
    try:
        with path.open("rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            start = max(0, size - TAIL_BYTES)
            fh.seek(start)
            data = fh.read()
    except OSError:
        return []
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]  # the first line is cut mid-record
    found: list[str] = []
    for raw in lines:
        line = raw.decode("utf-8", errors="replace")
        if any(marker in line for marker in markers):
            found.append(line)
    return found


def _hits_in(path: Path, since: float) -> list[LimitHit]:
    hits: list[LimitHit] = []
    for line in _tail_lines(path, _MARKERS):
        hit = _parse_hit(line, str(path))
        if hit is not None and hit.at >= since:
            hits.append(hit)
    return hits


def _parse_stop(line: str, path: str) -> SessionStop | None:
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict) or record.get("isApiErrorMessage") is not True:
        return None
    api_error = record.get("apiError")
    error = record.get("error")
    if api_error == "usage_limit_reached" or error in _NOT_LOGIN_ERRORS:
        return None
    kind = api_error if isinstance(api_error, str) and api_error else error
    if not isinstance(kind, str) or not kind:
        return None
    at = _epoch(record.get("timestamp"))
    if at is None:
        return None
    text = " ".join(_text(record).split())
    return SessionStop(at=at, kind=kind, text=text[:_STOP_TEXT_CHARS], path=path)


def _parse_hit(line: str, path: str) -> LimitHit | None:
    try:
        record = json.loads(line)
    except ValueError:
        return None
    if not isinstance(record, dict):
        return None
    if record.get("apiError") != "usage_limit_reached" and not (
        record.get("isApiErrorMessage") is True and _LIMIT_TEXT.search(_text(record))
    ):
        return None
    at = _epoch(record.get("timestamp"))
    if at is None:
        return None
    info = (record.get("apiErrorParams") or {}).get("rate_limit_info")
    if not isinstance(info, dict):
        info = record.get("quotaLimits")
    if not isinstance(info, dict):
        info = {}
    resets_at = info.get("resetsAt")
    limit_type = info.get("rateLimitType")
    return LimitHit(
        at=at,
        resets_at=float(resets_at) if isinstance(resets_at, (int, float)) else None,
        limit_type=limit_type if isinstance(limit_type, str) else None,
        path=path,
    )


def _text(record: dict) -> str:
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(
            part.get("text", "")
            for part in content
            if isinstance(part, dict) and isinstance(part.get("text"), str)
        )
    return ""


def _epoch(value: object) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None
