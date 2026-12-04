# Weekly review scores per agent (the trend on the Agents page). No database. Run: python -m pytest tests/test_scores.py -n 0
from datetime import datetime, timezone

import engine

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)  # a Friday; its week starts Monday 2026-11-30


def ev(at, approved, first=False):
    return {"at": at, "approved": approved, "first_pass": first}


def test_weeks_are_oldest_first_and_end_this_week():
    rows = engine.weekly_scores([], NOW, weeks=4)
    assert [r["week_start"] for r in rows] == ["2026-11-09", "2026-11-16", "2026-11-23", "2026-11-30"]
    assert all(r["reviews"] == 0 and r["approval_rate"] is None for r in rows)


def test_counts_and_rates():
    events = [ev("2026-12-01T09:00:00+00:00", True, True), ev("2026-12-03T09:00:00+00:00", False),
              ev("2026-11-24T09:00:00+00:00", True), ev("2026-11-25T09:00:00+00:00", True, True)]
    rows = engine.weekly_scores(events, NOW, weeks=4)
    assert (rows[3]["reviews"], rows[3]["approved"], rows[3]["first_pass"], rows[3]["approval_rate"]) == (2, 1, 1, 50)
    assert (rows[2]["reviews"], rows[2]["approval_rate"], rows[2]["first_pass"]) == (2, 100, 1)


def test_old_future_and_broken_events_are_ignored():
    events = [ev("2026-01-01T00:00:00+00:00", True), ev("2027-01-01T00:00:00+00:00", True), {"approved": True}, ev("garbage", True)]
    assert sum(r["reviews"] for r in engine.weekly_scores(events, NOW, weeks=4)) == 0
