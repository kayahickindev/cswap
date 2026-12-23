"""No real sign-ins, browser sessions or account backups."""

import json
import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from claude_swap import cli, profiles, renew
from claude_swap.exceptions import ConfigError
from claude_swap.switcher import ClaudeAccountSwitcher

WORK = "12345678-0000-4000-8000-000000000001"
HOME = "12345678-0000-4000-8000-000000000002"
ADDRESS = "someone@example.test"


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    monkeypatch.setattr(profiles, "root", lambda: tmp_path / "profiles")
    monkeypatch.delenv(profiles.MARKER, raising=False)


@pytest.fixture
def bound():
    profiles.init("business", ADDRESS, WORK)
    profiles.init("personal", ADDRESS, HOME)


def identity(name="business"):
    return dict(loggedIn=True, email=ADDRESS, authMethod="claude.ai",
                apiProvider="firstParty", orgId=WORK if name == "business" else HOME,
                configDirectory=str(profiles.root() / name / "config"),
                subscriptionType="team" if name == "business" else "max",
                planTier="team_premium" if name == "business" else "max_20x")


@pytest.fixture
def native(bound, tmp_path, monkeypatch):
    path = str(tmp_path / "claude")
    monkeypatch.setattr(profiles.shutil, "which", lambda _: path)
    probe = Mock(return_value=SimpleNamespace(returncode=0, stdout=json.dumps(identity())))
    launch = Mock()
    monkeypatch.setattr(profiles.subprocess, "run", probe)
    monkeypatch.setattr(profiles.os, "execve", launch)
    return probe, launch


def test_init_conflicts_and_retry(bound):
    profiles.init("business", ADDRESS.upper(), WORK)
    assert profiles.read_pin("business") == dict(org=WORK, email=ADDRESS)
    for email, org in [(ADDRESS, HOME), ("another@example.test", WORK),
                       ("invalid", HOME), (ADDRESS, "abc"), (ADDRESS, "0" * 32)]:
        with pytest.raises(ConfigError):
            profiles.init("business", email, org)
    assert profiles.read_pin("business") == dict(org=WORK, email=ADDRESS)
    if os.name != "nt":
        for path in profiles.root().glob("*/identity.json"):
            assert path.stat().st_mode & 0o777 == 0o600


def test_default_is_unchanged_without_business_pin():
    profiles.init("personal", ADDRESS, HOME)
    assert not profiles.reserved(HOME)
    assert not profiles.reserved("")
    assert not profiles.reserved(WORK)
    assert profiles.main(["business", "status"], "cswap") == 1


def test_broken_binding_fails_closed(bound):
    pin = profiles.root() / "business" / "identity.json"
    for raw in ["null", "[]", "{", "{}", '{"org": 0, "email": []}']:
        pin.write_text(raw, encoding="utf8")
        assert profiles.reserved(WORK)
        assert profiles.main(["business"], "cswap") == 1
    pin.unlink()
    assert profiles.reserved(WORK)


@pytest.mark.skipif(os.name == "nt", reason="POSIX owner modes and links")
def test_permissions_and_links(bound):
    folder = profiles.root() / "business"
    pin = folder / "identity.json"
    pin.chmod(0o644)
    assert profiles.reserved(WORK)
    assert profiles.main(["business"], "cswap") == 1
    pin.chmod(0o600)
    (folder / "config").rmdir()
    (folder / "config").symlink_to(profiles.root() / "personal" / "config")
    assert profiles.main(["business"], "cswap") == 1
    pin.unlink()
    pin.symlink_to(profiles.root() / "personal" / "identity.json")
    assert profiles.reserved(WORK)


@pytest.mark.parametrize("wrong", [
    {"orgId": HOME}, {"email": "other@example.test"}, {"authMethod": "api_key"},
    {"apiProvider": "bedrock"}, {"authMethod": "oauth_token"}, {"loggedIn": False},
    {"subscriptionType": "max"}, {"planTier": "team_standard"}, {"planTier": None},
    {"storedLoginOrganizationUuid": HOME}, {"configDirectory": "/wrong"},
    {"storedClaudeAiLogin": False}, {"loggedIn": 1},
])
def test_mismatch_never_launches_or_logs_account(native, wrong, capsys):
    probe, launch = native
    probe.return_value.stdout = json.dumps(identity() | wrong)
    assert profiles.main(["business"], "cswap") == 1
    launch.assert_not_called()
    out = capsys.readouterr()
    assert "example.test" not in out.out + out.err
    assert WORK not in out.out + out.err


@pytest.mark.parametrize("name", ["business", "personal"])
def test_open_uses_only_the_verified_directory_and_clean_environment(native, monkeypatch, name):
    probe, launch = native
    probe.return_value.stdout = json.dumps(identity(name))
    keys = ["CLAUDE_CONFIG_DIR", "CLAUDE_SECURESTORAGE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN",
            "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL",
            "CLAUDE_CODE_USE_BEDROCK", "AWS_PROFILE", "OTEL_EXPORTER_OTLP_ENDPOINT",
            "CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD", "CLAUDE_CODE_PROJECTS_DIR"]
    for key in keys:
        monkeypatch.setenv(key, "inherited")
    assert profiles.main([name], "cswap") == 0
    probe.assert_called_once()
    assert probe.call_args.args[0][-3:] == ["auth", "status", "--json"]
    assert probe.call_args.kwargs["cwd"] == profiles.root() / name / "config"
    launch.assert_called_once()
    binary, args, env = launch.call_args.args
    assert env == probe.call_args.kwargs["env"]
    assert env["CLAUDE_CONFIG_DIR"] == identity(name)["configDirectory"]
    assert env[profiles.MARKER] == name
    assert all(key not in env for key in keys[1:])
    assert os.environ["CLAUDE_CONFIG_DIR"] == "inherited"
    assert binary == args[0] and args[-1] == "--strict-mcp-config"
    assert json.loads(args[args.index("--settings") + 1])["forceLoginOrgUUID"] == identity(name)["orgId"]


def test_login_rechecks_and_does_not_open_a_chat(native):
    probe, launch = native
    assert profiles.main(["business", "login"], "cswap") == 0
    assert probe.call_count == 2
    assert probe.call_args_list[0].args[0][-5:] == ["auth", "login", "--claudeai", "--email", ADDRESS]
    assert probe.call_args_list[1].args[0][-3:] == ["auth", "status", "--json"]
    launch.assert_not_called()
    probe.return_value.stdout = json.dumps(identity("personal"))
    assert profiles.main(["business", "login"], "cswap") == 1
    launch.assert_not_called()


def test_status_no_side_effects(native, capsys):
    probe, launch = native
    assert profiles.main(["business", "status"], "cswap") == 0
    probe.return_value.stdout = b"not json"
    assert profiles.main(["business"], "cswap") == 1
    probe.return_value.returncode = 1
    assert profiles.main(["business"], "cswap") == 1
    probe.side_effect = profiles.subprocess.TimeoutExpired("check", 20)
    assert profiles.main(["business"], "cswap") == 1
    launch.assert_not_called()
    assert ADDRESS not in str(capsys.readouterr())


def test_no_nested_switch_or_override(native, monkeypatch):
    for argv in (["business", "open", "--settings", "{}"], ["business", "--", "run"]):
        with pytest.raises(SystemExit):
            profiles.main(argv, "cswap")
    monkeypatch.setenv(profiles.MARKER, "business")
    monkeypatch.setattr(cli.sys, "argv", ["cswap", "switch", "2"])
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 1
    native[0].assert_not_called()


def test_no_fallback_to_default_account_manager(native, monkeypatch):
    monkeypatch.setattr(cli.sys, "argv", ["cswap", "business", "status"])
    monkeypatch.setattr(cli, "ClaudeAccountSwitcher", Mock(side_effect=AssertionError))
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 0
    native[1].assert_not_called()


def test_isolation_covers_rotation_explicit_switch_session_and_renewal(bound):
    work = {"organizationUuid": WORK, "email": ADDRESS}
    personal = {"organizationUuid": HOME, "email": ADDRESS}
    data = {"accounts": {"1": work, "2": personal, "3": {"email": ADDRESS}}, "sequence": [1, 2, 3]}
    switcher = Mock()
    switcher._get_sequence_data.return_value = data
    switcher._get_sequence_data_migrated.return_value = data
    switcher._resolve_account_identifier.return_value = "1"
    switcher._get_current_account.return_value = None
    switcher.read_account_credentials.return_value = ""
    assert ClaudeAccountSwitcher._disabled_from_data(data, "1")
    assert not ClaudeAccountSwitcher._disabled_from_data(data, "2")
    assert ClaudeAccountSwitcher._disabled_from_data(data, "3")
    assert not ClaudeAccountSwitcher._account_is_switchable(switcher, "1")
    assert [row[0] for row in ClaudeAccountSwitcher._build_accounts_info(switcher)] == [2]
    switcher._read_account_credentials.assert_called_once_with("2", ADDRESS)
    with pytest.raises(ConfigError):
        ClaudeAccountSwitcher.resolve_account(switcher, "1")
    with pytest.raises(ConfigError):
        ClaudeAccountSwitcher._perform_switch(switcher, "1", force_activate=True)
    switcher._adopt_session_credential.assert_not_called()
    assert [slot.num for slot in renew.slots(switcher)] == ["2"]
    switcher.read_account_credentials.assert_called_once_with("2", ADDRESS)


def test_include_business_lists_the_slot_and_only_the_opt_in_moves_there(bound):
    data = {"accounts": {"1": {"organizationUuid": WORK, "email": ADDRESS},
                         "2": {"organizationUuid": HOME, "email": ADDRESS}}, "sequence": [1, 2]}
    switcher = Mock()
    switcher._get_sequence_data.return_value = data
    switcher._get_sequence_data_migrated.return_value = data
    switcher._get_current_account.return_value = None
    switcher._read_account_credentials.return_value = ""
    switcher._disabled_from_data = ClaudeAccountSwitcher._disabled_from_data
    switcher._duplicate_account_warnings.return_value = []
    switcher._lockstep_usage_warnings.return_value = []
    switcher._store._list_unclaimed_credentials.return_value = {}
    entry = Mock(fetched_at=None, age_s=None, last_good=None, last_error=None)
    entry.decision_value.return_value = None
    entry.in_backoff.return_value = False

    info = ClaudeAccountSwitcher._build_accounts_info(switcher, include_business=True)
    assert [row[0] for row in info] == [1, 2]
    payload = ClaudeAccountSwitcher._build_list_payload(switcher, info, {"1": entry, "2": entry})
    work, personal = payload["accounts"]
    assert work["switchArgs"] == ["switch", "1", "--include-business", "--json"]
    assert work["disabled"] is True
    assert "switchArgs" not in personal and "disabled" not in personal
    assert not ClaudeAccountSwitcher._account_is_switchable(switcher, "1")
    with pytest.raises(ConfigError):
        ClaudeAccountSwitcher._perform_switch(switcher, "1", force_activate=True)


def test_include_business_needs_a_list_or_a_named_target(monkeypatch, capsys):
    monkeypatch.setattr(cli.sys, "argv", ["cswap", "switch", "--include-business"])
    with pytest.raises(SystemExit) as result:
        cli.main()
    assert result.value.code == 2
    assert "only be used with 'list' or 'switch <num|email>'" in capsys.readouterr().err
