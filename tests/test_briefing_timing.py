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
