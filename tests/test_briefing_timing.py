"""Briefing lead time (job starts early to wake the TV) and the TV presence log."""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from lgtv_mcp.briefing import presence
from lgtv_mcp.briefing.config import Config

TZ = ZoneInfo("Asia/Kolkata")


def test_run_slots_start_lead_minutes_early():
    cfg = Config(weekdays=[1, 2, 3, 4, 5], time="07:30", lead_minutes=1)
    assert cfg.run_slots() == [(d, 7, 29) for d in (1, 2, 3, 4, 5)]
    assert Config(weekdays=[3], time="07:30", lead_minutes=0).run_slots() == [(3, 7, 30)]


def test_run_slots_cross_midnight_to_the_day_before():
    cfg = Config(weekdays=[1, 7], time="00:01", lead_minutes=2)  # Mon and Sun at 00:01
    assert cfg.run_slots() == [(6, 23, 59), (7, 23, 59)]  # Sat and Sun evenings


def test_briefing_date_counts_the_lead():
    cfg = Config(time="00:01", lead_minutes=2)
    assert cfg.briefing_date(datetime(2026, 11, 22, 23, 59, tzinfo=TZ)) == date(2026, 11, 23)
    cfg = Config(time="07:30", lead_minutes=1)
    assert cfg.briefing_date(datetime(2026, 11, 25, 7, 29, tzinfo=TZ)) == date(2026, 11, 25)


def test_presence_logs_only_changes_with_durations():
    t = presence.Tracker()
    assert t.update("port", "192.168.1.21", 0) == "watching the TV: it answers on port 3001 (at 192.168.1.21)"
    assert t.update("port", "192.168.1.21", 120) is None
    assert t.update("silent", "192.168.1.21", 3 * 3600 + 720) == (
        "TV went silent on the network (was answering on port 3001 for 3 h 12 min)")
    assert t.update("ping", "192.168.1.21", 3 * 3600 + 720 + 600) == (
        "TV at 192.168.1.21 answers ping but not port 3001 (network standby) (was silent for 10 min)")


def test_duration():
    assert presence.duration(30) == "under a minute"
    assert presence.duration(3600) == "1 h"
    assert presence.duration(26 * 3600 + 300) == "1 d 2 h"


# ------------------------------------------------------------------ catch-up

import asyncio

import pytest

from lgtv_mcp.briefing import control


@pytest.fixture
def catch_up_file(tmp_path, monkeypatch):
    monkeypatch.setattr(control, "CATCH_UP_FILE", tmp_path / "briefing-catchup.json")
    return tmp_path / "briefing-catchup.json"


def test_catch_up_deadline():
    cfg = Config(catch_up_until="09:00")
    assert cfg.catch_up_deadline(datetime(2026, 12, 3, 7, 34, tzinfo=TZ)) == datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
    assert cfg.catch_up_deadline(datetime(2026, 12, 3, 9, 5, tzinfo=TZ)) is None  # already past
    assert Config(catch_up_until="").catch_up_deadline(datetime(2026, 12, 3, 7, 34, tzinfo=TZ)) is None


def test_catch_up_pending_then_expires(catch_up_file):
    until = datetime(2026, 12, 3, 9, 0, tzinfo=TZ)
    control.set_catch_up(until)
    assert control.catch_up_until(datetime(2026, 12, 3, 7, 40, tzinfo=TZ)) == until
    assert control.catch_up_until(datetime(2026, 12, 3, 9, 0, tzinfo=TZ)) is None
    assert not catch_up_file.exists()  # an expired catch-up is removed


def _run_catch_up(monkeypatch, outcome):
    """Run presence.run_catch_up() against a fake show() that returns or raises `outcome`."""
    from lgtv_mcp.briefing import show as show_mod

    calls = {"auto_off": 0, "wake": None}

    async def fake_show(tv, cfg, *, take_over, wake=True, **kw):
        calls["wake"] = wake
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    async def fake_auto_off(tv, cfg, minutes):
        calls["auto_off"] += 1

    monkeypatch.setattr(show_mod, "show", fake_show)
    monkeypatch.setattr(show_mod, "_auto_off", fake_auto_off)
    return asyncio.run(presence.run_catch_up()), calls


def test_catch_up_waits_while_the_tv_is_in_standby(catch_up_file, monkeypatch):
    from lgtv_mcp.briefing.show import TVNotOn

    control.set_catch_up(datetime(2099, 1, 1, 9, 0, tzinfo=TZ))
    done, calls = _run_catch_up(monkeypatch, TVNotOn("The TV isn't on."))
    assert not done and calls["wake"] is False and catch_up_file.exists()


def test_catch_up_toast_when_tv_is_busy(catch_up_file, monkeypatch):
    control.set_catch_up(datetime(2099, 1, 1, 9, 0, tzinfo=TZ))
    done, calls = _run_catch_up(monkeypatch, "The TV was busy (HDMI 3 is open), so it got a notification")
    assert done and not catch_up_file.exists() and calls["auto_off"] == 0


def test_catch_up_page_then_auto_off(catch_up_file, monkeypatch):
    control.set_catch_up(datetime(2099, 1, 1, 9, 0, tzinfo=TZ))
    done, calls = _run_catch_up(monkeypatch, "The briefing is on the TV (2 meetings today).")
    assert done and not catch_up_file.exists() and calls["auto_off"] == 1
