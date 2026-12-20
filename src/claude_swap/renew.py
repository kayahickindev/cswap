"""Sign a slot in again before its login ends (``cswap renew``).

A Claude Code login carries a fixed end date, about four weeks after the
sign-in (``refreshTokenExpiresAt`` in the stored credential). Refreshing the
access token does not move it. Past that date the slot reads "re-login
needed" and stays dead until someone signs in again.

``cswap renew`` makes a fresh sign-in for a slot without touching the live
session or any other slot:

1. ``claude auth login`` runs in a throwaway config folder, with ``open``
   replaced by a shim that records the approval link instead of opening it.
2. The link is approved in a browser signed in to claude.ai as that account:
   by hand (the link is printed), by a command of yours (``--browser CMD``),
   or by a headless Claude driving the pinned Chrome tools (``--browser
   claude``, see ``cswap chrome``).
3. The new sign-in is checked against the slot's email and organization. A
   sign-in for anyone else is thrown away, never stored.
4. ``cswap add`` runs against the throwaway folder, which refreshes the slot in
   place, and the folder and its Keychain item are removed. The folder is
   never signed out: ``auth logout`` would revoke the token just stored.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from claude_swap.chrome import STRIPPED_ENV, ChromePin
from claude_swap.session import keychain_service_name

DEFAULT_DUE_DAYS = 5.0
DEFAULT_TIMEOUT_S = 600.0
LINK_WAIT_S = 45.0
TIDY_WAIT_S = 90.0
DAY_S = 86400.0
ALERT_EVERY_S = 20 * 3600.0

_SHIM = """#!/bin/sh
# cswap renew: record the approval link instead of opening a browser.
printf '%s\\n' "$@" >> "$CSWAP_RENEW_LINK_FILE"
"""

_CLAUDE_PROMPT = """\
You are finishing a Claude Code sign-in in the user's Chrome. Use only the \
browser tools. Work in tabs that you open yourself and never touch any other \
tab.

Target account: {email}
Target organization: {org_label}

Steps:
1. Open this link in a new tab: {url}
2. Read the page. If it is an organization picker or a page titled "Claude \
Code would like to connect to your Claude chat account", and its footer says \
"Logged in as {email}", go to step 3. If it is a "Log in" page, or the footer \
names any other account: {other_account}
3. If the page asks you to select an organization, pick {org_label}.
4. On "Claude Code would like to connect to your Claude chat account", check \
the footer still says {email}, then click Authorize.
5. Wait until the page says the sign-in was successful or moves to a \
localhost page.
6. Close every tab you opened or that opened from your clicks, including the \
success page.

Rules: never type a password, never approve for any other account or \
organization, and do nothing outside these steps.

End your reply with exactly one line:
RESULT: ok
RESULT: needs-sign-in <the account the browser was signed in to, or none>
RESULT: failed <one short reason>
"""

_OTHER_STOP = (
    "do not continue. Close your tab and end with the needs-sign-in line."
)

_MAIL_STEPS = """\
Open another new tab at {mail_url}
      It lists messages titled "Your secure link to Claude is here | <date \
and time>". Use only one that arrived after you asked for the link. If it is \
not there yet, reload that search every 15 seconds for up to 2 minutes. Open \
the newest message and click its "Sign in" link. That opens one more tab, \
which signs the browser in."""

_OTHER_SWITCH = """\
sign this browser in to claude.ai as {email} with an emailed link:
   a. If the footer names another account, click "Switch account". You land \
on a "Log in" page.
   b. On the "Log in" page make sure the email field holds {email} (type it \
if it does not) and click "Continue with email". The page then says a link \
was sent.
   c. {mail_steps} It then returns to the page from step 1; use that tab from \
here on. If no message arrives, close your tabs and end with the \
needs-sign-in line.
   d. Continue at step 3. The footer must now say {email}."""

_GOOGLE_STEPS = """\
On the "Log in" page type {email} in the email field and look for "Continue \
with SSO" (it may appear after you type the email). Use only that button: \
"Continue with Google" opens a separate window your tools cannot reach. If \
there is no "Continue with SSO", do not continue: close your tabs and end with \
the {fail_line} line. After "Continue with SSO", Google shows "Choose an \
account" in this tab. Click exactly {email}. If {email} is not listed, or Google asks for a \
password, a passkey, a code or any other proof, do not continue: close your \
tabs and end with the {fail_line} line. If Google asks to confirm signing in \
to Claude, click Continue. Wait until claude.ai shows you signed in."""

_GOOGLE_FIRST_PROMPT = """\
You are finishing a Claude Code sign-in in the user's Chrome. Use only the \
browser tools. Work in tabs that you open yourself and never touch any other \
tab.

Target account: {email}
Target organization: {org_label}

The approval link approves at once for whoever is signed in to claude.ai, so \
the browser must be signed in as {email} BEFORE you open it.

Steps:
1. Open https://claude.ai in a new tab and read which account is signed in \
(the account menu in the bottom left corner shows the email).
2. If it is not {email}: log out from that account menu (skip this if no one \
is signed in). {google_steps} Then check the account menu shows {email}.
3. Only now open this link in your tab: {url}
4. If the page asks you to select an organization, pick {org_label}.
5. If the page is titled "Claude Code would like to connect to your Claude \
chat account", check its footer says {email}, then click Authorize. If the \
footer names any other account, do not click anything: close your tabs and \
end with the needs-sign-in line.
6. Wait until the page says the sign-in was successful or moves to a \
localhost page.
7. Close every tab you opened or that opened from your clicks, including the \
success page.

Rules: never type a password, never approve for any other account or \
organization, and do nothing outside these steps.

End your reply with exactly one line:
RESULT: ok
RESULT: needs-sign-in <the account the browser was signed in to, or none>
RESULT: failed <one short reason>
"""

_HOME_PROMPT = """\
Make sure the user's Chrome is signed in to claude.ai as {email}. Use only \
the browser tools. Work in tabs that you open yourself and never touch any \
other tab.

1. Open https://claude.ai in a new tab and read which account is signed in \
(the account menu in the bottom left corner shows the email).
2. If it is {email}, close your tab and end with: RESULT: ok
3. Otherwise log out from that account menu. On the "Log in" page enter \
{email} and click "Continue with email".
4. {mail_steps}
5. Check claude.ai now shows {email}, then close every tab you opened or that \
opened from your clicks.

Rules: never type a password and do nothing outside these steps.

End your reply with exactly one line:
RESULT: ok
RESULT: failed <one short reason>
"""


def _home_prompt(email: str, mailboxes: dict[str, str] | None, google: frozenset[str] | None) -> str:
    if signs_in_with_google(google, email):
        sign_in = "Otherwise log out from that account menu. " + _GOOGLE_STEPS.format(
            email=email, fail_line="RESULT: failed",
        )
        return _HOME_PROMPT_GOOGLE.format(email=email, sign_in=sign_in)
    return _HOME_PROMPT.format(
        email=email,
        mail_steps=_MAIL_STEPS.format(mail_url=_mail_url(email, mailbox_for(mailboxes, email))),
    )


def parse_google(entries: list[str]) -> frozenset[str]:
    """Accounts that sign in to claude.ai with Google: emails, or ``@domain``
    for every account on a domain. Entries may be comma-separated."""
    out: set[str] = set()
    for entry in entries:
        for part in entry.split(","):
            part = part.strip().lower()
            if not part:
                continue
            if "@" not in part:
                raise ValueError(f"expected an email or @domain, got {part!r}")
            out.add(part)
    return frozenset(out)


def signs_in_with_google(google: frozenset[str] | None, email: str) -> bool:
    if not google:
        return False
    email = email.strip().lower()
    _, _, domain = email.partition("@")
    return email in google or (bool(domain) and f"@{domain}" in google)


_HOME_PROMPT_GOOGLE = """\
Make sure the user's Chrome is signed in to claude.ai as {email}. Use only \
the browser tools. Work in tabs that you open yourself and never touch any \
other tab.

1. Open https://claude.ai in a new tab and read which account is signed in \
(the account menu in the bottom left corner shows the email).
2. If it is {email}, close your tab and end with: RESULT: ok
3. {sign_in}
4. Check claude.ai now shows {email}, then close every tab you opened or that \
opened from your clicks.

Rules: never type a password and do nothing outside these steps.

End your reply with exactly one line:
RESULT: ok
RESULT: failed <one short reason>
"""


def _mail_url(email: str, mailbox: str | None = None) -> str:
    """Gmail search for the sign-in mail sent to ``email``, in the browser's
    Gmail account ``mailbox`` (its first account when None)."""
    from urllib.parse import quote

    query = f'in:anywhere newer_than:1h "secure link to Claude" to:{email}'
    base = f"u/?authuser={quote(mailbox, safe='')}" if mailbox else "u/0/"
    return f"https://mail.google.com/mail/{base}#search/" + quote(query, safe="")


def parse_mailboxes(default: str | None, pairs: list[str]) -> dict[str, str]:
    """Where each account's sign-in mail is read: {account email: Gmail
    account}, with the default under ''. ``pairs`` are ACCOUNT=MAILBOX."""
    out: dict[str, str] = {}
    if default:
        out[""] = default.strip()
    for pair in pairs:
        account, sep, mailbox = pair.partition("=")
        if not sep or not account.strip() or not mailbox.strip():
            raise ValueError(f"expected ACCOUNT=MAILBOX, got {pair!r}")
        out[account.strip().lower()] = mailbox.strip()
    return out


def mailbox_for(mailboxes: dict[str, str] | None, email: str) -> str | None:
    if not mailboxes:
        return None
    return mailboxes.get(email.lower(), mailboxes.get(""))


@dataclass(frozen=True)
class Slot:
    num: str
    email: str
    org_name: str
    org_uuid: str
    ends_at: float | None  # epoch seconds; None = unknown or no end date

    @property
    def label(self) -> str:
        org = f" [{self.org_name}]" if self.org_name else ""
        return f"{self.num}: {self.email}{org}"


@dataclass(frozen=True)
class Outcome:
    slot: Slot
    ok: bool
    detail: str
    ends_at: float | None = None

    def to_json(self) -> dict:
        return {
            "number": self.slot.num,
            "email": self.slot.email,
            "organizationName": self.slot.org_name,
            "ok": self.ok,
            "detail": self.detail,
            "loginEndsAt": _iso(self.ends_at),
        }


# -- end dates ---------------------------------------------------------------


def login_end(credentials: str | None) -> float | None:
    """Epoch seconds at which a stored login ends, or None when it has no end
    date on record (a setup-token, an API key, an unreadable credential)."""
    if not credentials:
        return None
    try:
        data = json.loads(credentials)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    oauth = data.get("claudeAiOauth", data)
    if not isinstance(oauth, dict):
        return None
    raw = oauth.get("refreshTokenExpiresAt")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or raw <= 0:
        return None
    return raw / 1000.0 if raw > 1e11 else float(raw)


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def describe_end(ends_at: float | None, now: float) -> str:
    """"ends Dec 12, 9:30 PM (in 6d)" in local time."""
    if ends_at is None:
        return "no end date on record"
    local = time.localtime(ends_at)
    hour = int(time.strftime("%I", local))
    when = f"{time.strftime('%b', local)} {local.tm_mday}, {hour}:{time.strftime('%M %p', local)}"
    left = ends_at - now
    if left <= 0:
        return f"ended {when}"
    if left < 2 * 3600:
        span = f"{max(1, int(left // 60))}m"
    elif left < 2 * DAY_S:
        span = f"{int(left // 3600)}h"
    else:
        span = f"{int(left // DAY_S)}d"
    return f"ends {when} (in {span})"


def slots(switcher) -> list[Slot]:
    """Eligible managed slots. Exclude the pinned business org before any login reads."""
    from claude_swap.profiles import reserved

    data = switcher._get_sequence_data_migrated() or {}
    out: list[Slot] = []
    accounts = data.get("accounts", {})
    for num in sorted(accounts, key=lambda n: (not str(n).isdigit(), int(n) if str(n).isdigit() else 0)):
        account = accounts[num]
        if reserved(account.get("organizationUuid", "")):
            continue
        email = account.get("email", "")
        try:
            creds = switcher.read_account_credentials(str(num), email)
        except Exception:
            creds = ""
        out.append(Slot(
            num=str(num),
            email=email,
            org_name=account.get("organizationName", "") or "",
            org_uuid=account.get("organizationUuid", "") or "",
            ends_at=login_end(creds),
        ))
    return out


def due(all_slots: list[Slot], days: float, now: float) -> list[Slot]:
    """Slots whose login ends within ``days`` (or already has)."""
    return [s for s in all_slots if s.ends_at is not None and s.ends_at - now <= days * DAY_S]


def ending_soon_lines(switcher, days: float = DEFAULT_DUE_DAYS, now: float | None = None) -> list[str]:
    """Footer for ``cswap list``: one line per slot inside the renew window."""
    now = time.time() if now is None else now
    try:
        soon = due(slots(switcher), days, now)
    except Exception:
        return []
    return [f"  {s.label}: sign-in {describe_end(s.ends_at, now)}" for s in soon]


def add_login_ends(switcher, payload: dict) -> None:
    """Add ``loginEndsAt`` (ISO 8601, UTC) to each ``cswap list --json`` row
    whose login has an end date on record. Never raises: the list must print."""
    try:
        ends = {s.num: s.ends_at for s in slots(switcher)}
        for row in payload.get("accounts") or []:
            ts = ends.get(str(row.get("number")))
            if ts is not None:
                row["loginEndsAt"] = _iso(ts)
    except Exception:
        pass


# -- dedicated browser -----------------------------------------------------------

DEFAULT_CHROME_APP = "Google Chrome"
# No extensions: a browser extension signed in to an account (Claude in Chrome)
# would offer this Chrome to every agent session on that account.
# The renderer's accessibility tree lets ``approve_in_own_chrome`` press
# Authorize through macOS accessibility: no debugger attached (claude.ai's
# browser check refuses a debugged page) and no focus taken from the user.
_CHROME_FLAGS = (
    "--no-first-run", "--no-default-browser-check", "--disable-extensions",
    "--force-renderer-accessibility",
)
APPROVE_WAIT_S = 90.0

# JXA: in Chrome process argv[0], press the "Authorize" button only when the
# page says it is signed in as argv[1]. Prints pressed, done, other <text>
# or wait.
_AX_APPROVE_JS = r"""
ObjC.import('ApplicationServices');
function run(argv) {
  const app = $.AXUIElementCreateApplication(parseInt(argv[0]));
  const email = argv[1].toLowerCase();
  function attr(e, name) {
    const out = Ref();
    if ($.AXUIElementCopyAttributeValue(e, $(name), out) !== 0) return null;
    return out[0];
  }
  function str(e, name) {
    const v = attr(e, name);
    if (!v) return '';
    try { return String(ObjC.unwrap(ObjC.castRefToObject(v)) || ''); } catch (x) { return ''; }
  }
  function kids(e) {
    const v = attr(e, 'AXChildren');
    if (!v) return [];
    const arr = ObjC.castRefToObject(v), out = [];
    for (let i = 0; i < arr.count; i++) out.push(arr.objectAtIndex(i));
    return out;
  }
  const texts = [], buttons = [];
  function walk(e, d) {
    if (d > 80) return;
    const role = str(e, 'AXRole');
    if (role === 'AXStaticText') texts.push(str(e, 'AXValue'));
    if (role === 'AXButton') {
      let label = str(e, 'AXTitle') || str(e, 'AXDescription');
      if (!label) kids(e).forEach(k => { label += str(k, 'AXValue'); });
      buttons.push([label.trim(), e]);
    }
    kids(e).forEach(k => walk(k, d + 1));
  }
  const wins = attr(app, 'AXWindows');
  if (!wins) return 'wait';
  const warr = ObjC.castRefToObject(wins);
  for (let i = 0; i < warr.count; i++) walk(warr.objectAtIndex(i), 0);
  const page = texts.join(' ');
  if (/all set up for Claude Code|sign-in was successful/i.test(page)) return 'done';
  const m = page.match(/(?:Signed|Logged) in as\s+([^\s@]+@[^\s]+)/i);
  if (!m) return 'wait';
  if (m[1].toLowerCase() !== email) return 'other ' + m[1];
  const b = buttons.find(x => x[0] === 'Authorize');
  if (!b) return 'wait';
  if (argv[2] === 'hold') return 'pressed';
  return $.AXUIElementPerformAction(b[1], $('AXPress')) === 0 ? 'pressed' : 'wait';
}
"""


class RenewBrowser:
    """Chrome folders of their own for accounts that should not share the
    pinned Chrome (``--profile-dir``): one user-data folder per account
    (``DIR/<email>``), kept signed in to claude.ai as that account.

    claude.ai approves a Claude Code sign-in link at once for an account that
    already approved Claude Code, so renewing one of these accounts only opens
    the link in that account's own Chrome: no browser driver, no switching,
    no emailed link. The identity gate in ``renew_slot`` still refuses a
    sign-in for any other account or organization."""

    def __init__(self, user_data_dir: Path, app: str = DEFAULT_CHROME_APP):
        self.user_data_dir = Path(user_data_dir).expanduser()
        self.app = app
        self._started: dict[str, Path] = {}

    def folder(self, email: str) -> Path:
        return self.user_data_dir / email.strip().lower()

    @staticmethod
    def _flag(folder: Path) -> str:
        return f"--user-data-dir={folder}"

    def _main_pids(self, folder: Path) -> list[int]:
        """Chrome's main process on ``folder`` (helpers carry --type=)."""
        flag = self._flag(folder)
        try:
            out = subprocess.run(
                ["pgrep", "-f", "--", flag], capture_output=True, text=True, check=False,
            ).stdout
        except OSError:
            return []
        pids = []
        for raw in out.split():
            try:
                cmd = subprocess.run(
                    ["ps", "-o", "command=", "-p", raw], capture_output=True, text=True, check=False,
                ).stdout
            except OSError:
                continue
            if flag in cmd and "--type=" not in cmd:
                pids.append(int(raw))
        return pids

    def open_argv(self, email: str, url: str) -> list[str]:
        """Open ``url`` in the account's Chrome, in the background. Not hidden:
        claude.ai's browser check fails in a hidden window."""
        return [
            "open", "-g", "-n", "-a", self.app, "--args", self._flag(self.folder(email)),
            *_CHROME_FLAGS, url,
        ]

    def approve_argv(self, email: str, url: str) -> list[str]:
        """The browser step for a dedicated account: open the link in its Chrome
        and press Authorize there (see ``approve_in_own_chrome``)."""
        return [
            sys.executable, "-c",
            ("import sys; from claude_swap.renew import approve_in_own_chrome as a; "
             "sys.exit(a(*sys.argv[1:]))"),
            str(self.user_data_dir), self.app, email, url,
        ]

    def check(self, email: str) -> str | None:
        """Why this account cannot be renewed here (None = it can)."""
        if not self.folder(email).is_dir():
            return (
                f"no browser folder at {self.folder(email)} "
                f"(sign it in with --open-profile {email})"
            )
        return None

    def note_start(self, email: str) -> None:
        """Remember to close the account's Chrome afterwards if it is not running now."""
        folder = self.folder(email)
        if not self._main_pids(folder):
            self._started[email.strip().lower()] = folder

    def stop(self) -> None:
        """Quit every Chrome this run started."""
        import signal

        for folder in self._started.values():
            for pid in self._main_pids(folder):
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
        self._started.clear()

    def open_for_sign_in(self, email: str, url: str = "https://claude.ai/login") -> None:
        """Open the account's folder in a normal window to sign claude.ai in by hand."""
        folder = self.folder(email)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        subprocess.run([
            "open", "-n", "-a", self.app, "--args", self._flag(folder), *_CHROME_FLAGS, url,
        ], check=False)


def approve_in_own_chrome(user_data_dir: str, app: str, email: str, url: str) -> int:
    """Open ``url`` in ``email``'s own Chrome and press Authorize once the page
    shows it is signed in as ``email``. Prints one RESULT line."""
    browser = RenewBrowser(Path(user_data_dir), app)
    subprocess.run(browser.open_argv(email, url), capture_output=True, check=False)
    deadline = time.time() + APPROVE_WAIT_S
    last = ""
    pressed_at = 0.0
    while time.time() < deadline:
        time.sleep(2)
        pids = browser._main_pids(browser.folder(email))
        if not pids:
            continue
        try:
            last = subprocess.run(
                [
                    "osascript", "-l", "JavaScript", "-e", _AX_APPROVE_JS, str(pids[0]), email,
                    "hold" if pressed_at and time.time() - pressed_at < 10 else "press",
                ],
                capture_output=True, text=True, timeout=30, check=False,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            continue
        if last == "done":
            print("RESULT: ok", flush=True)
            return 0
        if last == "pressed":
            # Wait for the success page; press again only if the button is
            # still there well after the first press (a cold page can drop it).
            pressed_at = pressed_at or time.time()
            continue
        if last.startswith("other"):
            print(f"RESULT: needs-sign-in {last[6:]}", flush=True)
            return 1
    if pressed_at:
        print(f"RESULT: failed pressed Authorize for {email} but no success page ({last})")
        return 1
    print(f"RESULT: failed the approval page never showed Authorize for {email} ({last or 'no page'})")
    return 1


# -- one renewal ---------------------------------------------------------------


def _org_label(slot: Slot) -> str:
    """What the organization picker calls this slot's organization."""
    personal = f"{slot.email}'s organization".lower()
    if not slot.org_name or slot.org_name.lower() == personal:
        return "Personal (the account's own organization, not a team)"
    return slot.org_name


def claude_prompt(
    slot: Slot, url: str, allow_switch: bool, mailboxes: dict[str, str] | None = None,
    google: frozenset[str] | None = None,
) -> str:
    if allow_switch and signs_in_with_google(google, slot.email):
        return _GOOGLE_FIRST_PROMPT.format(
            email=slot.email, org_label=_org_label(slot), url=url,
            google_steps=_GOOGLE_STEPS.format(email=slot.email, fail_line="needs-sign-in"),
        )
    if allow_switch:
        mail = _MAIL_STEPS.format(
            mail_url=_mail_url(slot.email, mailbox_for(mailboxes, slot.email)),
        )
        other = _OTHER_SWITCH.format(email=slot.email, mail_steps=mail)
    else:
        other = _OTHER_STOP
    return _CLAUDE_PROMPT.format(
        email=slot.email, org_label=_org_label(slot), url=url, other_account=other,
    )


def _browser_argv(
    browser: str, slot: Slot, url: str, claude_bin: str, allow_switch: bool,
    mailboxes: dict[str, str] | None = None, google: frozenset[str] | None = None,
    dedicated: RenewBrowser | None = None,
) -> list[str] | None:
    """Command that approves the link, or None for by-hand mode."""
    if not browser or browser == "manual":
        return None
    if dedicated is not None:
        return dedicated.approve_argv(slot.email, url)
    if browser == "claude":
        return _claude_argv(claude_bin, claude_prompt(slot, url, allow_switch, mailboxes, google))
    return shlex.split(browser)


def _claude_argv(claude_bin: str, prompt: str) -> list[str]:
    server = ChromePin().server_name
    extra = shlex.split(os.environ.get("CSWAP_RENEW_CLAUDE_ARGS", ""))
    return [
        claude_bin, "-p", prompt,
        "--allowedTools", f"mcp__{server}",
        "--no-session-persistence", *extra,
    ]


def _keep_log(switcher, source: Path, name: str) -> None:
    """Keep the browser step's output for a failed run (newest 20 kept)."""
    try:
        logs = Path(switcher.backup_dir) / "renew-logs"
        logs.mkdir(mode=0o700, exist_ok=True)
        target = logs / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}.log"
        shutil.copyfile(source, target)
        target.chmod(0o600)
        for old in sorted(logs.glob("*.log"))[:-20]:
            old.unlink()
    except OSError:
        pass


def restore_home(
    switcher, email: str, *, timeout_s: float = 420.0, claude_bin: str | None = None,
    mailboxes: dict[str, str] | None = None, google: frozenset[str] | None = None,
) -> str:
    """Sign the browser's claude.ai back in as ``email`` after renewals that
    switched it. Returns the browser step's RESULT line ('' when it left none)."""
    claude_bin = claude_bin or shutil.which("claude") or "claude"
    prompt = _home_prompt(email, mailboxes, google)
    work = Path(tempfile.mkdtemp(prefix="cswap-renew-home-"))
    log = work / "browser.log"
    try:
        with open(log, "wb") as out:
            subprocess.run(
                _claude_argv(claude_bin, prompt), env=_clean_env(), stdin=subprocess.DEVNULL,
                stdout=out, stderr=subprocess.STDOUT, timeout=timeout_s, check=False,
            )
    except (OSError, subprocess.SubprocessError):
        pass
    result = _driver_result(log)
    if result != "RESULT: ok":
        _keep_log(switcher, log, "home")
    shutil.rmtree(work, ignore_errors=True)
    return result


def _clean_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in STRIPPED_ENV and k != "CLAUDE_CONFIG_DIR"}


def _read_link(link_file: Path) -> str | None:
    try:
        for line in link_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("http"):
                return line
    except OSError:
        pass
    return None


def _auth_status(claude_bin: str, env: dict[str, str]) -> dict:
    try:
        proc = subprocess.run(
            [claude_bin, "auth", "status"], env=env, capture_output=True,
            text=True, timeout=60, stdin=subprocess.DEVNULL,
        )
        data = json.loads(proc.stdout)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        return {}


def identity_problem(slot: Slot, status: dict) -> str | None:
    """Why a finished sign-in must not be stored in ``slot`` (None = it matches)."""
    if not status.get("loggedIn"):
        return "the sign-in did not complete"
    email = str(status.get("email", ""))
    if email.lower() != slot.email.lower():
        return f"the browser approved as {email or 'an unknown account'}, not {slot.email}"
    org_id = str(status.get("orgId", "") or "")
    if slot.org_uuid and org_id and org_id != slot.org_uuid:
        got = status.get("orgName") or org_id
        return f"the browser approved for {got}, not {slot.org_name or slot.org_uuid}"
    return None


def _remove_profile(profile: Path) -> None:
    if sys.platform == "darwin":
        subprocess.run(
            ["security", "delete-generic-password", "-s", keychain_service_name(str(profile))],
            capture_output=True, check=False,
        )
    shutil.rmtree(profile.parent, ignore_errors=True)


def renew_slot(
    switcher,
    slot: Slot,
    *,
    browser: str = "manual",
    allow_switch: bool = False,
    mailboxes: dict[str, str] | None = None,
    google: frozenset[str] | None = None,
    dedicated: RenewBrowser | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
    say=print,
    claude_bin: str | None = None,
) -> Outcome:
    """Make a fresh sign-in for one slot and store it in place."""
    claude_bin = claude_bin or shutil.which("claude") or "claude"
    work = Path(tempfile.mkdtemp(prefix="cswap-renew-"))
    profile = work / "profile"
    shim_dir = work / "shim"
    link_file = work / "link.txt"
    profile.mkdir(mode=0o700)
    shim_dir.mkdir(mode=0o700)
    for name in ("open", "xdg-open"):
        shim = shim_dir / name
        shim.write_text(_SHIM, encoding="utf-8")
        shim.chmod(0o700)

    env = _clean_env()
    env["CLAUDE_CONFIG_DIR"] = str(profile)
    login_env = dict(env)
    login_env["PATH"] = f"{shim_dir}{os.pathsep}{env.get('PATH', '')}"
    login_env["CSWAP_RENEW_LINK_FILE"] = str(link_file)

    login = None
    driver = None
    try:
        with open(work / "login.log", "wb") as log:
            # stdin stays an open pipe: at EOF the login gives up on its
            # "paste code here" prompt and exits before the browser answers.
            login = subprocess.Popen(
                [claude_bin, "auth", "login", "--claudeai", "--email", slot.email],
                env=login_env, stdin=subprocess.PIPE, stdout=log, stderr=subprocess.STDOUT,
            )
        deadline = time.time() + timeout_s
        link = None
        link_deadline = time.time() + LINK_WAIT_S
        while time.time() < link_deadline and login.poll() is None:
            link = _read_link(link_file)
            if link:
                break
            time.sleep(0.5)
        if not link:
            return Outcome(slot, False, "claude auth login did not produce an approval link")

        if dedicated is not None:
            problem = dedicated.check(slot.email)
            if problem:
                return Outcome(slot, False, problem)
            dedicated.note_start(slot.email)
        argv = _browser_argv(
            browser, slot, link, claude_bin, allow_switch, mailboxes, google, dedicated,
        )
        if argv is None:
            say(f"Approve this link in a browser signed in to claude.ai as {slot.email}:")
            say(f"  {link}")
            say(f"Organization to pick: {_org_label(slot)}")
        else:
            driver_env = _clean_env()
            driver_env.update({
                "CSWAP_RENEW_URL": link,
                "CSWAP_RENEW_EMAIL": slot.email,
                "CSWAP_RENEW_ORG": slot.org_name,
                "CSWAP_RENEW_SLOT": slot.num,
            })
            with open(work / "browser.log", "wb") as blog:
                driver = subprocess.Popen(
                    argv, env=driver_env, stdin=subprocess.DEVNULL,
                    stdout=blog, stderr=subprocess.STDOUT,
                )

        driver_done_at = None
        while time.time() < deadline and login.poll() is None:
            if driver is not None and driver.poll() is not None:
                # The browser step ended; give the login a moment to catch the
                # callback, then stop waiting on a link nobody will approve.
                driver_done_at = driver_done_at or time.time()
                grace = 20
                if time.time() - driver_done_at > grace:
                    break
            time.sleep(1)

        if driver is not None and driver.poll() is None and login.poll() is not None:
            # The sign-in landed the moment the link was approved. Let the
            # browser step close its tabs before the cleanup below stops it.
            try:
                driver.wait(timeout=TIDY_WAIT_S)
            except subprocess.TimeoutExpired:
                pass

        status = _auth_status(claude_bin, env)
        problem = identity_problem(slot, status)
        if problem:
            note = _driver_result(work / "browser.log")
            if driver is not None:
                _keep_log(switcher, work / "browser.log", f"slot-{slot.num}")
            return Outcome(slot, False, problem + (f" ({note})" if note else ""))

        add = subprocess.run(
            [sys.executable, "-m", "claude_swap", "add"],
            env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=180,
        )
        if add.returncode != 0:
            tail = (add.stderr or add.stdout).strip().splitlines()[-1:] or [""]
            return Outcome(slot, False, f"cswap add failed: {tail[0]}")

        try:
            new_end = login_end(switcher.read_account_credentials(slot.num, slot.email))
        except Exception:
            new_end = None
        if slot.ends_at is not None and (new_end is None or new_end <= slot.ends_at):
            return Outcome(slot, False, "the sign-in finished but the slot's end date did not move", new_end)
        return Outcome(slot, True, "renewed", new_end)
    finally:
        for proc in (driver, login):
            if proc is not None and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
            if proc is not None and proc.stdin is not None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
        _remove_profile(profile)


def _driver_result(log: Path) -> str:
    """The browser step's last RESULT line, if it left one."""
    try:
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        if line.strip().startswith("RESULT:"):
            return line.strip()[:200]
    return ""


def alert_worthy(switcher, failed: list[Outcome], days: float, now: float) -> list[Outcome]:
    """Failures worth interrupting someone for: the login ends within ``days``
    and nobody was told about this slot in the last 20 hours."""
    state_file = Path(switcher.backup_dir) / "renew-alerts.json"
    try:
        state = json.loads(state_file.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            state = {}
    except (OSError, ValueError):
        state = {}
    picked = []
    for outcome in failed:
        ends = outcome.slot.ends_at
        if ends is None or ends - now > days * DAY_S:
            continue
        last = state.get(outcome.slot.num)
        if isinstance(last, (int, float)) and now - last < ALERT_EVERY_S:
            continue
        picked.append(outcome)
        state[outcome.slot.num] = now
    if picked:
        try:
            state_file.write_text(json.dumps(state), encoding="utf-8")
        except OSError:
            pass
    return picked


def _run_lock(switcher):
    """Hold the renew lock, or None when another renew holds it."""
    handle = open(Path(switcher.backup_dir) / "renew.lock", "w")
    try:
        if sys.platform == "win32":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle


# -- command -------------------------------------------------------------------


def _find(all_slots: list[Slot], switcher, identifier: str) -> Slot | None:
    num = switcher._resolve_account_identifier(identifier)
    for slot in all_slots:
        if slot.num == str(num):
            return slot
    return None


def main(argv: list[str], prog: str = "cswap") -> int:
    parser = argparse.ArgumentParser(
        prog=f"{prog} renew",
        description=(
            "Show when each login ends, or sign a slot in again before it does. "
            "With no arguments, lists the end dates."
        ),
    )
    parser.add_argument("account", nargs="?", help="Slot number, email or alias to renew now")
    parser.add_argument(
        "--due", nargs="?", type=float, const=DEFAULT_DUE_DAYS, default=None, metavar="DAYS",
        help=f"Renew every slot whose login ends within DAYS (default {DEFAULT_DUE_DAYS:g})",
    )
    parser.add_argument(
        "--browser", default=os.environ.get("CSWAP_RENEW_BROWSER", "manual"), metavar="HOW",
        help=(
            "How the link gets approved: 'manual' prints it and waits (default), "
            "'claude' has a headless Claude approve it with the pinned Chrome tools, "
            "anything else is run as a command with CSWAP_RENEW_URL, CSWAP_RENEW_EMAIL, "
            "CSWAP_RENEW_ORG and CSWAP_RENEW_SLOT set. Default: $CSWAP_RENEW_BROWSER"
        ),
    )
    parser.add_argument(
        "--allow-switch", action="store_true",
        help=(
            "With --browser claude: when the browser is signed in to claude.ai as another "
            "account, sign it in as the slot's account with an emailed link (read from "
            "Gmail in that browser), or with Google for --google-for accounts, and switch "
            "back afterwards"
        ),
    )
    parser.add_argument(
        "--home", default=os.environ.get("CSWAP_RENEW_HOME"), metavar="EMAIL",
        help=(
            "With --allow-switch: after the renewals, sign the browser's claude.ai back in "
            "as EMAIL. Default: $CSWAP_RENEW_HOME"
        ),
    )
    parser.add_argument(
        "--mailbox", default=os.environ.get("CSWAP_RENEW_MAILBOX"), metavar="GMAIL",
        help=(
            "With --allow-switch: the Gmail account in that browser where the sign-in "
            "mails arrive. Default: $CSWAP_RENEW_MAILBOX, else the browser's first Gmail account"
        ),
    )
    parser.add_argument(
        "--mailbox-for", action="append", default=[], metavar="ACCOUNT=GMAIL",
        help=(
            "An account whose sign-in mail arrives in a different Gmail account "
            "(repeatable). Also $CSWAP_RENEW_MAILBOX_FOR, comma-separated"
        ),
    )
    parser.add_argument(
        "--google-for", action="append", default=[], metavar="ACCOUNT",
        help=(
            "With --allow-switch: an account (email, or @domain for a whole domain) that "
            "signs in to claude.ai with Google, picked from the browser's Google accounts, "
            "instead of an emailed link (repeatable). Also $CSWAP_RENEW_GOOGLE_FOR, comma-separated"
        ),
    )
    parser.add_argument(
        "--profile-dir", default=os.environ.get("CSWAP_RENEW_PROFILE_DIR"), metavar="DIR",
        help=(
            "A folder holding one Chrome user-data folder per --profile-for account "
            "(DIR/<email>), each kept signed in to claude.ai as that account. Renewing such an "
            "account opens the approval link in its own Chrome, which claude.ai approves at "
            "once: no browser driver, no switching, no emailed link. Default: "
            "$CSWAP_RENEW_PROFILE_DIR"
        ),
    )
    parser.add_argument(
        "--profile-for", action="append", default=[], metavar="ACCOUNT",
        help=(
            "An account (email, or @domain) renewed in --profile-dir instead of the pinned "
            "Chrome (repeatable). Also $CSWAP_RENEW_PROFILE_FOR, comma-separated"
        ),
    )
    parser.add_argument(
        "--open-profile", metavar="ACCOUNT",
        help=(
            "Open ACCOUNT's folder under --profile-dir in a normal Chrome window, to sign "
            "claude.ai (and the Claude extension) in by hand, then exit"
        ),
    )
    parser.add_argument(
        "--include-active", action="store_true",
        help=(
            "Also renew the active login. Skipped by default: the live session still holds "
            "the old sign-in and the next switch stores that one back over the new one"
        ),
    )
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_S, metavar="SECONDS",
                        help="Give up on one slot after this long (default 600)")
    parser.add_argument("--on-fail", metavar="CMD",
                        help="Run CMD with one summary line appended when a renewal fails")
    parser.add_argument("--on-fail-days", type=float, default=2.0, metavar="DAYS",
                        help="Only run --on-fail for a login that ends within DAYS (default 2), "
                             "at most once per slot in 20 hours")
    parser.add_argument("--dry-run", action="store_true", help="Say what would be renewed, change nothing")
    parser.add_argument("--json", action="store_true", help="Machine-readable output")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    args = parser.parse_args(argv)
    env_pairs = [p for p in os.environ.get("CSWAP_RENEW_MAILBOX_FOR", "").split(",") if p.strip()]
    try:
        mailboxes = parse_mailboxes(args.mailbox, [*env_pairs, *args.mailbox_for])
        google = parse_google([os.environ.get("CSWAP_RENEW_GOOGLE_FOR", ""), *args.google_for])
        in_profile = parse_google([os.environ.get("CSWAP_RENEW_PROFILE_FOR", ""), *args.profile_for])
    except ValueError as exc:
        parser.error(str(exc))

    dedicated = None
    if args.profile_dir:
        dedicated = RenewBrowser(
            Path(args.profile_dir), os.environ.get("CSWAP_RENEW_CHROME_APP", DEFAULT_CHROME_APP),
        )
    if args.open_profile:
        if dedicated is None:
            parser.error("--open-profile needs --profile-dir")
        dedicated.open_for_sign_in(args.open_profile)
        print(
            f"Opened {dedicated.folder(args.open_profile)}. Sign claude.ai in as "
            f"{args.open_profile}, then quit that Chrome."
        )
        return 0
    if in_profile and dedicated is None:
        parser.error("--profile-for needs --profile-dir")

    from claude_swap.switcher import ClaudeAccountSwitcher

    switcher = ClaudeAccountSwitcher(debug=args.debug)
    now = time.time()
    all_slots = slots(switcher)

    if args.account is None and args.due is None:
        if args.json:
            print(json.dumps({"accounts": [
                {"number": s.num, "email": s.email, "organizationName": s.org_name,
                 "loginEndsAt": _iso(s.ends_at),
                 "daysLeft": None if s.ends_at is None else round((s.ends_at - now) / DAY_S, 2)}
                for s in all_slots
            ]}, indent=2))
        else:
            for s in sorted(all_slots, key=lambda s: (s.ends_at is None, s.ends_at or 0)):
                print(f"  {s.label}: {describe_end(s.ends_at, now)}")
        return 0

    if args.account is not None:
        slot = _find(all_slots, switcher, args.account)
        if slot is None:
            print(f"No managed account matches {args.account!r}", file=sys.stderr)
            return 2
        targets = [slot]
    else:
        targets = due(all_slots, args.due, now)

    say = (lambda *_a, **_k: None) if args.json else (lambda *a, **k: print(*a, flush=True, **k))
    if args.due is not None:
        say(time.strftime("%Y-%m-%d %H:%M renew --due ") + f"{args.due:g}")
    if not targets:
        if args.json:
            print(json.dumps({"renewed": [], "failed": []}))
        else:
            print(f"No login ends within {args.due:g} days.")
        return 0

    lock = None if args.dry_run else _run_lock(switcher)
    if lock is None and not args.dry_run:
        print("Another cswap renew is running; nothing done.", file=sys.stderr)
        return 0

    try:
        sequence = switcher._get_sequence_data_migrated() or {}
        active_num = str(sequence.get("activeAccountNumber") or "")
    except Exception:
        active_num = ""

    outcomes: list[Outcome] = []
    try:
        _renew_targets(
            switcher, targets, args, active_num, now, say, mailboxes, google,
            in_profile, dedicated, outcomes,
        )
    finally:
        if dedicated is not None:
            dedicated.stop()

    # Only the pinned Chrome's claude.ai sign-in needs putting back.
    pinned_used = any(not signs_in_with_google(in_profile, o.slot.email) for o in outcomes)
    if pinned_used and args.browser == "claude" and args.allow_switch and args.home:
        result = restore_home(switcher, args.home, mailboxes=mailboxes, google=google)
        say(f"browser back on {args.home}: {result or 'no result reported'}")
    return _report(switcher, outcomes, args, now)


def _renew_targets(
    switcher, targets, args, active_num, now, say, mailboxes, google, in_profile, dedicated,
    outcomes,
) -> None:
    for slot in targets:
        say(f"{slot.label}: sign-in {describe_end(slot.ends_at, now)}")
        if args.dry_run:
            say("  would renew")
            continue
        if slot.num == active_num and not args.include_active:
            outcomes.append(Outcome(
                slot, False, "it is the active login; it renews once another login is active",
            ))
            say("  skipped: it is the active login (renews once another login is active)")
            continue
        own = dedicated if signs_in_with_google(in_profile, slot.email) else None
        outcome = renew_slot(
            switcher, slot, browser=args.browser, allow_switch=args.allow_switch,
            mailboxes=mailboxes, google=google, dedicated=own,
            timeout_s=args.timeout, say=say,
        )
        outcomes.append(outcome)
        if outcome.ok:
            say(f"  renewed: now {describe_end(outcome.ends_at, time.time())}")
        else:
            say(f"  not renewed: {outcome.detail}")


def _report(switcher, outcomes, args, now) -> int:
    failed = [o for o in outcomes if not o.ok]
    if args.json:
        print(json.dumps({
            "renewed": [o.to_json() for o in outcomes if o.ok],
            "failed": [o.to_json() for o in failed],
        }, indent=2))
    loud = alert_worthy(switcher, failed, args.on_fail_days, now) if args.on_fail else []
    if loud:
        parts = [
            f"{o.slot.email}{' [' + o.slot.org_name + ']' if o.slot.org_name else ''} "
            f"({describe_end(o.slot.ends_at, now)}): {o.detail}"
            for o in loud
        ]
        message = "cswap renew could not renew: " + "; ".join(parts)
        try:
            subprocess.run([*shlex.split(args.on_fail), message], timeout=120, check=False)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"--on-fail command failed: {e}", file=sys.stderr)
    return 1 if failed else 0
