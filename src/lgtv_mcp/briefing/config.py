"""Briefing settings (~/.config/lgtv/briefing.toml), Keychain access and logging."""

from __future__ import annotations

import logging
import logging.handlers
import subprocess
import tomllib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from ..tv import CONFIG_DIR

CONFIG_FILE = CONFIG_DIR / "briefing.toml"
LOG_FILE = Path.home() / "Library/Logs/lg-tv-briefing.log"
KEYCHAIN_SERVICE = "lgtv-briefing"
KEYCHAIN_ACCOUNT = "google-calendar-ics"

DEFAULT_TOML = """\
# Morning briefing settings. After changing [schedule], run:  uv run briefing install
# Everything else is picked up on the next page refresh (within 5 minutes).

[location]
name = "New Delhi"         # set your own city: name, latitude, longitude
latitude = 28.6139
longitude = 77.2090
timezone = "Asia/Kolkata"

[schedule]
weekdays = [1, 2, 3, 4, 5]   # 1 = Monday ... 7 = Sunday
time = "07:30"
auto_off_minutes = 30        # turn the TV off if the briefing is still showing; 0 = never
lead_minutes = 1             # start this much early to wake the TV, so the page is up around `time`
catch_up_until = "09:00"     # if the TV won't wake, show the briefing when it's next turned on, until then; "" = off

[calendar]
# The Google Calendar secret iCal address is read from the macOS login Keychain, never a file.
keychain_service = "lgtv-briefing"
keychain_account = "google-calendar-ics"   # "" = any account

[server]
port = 8765
allow_ips = []               # extra IPs allowed to open the page (the TV and this Mac always can)

[[feeds]]
name = "India"
url = "https://www.thehindu.com/news/national/feeder/default.rss"
count = 3

[[feeds]]
name = "World"
url = "https://feeds.bbci.co.uk/news/world/rss.xml"
count = 3
"""


@dataclass
class Feed:
    name: str
    url: str
    count: int = 3


@dataclass
class Config:
    city: str = "New Delhi"
    latitude: float = 28.6139
    longitude: float = 77.2090
    timezone: str = "Asia/Kolkata"
    weekdays: list[int] = field(default_factory=lambda: [1, 2, 3, 4, 5])
    time: str = "07:30"
    auto_off_minutes: int = 30
    lead_minutes: int = 1
    catch_up_until: str = "09:00"
    keychain_service: str = KEYCHAIN_SERVICE
    keychain_account: str = KEYCHAIN_ACCOUNT
    port: int = 8765
    allow_ips: list[str] = field(default_factory=list)
    feeds: list[Feed] = field(default_factory=list)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def hour_minute(self) -> tuple[int, int]:
        h, m = self.time.split(":")
        return int(h), int(m)

    def run_slots(self) -> list[tuple[int, int, int]]:
        """When the scheduled job starts: (ISO weekday, hour, minute), lead_minutes before `time`.
        A lead that crosses midnight moves the start to the day before."""
        h, m = self.hour_minute
        out = []
        for d in sorted(set(self.weekdays)):
            # 2024-01-01 is a Monday, so day d of that week has isoweekday d
            start = datetime(2024, 1, d, h, m) - timedelta(minutes=self.lead_minutes)
            out.append((start.isoweekday(), start.hour, start.minute))
        return sorted(out)

    def catch_up_deadline(self, now: datetime) -> datetime | None:
        """Until when a briefing that couldn't reach the TV at `now` may still be shown today."""
        if not self.catch_up_until:
            return None
        h, m = (int(x) for x in self.catch_up_until.split(":"))
        until = now.replace(hour=h, minute=m, second=0, microsecond=0)
        return until if until > now else None

    def briefing_date(self, now: datetime) -> date:
        """The day a job starting at `now` is the briefing for (it starts lead_minutes early)."""
        return (now + timedelta(minutes=self.lead_minutes)).date()


def ensure_config_file() -> bool:
    """Write the default settings file if there isn't one. Returns True if it was created."""
    if CONFIG_FILE.exists():
        return False
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(DEFAULT_TOML)
    return True


def load_config() -> Config:
    raw = tomllib.loads(CONFIG_FILE.read_text() if CONFIG_FILE.exists() else DEFAULT_TOML)
    loc, sched, srv = raw.get("location", {}), raw.get("schedule", {}), raw.get("server", {})
    cal = raw.get("calendar", {})
    cfg = Config(
        city=loc.get("name", "New Delhi"),
        latitude=float(loc.get("latitude", 28.6139)),
        longitude=float(loc.get("longitude", 77.2090)),
        timezone=loc.get("timezone", "Asia/Kolkata"),
        weekdays=[int(d) for d in sched.get("weekdays", [1, 2, 3, 4, 5])],
        time=str(sched.get("time", "07:30")),
        auto_off_minutes=int(sched.get("auto_off_minutes", 30)),
        lead_minutes=max(0, min(10, int(sched.get("lead_minutes", 1)))),
        catch_up_until=str(sched.get("catch_up_until", "09:00")).strip(),
        keychain_service=str(cal.get("keychain_service", KEYCHAIN_SERVICE)),
        keychain_account=str(cal.get("keychain_account", KEYCHAIN_ACCOUNT)),
        port=int(srv.get("port", 8765)),
        allow_ips=list(srv.get("allow_ips", [])),
        feeds=[Feed(f["name"], f["url"], int(f.get("count", 3))) for f in raw.get("feeds", [])],
    )
    cfg.hour_minute  # validate "HH:MM" early
    cfg.catch_up_deadline(datetime.now(cfg.tz))
    cfg.tz
    return cfg


def calendar_url(cfg: Config | None = None) -> str | None:
    """The Google Calendar secret iCal address, from the login Keychain (never from a file)."""
    cfg = cfg or load_config()
    cmd = ["security", "find-generic-password", "-s", cfg.keychain_service]
    if cfg.keychain_account:
        cmd += ["-a", cfg.keychain_account]
    r = subprocess.run([*cmd, "-w"], capture_output=True, text=True, check=False, timeout=90)
    url = r.stdout.strip()
    return url or None


def setup_logging() -> logging.Logger:
    log = logging.getLogger("briefing")
    if not log.handlers:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        h = logging.handlers.RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=3)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
        log.propagate = False  # keep the MCP server's stderr quiet; everything goes to the log file
    return log
