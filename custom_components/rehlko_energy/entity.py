"""Base entities and device metadata."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Iterator
from functools import partial
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import translation
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api.util import printable
from .const import DOMAIN, MANUFACTURER
from .coordinator import RehlkoCoordinator
from .models import GeneratorData

if TYPE_CHECKING:
    from . import RehlkoConfigEntry

_LOGGER = logging.getLogger(__name__)

APP_URL = "https://apps.apple.com/us/app/kohler-energy-management/id1627740645"
# How a device names its parent. Newer Home Assistant wants the parent's ID in the device
# registry (`via_device_id`) and deprecates the parent's identifier (`via_device`), which is all
# that older versions accept.
VIA_BY_REGISTRY_ID = "via_device_id" in DeviceInfo.__annotations__


async def async_entity_texts(hass: HomeAssistant) -> dict[str, str]:
    """This integration's entity translations in Home Assistant's language (see texts.py)."""
    prefix = f"component.{DOMAIN}.entity."
    strings = await translation.async_get_translations(
        hass, hass.config.language, "entity", {DOMAIN}
    )
    return {key.removeprefix(prefix): value for key, value in strings.items()}


type EntityFactory = Callable[[], Entity | Iterable[Entity]]


@callback
def async_discover_entities(
    entry: RehlkoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    candidates: Callable[[], Iterable[tuple[str, EntityFactory]]],
) -> None:
    """Add entities as the account reports what they need: at setup and after every poll.

    `candidates` yields a key and a factory for each entity (or set of entities) that could
    exist now. A key's factory is called once, the first time the key is offered.
    """
    coordinator = entry.runtime_data
    created: set[str] = set()
    failed = False

    @callback
    def _discover() -> None:
        nonlocal failed
        entities: list[Entity] = []
        try:
            for key, factory in candidates():
                if key in created:
                    continue
                made = factory()
                created.add(key)
                entities.extend((made,) if isinstance(made, Entity) else made)
        except Exception:
            # Raised in the coordinator's update, this would skip every listener after it (other
            # entities, the sidebar panel) at every poll. What was made before it is still added.
            if not failed:  # once, not at every poll
                _LOGGER.exception("Could not add entities for %s", coordinator.name)
            failed = True
        else:
            failed = False
        if entities:
            async_add_entities(entities)

    @callback
    def _removed(generator_id: int) -> None:
        # The generator's devices, and with them its entities, were removed: if it comes back,
        # its entities are made again. A generator's keys are its id or start with it.
        prefix = f"{generator_id}-"
        created.difference_update(
            {key for key in created if key == str(generator_id) or key.startswith(prefix)}
        )

    _discover()
    entry.async_on_unload(coordinator.async_add_listener(_discover))
    entry.async_on_unload(coordinator.async_add_removal_listener(_removed))


@callback
def async_discover_generators(
    entry: RehlkoConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: Callable[[GeneratorData], Iterable[Entity]],
    eligible: Callable[[GeneratorData], bool] = lambda gen: True,
) -> None:
    """Add fixed entity sets when a generator first reports the required data."""
    coordinator = entry.runtime_data

    def candidates() -> Iterator[tuple[str, EntityFactory]]:
        for gen in coordinator.data.generators.values():
            if gen.details_available and eligible(gen):
                yield str(gen.device_id), partial(factory, gen)

    async_discover_entities(entry, async_add_entities, candidates)


def generator_unique_id(entry_id: str, device_id: int, key: str) -> str:
    """Unique per account: one generator can be shared with two configured accounts."""
    return f"{entry_id}-{device_id}-{key}"


def _text(value: Any) -> str | None:
    """A device-registry field as text: newer Home Assistant refuses anything else."""
    return None if value is None else str(value)


def installed_firmware(gen: GeneratorData) -> str | None:
    """The firmware version, written as the offered update's version is (`3.14`, not `3.14.2`)."""
    return _text(gen.device.get("firmwareVersion") or gen.device.get("currentFirmware"))


def generator_device_info(gen: GeneratorData) -> DeviceInfo:
    device = gen.device
    return DeviceInfo(
        identifiers={(DOMAIN, str(gen.device_id))},
        name=gen.name,
        manufacturer=MANUFACTURER,
        model=_text(gen.model),
        model_id=_text(device.get("model")),
        serial_number=_text(gen.serial_number),
        sw_version=installed_firmware(gen),
        hw_version=_text(device.get("controllerType") or device.get("productDisplayName")),
        configuration_url=APP_URL,
    )


def _register(registry: dr.DeviceRegistry, entry_id: str, info: DeviceInfo) -> dr.DeviceEntry:
    # Newer Home Assistant makes device infos dataclasses, and deprecates reading them as dicts.
    if hasattr(registry, "async_get_or_create_from_info"):
        return registry.async_get_or_create_from_info(config_entry_id=entry_id, device_info=info)
    return registry.async_get_or_create(config_entry_id=entry_id, **info)


def ats_device_info(
    gen: GeneratorData, coordinator: RehlkoCoordinator | None = None
) -> DeviceInfo | None:
    """The transfer switch's device, or None if the generator reports no switch.

    With a coordinator, the switch is linked to its generator's device, which is registered
    first if no entity of the generator has done so yet.
    """
    ats = gen.ats
    serial = ats.get("serialNumber")
    if not ats or not serial:
        return None
    fields: dict[str, Any] = {
        "identifiers": {(DOMAIN, f"{gen.device_id}:ats")},
        "name": printable(ats.get("displayName")) or f"{gen.name} transfer switch",
        "manufacturer": MANUFACTURER,
        "model": _text(ats.get("modelNo")) or "Automatic transfer switch",
        "serial_number": _text(serial),
    }
    if coordinator is not None:
        parent = _register(
            dr.async_get(coordinator.hass),
            coordinator.config_entry.entry_id,
            generator_device_info(gen),
        )
        if VIA_BY_REGISTRY_ID:
            fields["via_device_id"] = parent.id
        else:
            fields["via_device"] = (DOMAIN, str(gen.device_id))
    return DeviceInfo(**fields)


def account_device_info(coordinator: RehlkoCoordinator) -> DeviceInfo:
    # Not named after the entry's title, which is the account's email address: a device's name
    # becomes part of its entities' names and IDs, which end up in logs, automations and
    # screenshots. Two accounts' entity IDs differ by Home Assistant's numeric suffix.
    return DeviceInfo(
        identifiers={(DOMAIN, f"account:{coordinator.config_entry.entry_id}")},
        name="Rehlko account",
        manufacturer=MANUFACTURER,
        model="Energy Management account",
        entry_type=DeviceEntryType.SERVICE,
        configuration_url=APP_URL,
    )


class RehlkoCoordinatorEntity(CoordinatorEntity[RehlkoCoordinator]):
    """Updated by the coordinator, without one bad value stopping the others.

    Home Assistant raises while writing a state it refuses: text outside its length limits, a
    measurement that is not a number, a date out of range. Raised inside the coordinator's
    update, that would skip every listener after this one (other entities, the sidebar panel)
    at every poll, while the integration still looked healthy.
    """

    _update_failed = False

    @callback
    def _handle_coordinator_update(self) -> None:
        try:
            super()._handle_coordinator_update()
        except Exception:
            if not self._update_failed:  # once, not at every poll
                _LOGGER.exception("Could not update %s", self.entity_id)
            self._update_failed = True
        else:
            self._update_failed = False


class RehlkoEntity(RehlkoCoordinatorEntity):
    """An entity of one generator.

    It is available while what it shows is known, which depends on where that comes from:
    - the account's list of generators, read at every poll (`_needs_details = False`);
    - the generator's own read, which can fail while the list is read (the default);
    - a reading of the running controller (`_live = True`), which the service goes on
      repeating while the controller is offline: unavailable then, not frozen.
    """

    _attr_has_entity_name = True
    _needs_details = True
    _live = False

    def __init__(
        self,
        coordinator: RehlkoCoordinator,
        device_id: int,
        key: str,
        *,
        device_info: DeviceInfo | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._device_id = device_id
        self._attr_unique_id = generator_unique_id(
            coordinator.config_entry.entry_id, device_id, key
        )
        gen = coordinator.data.generators[device_id]
        self._attr_device_info = device_info or generator_device_info(gen)

    @property
    def gen(self) -> GeneratorData | None:
        data = self.coordinator.data
        return data.generators.get(self._device_id) if data else None

    @property
    def available(self) -> bool:
        gen = self.gen
        return (
            super().available
            and gen is not None
            and (gen.details_available or not self._needs_details)
            and (gen.is_connected or not self._live)
        )


class RehlkoAccountEntity(RehlkoCoordinatorEntity):
    """An entity of the account itself (notification preferences)."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: RehlkoCoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"account-{coordinator.config_entry.entry_id}-{key}"
        self._attr_device_info = account_device_info(coordinator)


def value_or_none(fn: Callable[[GeneratorData], Any], gen: GeneratorData | None) -> Any:
    if gen is None:
        return None
    try:
        return fn(gen)
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        return None
