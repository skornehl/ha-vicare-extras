"""The connection of a device as the gateway reports it (issue #90)."""

from __future__ import annotations

import pytest

from custom_components.vicare_extras.coordinator import ExtrasDevice, _read_online, shape_of

from .common import feature, gateway_devices


@pytest.mark.parametrize(
    ("status", "online"),
    [("online", True), ("offline", False), ("Online", True), ("Offline", False), ("asleep", None), (None, None)],
)
def test_status(status, online) -> None:
    assert _read_online({"data": [gateway_devices(("1", "online"), ("0", status))]}, "0") is online


@pytest.mark.parametrize(
    "cache",
    [
        None,
        {},
        {"data": None},
        {"data": ["odd", feature("a")]},
        {"data": [gateway_devices(("1", "online"))]},
        {"data": [gateway_devices()]},
        {"data": [feature("gateway.devices")]},
        {"data": [{"feature": "gateway.devices", "properties": None}]},
        {"data": [feature("gateway.devices", {"devices": {"value": "odd"}})]},
        {"data": [feature("gateway.devices", {"devices": {"value": ["odd", {}]}})]},
    ],
)
def test_the_gateway_says_nothing_about_the_device(cache) -> None:
    assert _read_online(cache, "0") is None


def test_shape_changes_when_the_status_appears_not_when_it_changes() -> None:
    nothing, online, offline = (
        {"d": ExtrasDevice("d", "m", online=value)} for value in (None, True, False)
    )
    assert shape_of(online) == shape_of(offline)
    assert shape_of(nothing) != shape_of(online)
