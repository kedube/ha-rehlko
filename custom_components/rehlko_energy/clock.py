"""Keeping the controllers' clocks set: the "Keep controller clocks set" option.

A controller does not follow daylight saving time and drifts a second or two a week, and one
that lost power can come back with its clock reset. Its exercise runs by that clock, so after
a daylight saving change it runs an hour early or late. With the option on, a generator's
clock is set:

- at once, the first time the option sees the generator (when it is turned on);
- at the daily check (CHECK_TIME, local, and when the entry starts) if the site's UTC offset
  has changed since its last sync (daylight saving time began or ended, or the time zone was
  changed), or the last sync was WEEKLY_DAYS or more ago;
- as soon as it can after the controller logs "Verify Date Time Setting" (it restarted without
  a valid time), or comes back after OFFLINE_RESET or more offline.

Never while the generator is offline, running, exercising or without utility power, nor within
EXERCISE_GUARD of its next exercise or after its last one started: moving the clock across an
exercise's start could skip or repeat it, and a clock an hour out (daylight saving) puts the
start an hour from where the service says it is. A blocked sync is tried at the next poll.
Automatic attempts on one generator are at least MIN_GAP apart, failed ones included, and a
sync that fails MAX_ATTEMPTS times waits for the next daily check.

A sync from the button or action (to now) counts as a sync too. Each sync is remembered per
generator (when, the UTC offset then, and why) across restarts.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api.util import parse_timestamp
from .const import DOMAIN, STORAGE_VERSION
from .coordinator import FEED_ALERT, FEED_DEVICE_EVENT
from .models import GeneratorData

if TYPE_CHECKING:
    from . import RehlkoConfigEntry
    from .coordinator import FeedItem, RehlkoCoordinator

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY_CLOCK = f"{DOMAIN}.clock"
SAVE_DELAY = 1  # seconds

CHECK_TIME = (3, 30, 0)  # local; after the 02:00 daylight saving changes
WEEKLY_DAYS = 7
EXERCISE_GUARD = timedelta(minutes=90)  # an hour's daylight saving error, and half an hour more
OFFLINE_RESET = timedelta(hours=1)
MIN_GAP = timedelta(hours=1)
MAX_ATTEMPTS = 3

# The activity-log entry a controller writes when it starts without a valid date and time.
VERIFY_DATE_TIME = "VerifyDateTimeSetting"

# Why a clock was (or is to be) set; written to the log, the stored record and diagnostics.
REASON_FIRST = "first_sync"
REASON_OFFSET = "utc_offset_changed"
REASON_WEEKLY = "weekly"
REASON_RESET = "controller_reset"
REASON_RECONNECTED = "reconnected"
REASON_MANUAL = "manual"

_REASON_TEXT = {
    REASON_FIRST: "first sync since the option was turned on",
    REASON_OFFSET: "the site's UTC offset changed (daylight saving time)",
    REASON_WEEKLY: f"{WEEKLY_DAYS} days since the last sync",
    REASON_RESET: "the controller reported its date and time need setting",
    REASON_RECONNECTED: "the controller is back after a long time offline",
}


def utc_offset(now: datetime) -> int:
    """The site's offset from UTC at `now` (a local, aware time), in seconds."""
    offset = now.utcoffset()
    return int(offset.total_seconds()) if offset is not None else 0


def scheduled_reason(record: dict[str, Any] | None, now: datetime) -> str | None:
    """Why the daily check should set a generator's clock (`now` is local), if it should."""
    if record is None:
        return REASON_FIRST
    if record["offset"] != utc_offset(now):
        return REASON_OFFSET
    synced = dt_util.utc_from_timestamp(record["synced"]).astimezone(now.tzinfo)
    if (now.date() - synced.date()).days >= WEEKLY_DAYS:
        return REASON_WEEKLY
    return None


def blocked(gen: GeneratorData, now: datetime, *, polled: bool = True) -> str | None:
    """Why a generator's clock must not be set right now, if it must not.

    `polled` is whether the last poll succeeded: without it, nothing is known to be current.
    """
    if not polled or not gen.details_available or not gen.is_connected:
        return "offline"
    if gen.is_active:
        return "running, exercising or without utility power"
    site = dt_util.get_default_time_zone()
    exercise = gen.exercise
    start = parse_timestamp(exercise.get("nextStartTimestamp"), site) if gen.has_schedule else None
    if start is not None and abs(start - now) <= EXERCISE_GUARD:
        return "close to the next exercise"
    last = parse_timestamp(exercise.get("lastStartTimestamp"), site)
    if last is not None and timedelta(0) <= now - last <= EXERCISE_GUARD:
        return "soon after the last exercise started"
    return None


def _usable(stored: Any) -> dict[str, dict[str, Any]]:
    """The well-formed records of what was stored; anything else is dropped (and set again)."""
    out: dict[str, dict[str, Any]] = {}
    for device_id, record in stored.items() if isinstance(stored, dict) else ():
        if (
            isinstance(device_id, str)
            and device_id.isdigit()
            and isinstance(record, dict)
            and type(record.get("synced")) in (int, float)
            and type(record.get("offset")) is int
        ):
            out[device_id] = {
                "synced": record["synced"],
                "offset": record["offset"],
                "reason": str(record.get("reason") or ""),
            }
    return out


class ClockKeeper:
    """Sets one account's controller clocks when they need it (the option is on)."""

    def __init__(
        self, hass: HomeAssistant, entry: RehlkoConfigEntry, coordinator: RehlkoCoordinator
    ) -> None:
        self.hass = hass
        self._entry = entry
        self._coordinator = coordinator
        self._store: Store[dict[str, Any]] = store(hass, entry.entry_id)
        self._records: dict[str, dict[str, Any]] = {}
        self._pending: dict[int, str] = {}  # generator -> why its clock is to be set
        self._attempted: dict[int, float] = {}  # generator -> last automatic attempt (monotonic)
        self._failures: dict[int, int] = {}
        self._offline_since: dict[int, float] = {}  # monotonic
        self._running = False
        self._unsubscribe: list[CALLBACK_TYPE] = []

    async def async_start(self) -> None:
        self._records = _usable(await self._store.async_load())
        coordinator = self._coordinator
        coordinator.clock = self
        self._unsubscribe = [
            coordinator.async_add_listener(self._async_polled),
            coordinator.async_add_feed_listener(self._async_feed_item),
            coordinator.async_add_removal_listener(self._async_forget),
            async_track_time_change(self.hass, self._async_daily, *CHECK_TIME),
        ]
        self._async_polled()  # what the first refresh saw
        self._async_check_schedule()

    async def async_stop(self) -> None:
        """Stop, and write the record now: a reload within the save delay would read it stale."""
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        if self._coordinator.clock is self:
            self._coordinator.clock = None
        await self._store.async_save(self._records)

    # ------------------------------------------------------------------ triggers
    @callback
    def _async_daily(self, _now: datetime) -> None:
        self._async_check_schedule()

    @callback
    def _async_check_schedule(self) -> None:
        data = self._coordinator.data
        now = dt_util.now()
        for device_id in data.generators if data else ():
            if reason := scheduled_reason(self._records.get(str(device_id)), now):
                self._pending.setdefault(device_id, reason)
        self._async_kick()

    @callback
    def _async_polled(self) -> None:
        """After each poll: note who went offline and who came back, then try what is due."""
        data = self._coordinator.data
        if data is not None and self._coordinator.last_update_success:
            now = time.monotonic()
            for device_id, gen in data.generators.items():
                if not gen.is_connected:
                    self._offline_since.setdefault(device_id, now)
                elif (since := self._offline_since.pop(device_id, None)) is not None and (
                    now - since >= OFFLINE_RESET.total_seconds()
                ):
                    self._pending[device_id] = REASON_RECONNECTED
        self._async_kick()

    @callback
    def _async_feed_item(self, feed_item: FeedItem) -> None:
        if (
            feed_item.feed in (FEED_DEVICE_EVENT, FEED_ALERT)
            and feed_item.item.get("deviceEventId") == VERIFY_DATE_TIME
        ):
            self._pending[feed_item.generator.device_id] = REASON_RESET
            self._async_kick()

    @callback
    def _async_forget(self, device_id: int) -> None:
        """A generator left the account."""
        for state in (self._pending, self._attempted, self._failures, self._offline_since):
            state.pop(device_id, None)
        if self._records.pop(str(device_id), None) is not None:
            self._save()

    # ------------------------------------------------------------------ syncing
    @callback
    def _async_kick(self) -> None:
        if self._pending and not self._running:
            self._running = True
            # Not started eagerly: this runs inside the coordinator's listener loop, and a sync
            # ends with a refresh of its own.
            self._entry.async_create_background_task(
                self.hass,
                self._async_sync_due(),
                f"{DOMAIN} controller clock sync",
                eager_start=False,
            )

    async def _async_sync_due(self) -> None:
        try:
            for device_id in list(self._pending):
                await self._async_sync_one(device_id)
        finally:
            self._running = False

    async def _async_sync_one(self, device_id: int) -> None:
        reason = self._pending.get(device_id)
        data = self._coordinator.data
        gen = data.generators.get(device_id) if data else None
        if reason is None or gen is None:
            self._pending.pop(device_id, None)
            return
        if why := blocked(gen, dt_util.now(), polled=self._coordinator.last_update_success):
            _LOGGER.debug("Not setting the clock of %s yet: %s", gen.name, why)
            return
        if "controllerClockTimestamp" not in gen.details:
            # This controller reports no clock; the option leaves it alone.
            self._pending.pop(device_id, None)
            return
        now = time.monotonic()
        last = self._attempted.get(device_id)
        if last is not None and now - last < MIN_GAP.total_seconds():
            return
        self._attempted[device_id] = now
        try:
            await self._coordinator.async_sync_controller_clock(device_id, reason=reason)
        except HomeAssistantError as err:
            failures = self._failures.get(device_id, 0) + 1
            if failures >= MAX_ATTEMPTS:
                self._failures.pop(device_id, None)
                if self._pending.get(device_id) == reason:
                    del self._pending[device_id]
                _LOGGER.warning(
                    "Could not set the clock of %s (%s); trying again at the next daily check",
                    gen.name,
                    err,
                )
            else:
                self._failures[device_id] = failures
                _LOGGER.warning(
                    "Could not set the clock of %s (%s); trying again in %s",
                    gen.name,
                    err,
                    MIN_GAP,
                )
            return
        _LOGGER.info("Set the clock of %s: %s", gen.name, _REASON_TEXT.get(reason, reason))

    @callback
    def async_synced(self, device_id: int, reason: str = REASON_MANUAL) -> None:
        """The generator's clock was set to now (by this option, the button or the action)."""
        now = dt_util.now()
        self._records[str(device_id)] = {
            "synced": now.timestamp(),
            "offset": utc_offset(now),
            "reason": reason,
        }
        self._pending.pop(device_id, None)
        self._failures.pop(device_id, None)
        self._save()

    def _save(self) -> None:
        self._store.async_delay_save(lambda: self._records, SAVE_DELAY)

    def diagnostics(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "last_sync": {
                device_id: {
                    "at": dt_util.utc_from_timestamp(record["synced"]).isoformat(),
                    "utc_offset_seconds": record["offset"],
                    "reason": record["reason"],
                }
                for device_id, record in self._records.items()
            },
            "pending": {str(device_id): reason for device_id, reason in self._pending.items()},
        }


def store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, STORAGE_VERSION, f"{STORAGE_KEY_CLOCK}.{entry_id}")


async def async_remove_store(hass: HomeAssistant, entry_id: str) -> None:
    """Forget an account's syncs (the option was turned off, or the entry removed).

    Turned on again later, the option then sets every clock at once.
    """
    await store(hass, entry_id).async_remove()
