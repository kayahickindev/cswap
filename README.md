# cswap

This fork of Onur Cetinkol’s [claude-swap](https://github.com/realiti4/claude-swap) supports Pro, Max and Team accounts in Claude Code and VS Code. Switch manually, run accounts in parallel or track them in the live dashboard.

## Installation

### Install or update this fork

Both versions provide `cswap`. This command replaces the upstream installation. Rerun it to update the fork.

```bash
uv tool install --force "claude-swap[menubar] @ git+https://github.com/kayahickindev/cswap"
```

[Add your accounts](#usage), then run `cswap auto` in a terminal or `cswap menubar --install-service` with *Settings → Auto-switch accounts* enabled.

### Fork features

- [Personal and business profiles](#personal-and-business-profiles) keep two native Claude Code sign-ins and histories separate.
- [Automatic switching](#automatic-switching) accounts for refusals, recent usage and manual choices. [Herdr](https://herdr.dev) can resume stalled sessions. `best` is the default. Opt into `consume-first` for upcoming resets or `tiered` for model limits. `weeklyBurnPctPerHour` defaults to 5 percentage points per active hour.
- [Chrome](#keep-chrome-connected-when-the-account-changes) keeps a separate sign-in across switches.
- [Desktop on macOS](#make-the-claude-desktop-app-follow-macos) can follow the active account. This is experimental, with automated tests only.

### Personal and business profiles

Use these commands for one person's Pro or Max subscription and their own Team Premium seat. First bind each profile to its exact email and Claude organization UUID. The organizations must differ even if you use the same address. Use the values from your account settings or the email and orgId shown by [Claude Code's local identity check](https://code.claude.com/docs/en/cli-reference). Keep those values private.

```bash
cswap personal init --email "$PERSONAL_EMAIL" --org "$PERSONAL_ORG"
cswap business init --email "$WORK_EMAIL" --org "$WORK_ORG"
cswap personal login
cswap business login
cswap personal status
cswap business status
```

Then type `cswap personal` or `cswap business` from the folder you want to use. Each command opens a new interactive session after checking the account, native sign-in method, directory, organization and subscription. Business requires an explicit Premium tier in local status. Missing or unfamiliar status, mismatched identity and inherited API credentials cannot supply a fallback. No session is imported and no chat opens during login or status checks.

Each profile has its own [Claude Code configuration directory](https://code.claude.com/docs/en/authentication) under `~/.cswap-profiles/`. Identity files contain just the email and organization. Claude Code controls its own sign-in. Keep this folder private. Repeating init with the same values is safe. It refuses to replace an existing identity.

Binding business reserves that organization from the default switch, session and renewal commands. The switcher also excludes unclassified slots while the binding exists. Before upgrading, disable existing work slots in any older switcher still running. To see those slots anyway, run `cswap list --include-business`. To move the default login to one on purpose, run `cswap switch <num> --include-business`. Every session on the default login follows. The choice holds like any manual switch. By default, automatic rotation skips all business slots. Close older sessions normally. This feature cannot revoke access, clear previously shared history or change a running process. Plain `claude`, Desktop, direct account management and Codex are separate.

To put an existing subscription in automatic rotation, check the slot with `cswap list --include-business` and run `cswap enable <num> --include-business` for each seat you want. The auto engine can then poll and activate that account on the default login. All sessions using that login follow its switches. Usual usage limits, cooldowns and manual overrides apply. A grant applies to the selected account in the pinned organization. Other seats, native profile directories, manual switch requirements, session access and renewal stay unchanged. Run `cswap disable <num>` to withdraw the grant. Disabling the current account leaves it active until you switch away.

The check is local and takes place at launch. It does not confirm server-side access, prevent a later in-app account change or isolate files in your working directory. Use separate working folders and close the session before changing accounts. These commands use the profile's own settings with managed policy and strict MCP configuration. They do not carry over default or project settings, extensions or arbitrary launch flags. Use the organization's required managed environment for restricted data.

### Banked resets

Run `cswap list` for Claude or `cswap codex list` for managed Codex accounts. `cswap codex status` reads the current Codex login, even without managed slots. The [NotchLimits companion](https://github.com/kayahickindev/NotchLimits) shows these balances beside each account on macOS.

- The existing signed-in usage reads supply the balance. Nothing here buys or uses a reset, changes the account selection, or adds resets to the quota used for switching.
- [Claude resets](https://support.claude.com/en/articles/17007452-what-is-a-limit-reset) can cover a session, a week, all limits or Fable. The reader identifies cswap and the installed Claude Code version when it can verify the native, Homebrew or npm install path. The optional reset data may be missing on older clients or other installs.
- [Codex resets](https://help.openai.com/en/articles/20001498-how-resets-work-in-codex) come from the app server. A full reset covers the main allowances on that plan. When only a count is available, the type is unspecified until a detailed reading. Automatic refreshes and purchase offers do not count.

With `--json`, `usage.bankedResets` is an array of groups like `{"kind":"fable","count":2,"expiresAt":"2027-03-09T07:59:00Z"}`. Sum the counts, not the number of groups. A missing field means unknown. An empty array means zero. Paused grants carry `paused: true`. A reset can be banked even while redemption is temporarily unavailable. Expired grants drop out on cached reads. Restart a running auto service after updating so its reads include resets.

### Codex

**Use `cswap codex add` to sign in.** `codex login` overwrites the active stored login. Each login has its own folder. `~/.codex/auth.json` points to the active one so refreshes reach the right account.

- `cswap codex add --adopt` takes the current login. `cswap codex list` shows 5-hour and weekly usage.
- `cswap codex home <dir>` selects the rotating home. Logins pinned to other homes stay outside rotation.
- `cswap codex auto` moves new sessions to the login with the most room before the current one runs out. Add `--install-service` to keep it running.

Existing sessions keep their original login. After a switch, Herdr agents on the rotating home resume the same conversation (`codex resume`) when idle, or immediately with “continue” if rate-limited. The home’s running app-server daemon restarts too. An orchestrator can instead call `cswap codex sync --agent NAME` before each task.

---

**Upstream only.** The installation and update commands below are for the original claude-swap. To keep this fork, use [the fork command](#install-or-update-this-fork).

### Using uv (recommended)

```bash
uv tool install claude-swap
```

### Using pipx

```bash
pipx install claude-swap
```

### From source

```bash
git clone https://github.com/realiti4/claude-swap.git
cd claude-swap
uv sync
uv run cswap help
```

### Updating

```bash
cswap upgrade          # uv/pipx installs on macOS/Linux: auto-detects and upgrades
# or run your installer directly:
uv tool upgrade claude-swap
pipx upgrade claude-swap
```

## Usage

### Add your first account

Log into Claude Code with your first account, then:

```bash
cswap add
```

### Add more accounts

Log in with another account, then:

```bash
cswap add
```

Do not run `/logout` first: current Claude Code may revoke the refresh token stored for the account you are leaving.

### Switch accounts

Rotate to the next account:

```bash
cswap switch
```

Or switch to a specific account:

```bash
cswap switch 2
cswap switch user@example.com
cswap switch dev                # or by alias, once set with `cswap alias 2 dev`
```

Not sure which one? `cswap list` is the dashboard — every account's 5-hour and 7-day usage and reset times at a glance:

```bash
cswap list
```

Or let claude-swap auto-pick by remaining quota — `cswap switch --strategy best` (most quota left) or `--strategy next-available` (skip rate-limited accounts).

**Note:** You usually don't need to restart — on Linux/Windows the new account is picked up automatically, and on macOS after the Keychain cache expires. To apply it instantly, restart Claude Code or reopen the VS Code extension tab. See [Tips](#tips) for the per-platform details.

### Automatic switching

Let claude-swap watch your usage and switch for you. When the active account's 5-hour or 7-day window reaches the threshold (default 90%), it switches to the account with the most quota left — before you hit the limit, and safe to run while Claude Code is working:

```bash
cswap auto                     # foreground loop, polls every 60s
cswap auto --threshold 80      # switch earlier
cswap auto --model Fable       # also switch when the Fable weekly limit is hit
cswap auto --once              # single check-and-switch, for cron/scripts
cswap auto --dry-run           # log what it would do, never switch
cswap auto --strategy consume-first   # burn the soonest-resetting account first
cswap auto --strategy tiered --model Fable --threshold 99 --model-threshold 90
```

<details>
<summary>How it behaves & advanced usage</summary>

- Runs safely alongside Claude Code: switches take the same credential locks Claude Code uses, so a swap never collides with a token refresh.
- A cooldown (default 5 min) and a hysteresis margin stop it flip-flopping near the threshold: a proactive switch only lands on an account that's below the threshold *and* better than the current one by the margin — a candidate that clears the margin is always taken, but two accounts hovering at the line never ping-pong. When every account is exhausted it keeps checking on a bounded slow cadence, waking sooner for an imminent reset.
- **Strategies** (`--strategy`, or `cswap config set autoswitch.strategy`): `best` (default) stays put until the active account nears its limit, then moves to the account with the most quota left. `consume-first` proactively keeps you on the account whose **weekly window resets soonest** — use-it-or-lose-it — switching to a sooner-resetting account (with room to spare) even below the threshold, so perishable weekly quota isn't wasted. With `autoswitch.model` set, an account's weekly reset is its model row's reset, or its 7-day reset when it reports no model row. Only accounts whose 5h window is at or under 75% count as having room (when none do, the most headroom wins), and an early move needs a weekly reset at least an hour sooner, so accounts sharing a reset hour never trade places. An account that reports a 5h window (a Team seat) comes before every account that does not (a Max account since November 2026) while its 5h window has room: a weekly-only account hands off to such a seat, and a seat never leaves for a weekly-only account below the threshold. The preference follows the response, so it ends by itself if every account reports a 5h window or none does. Weekly-only weeks are planned earliest deadline first: each needs (threshold - 7d pct) / `weeklyBurnPctPerHour` hours, and when the weeks ending by some reset need that time plus a two-hour margin, the week ending first goes ahead of the seats. The account spending it holds it while the weeks would need the time left at twice the planned hours, so running ahead of plan does not hand it back and forth. `cswap config set autoswitch.weeklyBurnPctPerHour 0` turns this off. A seat spends its week only through 5h windows, and one full window is about 16% of it. When the rest of a seat's week needs more than half of the windows it has left, that seat goes ahead of everything, including a closing weekly-only week, until its 5h window is full. With `autoswitch.drainFirst` on, the active login is drained before moving to another of its kind, except between seats of one organization: they share a prompt cache, so the seat whose week ends sooner takes over right away. `tiered` requires `autoswitch.model`: it rotates usable model quota at `modelThreshold` (default 90%), ranked the same way as consume-first on the model's own weekly reset, drains the final model allocation near `threshold`, then ignores exhausted model rows and drains account-wide quota in weekly-reset order. A model reset immediately returns it to model mode. The final drain margin adapts from one point up to ten points based on recent burn, covering one polling interval plus the macOS credential pickup tail.
- **Manual selection wins**: an explicit switch from the CLI, TUI, or menu bar holds the selected account through its current relevant quota cycle, and so does an account change cswap did not make (a Claude Code `/login`). Auto-switch resumes when that account reaches the adaptive drain boundary, its relevant weekly/model quota resets, its token is rejected, its usage stays unreadable for 30 minutes, or an eight-day safety cap expires. Picking an account whose model quota is already spent holds it on its account-wide 5h/7d quota instead, since it still serves every other model. The manual switch and scheduler share a lock, so a background tick cannot immediately undo the selection.
- An at-limit or failover escape lands on an account below the threshold whenever one exists, so it never takes two switches to settle.
- The usage endpoint lags the limit Anthropic enforces, so sessions can be refused while the active account still reads a few points short. Claude Code records each refusal in its session transcript with the window that refused it, and the loop treats a refusal on one of the active account's current windows as that account being at its limit: it switches on the next check, past the cooldown and any manual hold. Refusals from the first 90 seconds after a login change are ignored, since they can still come from the previous login.
- A session refused on its limit waits for that window's reset and does not notice the new login. If you run Claude Code in [Herdr](https://herdr.dev), the loop sends `continue` to every Claude pane still showing the "Usage limit reached" banner, 45 seconds and again 150 seconds after any account change. Turn it off with `cswap config set autoswitch.resumeStalled false`.
- A Claude Code update can make a login change stop sessions outright (2.1.339 began refusing to send from a session that started on another account, until `CLAUDE_CODE_DISABLE_ACCOUNT_DIALOG=1` was set). For 15 minutes after any account change the loop counts the sessions whose transcript recorded a login-related refusal. Three sharing one refusal logs a `stall` event and, if `autoswitch.stallAlertCommand` is set, runs that command with a short message as its last argument, at most once in six hours per kind of refusal. Change the count with `autoswitch.stallAlertSessions`; 0 turns it off.
- Usage polling is adaptive — a couple of accounts per check, busy alternates watched more closely, and exhausted ones checked about every ten minutes (or slower after 429s) — so API traffic stays flat no matter how many accounts you manage.
- It fails safe: if a usage check errors it keeps trusting the last-known numbers while retries back off, and an expired token on an idle machine makes it hold rather than fail over (Claude Code refreshes the token on your next message).
- An account whose refresh token has died is quarantined and reported until you either log in with it and re-run `cswap add --slot N`, or replace its stored credentials from a known-good export — a plain `cswap import backup.cswap` replaces dead-token slots on its own (`--force` is still required to replace other existing accounts; note a stale export can carry an already-superseded token). API-key accounts are never rotated onto unless you pass `--include-api-key-accounts`.
- To hold an account out of rotation yourself — a work account you don't want touched, one you're resting — run `cswap disable <num|email>`; `cswap enable <num|email>` puts it back. Disabled accounts are skipped by auto-switch, bare `cswap switch`, and the `best` / `next-available` strategies, but stay fully managed and remain a valid explicit `cswap switch <num|email>` target. They show a `(disabled)` marker in `cswap list`, in the [TUI](#interactive-dashboard-tui), and in the [menu bar](#menu-bar-macos) — both of which also let you toggle the state in place (TUI: menu → *Disable / enable account…*; menu bar: *Disable / enable account*).
- By default only the account-wide 5h/7d windows drive switching. If you work on one model and hit its **weekly per-model limit** first (e.g. Fable), add `--model Fable` (or `cswap config set autoswitch.model Fable`) to fold that model's window into the decision, so it switches off an account whose model quota is spent even while its 5h/7d windows still have room.
  - **Model names** are Anthropic's own per-model `display_name`s, matched case-insensitively. The exact strings for your accounts are the per-model rows in `cswap list` (e.g. a line reading `Fable: 100%`).

For cron/systemd timers, `--once` reports the outcome in its exit code (`0` switched, `1` error, `2` nothing to do, `3` blocked — no viable target), and `--json` emits one JSON event per line:

```bash
*/5 * * * * cswap auto --once --json >> ~/.cswap-auto.log 2>&1
```

Defaults like the threshold and cooldown are configurable with `cswap config set autoswitch.threshold 80` — flags override them (see [Configuration](#configuration)).

</details>

### Run multiple accounts at the same time (session mode)

Launch Claude Code as a specific account in the current terminal only — every other terminal and the VS Code extension stay on your default account, so two accounts can work in parallel.

```bash
cswap run 2                     # launch Claude Code as account 2, here only
cswap run user@example.com      # by email
cswap run 2 -- --resume         # everything after '--' is forwarded to claude
cswap run 2 --share-history     # share your chat history with this account too
cswap run 2 --require-session   # refuse rather than run plain claude if 2 is the default login
```

Sessions use your normal `~/.claude` setup (settings, CLAUDE.md, skills, MCP servers, etc.), but each account keeps its own chat history — pass `--share-history` if you want your accounts to continue the same conversations.

Running the account that is already your default login launches plain `claude` on that login instead of a session (a second copy of the active credential would go stale). Scripts that need the isolation guaranteed can pass `--require-session`, which refuses in that case instead.
  
A session refreshes its own copy of the account's token, so once it exits, the credential it rotated is captured back into the account's stored backup before a switch or usage check uses that backup. While a session is still running, `cswap switch` refuses to move the default login onto its account if the stored backup has already fallen behind (activating it could only fail); exit the session first, or pick another account. While a session runs, its account's usage is read with the session's own credential and never refreshed by cswap; a read the server refuses shows as token expired, and is not requested again, until the session renews the credential on its next call.

<details>
<summary>Sharing details — MCP servers & chat history</summary>

- With `--share-history`, a session started under one account shows up in `--resume` under the others, and nothing already saved is lost.
- User-scope MCP servers (`claude mcp add -s user`) are mirrored from your default profile on every launch — manage them there; changes made inside a session don't persist. Definitions are copied as-is (including inline `env`/`headers` values), but MCP OAuth logins are not — HTTP servers may ask you to authenticate once per profile via `/mcp`.
- `--no-share` turns sharing off and removes the mirrored MCP config (profiles that never mirrored are left alone).

</details>

<details>
<summary>Map accounts to directories — auto-pick per repo</summary>

Bind a directory to an account, and a bare `cswap run` there launches that account in session mode — e.g. work account in work repos, personal elsewhere:

```bash
cswap map 2 ~/work/client-app   # map a directory to account 2
cswap map user@example.com      # map the current directory
cswap map                       # list mappings
cswap unmap ~/work/client-app   # remove one (defaults to current directory)

cd ~/work/client-app/src
cswap run                       # → account 2, session mode
```

Subfolders inherit the nearest mapped ancestor. In an unmapped directory, `cswap run` just launches plain `claude` with your default login. Mappings are per-machine (not part of `cswap export`) and are cleaned up when their account is removed.

</details>

### Make the Claude desktop app follow (macOS)

The desktop app keeps one sign-in. cswap can keep one per account and move the app onto whichever account Claude Code is using. Connect each account once:

```bash
cswap desktop connect 2       # the app is signed in as account 2 right now
cswap desktop new             # park that sign-in and reopen the app signed out
cswap desktop connect 4       # after signing the app in as account 4
```

After that, a manual `cswap switch` quits the app, moves it to the new account and reopens it (a few seconds). `cswap auto` never restarts an open app, because it cannot tell whether a chat is mid-reply; it switches the app the next time it finds it closed. `cswap desktop` shows the status, `cswap desktop switch` moves the app now, and `cswap desktop off` stops following.

Each account's sign-in files are parked under `~/.claude-swap-backup/desktop/logins/` and moved in and out by rename, so nothing is copied. The Cowork VM, caches, MCP server config and Code-tab session list stay shared. This uses the app's undocumented storage, so an app update can break it; a failure is logged and never blocks the Claude Code switch. This feature is experimental: it is covered by tests but has not yet been tried against a real desktop app.

### Keep Chrome connected when the account changes

The Claude in Chrome extension only connects to a session signed into the same claude.ai account as the extension, and Claude Code's built-in Chrome tools connect as the session's account. So after a switch you get "Browser extension is not connected", and `/chrome` → Reconnect only lasts until the next one.

Claude Code can also run its Chrome tools as a separate MCP server (`claude --claude-in-chrome-mcp`), which connects to Chrome with its own sign-in. `cswap chrome` gives that server a permanent sign-in on the extension's account:

```bash
cswap chrome setup     # one time
cswap chrome status    # pinned account, server, built-in default
cswap chrome test      # which browsers the pinned account can reach
cswap chrome undo      # remove it and restore the earlier setting
```

`setup`:

1. Signs a separate folder (`~/.claude-chrome`) into the account your Chrome extension uses. The sign-in page uses whichever claude.ai account your browser is logged into, so check that first. This is an independent sign-in, never a copy of an account cswap manages: two copies of one login refresh against each other and the loser stops working.
2. Adds a user-level MCP server named `chrome` that runs the Chrome tools with that folder. Sign-in variables in the environment (`CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`) are removed for it, so they can't override the pinned sign-in.
3. Turns off the built-in Chrome tools by default (`claudeInChromeDefaultEnabled`), so sessions load one set of browser tools. The earlier setting is saved, and `undo` puts it back.

New sessions get the tools as `mcp__chrome__*`; open sessions keep the old ones until they restart. Good to know:

- **Organization policy.** Whether Claude in Chrome is allowed is decided by the pinned account's organization. If the organization your sessions are signed into has turned off Claude in Chrome, don't use this to get around that; `setup` points it out when the two organizations differ.
- **Model usage.** Your session's own work runs on your session's account. Whether any browser tool (such as `find`) makes its own model requests as the pinned account hasn't been measured.
- **Names.** `claude-in-chrome` is reserved by Claude Code, so the server is called `chrome` (`CSWAP_CHROME_NAME` changes it). If a different server already uses the name, `setup` stops instead of touching it, and `undo` only removes the server it created.
- **Several configuration folders.** The server is registered in the Claude Code configuration you run `setup` from; run it once per `CLAUDE_CONFIG_DIR` you use.
- **Not a documented interface.** `--claude-in-chrome-mcp` isn't one of Claude Code's documented options, so an update can change it. `cswap chrome test` shows whether it still works.

### Interactive dashboard (TUI)

Run `cswap` on its own (or `cswap tui`) for the full-screen dashboard: live usage for every account, switching, and the auto-switcher, all keyboard-driven. `cswap watch` opens it straight to the live monitor. Works on macOS, Linux, and Windows.

<img src="assets/tui-watch.png" width="760" alt="cswap watch — live 5h/7d usage bars for every account, with reset times and the active account marked">

### Refresh expired tokens

If an account's token expires, log back into Claude Code with that account and re-run:

```bash
cswap add
```

This will update the stored credentials without creating a duplicate.

### Renew a login before it ends

A Claude Code login has a fixed end date, about four weeks after the sign-in. Refreshing does not move it; past that date the slot reads "re-login needed". `cswap renew` shows the dates and signs a slot in again without touching your live session or any other slot:

```bash
cswap renew                       # when each login ends
cswap renew 3                     # sign slot 3 in again now (prints a link to approve)
cswap renew --due 5               # renew every slot that ends within 5 days
cswap renew --due --browser claude --allow-switch --home you@example.com
```

The link has to be approved in a browser signed in to claude.ai as that account. `--browser manual` (the default) prints it and waits. `--browser claude` has a headless Claude approve it with the pinned Chrome tools (`cswap chrome setup`); with `--allow-switch` it also signs the browser in as the slot's account using claude.ai's emailed link, read from Gmail in that browser, and `--home` signs the browser back in as your usual account afterwards. `--mailbox you@example.com` names the Gmail account where those mails arrive, and `--mailbox-for other@gmail.com=other@gmail.com` (repeatable) sends one login's lookup to a different Gmail account signed in to the same browser. Anything else is run as your own command with `CSWAP_RENEW_URL`, `CSWAP_RENEW_EMAIL`, `CSWAP_RENEW_ORG` and `CSWAP_RENEW_SLOT` set. `CSWAP_RENEW_CLAUDE_ARGS` adds arguments to the headless Claude (for example `--model sonnet`).

A sign-in approved as the wrong account or organization is thrown away, never stored. The active login is skipped until another login is active (`--include-active` overrides). `--on-fail CMD` runs your command with a one-line summary when a login that ends within two days could not be renewed. `cswap list` names logins ending within five days, and `cswap list --json` carries `loginEndsAt` per account. Schedule `cswap renew --due` daily (launchd, cron) to keep every slot alive.

### Other commands

```bash
cswap run 2                     # Run an account in this terminal only (session mode)
cswap auto                      # Auto-switch when nearing rate limits (see above)
cswap config                    # Show or edit settings (see Configuration below)
cswap list                      # Show all accounts with 5h/7d usage and reset times
cswap list --token-status       # Add source-labelled OAuth token diagnostics
cswap status                    # Show current account
cswap add --slot 3              # Add account to a specific slot (prompts before overwrite)
cswap add --alias dev           # Add account and give it a short alias
cswap remove 2                  # Remove an account
cswap disable 2                 # Hold an account out of auto-rotation (keeps its login)
cswap enable 2                  # Return a disabled account to rotation
cswap alias 2 dev               # Give an account a short alias (usable anywhere NUM|EMAIL is)
cswap alias 2 --unset           # Remove an account's alias
cswap alias                     # List all aliases
cswap move 2 1                  # Assign an account to a slot (relocates to an empty slot, swaps if taken)
cswap unclaimed                 # List stashed credential entries (slot + why they were stashed)
cswap unclaimed --purge ID      # Drop one (deletes its bytes; recover with /login + `cswap add`)
cswap tui                       # Interactive dashboard (also: bare `cswap`)
cswap watch                     # Dashboard, opened on the live watch page
cswap upgrade                   # Upgrade claude-swap to the latest version
cswap purge                     # Remove all claude-swap data
```

The original flag spellings (`cswap --switch`, `cswap --list`, ...) keep working.

## Tips

- **Do you need to restart after switching?** Usually not. On **Linux and Windows**, credentials are stored in a file and Claude Code re-reads them whenever that file changes, so the new account takes effect on your next message — no restart needed. On **macOS**, credentials live in the Keychain, which Claude Code caches for about 30 seconds; a running session picks up the switch once that cache expires. Restart Claude Code (or close and reopen the VS Code extension tab) only if you want the change to apply instantly.
- **Continuing sessions after switching:** You can keep using the same Claude Code session after switching — run `cswap switch` in any terminal and carry on. If you'd prefer a clean start, close and reopen Claude Code (or the VS Code extension tab) and use `--resume` to pick your previous session. Either way, the first message on the new account may use extra usage as its conversation cache rebuilds.

## How it works

- Backs up OAuth tokens and config when you add an account
- Swaps only the account-specific Claude login when you switch accounts;
  live account-independent OAuth state (such as MCP server logins) is
  preserved instead of being overwritten by a slot's older snapshot
- Account credentials stored securely using platform-appropriate methods
- Switches (manual and automatic) hold Claude Code's own credential locks while writing, so a swap never interleaves with a token refresh
- Auto-switch freshens a target's token before activating it, and quarantines accounts whose refresh token has died (recover by re-adding it with `cswap add --slot N`, or by replacing its stored credentials from a known-good export — a plain `cswap import backup.cswap` replaces dead-token slots automatically)
- Usage numbers refresh every few minutes — faster for an account being used or close to switching, slower for idle ones — keeping cswap comfortably inside Anthropic's rate limits however many dashboards you keep open on a machine. An age note like `· 6m ago` just means the next scheduled check hasn't come yet, not that something is stuck.

## Data locations

| Platform | Credentials | Config backups |
|----------|-------------|----------------|
| Windows | File-based (inside the backup directory, under `credentials/`) | `~/.claude-swap-backup/` |
| macOS | macOS Keychain | `~/.claude-swap-backup/` |
| Linux / WSL | File-based (inside the backup directory, under `credentials/`) | `${XDG_DATA_HOME:-~/.local/share}/claude-swap/` |

Session-mode profiles (`cswap run`) live under the backup directory in `sessions/`. Tool preferences (`settings.json`) and auto-switch state (`autoswitch_state.json` — cooldown, quarantined accounts, and any active manual override; delete it to reset) live in the backup directory root.

On Linux/WSL, set `XDG_DATA_HOME` to override the default location.

## Menu bar (macOS)

<details>
<summary>Optional macOS menu bar app — usage at a glance, click to switch</summary>

Needs the `menubar` extra (macOS only):

```bash
uv tool install 'claude-swap[menubar]'   # or: pipx install 'claude-swap[menubar]'
cswap menubar
```

Shows every account's 5h / 7d / spend usage and switches with a click (specific / rotate / best / next-available), plus the TUI's add / disable-enable / remove / refresh actions. Enable *Settings → Auto-switch accounts* to run the same engine as [`cswap auto`](#automatic-switching) in the background; it shares the `autoswitch.*` settings, so the menu bar and CLI stay in sync. Off until you turn it on.

**Keep it running without a terminal.** `cswap menubar` runs in the foreground, so the status item dies with the terminal that started it and does not come back after a reboot. `--install-service` hands it to launchd instead — starts at login, restarts on crash, no `.app` bundle:

```bash
cswap menubar --install-service     # start now, and at every login
cswap menubar --service-status      # installed? loaded? pid?
cswap menubar --uninstall-service   # stop it and remove the plist
```

The agent lives at `~/Library/LaunchAgents/com.cswap.menubar.plist` and logs to `~/Library/Logs/com.cswap.menubar.{log,err}`. It pins the `cswap` console script, whose path survives an upgrade — but the running process keeps the old build until it restarts, so after `cswap upgrade` either re-run `--install-service` or `launchctl kickstart -k gui/$(id -u)/com.cswap.menubar`.

</details>

## Advanced

### Configuration

Tool preferences live in `settings.json` in the backup root; `cswap config` reads and edits it with validation, so you never have to find the file or guess valid ranges.

<details>
<summary>Commands & usage</summary>

```bash
cswap config                              # list effective settings ("(default)" = not set)
cswap config get autoswitch.threshold
cswap config set autoswitch.threshold 80  # validated: rejects out-of-range values loudly
cswap config set autoswitch.model Fable   # per-model switching (see "auto"); Fable,Opus for several
cswap config set autoswitch.strategy tiered
cswap config set autoswitch.modelThreshold 90
cswap config unset autoswitch.threshold   # back to the default
cswap config path                         # where settings.json lives
```

`cswap config --help` lists every key with its valid range and default. Hand-editing the file still works — `cswap config` is just a safer front door. `list` and `get` take `--json` for scripting.

</details>

### Backup and migration

Move account data between machines or back it up:

```bash
cswap export backup.cswap                    # All accounts to a file
cswap export backup.cswap --account 2        # One account
cswap export backup.cswap --full             # Include full ~/.claude.json and credential object (same-PC backup)
cswap import backup.cswap                    # Skips accounts that already exist
cswap import backup.cswap --force            # Overwrite existing
```

The export file is plaintext JSON and, by default, carries only each account's own login — machine-shared MCP/plugin OAuth tokens and the device token stay on the source machine (`--full` keeps everything, for same-PC backups). If you need encryption, pipe through your tool of choice (e.g. `cswap export - | gpg -c > backup.gpg`).

If an imported account is the one you're currently logged in as, activate the imported credentials with `cswap switch N --force` (a plain `switch` to the current account is a safe no-op and won't touch the import).

### Share usage readings between machines

Machines that hold the same accounts can end up spending one usage-endpoint budget: when they share a login (moved between them with `export`/`import`, so the same token is live on each), or when the account's usage requests are limited per account rather than per token. Their polling then adds up. `import-usage` lets one machine poll and hand its readings to the others:

```bash
cswap list --json | ssh laptop cswap import-usage - --hold 600
```

<details>
<summary>How it works — matching, holds & when a hold ends</summary>

The input is `cswap list --json` output. Each row with `usageStatus: "ok"` is matched to a local account by email and organization, and adopted when it is newer than the reading already stored. Its age comes from `usageAgeSeconds`, so the two machines' clocks never have to agree; a script that delays the hand-over should add the delay to that field. `--hold SECONDS` keeps every collector on the receiving machine (`list`, `status`, `auto`, the dashboard, the menu bar) from fetching those accounts for that long, and the held reading stays trusted for switch decisions meanwhile. A hold never runs past the reading's earliest window reset (per-model windows included), nor past an hour after the reading was taken. Renew it with each hand-over, or lift it early with `--hold 0`; when it lapses, the machine goes back to fetching for itself.

</details>

### JSON output for scripting

Add `--json` to `list`, `status`, or `switch` to emit a single machine-readable JSON object on stdout (human-readable notices go to stderr). Useful for scripting auto-swap and quota tracking.

```bash
cswap list --json                   # all accounts with usage/quota
cswap status --json                 # current active account
cswap switch --strategy best --json # switch, then report the result
cswap switch 2 --json
```

<details>
<summary>Example output & schema notes</summary>

```json
{
  "schemaVersion": 1,
  "activeAccountNumber": 2,
  "accounts": [
    { "number": 2, "email": "you@example.com", "active": true, "usageStatus": "ok",
      "usage": { "fiveHour": { "pct": 25.0, "resetsAt": "2026-06-22T23:29:59Z" },
                 "sevenDay": { "pct": 16.0, "resetsAt": "2026-06-26T17:59:59Z" } } }
  ]
}
```

Every payload carries a `schemaVersion` (currently `1`); on a handled error stdout is `{"schemaVersion":1,"error":{...}}` with a non-zero exit code. `--switch`/`--switch-to` report `{"switched": true|false, "from": …, "to": …, "reason": …}`.

Usage is served from a per-account cache: when the usage API is briefly unreachable, the last-known numbers are shown instead of nothing (the human view marks them with their age, e.g. `· 2m ago`). Rows with decision-trusted usage carry additive `usageFetchedAt`/`usageAgeSeconds` fields telling you how old the measurement is. Whenever `usage` is null but a last-known measurement exists — data too old to drive a decision (`usageStatus` stays `unavailable`), or a row in a non-`ok` state such as `token_expired` — additive `lastGoodUsage`/`lastGoodFetchedAt`/`lastGoodAgeSeconds` fields preserve the human display without making the account actionable. When `usage` is null and nothing else explains it (`usageStatus` is `unavailable`), an additive `usageError` names the last fetch failure by kind (e.g. `http-429`, `timeout`) and, while the cache is backing off from it, `usageRetryAt` gives the time of the next attempt. These fields apply to list rows and the managed active row from `status --json`. An account held out of rotation with `cswap disable` carries an additive `"disabled": true` on its row (absent otherwise).

A row carries an additive `loginExpiresAt` (ISO-8601 UTC) when the stored login records when its refresh token expires, which is the moment the slot will need a fresh `/login` and `cswap add --slot N`; a script can warn a few days ahead instead of discovering `relogin_required`. Absent when Claude Code recorded no such date for that login.

An account row also carries an additive `alias` field once one is set with `cswap alias` (e.g. `"alias": "dev"`); accounts without one simply omit the key.

Weekly windows (`sevenDay` and per-model `scoped` entries — never `fiveHour`) additively carry pace fields once the week is ~a day old: `expectedPct` (where usage would sit if spread evenly across the week) and `aheadOfPace` (`true` when meaningfully above that — the same signal the human views show as an `(ahead)`/`(ahead of pace)` marker). `projectedExhaustionAt`/`willLastToReset` extrapolate the current rate into an ETA to 100% and a yes/no "will it last to the reset"; they stay `--json`-only since a linear projection is too rough to present as fact in the UI.

</details>

`cswap auto --json` emits an event *stream* instead — one JSON object per line (`{"schemaVersion":1,"event":"switch","ts":…, …}` with kinds like `poll`, `switch`, `no-switch`, `account-quarantined`, `all-exhausted`, `error`). The contract is additive: new kinds and fields may appear, so scripts should ignore unknown ones.

### Add an account from a raw token or API key

If you only have a long-lived setup-token (e.g., produced by `claude setup-token`)
or a Console API key (`sk-ant-api03-...` workspace key, `sk-ant-usr-...` personal
key, or a service-account key) and you don't want to log in via the browser
flow first — useful on headless servers or when receiving a token from another
machine — register it directly. The token type is auto-detected:

```bash
cswap add-token sk-ant-oat01-...             # OAuth setup-token
cswap add-token sk-ant-api03-...             # API key (any Console key family)
cswap add-token sk-ant-oat01-... --slot 3
cswap add-token - --slot 3                   # read token from stdin
cswap add-token --email user@example.com     # optional label override
```

`--email` is optional; omitted values use `setup-token-{slot}@token.local`
(or `api-key-{slot}@token.local` for API keys). No Anthropic API calls are made.

**API-key accounts.** Any bare `sk-ant-...` value that is not an OAuth token
(`sk-ant-oat...`) registers a managed API-key account (the kind Claude Code uses
after `/login` with a key) rather than an OAuth setup-token. It switches like any
other account; since API keys have no subscription quota, they show no usage and the
usage-aware `switch` strategies never skip them as rate-limited. Create personal and
service-account keys scoped to a single workspace: a multi-workspace key needs an
`anthropic-workspace-id` header on every request, which Claude Code does not add for
a stored key.

## Uninstall

Remove all data:

```bash
cswap purge
```

Then uninstall the tool:

```bash
uv tool uninstall claude-swap
# or
pipx uninstall claude-swap
```

## Requirements

- Python 3.12+
- Claude Code installed and logged in

## License

MIT
