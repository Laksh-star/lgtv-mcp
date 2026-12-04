"""Log when the TV joins and leaves the network, and show a missed briefing once it is switched on.

The page server checks every couple of minutes and logs only changes, e.g.

    presence: TV went silent on the network (was answering on port 3001 for 3 h 12 min)
    presence: TV at 192.168.1.21 answers on port 3001 (was silent for 9 h 40 min)

Three states:
- "port"   port 3001 open: on, or in Active Standby (Wake-on-LAN / turnOn work)
- "ping"   answers ping but not port 3001: a lighter network standby
- "silent" no answer at all: fully off, deep sleep, unplugged, or at an address we can't find
"""

from __future__ import annotations

import asyncio
import logging
import time

log = logging.getLogger("briefing")

CHECK_SECONDS = 120
CATCH_UP_CHECK_SECONDS = 20  # while a missed briefing waits for the TV to be switched on
SEARCH_EVERY = 600  # while silent, look for the TV at a new DHCP address this often (SSDP)

DESCRIBE = {
    "port": "answers on port 3001",
    "ping": "answers ping but not port 3001 (network standby)",
    "silent": "is silent on the network",
}
WAS = {"port": "answering on port 3001", "ping": "answering ping only", "silent": "silent"}


def duration(seconds: float) -> str:
    m = int(seconds // 60)
    if m < 1:
        return "under a minute"
    h, m = divmod(m, 60)
    d, h = divmod(h, 24)
    parts = [f"{d} d" if d else "", f"{h} h" if h else "", f"{m} min" if m and not d else ""]
    return " ".join(p for p in parts if p)


class Tracker:
    """Turns a stream of observations into one log line per change."""

    def __init__(self) -> None:
        self.state: str | None = None
        self.since = 0.0

    def update(self, state: str, host: str | None, now: float) -> str | None:
        if state == self.state:
            return None
        where = f" at {host}" if host and state != "silent" else ""
        if state == "silent":
            msg = "TV went silent on the network"
        else:
            msg = f"TV{where} {DESCRIBE[state]}"
        if self.state is None:
            last = "last known address" if state == "silent" else "at"
            msg = f"watching the TV: it {DESCRIBE[state]}" + (f" ({last} {host})" if host else "")
        else:
            msg += f" (was {WAS[self.state]} for {duration(now - self.since)})"
        self.state, self.since = state, now
        return msg


async def _ping(host: str) -> bool:
    try:
        p = await asyncio.create_subprocess_exec(
            "ping", "-c", "1", "-t", "2", host,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        return await asyncio.wait_for(p.wait(), 5) == 0
    except (OSError, TimeoutError):
        return False


async def probe(tv, last_search: float, now: float) -> tuple[str, float]:
    """One observation of the TV. Returns (state, when we last searched the network)."""
    from ..tv import port_open

    host = tv.host
    if host and await port_open(host, timeout=1.5):
        return "port", last_search
    if host and await _ping(host):
        return "ping", last_search
    if now - last_search >= SEARCH_EVERY:  # may have come back at a new address
        last_search = now
        if await tv.reachable():
            return "port", last_search
    return "silent", last_search


async def run_catch_up() -> bool:
    """The TV answers while a missed briefing is waiting: if someone has switched it on, show it
    (a notification if they're watching something). Never turns the TV on. True once shown."""
    from ..tv import TV, TVError
    from . import control
    from .config import load_config
    from .show import TVNotOn, _auto_off, show

    cfg, tv = load_config(), TV()
    try:
        try:
            msg = await show(tv, cfg, take_over=False, wake=False)
        except TVNotOn:  # standby, e.g. the minute or two it stays on the network after being switched off
            return False
        control.clear_catch_up()
        log.info("catch-up: the TV was switched on, so it got the briefing it missed: %s", msg)
        if msg.startswith("The briefing is on the TV") and cfg.auto_off_minutes:
            await _auto_off(tv, cfg, cfg.auto_off_minutes)
        return True
    except TVError as e:
        log.info("catch-up: couldn't show it yet (%s)", e)
        return False
    finally:
        await tv.close()


async def watch() -> None:
    """Runs inside the page server for as long as it is up."""
    from datetime import datetime

    from ..tv import TV
    from . import control

    tracker, last_search, catch_up = Tracker(), 0.0, None
    while True:
        pending = None
        try:
            tv = TV()  # re-read the config each time: the address may have been updated elsewhere
            now = time.time()
            state, last_search = await probe(tv, last_search, now)
            if msg := tracker.update(state, tv.host, now):
                log.info("presence: %s", msg)
            pending = control.catch_up_until(datetime.now().astimezone())
            if pending and state == "port" and (catch_up is None or catch_up.done()):
                catch_up = asyncio.create_task(run_catch_up())
        except asyncio.CancelledError:
            if catch_up:
                catch_up.cancel()
            raise
        except Exception as e:  # noqa: BLE001 - the watcher must keep running
            log.exception("presence: check failed: %s", e)
        await asyncio.sleep(CATCH_UP_CHECK_SECONDS if pending else CHECK_SECONDS)
