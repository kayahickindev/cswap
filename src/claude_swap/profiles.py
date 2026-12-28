"""Opt-in native Claude Code profiles. Never import a login or consult a backup."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
from uuid import UUID, uuid4

from claude_swap.exceptions import ConfigError, LockError

NAMES = ("personal", "business")
MARKER = "CSWAP_ISOLATED_PROFILE"


def root() -> Path:
    return Path.home() / ".cswap-profiles"


def _check(path: Path, *, directory: bool = True) -> None:
    info = path.lstat()
    if (path.is_symlink() or path.is_junction()
            or not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            or (not directory and info.st_nlink != 1)):
        raise ConfigError("Profile paths must be private, ordinary files and directories.")
    if os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077):
        raise ConfigError("Profile path is not private. Check ownership and permissions.")


def _identity(email: str, org: str) -> dict[str, str]:
    if (not isinstance(email, str) or len(email) > 254
            or not re.fullmatch(r"[^\s@-][^\s@]*@[^\s@]+\.[^\s@]+", email)):
        raise ConfigError("Supply the exact account email.")
    try:
        value = UUID(str(org))
        if not value.int:
            raise ValueError
    except ValueError:
        raise ConfigError("Supply a valid organization UUID.") from None
    return {"email": email.casefold(), "org": str(value)}


def read_pin(name: str) -> dict[str, str] | None:
    base = root()
    folder = base / name
    pin = folder / "identity.json"
    try:
        _check(base)
    except FileNotFoundError:
        return None
    try:
        _check(folder)
    except FileNotFoundError:
        return None
    try:
        _check(pin, directory=False)
        obj = json.loads(pin.read_text(encoding="utf-8"))
        if not isinstance(obj, dict) or set(obj) != {"email", "org"}:
            raise ValueError
        return _identity(obj["email"], obj["org"])
    except (OSError, ValueError, TypeError):
        raise ConfigError("Cannot verify the saved profile identity. Check its private files.") from None


def init(name: str, email: str, org: str) -> None:
    """Create once. Reject partial state or a different binding on retry."""
    pin = _identity(email, org)
    base = root()
    base.mkdir(mode=0o700, exist_ok=True)
    _check(base)
    # Serialize creation so two terminals cannot pin both profiles to the same org.
    from claude_swap.locking import FileLock

    with FileLock(base / "init.lock"):
        other = read_pin(next(n for n in NAMES if n != name))
        if other and other["org"] == pin["org"]:
            raise ConfigError("Personal and business profiles need different organizations.")
        old = read_pin(name)
        if old:
            if old != pin:
                raise ConfigError("This profile is already bound. Refusing to replace its identity.")
            _check(base / name / "config")
            return
        folder = base / name
        folder.mkdir(mode=0o700)
        (folder / "config").mkdir(mode=0o700)
        with open(
            folder / "identity.json", "x", encoding="utf-8",
            opener=lambda p, flags: os.open(p, flags, 0o600)
        ) as out:
            json.dump(pin, out)
            out.write("\n")


def reserved(org: str) -> bool:
    """A business org stays out of the default profile even if its slot is enabled."""
    try:
        pin = read_pin("business")
    except (ConfigError, OSError):
        return True  # ambiguous policy must not silently unlock an account
    return bool(pin and (not org or pin["org"] == str(org).casefold()))


def business_identity(record: dict) -> dict[str, str]:
    """Bind one managed subscription slot to its current business identity."""
    pin = read_pin("business")
    account = record.get("uuid")
    if (not pin or record.get("kind", "oauth") != "oauth"
            or not isinstance(account, str) or not account.strip()):
        raise ConfigError("Expected a managed OAuth account in the pinned business organization.")
    identity = _identity(record.get("email"), record.get("organizationUuid"))
    if identity["org"] != pin["org"]:
        raise ConfigError("Account is outside the pinned business organization.")
    return {**identity, "uuid": account}


def _permit(record: dict) -> Path | None:
    key = record.get("businessRotation")
    if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
        return None
    _check(root())
    return root() / f"rotation-{key}.json"


def revoke(record: dict) -> None:
    """A stale roster write cannot restore a withdrawn permission."""
    permit = _permit(record)
    if permit:
        permit.unlink(missing_ok=True)
    record.pop("businessRotation", None)


def enroll(record: dict) -> None:
    identity = business_identity(record)
    if "businessRotation" in record and rotation_allowed(record):
        return
    revoke(record)
    key = uuid4().hex
    permit = root() / f"rotation-{key}.json"
    with open(permit, "x", encoding="utf-8",
              opener=lambda p, flags: os.open(p, flags, 0o600)) as out:
        json.dump(identity, out)
    record["businessRotation"] = key


def rotation_allowed(record: dict) -> bool:
    """A permit is for the auto engine only, never sessions or renewal."""
    if "businessRotation" not in record:
        return not reserved(record.get("organizationUuid", ""))
    if record.get("disabled"):
        return False
    try:
        permit = _permit(record)
        if not permit:
            return False
        _check(permit, directory=False)
        return json.loads(permit.read_text(encoding="utf-8")) == business_identity(record)
    except (ConfigError, OSError, ValueError):
        return False


def guard_native_directory() -> None:
    """A copied or symlinked CLAUDE_CONFIG_DIR may have lost the launcher marker."""
    folder = os.environ.get("CLAUDE_CONFIG_DIR")
    if (os.environ.get(MARKER)
            or (folder and Path(folder).expanduser().resolve().is_relative_to(root().resolve()))):
        raise ConfigError("Leave the isolated Claude profile before using cswap.")


def guard(org: str) -> None:
    if reserved(org):
        raise ConfigError(
            "Business organization or unverified identity. Use 'cswap business status' "
            "and check your profile before continuing. To move the default login "
            "there on purpose, run 'cswap switch <num> --include-business'."
        )


def _env(name: str, folder: Path) -> dict[str, str]:
    # An allowlist keeps inherited provider, secure-storage and transcript overrides out.
    keep = {
        "PATH", "HOME", "USER", "LOGNAME", "SHELL", "TERM", "COLORTERM", "LANG",
        "TMPDIR", "TMP", "TEMP", "TZ", "NO_COLOR", "SYSTEMROOT", "WINDIR",
        "COMSPEC", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "PATHEXT",
        "HOMEDRIVE", "HOMEPATH", "USERNAME", "DISPLAY", "WAYLAND_DISPLAY",
        "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keep or k.startswith("LC_")}
    env["CLAUDE_CONFIG_DIR"] = str(folder)
    env["CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC"] = "1"
    env[MARKER] = name
    return env


def _verify(name: str, pin: dict[str, str], folder: Path, status: object) -> None:
    if not isinstance(status, dict) or status.get("loggedIn") is not True:
        raise ConfigError(f"No verified sign-in. Run 'cswap {name} login'.")
    if (status.get("authMethod") != "claude.ai" or status.get("apiProvider") != "firstParty"
            or status.get("configDirectory") != str(folder)
            or status.get("storedClaudeAiLogin") is False
            or str(status.get("email", "")).casefold() != pin["email"]
            or str(status.get("orgId", "")).casefold() != pin["org"]
            or str(status.get("storedLoginOrganizationUuid", pin["org"])).casefold() != pin["org"]):
        raise ConfigError("Claude account, sign-in method, organization or profile directory differs.")
    plan = str(status.get("subscriptionType", "")).casefold()
    tier = str(status.get("planTier", "")).casefold().replace("-", "_")
    if name == "personal" and plan not in ("pro", "max"):
        raise ConfigError("A personal Pro or Max subscription is required.")
    if name == "business" and (plan != "team" or tier not in ("team_premium", "premium")):
        raise ConfigError("Cannot verify a Team Premium seat. Check your plan and CLI version.")


def _native(name: str, action: str) -> int:
    pin = read_pin(name)
    if not pin:
        raise ConfigError(f"Unconfigured. Run 'cswap {name} init --help'.")
    other = read_pin(next(n for n in NAMES if n != name))
    if other and other["org"] == pin["org"]:
        raise ConfigError("Personal and business organizations overlap.")
    folder = root() / name / "config"
    _check(folder)
    for item in folder.iterdir():
        if item.is_symlink() or item.is_junction():
            raise ConfigError("Refusing a linked entry in the isolated profile.")
    binary = shutil.which("claude")
    if not binary:
        raise ConfigError("Install Claude Code and put it on PATH.")
    env = _env(name, folder)
    args = [str(Path(binary).resolve()), "--setting-sources", "user",
            "--settings", json.dumps({"forceLoginMethod": "claudeai",
                                       "forceLoginOrgUUID": pin["org"]})]
    if action == "login":
        result = subprocess.run([*args, "auth", "login", "--claudeai", "--email", pin["email"]],
                                cwd=folder, env=env)
        if result.returncode:
            raise ConfigError("Sign-in did not complete.")
    status = subprocess.run([*args, "auth", "status", "--json"], cwd=folder, env=env,
                            capture_output=True, timeout=20)
    if status.returncode:
        raise ConfigError(f"No verified sign-in. Run 'cswap {name} login'.")
    try:
        _verify(name, pin, folder, json.loads(status.stdout))
    except (ValueError, TypeError):
        raise ConfigError("Cannot read Claude Code identity status.") from None
    print(f"{name.capitalize()} profile matches the configured account and plan.", flush=True)
    if action == "open":
        # Preserve the caller's working directory. Never forward arbitrary CLI overrides.
        os.execve(args[0], [*args, "--strict-mcp-config"], env)
    return 0


def main(argv: list[str], prog: str) -> int:
    name = argv[0]
    parser = argparse.ArgumentParser(prog=f"{prog} {name}", allow_abbrev=False,
                                     description="Use an isolated, pinned Claude Code profile.")
    subs = parser.add_subparsers(dest="action")
    setup = subs.add_parser("init", help="Bind an email and organization once.", allow_abbrev=False)
    setup.add_argument("--email", required=True)
    setup.add_argument("--org", required=True, help="Claude organization UUID")
    subs.add_parser("status", help="Verify the local sign-in without launching a chat.")
    subs.add_parser("login", help="Sign in through Claude Code and verify the resulting identity.")
    subs.add_parser("open", help="Start Claude Code after verification (default).")
    args = parser.parse_args(argv[1:])
    try:
        if args.action == "init":
            init(name, args.email, args.org)
            print(f"Profile bound. Use '{prog} {name} login' to sign in.")
            return 0
        return _native(name, args.action or "open")
    except (ConfigError, LockError) as exc:
        print(f"{name.capitalize()} profile: {exc}", file=sys.stderr)
    except (OSError, subprocess.TimeoutExpired):
        print("Could not safely access the profile or run Claude Code.", file=sys.stderr)
    return 1
