"""The entity for the connection of a device (issue #90, needs the test harness)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE

from custom_components.vicare_extras import expected_unique_ids
from custom_components.vicare_extras.const import DOMAIN, VICARE_DOMAIN

from .common import gateway_devices
from .test_init_hass import IDENT, _core_device, _features, _setup, _uid


async def _loaded(hass, status: str):
    entry, dev, _, registry = await _setup(hass, {}, features=[*_features(), gateway_devices(("0", status))])
    # As PyViCare does: the list belongs to the gateway, not to the device.
    dev.api.accessor = SimpleNamespace(device_id="0")
    dev.api.service._extract_entities = lambda data, accessor: [
        f for f in data["data"] if f["feature"] != "gateway.devices"
    ]
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    async def update(features: list[dict], age: timedelta = timedelta()) -> str:
        dev.api.service._cache = {"data": features}
        dev.api.service._cacheTime = datetime.now() - age
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        return hass.states.get(_uid(registry, "binary_sensor", "connection")).state

    return entry, registry, update


async def test_entity_follows_thegateway_devices(extras_hass) -> None:
    hass = extras_hass
    entry, registry, update = await _loaded(hass, "online")
    state = hass.states.get(_uid(registry, "binary_sensor", "connection"))
    assert state.state == STATE_ON
    assert state.attributes["device_class"] == "connectivity"
    assert f"{IDENT}-extras-connection" in expected_unique_ids(entry.runtime_data, IDENT)

    assert await update([*_features(), gateway_devices(("0", "offline"))]) == STATE_OFF
    assert await update([*_features(), gateway_devices(("0", "online"))]) == STATE_ON
    # Nothing current from the gateway, or not a word about the device.
    assert await update([*_features(), gateway_devices(("0", "online"))], timedelta(hours=1)) == STATE_UNAVAILABLE
    assert await update(_features()) == STATE_UNAVAILABLE
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_offline_without_features_shows_at_once(extras_hass) -> None:
    """The last values of the device are kept for a while, not its connection."""
    hass = extras_hass
    entry, registry, update = await _loaded(hass, "online")
    assert await update([gateway_devices(("0", "offline"))]) == STATE_OFF
    boiler = _uid(registry, "sensor", "boiler_target_temperature")
    assert hass.states.get(boiler).state == "50"

    # Later the old values are gone, the connection still is known.
    data = entry.runtime_data.data[IDENT]
    data.cache_time = datetime.now() - timedelta(hours=1)
    assert await update([gateway_devices(("0", "offline"))]) == STATE_OFF
    assert hass.states.get(boiler).state == STATE_UNAVAILABLE
    # A current list without the device: not known any more, also while old values are kept.
    assert await update([*_features(), gateway_devices(("0", "online"))]) == STATE_ON
    assert await update([gateway_devices(("1", "online"))]) == STATE_UNAVAILABLE
    assert hass.states.get(boiler).state == "50"
    # Back again.
    assert await update([*_features(), gateway_devices(("0", "online"))]) == STATE_ON
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_no_entity_without_a_status(extras_hass) -> None:
    hass = extras_hass
    entry, _, _, registry = await _setup(hass, {})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert _uid(registry, "binary_sensor", "connection") is None
    assert f"{IDENT}-extras-connection" not in expected_unique_ids(entry.runtime_data, IDENT)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_each_device_has_its_own_status(extras_hass) -> None:
    hass = extras_hass
    features = [*_features(), gateway_devices(("0", "online"), ("zigbee-1", "offline"))]
    entry, dev, core, registry = await _setup(hass, {}, features=features)
    other = _core_device(features, core)
    other.serial = "dev-2"
    other.config.getId = lambda: "zigbee-1"
    vicare = hass.config_entries.async_entries(VICARE_DOMAIN)[0]
    vicare.runtime_data = SimpleNamespace(devices=[dev, other])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    data = entry.runtime_data.data
    assert (data["7633_dev_1"].online, data["7633_dev_2"].online) == (True, False)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_offline_without_features_at_the_start(extras_hass) -> None:
    hass = extras_hass
    features = [
        *({**f, "deviceId": "0"} for f in _features()),
        {**gateway_devices(("0", "online"), ("zigbee-1", "offline")), "deviceId": "gateway"},
    ]
    entry, dev, core, registry = await _setup(hass, {}, features=features)
    other = _core_device(features, core)
    other.serial = "dev-2"
    other.config.getId = lambda: "zigbee-1"
    vicare = hass.config_entries.async_entries(VICARE_DOMAIN)[0]
    vicare.runtime_data = SimpleNamespace(devices=[dev, other])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.data["7633_dev_2"].features == {}
    prefix = "7633_dev_2-extras-"
    ours = {e.unique_id for e in registry.entities.values() if e.unique_id.startswith(prefix)}
    assert ours == {f"{prefix}connection"}
    entity_id = registry.async_get_entity_id("binary_sensor", DOMAIN, f"{prefix}connection")
    assert hass.states.get(entity_id).state == STATE_OFF
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_a_write_keeps_the_connection(extras_hass) -> None:
    """PyViCare empties its cache after a write, until the core fetches again."""
    hass = extras_hass
    entry, dev, _, registry = await _setup(
        hass, {}, features=[*_features(), gateway_devices(("0", "online"))]
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    dev.api.service._cache = None
    dev.api.service._cacheTime = None
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(_uid(registry, "binary_sensor", "connection")).state == STATE_ON
    assert await hass.config_entries.async_unload(entry.entry_id)
