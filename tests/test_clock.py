"""The "Keep controller clocks set" option (clock.py)."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed

from custom_components.rehlko_energy import clock
from custom_components.rehlko_energy.api import RehlkoApiError
from custom_components.rehlko_energy.clock import (
    EXERCISE_GUARD,
    MIN_GAP,
    OFFLINE_RESET,
    REASON_FIRST,
    REASON_MANUAL,
    REASON_OFFSET,
    REASON_RECONNECTED,
    REASON_RESET,
    REASON_WEEKLY,
    blocked,
    scheduled_reason,
    utc_offset,
)
from custom_components.rehlko_energy.const import CONF_AUTO_CLOCK_SYNC, DOMAIN
from custom_components.rehlko_energy.diagnostics import async_get_config_entry_diagnostics

from .conftest import standby
from .test_entities import build_sample_gen

NY = ZoneInfo("America/New_York")
ENTRY_ID = "clock-entry"
STORE_KEY = f"{DOMAIN}.clock.{ENTRY_ID}"
GAP = MIN_GAP.total_seconds() + 1


@pytest.fixture(autouse=True)
async def new_york(hass):
    await hass.config.async_set_time_zone("America/New_York")


@pytest.fixture
def writes(client) -> AsyncMock:
    """The clock write; the generator at rest, its exercises days away."""
    client.set_controller_clock = AsyncMock(return_value=None)
    standby(client)
    _exercise(client)
    return client.set_controller_clock


def _exercise(
    client, *, next_in: timedelta = timedelta(days=3), last_ago: timedelta = timedelta(days=4)
) -> None:
    now = dt_util.now()
    exercise = client.get_device.return_value["exercise"]
    exercise["nextStartTimestamp"] = _naive(now + next_in)
    exercise["lastStartTimestamp"] = (now - last_ago).astimezone(UTC).isoformat()


def _naive(when: datetime) -> str:
    """As the service writes the controller's times: local wall-clock, no offset."""
    return when.astimezone(NY).replace(tzinfo=None).isoformat(timespec="seconds")


@contextmanager
def monotonic(value: float) -> Iterator[MagicMock]:
    """The clock option's monotonic clock only (see test_runtime.monotonic)."""
    with patch("custom_components.rehlko_energy.clock.time") as clock_time:
        clock_time.monotonic.return_value = value
        yield clock_time.monotonic


def _record(hass_storage, *, synced: datetime, offset: int | None = None) -> None:
    hass_storage[STORE_KEY] = {
        "version": 1,
        "key": STORE_KEY,
        "data": {
            "1": {
                "synced": synced.timestamp(),
                "offset": utc_offset(synced) if offset is None else offset,
                "reason": REASON_WEEKLY,
            }
        },
    }


async def _start(hass, client, *, on: bool = True) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test account",
        unique_id="owner",
        entry_id=ENTRY_ID,
        data={},
        options={CONF_AUTO_CLOCK_SYNC: on},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.rehlko_energy.build_client", return_value=client):
        assert await hass.config_entries.async_setup(entry.entry_id)
    await _settle(hass)
    return entry


async def _settle(hass) -> None:
    await hass.async_block_till_done(wait_background_tasks=True)


async def _poll(hass, entry) -> None:
    await entry.runtime_data.async_refresh()
    await _settle(hass)


async def _stop(hass, entry) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


def _reasons(entry) -> dict[str, str]:
    keeper = entry.runtime_data.clock
    return {device_id: record["reason"] for device_id, record in keeper._records.items()}


# ------------------------------------------------------------------ when and when not


def test_the_daily_check_follows_daylight_saving_and_the_week() -> None:
    synced = datetime(2026, 10, 28, 19, 18, tzinfo=NY)  # daylight time
    record = {"synced": synced.timestamp(), "offset": utc_offset(synced), "reason": "manual"}
    assert scheduled_reason(None, synced) == REASON_FIRST
    assert scheduled_reason(record, datetime(2026, 10, 31, 3, 30, tzinfo=NY)) is None
    # Standard time from 2026-11-01: the controller is an hour out.
    assert scheduled_reason(record, datetime(2026, 11, 1, 3, 30, tzinfo=NY)) == REASON_OFFSET
    winter = datetime(2026, 12, 4, 19, 18, tzinfo=NY)
    record = {"synced": winter.timestamp(), "offset": utc_offset(winter), "reason": "manual"}
    # A week by the calendar: the evening's sync is followed up at the check seven days on.
    assert scheduled_reason(record, datetime(2026, 12, 10, 23, 59, tzinfo=NY)) is None
    assert scheduled_reason(record, datetime(2026, 12, 11, 3, 30, tzinfo=NY)) == REASON_WEEKLY


async def test_what_holds_a_sync_back(hass) -> None:
    now = dt_util.now()
    gen = build_sample_gen()  # running on generator power
    assert blocked(gen, now) == "running, exercising or without utility power"
    gen.device["status"] = "ReadyToRun"
    gen.details.update(
        powerSource="Utility", utilityVoltageV=241, engineState="Off", engineSpeedRpm=0
    )
    gen.details["exercise"].update(
        nextStartTimestamp=_naive(now + timedelta(days=3)),
        lastStartTimestamp=_naive(now - timedelta(days=4)),
    )
    assert blocked(gen, now) is None
    assert blocked(gen, now, polled=False) == "offline"
    gen.device["isConnected"] = False
    assert blocked(gen, now) == "offline"
    gen.device["isConnected"] = True
    exercise = gen.details["exercise"]
    # Before and after the next start, by more than an hour (a controller an hour out).
    for gap in (EXERCISE_GUARD, -EXERCISE_GUARD + timedelta(minutes=1)):
        exercise["nextStartTimestamp"] = _naive(now + gap)
        assert blocked(gen, now) == "close to the next exercise"
    exercise["nextStartTimestamp"] = _naive(now + EXERCISE_GUARD + timedelta(minutes=2))
    assert blocked(gen, now) is None
    exercise["lastStartTimestamp"] = (now - timedelta(minutes=80)).astimezone(UTC).isoformat()
    assert blocked(gen, now) == "soon after the last exercise started"


def test_a_damaged_record_is_dropped() -> None:
    good = {"synced": 1.5, "offset": -18000, "reason": "weekly"}
    stored = {"1": good, "2": {"synced": "x", "offset": 0}, "x": good, "3": [], "4": {"offset": 1}}
    assert clock._usable(stored) == {"1": good}
    assert clock._usable(["not", "a", "dict"]) == {}


# ------------------------------------------------------------------ the option at work


async def test_off_by_default_nothing_is_written(
    hass, client, writes, hass_storage, enable_custom_integrations
):
    _record(hass_storage, synced=dt_util.now() - timedelta(days=30))
    entry = await _start(hass, client, on=False)
    writes.assert_not_awaited()
    # Forgotten, so turning the option on later sets every clock at once.
    assert STORE_KEY not in hass_storage
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["clock_sync"] == {"enabled": False}
    await entry.runtime_data.async_sync_controller_clock(1)  # the button still works
    await _settle(hass)
    writes.assert_awaited_once()
    await _stop(hass, entry)


async def test_turning_it_on_sets_the_clock_at_once_and_only_once(
    hass, client, writes, hass_storage, enable_custom_integrations
):
    entry = await _start(hass, client)
    writes.assert_awaited_once()
    device_id, value = writes.await_args.args
    assert device_id == 1
    # The site's wall-clock time without an offset, like the controller clock it replaces.
    sent = datetime.fromisoformat(value).replace(tzinfo=NY)
    assert abs(sent - dt_util.now()) < timedelta(seconds=5)
    assert _reasons(entry) == {"1": REASON_FIRST}
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["clock_sync"]["last_sync"]["1"]["reason"] == REASON_FIRST
    assert diagnostics["clock_sync"]["pending"] == {}
    await _poll(hass, entry)
    writes.assert_awaited_once()

    # Restarted (or reloaded): the record is kept, and nothing is due.
    with patch("custom_components.rehlko_energy.build_client", return_value=client):
        assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    assert hass_storage[STORE_KEY]["data"]["1"]["reason"] == REASON_FIRST
    writes.assert_awaited_once()
    await _stop(hass, entry)


async def test_a_running_generator_is_set_once_it_is_at_rest(
    hass, client, writes, enable_custom_integrations
):
    client.get_device.return_value.update(
        powerSource="Generator", utilityVoltageV=0, engineState="Running", engineSpeedRpm=1800
    )
    entry = await _start(hass, client)
    writes.assert_not_awaited()
    assert entry.runtime_data.clock._pending == {1: REASON_FIRST}
    standby(client)
    await _poll(hass, entry)
    writes.assert_awaited_once()
    await _stop(hass, entry)


async def test_nothing_is_set_close_to_an_exercise(
    hass, client, writes, enable_custom_integrations
):
    _exercise(client, next_in=timedelta(minutes=45))
    entry = await _start(hass, client)
    writes.assert_not_awaited()
    _exercise(client)  # it ran; the next one is a week away
    await _poll(hass, entry)
    writes.assert_awaited_once()
    await _stop(hass, entry)


@pytest.mark.parametrize(
    ("age", "offset_change", "reason"),
    [
        (timedelta(days=1), 3600, REASON_OFFSET),
        (timedelta(days=8), 0, REASON_WEEKLY),
        (timedelta(days=2), 0, None),
    ],
)
async def test_a_restart_syncs_only_what_is_due(
    hass, client, writes, hass_storage, enable_custom_integrations, age, offset_change, reason
):
    synced = dt_util.now() - age
    _record(hass_storage, synced=synced, offset=utc_offset(dt_util.now()) + offset_change)
    entry = await _start(hass, client)
    if reason is None:
        writes.assert_not_awaited()
    else:
        writes.assert_awaited_once()
        assert _reasons(entry) == {"1": reason}
    await _stop(hass, entry)


async def test_the_daily_check_runs_at_half_past_three(
    hass, client, writes, hass_storage, enable_custom_integrations
):
    _record(hass_storage, synced=dt_util.now() - timedelta(days=2))
    entry = await _start(hass, client)
    writes.assert_not_awaited()
    keeper = entry.runtime_data.clock
    keeper._records["1"]["synced"] -= timedelta(days=6).total_seconds()  # now a week old
    now = dt_util.now()
    check = now.replace(hour=3, minute=30, second=0, microsecond=0)
    if check <= now:
        check += timedelta(days=1)
    async_fire_time_changed(hass, check - timedelta(minutes=1))
    await _settle(hass)
    writes.assert_not_awaited()
    async_fire_time_changed(hass, check)
    await _settle(hass)
    writes.assert_awaited_once()
    assert _reasons(entry) == {"1": REASON_WEEKLY}
    await _stop(hass, entry)


async def test_a_controller_that_restarted_without_its_time_is_set(
    hass, client, writes, enable_custom_integrations
):
    with monotonic(10_000.0) as now:
        entry = await _start(hass, client)
        writes.assert_awaited_once()
        client.get_events.return_value = [
            {
                "id": 77,
                "deviceEventId": "VerifyDateTimeSetting",
                "level": "Warning",
                "type": "warning",
                "timestamp": dt_util.utcnow().isoformat(),
            }
        ]
        await entry.runtime_data.async_refresh_everything()
        await _settle(hass)
        # At least an hour after the last automatic attempt: a loop cannot write every poll.
        assert writes.await_count == 1
        assert entry.runtime_data.clock._pending == {1: REASON_RESET}
        now.return_value += GAP
        await _poll(hass, entry)
        assert writes.await_count == 2
        assert _reasons(entry) == {"1": REASON_RESET}
    await _stop(hass, entry)


@pytest.mark.parametrize(
    ("away", "synced"), [(OFFLINE_RESET, True), (OFFLINE_RESET - timedelta(minutes=1), False)]
)
async def test_a_generator_back_after_an_hour_offline_is_set(
    hass, client, writes, enable_custom_integrations, away, synced
):
    devices = client.get_homes.return_value[0]["devices"]
    with monotonic(10_000.0) as now:
        entry = await _start(hass, client)
        devices[0]["isConnected"] = False
        await _poll(hass, entry)
        now.return_value += away.total_seconds()
        devices[0]["isConnected"] = True
        await _poll(hass, entry)
    assert writes.await_count == (2 if synced else 1)
    if synced:
        assert _reasons(entry) == {"1": REASON_RECONNECTED}
    await _stop(hass, entry)


async def test_a_refused_sync_is_tried_hourly_then_left_to_the_daily_check(
    hass, client, writes, enable_custom_integrations, caplog
):
    writes.side_effect = RehlkoApiError(400, "Bad request")
    with monotonic(10_000.0) as now:
        entry = await _start(hass, client)
        assert writes.await_count == 1
        await _poll(hass, entry)
        assert writes.await_count == 1  # not before the hour is up
        for attempts in (2, 3):
            now.return_value += GAP
            await _poll(hass, entry)
            assert writes.await_count == attempts
        now.return_value += GAP
        await _poll(hass, entry)
        assert writes.await_count == 3
        assert entry.runtime_data.clock._pending == {}
        assert "trying again at the next daily check" in caplog.text
        entry.runtime_data.clock._async_check_schedule()  # the next day's check
        await _settle(hass)
        assert writes.await_count == 4
    await _stop(hass, entry)


async def test_the_button_and_the_action_count_as_syncs(
    hass, client, writes, enable_custom_integrations
):
    entry = await _start(hass, client)
    coordinator = entry.runtime_data
    await coordinator.async_sync_controller_clock(1)
    assert _reasons(entry) == {"1": REASON_MANUAL}
    # A chosen time is not "now": the record stays as it was.
    await coordinator.async_sync_controller_clock(1, dt_util.now() - timedelta(hours=5))
    assert _reasons(entry) == {"1": REASON_MANUAL}
    await _settle(hass)
    await _stop(hass, entry)


async def test_a_controller_that_reports_no_clock_is_left_alone(
    hass, client, writes, enable_custom_integrations
):
    del client.get_device.return_value["controllerClockTimestamp"]
    entry = await _start(hass, client)
    writes.assert_not_awaited()
    assert entry.runtime_data.clock._pending == {}
    await _stop(hass, entry)


async def test_a_generator_that_leaves_is_forgotten(
    hass, client, writes, enable_custom_integrations
):
    entry = await _start(hass, client)
    coordinator = entry.runtime_data
    assert _reasons(entry) == {"1": REASON_FIRST}
    for listener in list(coordinator._removal_listeners):
        listener(1)
    assert _reasons(entry) == {}
    await _stop(hass, entry)
    assert coordinator.clock is None
