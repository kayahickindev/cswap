"""Banked resets are optional inventory, independent of quota and switching."""
from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from claude_swap import oauth
from claude_swap.codex import CodexUsage, parse_rate_limits
from claude_swap.json_output import usage_from_json, usage_to_json

PAST = "2000-01-01T00:00:00Z"
FUTURE = "2099-01-01T00:00:00Z"
FUTURE_EPOCH = 4_070_908_800


def claude(grants, **other):
    raw = {
        "seven_day": {"utilization": 96},
        "cedar_ember": {"eligible": True, "grants": grants, **other},
    }
    return oauth.build_usage_result(raw)


def test_claude_counts_remaining_by_kind_and_expiry_not_number_of_grants():
    fable = {"id": "private-id", "type": "full", "resets_left": 2, "resets_total": 5,
             "ends_at": FUTURE, "gives_back_weekly": True, "usable_now": False}
    usage = claude([
        fable, fable,
        {**fable, "id": "another-private-id", "resets_left": 1},
        {"type": "weekly", "resets_left": 1, "paused": True},
        {"type": "session", "resets_left": 1},
        {"type": "full", "resets_left": 0},
        {"type": "full", "resets_left": 1, "ends_at": PAST},
        {"type": "full", "resets_left": 1, "starts_at": FUTURE},
        {"type": "full", "resets_left": 1},
        {"type": "new", "resets_left": 1},
    ])
    assert oauth.account_headroom(usage) == 4
    payload = usage_to_json(usage)
    assert payload["bankedResets"] == [
        {"kind": "fable", "count": 3, "expiresAt": FUTURE},
        {"kind": "weekly", "count": 1, "paused": True},
        {"kind": "session", "count": 1},
        {"kind": "full", "count": 1},
        {"kind": "unknown", "count": 1},
    ]
    assert "private-id" not in json.dumps(usage)
    assert usage_to_json(usage_from_json(payload)) == payload


def test_claude_older_fable_grant_and_ordinary_full():
    usage = claude([
        {"type": "full", "resets_left": 1, "clears": ["seven_day_overage_included"]},
        {"type": "full", "resets_left": 2, "clears": ["seven_day", "seven_day_overage_included"]},
    ])
    assert usage_to_json(usage)["bankedResets"] == [
        {"kind": "fable", "count": 1}, {"kind": "full", "count": 2}]


def test_claude_omitted_or_ineligible_is_not_zero_and_never_supplies_quota():
    assert usage_to_json(claude([]))["bankedResets"] == []
    assert "bankedResets" not in usage_to_json(claude([], eligible=False, ineligible_reason="surface"))
    assert oauth.build_usage_result({"cedar_ember": {"eligible": True, "grants": []}}) is None
    with pytest.raises(ValueError):
        usage_from_json({"bankedResets": [{"kind": "full", "count": 1}]})


@pytest.mark.parametrize("grants", [
    None, {}, [None], [{"resets_left": True}], [{"resets_left": -1}],
    [{"resets_left": 1, "ends_at": "bad"}], [{"resets_left": 1, "starts_at": "2099-03-02"}],
])
def test_claude_bad_optional_data_does_not_break_usage_or_invent_zero(grants):
    assert usage_to_json(claude(grants)) == {"sevenDay": {"pct": 96}}


def test_usage_request_is_one_get_for_the_installed_client(tmp_path):
    install = tmp_path / "versions" / "2.1.345"
    install.parent.mkdir()
    install.touch()
    with patch("shutil.which", return_value=str(install)), patch("urllib.request.urlopen") as urlopen:
        urlopen.return_value.__enter__.return_value.read.return_value = b"{}"
        oauth.request_usage_data("test")
    req = urlopen.call_args.args[0]
    assert urlopen.call_count == 1
    assert req.get_method() == "GET"
    assert req.full_url == "https://api.anthropic.com/api/oauth/usage?cedar_ember=1"
    assert "claude-cli/2.1.345" in req.get_header("User-agent")
    assert "claude-swap/" in req.get_header("User-agent")


def codex(summary):
    return parse_rate_limits({
        "ordinaryUsageAllowed": False,
        "rateLimits": {"primary": {"windowDurationMins": 300, "usedPercent": 50}},
        "rateLimitResetCredits": summary,
    }, 1_790_000_000)


def test_codex_filtered_details_and_cache_roundtrip():
    full = {"id": "unused-private-id", "resetType": "codexRateLimits", "status": "available",
            "title": "Full reset (Weekly + 5 hr)", "expiresAt": FUTURE_EPOCH}
    usage = codex({"availableCount": 3, "credits": [
        {**full, "status": "redeemed", "id": "old"},
        {**full, "status": "redeeming", "id": "in-progress"},
        {**full, "id": "expired", "expiresAt": 123},
        full, full,
        {**full, "id": "new", "resetType": "unknown", "title": None, "expiresAt": None},
    ]})
    assert usage.binding_pct == 100 and usage.weekly_blocked
    wire = usage.to_json()
    assert wire["bankedResets"] == [
        {"kind": "full", "count": 1, "expiresAt": FUTURE},
        {"kind": "unknown", "count": 1},
    ]
    assert "private-id" not in json.dumps(wire)
    assert CodexUsage.from_json(wire).to_json() == wire


def test_codex_count_only_and_capped_details_are_not_an_empty_inventory():
    assert codex({"availableCount": 4, "credits": None}).to_json()["bankedResets"] == [
        {"kind": "unknown", "count": 4}]
    assert codex({"availableCount": 3, "credits": [
        {"status": "available", "resetType": "codexRateLimits"}
    ]}).to_json()["bankedResets"] == [
        {"kind": "full", "count": 1}, {"kind": "unknown", "count": 2}]
    assert codex({"availableCount": 0, "credits": []}).to_json()["bankedResets"] == []
    assert "bankedResets" not in codex(None).to_json()
    assert "bankedResets" not in codex({"availableCount": False}).to_json()


def test_expiry_checked_again_on_cached_read_and_untrusted_fields_stripped():
    wire = codex(None).to_json()
    wire["bankedResets"] = [
        {"kind": "full", "count": 1, "expiresAt": PAST},
        {"kind": "full", "count": 2, "id": "hidden"},
    ]
    assert CodexUsage.from_json(wire).to_json()["bankedResets"] == [{"kind": "full", "count": 2}]
    assert usage_to_json(usage_from_json({"sevenDay": {"pct": 9}, "bankedResets": wire["bankedResets"]}))[
        "bankedResets"] == [{"kind": "full", "count": 2}]


def test_current_codex_status_reads_only_the_existing_home(tmp_path, monkeypatch, capsys):
    from claude_swap.cli import _codex_command
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    with (patch("claude_swap.codex.find_codex", return_value="codex"),
          patch("claude_swap.codex.read_usage", return_value=codex({"availableCount": 2})) as read):
        _codex_command(["status", "--json"])
    assert read.call_args.args == ("codex", tmp_path)
    assert json.loads(capsys.readouterr().out)["usage"]["bankedResets"] == [
        {"kind": "unknown", "count": 2}]


def test_codex_usage_request_has_no_redemption_method(tmp_path):
    from io import StringIO
    from claude_swap.codex import read_usage

    with patch("claude_swap.codex.subprocess.Popen") as popen:
        proc = popen.return_value
        proc.stdin = StringIO()
        proc.stdout = [json.dumps({"id": 2, "result": {
            "rateLimitResetCredits": {"availableCount": 0}}})]
        usage = read_usage("codex", tmp_path)
        requests = [json.loads(line) for line in proc.stdin.getvalue().splitlines()]
    assert usage.banked_resets == []
    assert [r["method"] for r in requests] == ["initialize", "initialized", "account/rateLimits/read"]
    assert requests[-1]["params"]["excludeResetCreditDetails"] is False


def test_usage_version_from_the_native_install(tmp_path):
    versions = tmp_path / "share" / "claude" / "versions"
    plain = versions / "2.1.345"
    plain.parent.mkdir(parents=True)
    plain.touch()
    with patch("shutil.which", return_value=str(plain)):
        assert "claude-cli/2.1.345 " in oauth._usage_client()

    # macOS: versions/<semver> links on into an app bundle.
    for name, known in (("2.1.357@72a7498efce8.b1f8c440", True), ("next@72a7498efce8", False)):
        binary = versions / "bundles" / name / "claude.app" / "Contents" / "MacOS" / "claude"
        binary.parent.mkdir(parents=True)
        binary.touch()
        with patch("shutil.which", return_value=str(binary)):
            client = oauth._usage_client()
        assert client.startswith("claude-cli/2.1.357 " if known else "claude-swap/")


def test_usage_version_from_homebrew_or_the_real_package_only(tmp_path):
    brew = tmp_path / "Caskroom" / "claude-code" / "2.1.345" / "claude"
    brew.parent.mkdir(parents=True)
    brew.touch()
    with patch("shutil.which", return_value=str(brew)):
        assert "claude-cli/2.1.345" in oauth._usage_client()

    binary = tmp_path / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
    binary.parent.mkdir(parents=True)
    binary.touch()
    package = binary.with_name("package.json")
    with patch("shutil.which", return_value=str(binary)):
        for bad in ("{", '[]', '{"name":"other","version":"2.1.345"}',
                    '{"name":"@anthropic-ai/claude-code","version":"bad\\nversion"}'):
            package.write_text(bad)
            assert oauth._usage_client().startswith("claude-swap/")
        package.write_text('{"name":"@anthropic-ai/claude-code","version":"2.1.345"}')
        assert "claude-cli/2.1.345" in oauth._usage_client()
