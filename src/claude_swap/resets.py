"""Read-only banked resets. Missing inventory is unknown, [] is a measured zero.

Only the kind, remaining quantity, expiry and pause state leave these parsers.
A grant can restore multiple windows, but is still a single reset.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

KINDS = {"session": "5h", "weekly": "weekly", "full": "full", "fable": "Fable", "unknown": "unspecified"}


def _timestamp(value: object) -> float:
    if not isinstance(value, str):
        raise ValueError("expected ISO time")
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError("missing timezone")
    return instant.timestamp()


def _count(value: object) -> bool:
    return type(value) is int and 0 <= value <= 1_000_000


def current(items: object, *, now: float | None = None) -> list[dict] | None:
    """Recheck deadlines even on cached reads. Never pass provider IDs through."""
    if not isinstance(items, list):
        return None
    now = time.time() if now is None else now
    groups: dict[tuple, dict] = {}
    for item in items:
        if not isinstance(item, dict) or not _count(item.get("count")):
            return None
        if not item["count"]:
            continue
        kind = item.get("kind")
        if not isinstance(kind, str) or kind not in KINDS:
            kind = "unknown"
        expiry = item.get("expiresAt")
        if expiry is not None:
            try:
                if _timestamp(expiry) <= now:
                    continue
            except (ValueError, OverflowError, OSError):
                return None
        paused = item.get("paused") is True
        row = groups.setdefault((kind, expiry, paused), {"kind": kind, "count": 0})
        row["count"] += item["count"]
        if expiry is not None:
            row["expiresAt"] = expiry
        if paused:
            row["paused"] = True
    return list(groups.values())


def claude(block: object) -> list[dict] | None:
    """The optional reset block on Claude Code's regular usage response."""
    if not isinstance(block, dict) or block.get("eligible") is not True:
        return None
    grants = block.get("grants")
    if not isinstance(grants, list):
        return None
    now = time.time()
    rows = []
    seen = set()
    for grant in grants:
        if not isinstance(grant, dict) or not _count(grant.get("resets_left")):
            return None
        if not grant["resets_left"]:
            continue
        grant_id = grant.get("id")
        if isinstance(grant_id, str) and grant_id:
            if grant_id in seen:
                continue
            seen.add(grant_id)
        if grant.get("starts_at") is not None:
            try:
                if _timestamp(grant["starts_at"]) > now:
                    continue
            except (ValueError, OverflowError, OSError):
                return None
        # A Fable grant may say "full". The weekly refund is Fable-only.
        kind = grant.get("type")
        if grant.get("gives_back_weekly") is True or grant.get("clears") == ["seven_day_overage_included"]:
            kind = "fable"
        # usable_now can be false during a cooldown. The balance is still held.
        rows.append({"kind": kind, "count": grant["resets_left"], "expiresAt": grant.get("ends_at"),
                     "paused": grant.get("paused")})
    return current(rows, now=now)


def codex(summary: object, *, now: float) -> list[dict] | None:
    """Codex may send a count without details, or only the first few credits."""
    if not isinstance(summary, dict) or not _count(summary.get("availableCount")):
        return None
    remaining = summary["availableCount"]
    rows = []
    seen = set()
    credits = summary.get("credits")
    for credit in credits if isinstance(credits, list) else []:
        if not remaining:
            break
        if not isinstance(credit, dict) or credit.get("status") != "available":
            continue
        credit_id = credit.get("id")
        if isinstance(credit_id, str) and credit_id:
            if credit_id in seen:
                continue
            seen.add(credit_id)
        # Account-wide grants are called Full resets. Never infer the
        # included windows from the plan or count paid upsells as grants.
        kind = "full" if credit.get("resetType") == "codexRateLimits" else "unknown"
        row = {"kind": kind, "count": 1}
        expiry = credit.get("expiresAt")
        if expiry is not None:
            if type(expiry) is not int:
                continue
            try:
                row["expiresAt"] = datetime.fromtimestamp(expiry, timezone.utc).isoformat().replace("+00:00", "Z")
            except (ValueError, OverflowError, OSError):
                continue
        remaining -= 1
        rows.append(row)
    if remaining:
        rows.append({"kind": "unknown", "count": remaining})
    return current(rows, now=now)


def describe(items: object) -> str:
    rows = current(items)
    if rows is None:
        return ""
    if not rows:
        return "0 banked resets"
    parts = []
    for row in rows:
        part = f"{row['count']} {KINDS[row['kind']]}"
        if row.get("paused"):
            part += " (paused)"
        if "expiresAt" in row:
            part += datetime.fromisoformat(row["expiresAt"]).astimezone().strftime(" (expires %b %d)")
        parts.append(part)
    return "banked resets: " + ", ".join(parts)
