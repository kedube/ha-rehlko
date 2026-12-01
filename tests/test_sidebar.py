"""WebSocket authorization, streaming cleanup and sidebar lifecycle."""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.rehlko_energy.const import CONF_SIDEBAR_PANEL, DOMAIN
from custom_components.rehlko_energy.services import async_setup_services
from custom_components.rehlko_energy.sidebar import TITLES, URL_PATH, async_setup_sidebar
from custom_components.rehlko_energy.sidebar.commands import (
    DATA_SNAPSHOTS,
    async_register_commands,
)


def loaded_entry(hass, coordinator, title="Test"):
    """An account entry of this integration, loaded, with `coordinator` as its runtime data."""
    entry = MockConfigEntry(domain=DOMAIN, title=title, data={})
    entry.add_to_hass(hass)
    entry.runtime_data = coordinator
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    return entry


def notification_coordinator(settings):
    coordinator = MagicMock()
    coordinator.data.notification_settings = settings
    coordinator.async_set_notification_setting = AsyncMock()
    return coordinator


@pytest.mark.parametrize("command", ["snapshot", "subscribe", "definitions", "set_notification"])
async def test_websocket_commands_require_admin(hass, hass_ws_client, hass_read_only_user, command):
    async_register_commands(hass)
    refresh_token = await hass.auth.async_create_refresh_token(
        hass_read_only_user, client_id="http://example.test"
    )
    token = hass.auth.async_create_access_token(refresh_token)
    ws = await hass_ws_client(hass, token)
    message = {"id": 1, "type": f"{DOMAIN}/{command}"}
    if command == "definitions":
        message.update(entry_id="other-account", device_id=1, kind="generators", serial_number="x")
    if command == "set_notification":
        message.update(entry_id="other-account", key="sendWarnings", enabled=False)
    await ws.send_json(message)
    response = await ws.receive_json()
    assert not response["success"]
    assert response["error"]["code"] == "unauthorized"


async def test_subscription_is_released(hass, hass_ws_client):
    entry = MockConfigEntry(domain=DOMAIN, title="Test", data={})
    entry.add_to_hass(hass)
    coordinator = MagicMock()
    coordinator.data = None
    unsubscribe = MagicMock()
    coordinator.async_add_listener.return_value = unsubscribe
    entry.runtime_data = coordinator
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    async_register_commands(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": f"{DOMAIN}/subscribe"})
    assert (await ws.receive_json())["success"]
    snapshot = await ws.receive_json()
    assert snapshot["type"] == "event"
    await ws.send_json({"id": 2, "type": "unsubscribe_events", "subscription": 1})
    assert (await ws.receive_json())["success"]
    unsubscribe.assert_called_once()


async def test_domain_services_reject_read_only_users(hass, hass_read_only_user):
    async_setup_services(hass)
    with pytest.raises(Unauthorized):
        await hass.services.async_call(
            DOMAIN, "refresh", {}, blocking=True, context=Context(user_id=hass_read_only_user.id)
        )


async def test_panel_tracks_options_and_entry_removal(hass):
    assert await async_setup_component(hass, "panel_custom", {})
    entry = MockConfigEntry(domain=DOMAIN, title="Test", data={})
    entry.add_to_hass(hass)
    await async_setup_sidebar(hass)
    assert URL_PATH in hass.data["frontend_panels"]
    hass.config_entries.async_update_entry(entry, options={CONF_SIDEBAR_PANEL: False})
    await hass.async_block_till_done()
    assert URL_PATH not in hass.data["frontend_panels"]
    hass.config_entries.async_update_entry(entry, options={CONF_SIDEBAR_PANEL: True})
    await hass.async_block_till_done()
    assert URL_PATH in hass.data["frontend_panels"]
    # No cloud requests are needed when removing an unloaded account.
    with patch("custom_components.rehlko_energy.async_remove_entry"):
        assert await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert URL_PATH not in hass.data["frontend_panels"]


async def test_definitions_rejects_a_serial_from_another_device(hass, hass_ws_client):
    from custom_components.rehlko_energy.models import AccountData

    from .test_entities import build_sample_gen

    entry = MockConfigEntry(domain=DOMAIN, title="Test", data={})
    entry.add_to_hass(hass)
    coordinator = MagicMock()
    gen = build_sample_gen()
    coordinator.data = AccountData(generators={1: gen})
    coordinator.generator.return_value = gen
    entry.runtime_data = coordinator
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    async_register_commands(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json(
        {
            "id": 1,
            "type": f"{DOMAIN}/definitions",
            "entry_id": entry.entry_id,
            "device_id": 1,
            "kind": "generators",
            "serial_number": "another-owner",
        }
    )
    result = await ws.receive_json()
    assert not result["success"]
    assert result["error"]["code"] == "not_found"
    coordinator.async_get_parameter_definitions.assert_not_called()


def test_trimming_remembers_each_subscriber_and_forgets_removed_generators():
    from copy import deepcopy

    from custom_components.rehlko_energy.sidebar.snapshot import trim_snapshot

    generator = {
        "entry_id": "a",
        "device_id": 1,
        "details": {"batteryVoltageV": 13.6},
        "events": [{"id": 1}],
        "notifications": [],
        "maintenance_notes": [{"id": 9}],
        "entities": {"sensor.battery_voltage": "sensor.x"},
    }
    snapshot = {"accounts": [{"entry_id": "a"}], "generators": [generator]}
    sent: dict = {}
    assert trim_snapshot(snapshot, sent) == snapshot
    assert snapshot["generators"][0] is generator and "events" in generator  # input untouched

    again = trim_snapshot(deepcopy(snapshot), sent)
    assert again["generators"] == [
        {"entry_id": "a", "device_id": 1, "details": {"batteryVoltageV": 13.6}}
    ]
    assert again["accounts"] == snapshot["accounts"]

    emptied = deepcopy(snapshot)
    emptied["generators"][0]["maintenance_notes"] = []
    assert trim_snapshot(emptied, sent)["generators"][0]["maintenance_notes"] == []

    # Another subscriber has its own memory; a generator that left is forgotten.
    assert "events" in trim_snapshot(deepcopy(snapshot), {})["generators"][0]
    trim_snapshot({"accounts": [], "generators": []}, sent)
    assert sent == {}


async def test_first_snapshot_failure_is_an_error_not_a_silent_subscription(
    hass, hass_ws_client, caplog
):
    coordinator = MagicMock()
    coordinator.data = None
    loaded_entry(hass, coordinator)
    async_register_commands(hass)
    ws = await hass_ws_client(hass)
    with (
        patch(
            "custom_components.rehlko_energy.sidebar.commands.build_snapshot",
            side_effect=RuntimeError("broken payload"),
        ),
        caplog.at_level(logging.ERROR),
    ):
        await ws.send_json({"id": 1, "type": f"{DOMAIN}/subscribe"})
        response = await ws.receive_json()
    assert not response["success"]
    assert response["error"]["code"] == "unknown_error"
    assert "broken payload" in caplog.text
    # Nothing is left listening for a subscriber that does not exist.
    coordinator.async_add_listener.assert_not_called()
    assert DATA_SNAPSHOTS not in hass.data or not hass.data[DATA_SNAPSHOTS]._subscribers

    # The panel's retry then succeeds and gets its snapshot.
    await ws.send_json({"id": 2, "type": f"{DOMAIN}/subscribe"})
    assert (await ws.receive_json())["success"]
    assert (await ws.receive_json())["type"] == "event"


async def test_set_notification_writes_through_the_coordinator(hass, hass_ws_client):
    coordinator = notification_coordinator({"sendWarnings": True, "sendShutdowns": True})
    entry = loaded_entry(hass, coordinator)
    async_register_commands(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json(
        {
            "id": 1,
            "type": f"{DOMAIN}/set_notification",
            "entry_id": entry.entry_id,
            "key": "sendWarnings",
            "enabled": False,
        }
    )
    response = await ws.receive_json()
    assert response["success"], response
    coordinator.async_set_notification_setting.assert_awaited_once_with("sendWarnings", False)


@pytest.mark.parametrize(
    ("key", "code"),
    [("sendSomethingElse", "not_found"), ("contactEmail", "not_supported")],
)
async def test_set_notification_refuses_unknown_and_non_switch_settings(
    hass, hass_ws_client, key, code
):
    coordinator = notification_coordinator({"sendWarnings": True, "contactEmail": "a@b.test"})
    entry = loaded_entry(hass, coordinator)
    async_register_commands(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json(
        {
            "id": 1,
            "type": f"{DOMAIN}/set_notification",
            "entry_id": entry.entry_id,
            "key": key,
            "enabled": True,
        }
    )
    response = await ws.receive_json()
    assert not response["success"]
    assert response["error"]["code"] == code
    coordinator.async_set_notification_setting.assert_not_called()


async def test_set_notification_refuses_a_non_boolean_value(hass, hass_ws_client):
    coordinator = notification_coordinator({"sendWarnings": True})
    entry = loaded_entry(hass, coordinator)
    async_register_commands(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json(
        {
            "id": 1,
            "type": f"{DOMAIN}/set_notification",
            "entry_id": entry.entry_id,
            "key": "sendWarnings",
            "enabled": "off",
        }
    )
    response = await ws.receive_json()
    assert not response["success"]
    assert response["error"]["code"] == "invalid_format"
    coordinator.async_set_notification_setting.assert_not_called()


@pytest.mark.parametrize("which", ["missing", "not_loaded", "other_domain"])
async def test_set_notification_needs_a_loaded_account_of_this_integration(
    hass, hass_ws_client, which
):
    coordinator = notification_coordinator({"sendWarnings": True})
    entry_id = "missing"
    if which != "missing":
        entry = MockConfigEntry(
            domain=DOMAIN if which == "not_loaded" else "other_integration", title="X", data={}
        )
        entry.add_to_hass(hass)
        entry.runtime_data = coordinator
        if which == "other_domain":
            entry._async_set_state(hass, ConfigEntryState.LOADED, None)
        entry_id = entry.entry_id
    async_register_commands(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json(
        {
            "id": 1,
            "type": f"{DOMAIN}/set_notification",
            "entry_id": entry_id,
            "key": "sendWarnings",
            "enabled": False,
        }
    )
    response = await ws.receive_json()
    assert not response["success"]
    assert response["error"]["code"] == "not_found"
    coordinator.async_set_notification_setting.assert_not_called()


async def test_set_notification_passes_on_the_translated_error(hass, hass_ws_client):
    coordinator = notification_coordinator({"sendWarnings": True})
    coordinator.async_set_notification_setting.side_effect = HomeAssistantError(
        translation_domain=DOMAIN,
        translation_key="api_error",
        translation_placeholders={"message": "Bad gateway", "status": "502"},
    )
    entry = loaded_entry(hass, coordinator)
    async_register_commands(hass)
    ws = await hass_ws_client(hass)
    await ws.send_json(
        {
            "id": 1,
            "type": f"{DOMAIN}/set_notification",
            "entry_id": entry.entry_id,
            "key": "sendWarnings",
            "enabled": False,
        }
    )
    error = (await ws.receive_json())["error"]
    assert error["code"] == "home_assistant_error"
    assert error["translation_domain"] == DOMAIN
    assert error["translation_key"] == "api_error"
    assert error["translation_placeholders"] == {"message": "Bad gateway", "status": "502"}


async def test_snapshot_leaves_out_the_account_holder(hass):
    from custom_components.rehlko_energy.models import AccountData
    from custom_components.rehlko_energy.sidebar.snapshot import build_snapshot

    from .test_entities import build_sample_gen

    coordinator = MagicMock()
    coordinator.last_update_success = True
    coordinator.ha_device_id.return_value = "ha-device"
    coordinator.data = AccountData(
        me={"firstName": "Pat", "lastName": "Kim", "email": "owner@example.com"},
        generators={1: build_sample_gen()},
        notification_settings={"sendWarnings": True},
    )
    loaded_entry(hass, coordinator, title="owner@example.com")
    MockConfigEntry(domain=DOMAIN, title="second@example.com", data={}).add_to_hass(hass)
    snapshot = build_snapshot(hass)
    assert [set(account) for account in snapshot["accounts"]] == [
        {"entry_id", "loaded", "last_update_success", "notification_settings"},
        {"entry_id", "loaded"},
    ]
    assert snapshot["generators"]
    for text in ("owner@example.com", "second@example.com", "Pat", "Kim"):
        assert text not in repr(snapshot["accounts"])


async def test_panel_title_follows_the_servers_language(hass):
    assert await async_setup_component(hass, "panel_custom", {})
    hass.config.language = "en"
    entry = MockConfigEntry(domain=DOMAIN, title="Test", data={})
    entry.add_to_hass(hass)
    await async_setup_sidebar(hass)
    panels = hass.data["frontend_panels"]
    assert panels[URL_PATH].sidebar_title == TITLES["en"]

    await hass.config.async_update(language="fr")
    await hass.async_block_till_done()
    assert panels[URL_PATH].sidebar_title == TITLES["fr"]
    assert panels[URL_PATH].require_admin

    # A hidden panel stays hidden, and comes back in the language of the moment.
    hass.config_entries.async_update_entry(entry, options={CONF_SIDEBAR_PANEL: False})
    await hass.async_block_till_done()
    await hass.config.async_update(language="de")
    await hass.async_block_till_done()
    assert URL_PATH not in panels
    hass.config.language = "es"
    hass.config_entries.async_update_entry(entry, options={CONF_SIDEBAR_PANEL: True})
    await hass.async_block_till_done()
    assert panels[URL_PATH].sidebar_title == TITLES["es"]
