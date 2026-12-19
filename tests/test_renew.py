"""cswap renew: end dates, the due window, and the identity gate."""

from __future__ import annotations

import json
import subprocess
import time

import pytest

from claude_swap import renew
from claude_swap.renew import Slot


def _creds(expires_ms):
    return json.dumps({"claudeAiOauth": {"accessToken": "a", "refreshToken": "r",
                                         "refreshTokenExpiresAt": expires_ms}})


def test_login_end_reads_milliseconds():
    assert renew.login_end(_creds(1_800_000_000_000)) == 1_800_000_000.0


def test_login_end_none_without_an_end_date():
    assert renew.login_end(None) is None
    assert renew.login_end("") is None
    assert renew.login_end("not json") is None
    assert renew.login_end(json.dumps({"claudeAiOauth": {"accessToken": "a"}})) is None
    assert renew.login_end(_creds(0)) is None
    assert renew.login_end(_creds(True)) is None


def test_due_takes_slots_inside_the_window_and_ended_ones():
    now = 1_000_000.0
    far = Slot("1", "a@x.test", "", "", now + 9 * renew.DAY_S)
    near = Slot("2", "b@x.test", "", "", now + 3 * renew.DAY_S)
    ended = Slot("3", "c@x.test", "", "", now - 60)
    unknown = Slot("4", "d@x.test", "", "", None)
    assert renew.due([far, near, ended, unknown], 5, now) == [near, ended]


def test_describe_end_spans():
    now = time.mktime((2026, 12, 5, 12, 0, 0, 0, 0, -1))
    assert "(in 6d)" in renew.describe_end(now + 6.5 * renew.DAY_S, now)
    assert "(in 11h)" in renew.describe_end(now + 11.5 * 3600, now)
    assert "(in 30m)" in renew.describe_end(now + 30 * 60, now)
    assert renew.describe_end(now - 5, now).startswith("ended ")
    assert renew.describe_end(None, now) == "no end date on record"


def test_identity_gate_refuses_another_account_or_org():
    slot = Slot("2", "Me@x.test", "Team", "org-1", None)
    ok = {"loggedIn": True, "email": "me@x.test", "orgId": "org-1"}
    assert renew.identity_problem(slot, ok) is None
    assert "did not complete" in renew.identity_problem(slot, {})
    assert "not Me@x.test" in renew.identity_problem(slot, {**ok, "email": "other@x.test"})
    assert "not Team" in renew.identity_problem(slot, {**ok, "orgId": "org-2", "orgName": "Personal"})


def test_org_label_names_the_personal_org():
    personal = Slot("1", "me@x.test", "me@x.test's Organization", "o", None)
    team = Slot("2", "me@x.test", "Team", "o2", None)
    assert renew._org_label(personal).startswith("Personal")
    assert renew._org_label(team) == "Team"


def test_claude_prompt_stops_on_another_account_unless_switching_is_allowed():
    slot = Slot("2", "me@x.test", "Team", "o2", None)
    stop = renew.claude_prompt(slot, "https://example.test/a", allow_switch=False)
    switch = renew.claude_prompt(slot, "https://example.test/a", allow_switch=True)
    assert "do not continue" in stop and "Switch account" not in stop
    assert "Switch account" in switch and "secure%20link%20to%20Claude" in switch
    assert "never type a password" in stop


def test_browser_argv_modes(monkeypatch):
    slot = Slot("2", "me@x.test", "Team", "o2", None)
    monkeypatch.delenv("CSWAP_RENEW_CLAUDE_ARGS", raising=False)
    monkeypatch.delenv("CSWAP_CHROME_NAME", raising=False)
    assert renew._browser_argv("manual", slot, "u", "claude", False) is None
    argv = renew._browser_argv("claude", slot, "u", "/bin/claude", False)
    assert argv[:2] == ["/bin/claude", "-p"] and "mcp__chrome" in argv
    assert renew._browser_argv("my-driver --x", slot, "u", "claude", False) == ["my-driver", "--x"]


class _FakeSwitcher:
    def __init__(self, backup_dir):
        self.backup_dir = backup_dir


def test_alerts_only_for_logins_ending_soon_and_not_twice_a_day(tmp_path):
    now = 2_000_000.0
    sw = _FakeSwitcher(tmp_path)
    soon = renew.Outcome(Slot("1", "a@x.test", "", "", now + renew.DAY_S), False, "x")
    later = renew.Outcome(Slot("2", "b@x.test", "", "", now + 4 * renew.DAY_S), False, "x")
    assert renew.alert_worthy(sw, [soon, later], 2, now) == [soon]
    assert renew.alert_worthy(sw, [soon, later], 2, now + 3600) == []
    assert renew.alert_worthy(sw, [soon], 2, now + 21 * 3600) == [soon]


def test_run_lock_is_exclusive(tmp_path):
    sw = _FakeSwitcher(tmp_path)
    first = renew._run_lock(sw)
    assert first is not None
    assert renew._run_lock(sw) is None
    first.close()
    again = renew._run_lock(sw)
    assert again is not None
    again.close()


def test_mailbox_routing_picks_the_gmail_account_per_login():
    boxes = renew.parse_mailboxes("work@example.com", ["Me@Gmail.com=me@gmail.com"])
    assert renew.mailbox_for(boxes, "me@gmail.com") == "me@gmail.com"
    assert renew.mailbox_for(boxes, "alias@example.com") == "work@example.com"
    assert renew.mailbox_for({}, "alias@example.com") is None
    assert "/mail/u/0/#search/" in renew._mail_url("a@example.com")
    url = renew._mail_url("me@gmail.com", "me@gmail.com")
    assert "/mail/u/?authuser=me%40gmail.com#search/" in url
    assert "to%3Ame%40gmail.com" in url
    with pytest.raises(ValueError):
        renew.parse_mailboxes(None, ["no-equals-sign"])


def test_google_accounts_parse_emails_and_domains():
    google = renew.parse_google(["Ops@Team.test, @corp.test", ""])
    assert renew.signs_in_with_google(google, "ops@team.test")
    assert renew.signs_in_with_google(google, "Anyone@Corp.test")
    assert not renew.signs_in_with_google(google, "other@team.test")
    assert not renew.signs_in_with_google(frozenset(), "ops@team.test")
    with pytest.raises(ValueError):
        renew.parse_google(["no-at-sign"])


def test_claude_prompt_signs_google_accounts_in_with_google_not_mail():
    slot = Slot("7", "hello@team.test", "Team", "o2", None)
    google = renew.parse_google(["@team.test"])
    prompt = renew.claude_prompt(slot, "https://example.test/a", True, None, google)
    assert "Continue with SSO" in prompt and "Click exactly hello@team.test" in prompt
    assert "secure link" not in prompt and "mail.google.com" not in prompt
    assert "needs-sign-in line" in prompt and "never type a password" in prompt
    other = Slot("3", "me@gmail.test", "", "", None)
    mail = renew.claude_prompt(other, "https://example.test/a", True, None, google)
    assert "secure%20link%20to%20Claude" in mail and "Continue with SSO" not in mail
    stop = renew.claude_prompt(slot, "https://example.test/a", False, None, google)
    assert "Continue with SSO" not in stop


def test_home_prompt_uses_google_for_google_accounts():
    google = renew.parse_google(["@team.test"])
    home = renew._home_prompt("kaya@team.test", None, google)
    assert "Continue with SSO" in home and "mail.google.com" not in home
    assert "RESULT: failed line" in home
    mail = renew._home_prompt("me@gmail.test", None, google)
    assert "mail.google.com" in mail and "Continue with SSO" not in mail


def test_dedicated_accounts_open_the_link_in_their_own_chrome(tmp_path):
    browser = renew.RenewBrowser(tmp_path, "Google Chrome")
    slot = Slot("7", "Hello@Team.test", "Team", "o2", None)
    argv = browser.open_argv(slot.email, "https://x.test/a")
    assert argv[:3] == ["open", "-g", "-n"] and "-j" not in argv
    assert "--disable-extensions" in argv and "--force-renderer-accessibility" in argv
    assert f"--user-data-dir={tmp_path / 'hello@team.test'}" in argv
    assert argv[-1] == "https://x.test/a"
    step = renew._browser_argv("claude", slot, "https://x.test/a", "claude", True, None, None, browser)
    assert "approve_in_own_chrome" in step[2]
    assert step[3:] == [str(tmp_path), "Google Chrome", "Hello@Team.test", "https://x.test/a"]
    manual = renew._browser_argv("manual", slot, "https://x.test/a", "claude", True, None, None, browser)
    assert manual is None


def test_approve_presses_only_for_the_signed_in_account(tmp_path, monkeypatch):
    calls = []

    def fake_run(argv, **kwargs):
        calls.append(argv)
        out = "other Signed in as someone@else.test" if argv[0] == "osascript" else ""
        return subprocess.CompletedProcess(argv, 0, out, "")

    monkeypatch.setattr(renew.subprocess, "run", fake_run)
    monkeypatch.setattr(renew.time, "sleep", lambda s: None)
    monkeypatch.setattr(renew.RenewBrowser, "_main_pids", lambda self, folder: [42])
    assert renew.approve_in_own_chrome(str(tmp_path), "Google Chrome", "a@team.test", "https://x") == 1
    assert calls[0][0] == "open" and calls[1][-3:] == ["42", "a@team.test", "press"]


def test_approve_waits_for_the_success_page_after_pressing(tmp_path, monkeypatch):
    replies = iter(["pressed", "pressed", "done"])
    sent = []

    def fake_run(argv, **kwargs):
        if argv[0] != "osascript":
            return subprocess.CompletedProcess(argv, 0, "", "")
        sent.append(argv[-1])
        return subprocess.CompletedProcess(argv, 0, next(replies), "")

    monkeypatch.setattr(renew.subprocess, "run", fake_run)
    monkeypatch.setattr(renew.time, "sleep", lambda s: None)
    monkeypatch.setattr(renew.RenewBrowser, "_main_pids", lambda self, folder: [42])
    assert renew.approve_in_own_chrome(str(tmp_path), "Google Chrome", "a@team.test", "https://x") == 0
    assert sent[0] == "press" and sent[1] == "hold"


def test_dedicated_account_needs_its_folder(tmp_path):
    browser = renew.RenewBrowser(tmp_path)
    assert "--open-profile a@team.test" in browser.check("a@team.test")
    (tmp_path / "a@team.test").mkdir()
    assert browser.check("A@team.test") is None


def test_stop_closes_only_browsers_this_run_started(tmp_path, monkeypatch):
    browser = renew.RenewBrowser(tmp_path)
    running = {tmp_path / "up@team.test": [11]}
    monkeypatch.setattr(browser, "_main_pids", lambda folder: running.get(folder, []))
    browser.note_start("up@team.test")
    browser.note_start("down@team.test")
    running[tmp_path / "down@team.test"] = [22]
    killed = []
    monkeypatch.setattr(renew.os, "kill", lambda pid, sig: killed.append(pid))
    browser.stop()
    assert killed == [22]
