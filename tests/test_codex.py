"""Tests for Codex login rotation (codex.py)."""

from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest

from claude_swap import launch_agent
from claude_swap.codex import (
    CodexAutoEngine,
    CodexAutoSettings,
    CodexError,
    CodexStore,
    CodexUsage,
    CodexWindow,
    parse_rate_limits,
    read_identity,
)


def _jwt(claims: dict) -> str:
    def part(obj):
        raw = base64.urlsafe_b64encode(json.dumps(obj).encode()).decode()
        return raw.rstrip("=")

    return f"{part({'alg': 'none'})}.{part(claims)}.sig"


def _auth(email: str, account_id: str, user_id: str, plan: str, refresh: str) -> str:
    claims = {
        "email": email,
        "https://api.openai.com/auth": {
            "chatgpt_account_id": account_id,
            "chatgpt_user_id": user_id,
            "chatgpt_plan_type": plan,
        },
    }
    return json.dumps({
        "OPENAI_API_KEY": None,
        "auth_mode": "chatgpt",
        "last_refresh": "2026-10-19T22:11:37Z",
        "tokens": {
            "id_token": _jwt(claims),
            "access_token": "at-" + refresh,
            "refresh_token": refresh,
            "account_id": account_id,
        },
    })


PRO = ("kaya@example.com", "acct-personal", "user-kaya", "pro")
SEAT_OPS = ("ops@example.com", "acct-team", "user-ops", "team")
SEAT_HELLO = ("hello@example.com", "acct-team", "user-hello", "team")


def _usage(pct5: float | None, pct7: float, *, allowed: bool | None = True, error=None):
    windows = []
    if pct5 is not None:
        windows.append(CodexWindow("5h", pct5, 2_000_000.0))
    windows.append(CodexWindow("7d", pct7, 2_500_000.0))
    return CodexUsage(tuple(windows), allowed, False, 1_000_000.0, error=error)


class Harness:
    def __init__(self, tmp_path: Path):
        self.backup = tmp_path / "backup"
        self.live = tmp_path / "codex-home"
        self.live.mkdir()
        self.logins: list[tuple] = []
        self.readings: dict[str, CodexUsage] = {}
        self.store = CodexStore(
            self.backup,
            live_home=self.live,
            codex="/bin/false",
            usage_reader=self._read,
            login_runner=self._login,
        )

    def _read(self, home: Path) -> CodexUsage:
        identity = read_identity(home / "auth.json")
        return self.readings.get(identity.email if identity else "", _usage(None, 0, error="unread"))

    def _login(self, home: Path) -> int:
        who = self.logins.pop(0)
        (home / "auth.json").write_text(_auth(*who, refresh=f"rt-{who[0]}-{len(self.logins)}"))
        return 0

    def write_live(self, who, refresh="rt-live") -> None:
        (self.live / "auth.json").write_text(_auth(*who, refresh=refresh))


@pytest.fixture
def h(tmp_path):
    return Harness(tmp_path)


class TestStore:
    def test_adopt_links_the_live_login_without_a_second_copy(self, h):
        h.write_live(PRO)
        inode = (h.live / "auth.json").stat().st_ino
        account = h.store.adopt_live()
        assert (account.number, account.email, account.plan) == ("1", "kaya@example.com", "pro")
        assert account.active
        live = h.live / "auth.json"
        assert live.is_symlink()
        assert live.resolve() == h.store.slot_auth("1").resolve()
        assert h.store.slot_auth("1").stat().st_ino == inode
        if os.name == "nt":
            # Windows chmod only controls the read-only attribute. The
            # login must still point at the same writable file for refresh.
            assert live.samefile(h.store.slot_auth("1"))
            assert os.access(live, os.W_OK)
        else:
            assert oct(h.store.slot_auth("1").stat().st_mode & 0o777) == "0o600"
        assert h.store.adopt_live().number == "1"

    def test_add_stores_a_new_login_and_leaves_the_live_one(self, h):
        h.write_live(PRO)
        h.logins.append(SEAT_OPS)
        account = h.store.add_login()
        assert (account.number, account.email, account.active) == ("2", "ops@example.com", False)
        assert h.store.active_number() == "1"
        assert not list(h.store.slots.glob(".login-*"))

    def test_logging_in_a_stored_account_again_replaces_it(self, h):
        h.write_live(PRO)
        h.logins += [SEAT_OPS, SEAT_OPS]
        first = h.store.add_login()
        again = h.store.add_login()
        assert first.number == again.number == "2"
        assert len(h.store.accounts()) == 2

    def test_same_email_in_another_workspace_is_a_separate_account(self, h):
        h.write_live(PRO)
        h.logins.append(("kaya@example.com", "acct-team", "user-kaya", "team"))
        assert h.store.add_login().number == "2"

    def test_failed_login_adds_nothing(self, h):
        h.store._login_runner = lambda home: 1
        with pytest.raises(CodexError):
            h.store.add_login()
        assert h.store.accounts() == []

    def test_switch_repoints_the_live_login(self, h):
        h.write_live(PRO)
        h.logins.append(SEAT_OPS)
        h.store.add_login()
        before, after = h.store.switch("ops@example.com")
        assert (before.number, after.number) == ("1", "2")
        assert h.store.active_number() == "2"
        assert read_identity(h.live / "auth.json").email == "ops@example.com"

    def test_a_refresh_through_the_live_path_lands_in_the_active_slot(self, h):
        h.write_live(PRO)
        h.logins.append(SEAT_OPS)
        h.store.add_login()
        h.store.switch("2")
        pro_before = h.store.slot_auth("1").read_text()
        # Codex saves by opening auth.json in place (truncate + write).
        with open(h.live / "auth.json", "w") as f:
            f.write(_auth(*SEAT_OPS, refresh="rt-rotated"))
        assert json.loads(h.store.slot_auth("2").read_text())["tokens"]["refresh_token"] == "rt-rotated"
        assert h.store.slot_auth("1").read_text() == pro_before

    def test_switch_first_stores_an_unmanaged_live_login(self, h):
        h.write_live(PRO)
        h.store.adopt_live()
        h.logins.append(SEAT_OPS)
        h.store.add_login()
        # `codex logout` then `codex login` leaves a plain file.
        (h.live / "auth.json").unlink()
        h.write_live(SEAT_HELLO, refresh="rt-hello")
        h.store.switch("1")
        emails = {a.email for a in h.store.accounts()}
        assert emails == {"kaya@example.com", "ops@example.com", "hello@example.com"}
        assert h.store.active_number() == "1"

    def test_a_plain_codex_login_through_the_link_is_relabelled(self, h):
        h.write_live(PRO)
        h.store.adopt_live()
        with open(h.live / "auth.json", "w") as f:
            f.write(_auth(*SEAT_HELLO, refresh="rt-x"))
        notes = h.store.check_slots()
        assert notes and "hello@example.com" in notes[0]
        assert h.store.resolve("1").email == "hello@example.com"

    def test_remove_refuses_the_active_login(self, h):
        h.write_live(PRO)
        h.logins.append(SEAT_OPS)
        h.store.add_login()
        with pytest.raises(CodexError):
            h.store.remove("1")
        h.store.remove("2")
        assert [a.number for a in h.store.accounts()] == ["1"]
        assert not h.store.slot_dir("2").exists()

    def test_unknown_target(self, h):
        with pytest.raises(CodexError):
            h.store.resolve("9")

    def test_failed_read_keeps_the_last_good_reading(self, h):
        h.write_live(PRO)
        h.store.adopt_live()
        h.readings["kaya@example.com"] = _usage(None, 40)
        h.store.refresh_usage()
        h.readings["kaya@example.com"] = _usage(None, 0, error="timeout")
        h.store.refresh_usage()
        assert h.store.resolve("1").usage.binding_pct == 40


class TestRateLimits:
    def test_team_seat_with_both_windows(self):
        usage = parse_rate_limits({
            "ordinaryUsageAllowed": True,
            "rateLimits": {
                "primary": {"usedPercent": 67, "windowDurationMins": 300, "resetsAt": 1_792_730_000},
                "secondary": {"usedPercent": 26, "windowDurationMins": 10080, "resetsAt": 1_793_000_000},
            },
        }, 1.0)
        assert [(w.label, w.pct) for w in usage.windows] == [("5h", 67.0), ("7d", 26.0)]
        assert usage.binding_pct == 67.0
        assert usage.weekly_reset == 1_793_000_000

    def test_named_model_limits_do_not_bind(self):
        usage = parse_rate_limits({
            "rateLimitsByLimitId": {
                "codex": {"primary": {"usedPercent": 10, "windowDurationMins": 10080}},
                "spark": {
                    "limitName": "GPT-5.3-Codex-Spark",
                    "primary": {"usedPercent": 99, "windowDurationMins": 300},
                },
            },
        }, 1.0)
        assert usage.binding_pct == 10.0
        assert ("Spark 5h", 99.0) in [(w.label, w.pct) for w in usage.windows]

    def test_backend_verdict_overrides_percentages(self):
        usage = parse_rate_limits({
            "ordinaryUsageAllowed": False,
            "rateLimits": {"primary": {"usedPercent": 80, "windowDurationMins": 10080}},
        }, 1.0)
        assert usage.binding_pct == 100.0

    def test_round_trip_through_the_cache(self):
        usage = _usage(30, 50)
        again = CodexUsage.from_json(usage.to_json())
        assert again.binding_pct == 50
        assert [w.label for w in again.windows] == ["5h", "7d"]


class TestAuto:
    def _setup(self, h, live_pct, ops_pct, hello_pct):
        h.write_live(PRO)
        h.logins += [SEAT_OPS, SEAT_HELLO]
        h.store.add_login()
        h.store.add_login()
        h.readings.update({
            "kaya@example.com": live_pct,
            "ops@example.com": ops_pct,
            "hello@example.com": hello_pct,
        })
        events: list[dict] = []
        clock = [1_000_000.0]
        engine = CodexAutoEngine(h.store, CodexAutoSettings(threshold=90), events.append,
                                 clock=lambda: clock[0])
        return engine, events, clock

    def test_below_threshold_stays(self, h):
        engine, events, _ = self._setup(h, _usage(None, 40), _usage(10, 10), _usage(5, 5))
        assert engine.tick() == "no-action"
        assert h.store.active_number() == "1"

    def test_moves_to_the_most_room_at_the_threshold(self, h):
        engine, events, _ = self._setup(h, _usage(None, 92), _usage(40, 10), _usage(5, 20))
        assert engine.tick() == "switched"
        assert h.store.active_number() == "3"
        switch = next(e for e in events if e["event"] == "switch")
        assert switch["trigger"] == "proactive"
        assert switch["to"]["email"] == "hello@example.com"

    def test_cooldown_holds_a_proactive_move_but_not_an_exhausted_login(self, h):
        engine, events, clock = self._setup(h, _usage(None, 92), _usage(40, 10), _usage(5, 20))
        engine.tick()
        h.readings["hello@example.com"] = _usage(93, 30)
        clock[0] += 60
        assert engine.tick() == "no-action"
        assert events[-1]["reason"] == "cooldown"
        h.readings["hello@example.com"] = _usage(100, 30, allowed=False)
        clock[0] += 60
        assert engine.tick() == "switched"
        assert h.store.active_number() == "2"

    def test_nothing_with_room_blocks(self, h):
        # Active hard out, one peer also refused, the other unreadable: the
        # at-limit fallback has nowhere with room to land, so it blocks.
        engine, events, _ = self._setup(h, _usage(None, 100, allowed=False), _usage(100, 10, allowed=False), _usage(None, 0, error="x"))
        assert engine.tick() == "blocked"
        assert h.store.active_number() == "1"

    def test_dry_run_never_switches(self, h):
        engine, events, _ = self._setup(h, _usage(None, 95), _usage(10, 10), _usage(50, 50))
        engine.dry_run = True
        assert engine.tick() == "switched"
        assert h.store.active_number() == "1"

    def test_an_unmanaged_live_login_is_left_alone(self, h):
        h.write_live(PRO)
        events: list[dict] = []
        engine = CodexAutoEngine(h.store, CodexAutoSettings(), events.append)
        h.logins.append(SEAT_OPS)
        h.store.add_login()
        (h.live / "auth.json").unlink()
        h.write_live(SEAT_HELLO)
        assert engine.tick() == "no-action"
        assert events[-1]["reason"] == "unmanaged-login"


def test_launch_agent_runs_any_subcommand(tmp_path):
    plist = launch_agent.build_plist(
        ["/x/cswap"], label="com.cswap.codex-auto", home=tmp_path,
        arguments=("codex", "auto", "--json"),
    )
    import plistlib

    data = plistlib.loads(plist)
    assert data["ProgramArguments"] == ["/x/cswap", "codex", "auto", "--json"]
    assert data["StandardOutPath"].endswith("com.cswap.codex-auto.log")
    assert plistlib.loads(launch_agent.build_plist(["/x/cswap"], home=tmp_path))[
        "ProgramArguments"
    ] == ["/x/cswap", "menubar"]


class TestRotatingHome:
    def _two_homes(self, h, tmp_path):
        h.write_live(PRO)
        h.store.adopt_live()  # ~/.codex analogue keeps Pro
        daybreak = tmp_path / "codex-daybreak"
        daybreak.mkdir()
        (daybreak / "auth.json").write_text(_auth(*SEAT_OPS, refresh="rt-db"))
        return daybreak

    def test_moving_the_rotation_pins_the_old_home(self, h, tmp_path):
        daybreak = self._two_homes(h, tmp_path)
        account = h.store.set_live_home(daybreak)
        assert (account.number, account.email) == ("2", "ops@example.com")
        assert (daybreak / "auth.json").is_symlink()
        assert h.store.live_home == daybreak
        pro = h.store.resolve("1")
        assert pro.pinned_to == (str(h.live),)
        assert not pro.active
        # The old home still runs Pro through its own link.
        assert read_identity(h.live / "auth.json").email == "kaya@example.com"

    def test_a_pinned_login_is_never_rotated_in_or_removed(self, h, tmp_path):
        daybreak = self._two_homes(h, tmp_path)
        h.store.set_live_home(daybreak)
        with pytest.raises(CodexError):
            h.store.switch("1")
        with pytest.raises(CodexError):
            h.store.remove("1")
        h.logins.append(SEAT_HELLO)
        h.store.add_login()
        h.readings.update({
            "ops@example.com": _usage(95, 10),
            "kaya@example.com": _usage(None, 1),
            "hello@example.com": _usage(10, 10),
        })
        events: list[dict] = []
        engine = CodexAutoEngine(h.store, CodexAutoSettings(threshold=90), events.append)
        assert engine.tick() == "switched"
        assert h.store.active_number() == "3"

    def test_switches_are_logged_and_the_log_resets_with_the_home(self, h, tmp_path):
        h.write_live(PRO)
        h.logins.append(SEAT_OPS)
        h.store.add_login()
        h.store.switch("2")
        log = h.store._read_index()["switchLog"]
        assert [(e["from"], e["to"]) for e in log] == [("1", "2")]
        daybreak = tmp_path / "db"
        daybreak.mkdir()
        h.store.set_live_home(daybreak)
        assert h.store._read_index()["switchLog"] == []


class TestAtLimitFallback:
    """10-23: the active Daybreak seat hit 100% while the only peer sat at 98%
    (over the 90% line but still allowed). The switcher must take it, not stall."""

    def _setup(self, h, tmp_path, active_pct, peer):
        h.write_live(PRO)
        h.store.adopt_live()
        db = tmp_path / "db"; db.mkdir()
        (db / "auth.json").write_text(_auth(*SEAT_OPS, refresh="rt-db"))
        h.store.set_live_home(db)          # ops (slot 2) rotates, Pro pinned
        h.logins.append(SEAT_HELLO)
        h.store.add_login()                # hello = slot 3
        h.readings.update({
            "kaya@example.com": _usage(None, 43),   # pinned Pro, ignored
            "ops@example.com": active_pct,
            "hello@example.com": peer,
        })
        events: list[dict] = []
        engine = CodexAutoEngine(h.store, CodexAutoSettings(threshold=90), events.append)
        return engine, events

    def test_hard_out_takes_the_only_seat_with_room(self, h, tmp_path):
        engine, events = self._setup(
            h, tmp_path,
            active_pct=_usage(100, 16, allowed=False),
            peer=_usage(98, 62, allowed=True),
        )
        assert engine.tick() == "switched"
        assert h.store.active_number() == "3"
        assert next(e for e in events if e["event"] == "switch")["trigger"] == "at-limit"

    def test_no_fallback_to_a_peer_also_refused(self, h, tmp_path):
        engine, events = self._setup(
            h, tmp_path,
            active_pct=_usage(100, 16, allowed=False),
            peer=_usage(100, 20, allowed=False),
        )
        assert engine.tick() == "blocked"
        assert h.store.active_number() == "2"

    def test_merely_over_threshold_still_waits_for_the_cooldown_line(self, h, tmp_path):
        # Active at 92% (not hard out) with a 98% peer: no proactive move to a
        # fuller seat, so it does not thrash over the line.
        engine, events = self._setup(
            h, tmp_path,
            active_pct=_usage(92, 16, allowed=True),
            peer=_usage(98, 62, allowed=True),
        )
        assert engine.tick() == "blocked"
        assert h.store.active_number() == "2"


class TestFiveHourAxis:
    """Kaya 10-23: rotate to spend each Daybreak seat's 5-hour window, with
    the weekly as a hard wall — not the old max(5h, weekly) decision."""

    def _setup(self, h, tmp_path, active, ops, hello, **kw):
        h.write_live(PRO)
        h.store.adopt_live()
        db = tmp_path / "db"; db.mkdir()
        (db / "auth.json").write_text(_auth(*SEAT_OPS, refresh="rt-db"))
        h.store.set_live_home(db)          # ops = slot 2, active; Pro pinned
        h.logins.append(SEAT_HELLO)
        h.store.add_login()                # hello = slot 3
        h.readings.update({"ops@example.com": active, "hello@example.com": hello,
                           "kaya@example.com": _usage(None, 43)})
        if ops is not None:
            h.readings["ops@example.com"] = ops
        events: list[dict] = []
        engine = CodexAutoEngine(h.store, CodexAutoSettings(threshold=90, **kw), events.append)
        return engine, events

    def test_picks_the_seat_with_more_5h_room_despite_higher_weekly(self, h, tmp_path):
        # Active 5h full. Peer A: 5h 0% but weekly 62%. Peer B: 5h 50% weekly 16%.
        # max(5h,weekly) would wrongly prefer B (50<62); the 5h axis takes A.
        engine, events = self._setup(
            h, tmp_path,
            active=_usage(100, 20, allowed=False),
            ops=None,                                  # active (slot 2) set below
            hello=_usage(0, 62),                       # slot 3: empty 5h, high weekly
        )
        # add a 4th seat with 5h 50% / weekly 16%
        h.logins.append(("sam@example.com", "acct-team", "user-sam", "team"))
        h.store.add_login()
        h.readings["sam@example.com"] = _usage(50, 16)
        assert engine.tick() == "switched"
        assert h.store.resolve(h.store.active_number()).email == "hello@example.com"

    def test_leaves_on_5h_not_on_a_high_weekly(self, h, tmp_path):
        # Active 5h 40% (room) but weekly 95%. The old axis (binding 95) would
        # bail; the 5h axis keeps draining the 5-hour window.
        engine, events = self._setup(
            h, tmp_path,
            active=_usage(40, 95),
            ops=_usage(40, 95),
            hello=_usage(5, 10),
        )
        assert engine.tick() == "no-action"
        assert events[-1]["reason"] == "below-threshold"
        assert h.store.active_number() == "2"

    def test_a_weekly_walled_seat_is_never_a_target(self, h, tmp_path):
        # Active 5h full. Only peer has a fresh 5h (5%) but its weekly is 100%:
        # no real room, so it is not chosen and the rotation blocks.
        engine, events = self._setup(
            h, tmp_path,
            active=_usage(100, 30, allowed=False),
            ops=_usage(100, 30, allowed=False),
            hello=_usage(5, 100),
        )
        assert engine.tick() == "blocked"
        assert h.store.active_number() == "2"

    def test_binding_axis_still_available(self, h, tmp_path):
        # With decide_on="binding", a high weekly does bail (old behavior).
        engine, events = self._setup(
            h, tmp_path,
            active=_usage(40, 95),
            ops=_usage(40, 95),
            hello=_usage(5, 10),
            decide_on="binding",
        )
        assert engine.tick() == "switched"
        assert h.store.active_number() == "3"


def test_explicit_relogin_replaces_a_cached_balance_but_timeout_keeps_it(h):
    from dataclasses import replace
    h.write_live(PRO)
    h.store.adopt_live()
    h.readings[PRO[0]] = replace(_usage(10, 45), banked_resets=[{"kind": "full", "count": 1}])
    h.store.refresh_usage()
    h.readings[PRO[0]] = _usage(None, 0, error="timeout")
    h.store.refresh_usage()
    assert h.store.resolve("1").usage.banked_resets == [{"kind": "full", "count": 1}]
    h.readings[PRO[0]] = _usage(None, 0, error="401 Unauthorized")
    h.store.refresh_usage()
    wire = h.store.resolve("1").usage.to_json()
    assert wire["reloginRequired"] is True and "bankedResets" not in wire
    assert wire["bindingPct"] == 45  # the display signal does not change rotation


def test_empty_reset_balance_uses_count_poll_until_a_new_grant(h, monkeypatch):
    from dataclasses import replace
    h.write_live(PRO)
    h.store.adopt_live()
    h.store._usage_reader = None
    reads = []

    def read(codex, home, *, details):
        reads.append(details)
        rows = [] if len(reads) == 1 else [{"kind": "unknown", "count": 1}]
        return replace(_usage(45, 20), banked_resets=rows)

    monkeypatch.setattr("claude_swap.codex.read_usage", read)
    for _ in range(3):
        h.store.refresh_usage()
    assert reads == [True, False, True]


def test_relabel_drops_old_reset_inventory_even_during_an_inflight_read(h):
    from dataclasses import replace
    h.write_live(SEAT_OPS)
    h.store.adopt_live()
    old = replace(_usage(38, 77), banked_resets=[{"kind": "full", "count": 2}])
    h.readings[SEAT_OPS[0]] = old
    h.store.refresh_usage()
    assert h.store.resolve("1").usage.banked_resets == old.banked_resets

    def replace_during_read(home):
        h.write_live(SEAT_HELLO)
        assert h.store.check_slots()
        return old

    h.store._usage_reader = replace_during_read
    h.store.refresh_usage()
    after = h.store.resolve("1")
    assert after.email == SEAT_HELLO[0] and after.usage is None
