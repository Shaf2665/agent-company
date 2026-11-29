# Reading real subscription usage without spending a request. Run: python -m pytest tests/test_usage_probe.py -n 0
import json
from pathlib import Path

import pytest

import cli
import usage_probe as up

FIX = Path(__file__).parent / "fixtures" / "cli"


def fixture(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def labels():
    return up.parse_models((FIX / "antigravity_models.txt").read_text(encoding="utf-8"))


def pools():
    return up.parse_usage(fixture("antigravity_usage.json")["command"]["data"], "2026-11-29T10:06:00+00:00")


def test_parse_usage_gives_two_pools_with_real_windows():
    p = {x["pool"]: x for x in pools()}
    assert set(p) == {"gemini", "3p"}
    assert p["gemini"]["label"] == "Gemini Models" and "Gemini 4 Neon" in p["gemini"]["models"]
    assert "Claude Opus 5.5" in p["3p"]["models"] and "GPT-OSS 120B" in p["3p"]["models"]
    g = {w["window"]: w for w in p["gemini"]["windows"]}
    assert g["weekly"]["used_pct"] == 35 and g["weekly"]["resets_at"] == "2026-12-04T10:45:15Z" and g["weekly"]["key"] == "gemini-weekly"
    assert g["5h"]["used_pct"] == 0 and g["5h"]["resets_at"] == "2026-11-29T15:06:32Z"
    t = {w["window"]: w for w in p["3p"]["windows"]}
    assert t["weekly"]["used_pct"] == 50 and t["5h"]["used_pct"] == 0 and t["5h"]["resets_at"] is None  # 1970 = never used
    assert all(x["fetched_at"] == "2026-11-29T10:06:00+00:00" for x in p.values())


def test_parse_usage_skips_disabled_and_amount_only_buckets():
    data = {"groups": [{"name": "G", "description": "Models within this group: A", "buckets": [
        {"id": "g-weekly", "window": "weekly", "remaining_fraction": 0.5, "reset_time": "2026-12-01T00:00:00Z", "disabled": True},
        {"id": "g-5h", "window": "5h", "remaining_amount": 3, "reset_time": "2026-12-01T00:00:00Z"},
        {"id": "g-x", "window": "5h", "remaining_fraction": 0.25, "reset_time": "2026-12-01T00:00:00Z"}]}]}
    [p] = up.parse_usage(data, "t")
    assert [w["key"] for w in p["windows"]] == ["g-x"] and p["windows"][0]["used_pct"] == 75


def test_parse_usage_ignores_garbage():
    assert up.parse_usage({}, "t") == [] and up.parse_usage({"groups": "x"}, "t") == []
    assert up.parse_usage({"groups": [{"name": "G", "buckets": [{"id": "a", "remaining_fraction": "x"}]}]}, "t")[0]["windows"] == []


@pytest.mark.parametrize("model,want", [
    ("gemini-4-neon-high", "gemini"), ("gemini-3.8-flash-low", "gemini"), ("gemini-pro-orchestrator", "gemini"),
    ("claude-opus-5-5-high", "3p"), ("gpt-oss-120b-medium", "3p"), ("default", "gemini"), (None, "gemini"),
    ("some-new-model", None),
])
def test_pool_for_model(model, want):
    assert up.pool_for_model(model, pools(), labels(), "gemini-4-neon-high") == want


def test_default_model_without_a_known_default_has_no_pool():
    assert up.pool_for_model("default", pools(), labels(), None) is None


def test_probe_accepts_only_a_turnless_answer(monkeypatch):
    monkeypatch.setattr(up, "_disabled", None)
    good = json.dumps(fixture("antigravity_credits.json"))
    monkeypatch.setattr(cli, "_which", lambda v: "agy")
    cases = [((0, good, ""), {"remaining_credits": 0, "upgrade_uri": "https://antigravity.google/g1-upgrade"}),
             ((1, good, ""), None),
             ((0, good.replace('"num_turns": 0', '"num_turns": 1'), ""), None),
             ((0, "not json", ""), None)]
    for result, want in cases:
        monkeypatch.setattr(cli, "_exec", lambda *a, r=result, **k: r)
        assert up.probe("credits") == want
    monkeypatch.setattr(cli, "_exec", lambda *a, **k: (0, good, ""))
    assert up.probe("usage") is None  # the answer is for another command
    seen = {}
    monkeypatch.setattr(up, "_disabled", None)  # the num_turns case above switched reading off, as it should
    monkeypatch.setattr(cli, "_exec", lambda argv, *a, **k: seen.update(argv=argv) or (0, good, ""))
    up.probe("credits")
    assert seen["argv"][1:5] == ["-p", "/credits", "--output-format", "json"] and "--disable-slash-commands" not in seen["argv"]


def test_probe_without_agy_is_none(monkeypatch):
    monkeypatch.setattr(cli, "_which", lambda v: None)
    assert up.probe("usage") is None


def test_account_parsers():
    assert up.claude_account(json.dumps({"loggedIn": True, "email": "a@b.c", "orgId": "o1"})) == "a@b.c"
    assert up.claude_account("not json") == "unknown"
    assert up.codex_account({"tokens": {"account_id": "acct-1", "access_token": "secret"}}) == "acct-1"
    assert up.codex_account({}) == "unknown"
    assert up.cursor_account("✓ Logged in as a@b.c\n") == "a@b.c"
    assert up.cursor_account("Not logged in") == "unknown"


def test_probe_runs_read_only_with_credits_off(monkeypatch):
    seen = {}
    good = json.dumps(fixture("antigravity_credits.json"))
    monkeypatch.setattr(cli, "_which", lambda v: "agy")
    monkeypatch.setattr(up, "_disabled", None)
    monkeypatch.setattr(cli, "_exec", lambda argv, *a, **k: seen.update(argv=argv) or (0, good, ""))
    up.probe("credits")
    argv = seen["argv"]
    assert argv[argv.index("--mode") + 1] == "plan"
    assert json.loads(argv[argv.index("--settings") + 1]) == {"useG1Credits": False}


def test_a_probe_that_starts_a_turn_stops_all_probing(monkeypatch):
    calls = []
    turn = json.dumps({**fixture("antigravity_credits.json"), "num_turns": 1})
    monkeypatch.setattr(cli, "_which", lambda v: "agy")
    monkeypatch.setattr(up, "_disabled", None)
    monkeypatch.setattr(cli, "_exec", lambda *a, **k: calls.append(1) or (0, turn, ""))
    assert up.probe("credits") is None
    assert up.probe("usage") is None and up.antigravity() is None
    assert len(calls) == 1 and "turn" in up.disabled_reason()


def test_probe_survives_non_object_json(monkeypatch):
    monkeypatch.setattr(cli, "_which", lambda v: "agy")
    monkeypatch.setattr(up, "_disabled", None)
    for out in ("null", "[]", "3"):
        monkeypatch.setattr(cli, "_exec", lambda *a, o=out, **k: (0, o, ""))
        assert up.probe("usage") is None


def test_an_answer_with_no_pools_is_unavailable(monkeypatch):
    monkeypatch.setattr(cli, "_which", lambda v: "agy")
    monkeypatch.setattr(up, "probe", lambda cmd, exe=None, timeout=30: {"groups": []} if cmd == "usage" else {})
    assert up.antigravity() is None
