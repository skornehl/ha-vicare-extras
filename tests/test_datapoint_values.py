"""What the report about new data points shows of their values. All values are invented."""

from __future__ import annotations

import base64
import json
import random
import string
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit
import uuid

import pytest

from custom_components.vicare_extras.datapoint_catalog import load_catalog, new_datapoints
from custom_components.vicare_extras.datapoint_report import MAX_URL, report_text, report_url
from custom_components.vicare_extras.datapoint_values import current_values, is_private, safe_value

from .common import device, feature, num

THING = "heating.invented.thing"


def _shown(value: Any, unit: Any = None, kind: str = "any", name: str = THING, prop: str = "value") -> str:
    """The value as the report has it, through the whole way from the device."""
    content = {"type": kind, "value": value}
    if unit is not None:
        content["unit"] = unit
    (text,) = current_values([device([feature(name, {prop: content})])], _keys(name, prop)).values()
    return text


def _keys(name: str, prop: str) -> dict[str, str]:
    return new_datapoints(device([feature(name, {prop: num()})]), load_catalog())


# ---------------------------------------------------------------- what is shown


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        (None, None, "null"),
        (None, "bar", "null (unit: bar)"),
        (True, None, "true"),
        (False, "", "false"),
        (0, None, "0"),
        (3.4, "", "3.4"),
        (-12, None, "-12"),
        (0.85, None, "0.85"),
        (999, None, "999"),
        (7.5, None, "7.5"),
        (12.0, None, "12.0"),
        (1.5, "kelvin", "1.5 (unit: kelvin)"),
        (23.456789, "celsius", "23.457 (unit: celsius)"),
        (123456, "kilowattHour", "123456 (unit: kilowattHour)"),
        (12.5, "cubicMeter/hour", "12.5 (unit: cubicMeter/hour)"),
        (55, "%", "55 (unit: %)"),
        (55, "degree", "55 (unit: degree)"),
        ("connected", None, "connected"),
        ("OK", None, "OK"),
        ("dhwAndHeating", None, "dhwAndHeating"),
        ("not-ready", None, "not-ready"),
        ("passive_defrost", None, "passive_defrost"),
        ("level2", None, "level2"),
        ("1", None, "1"),
        ("", None, '""'),
        ("null", None, '"null"'),
        ([], None, "[]"),
        ([], "bar", "[] (unit: bar)"),
        ([1.5, 2], "bar", "<list of 2: 1.5, 2> (unit: bar)"),
        ([1, 2, 3, 4, 5], "kilowattHour", "<list of 5: 1, 2, 3, ...> (unit: kilowattHour)"),
        (["heating", "Erika"], None, "<list of 2: heating, <text>>"),
        ({}, None, "{}"),
    ],
)
def test_harmless_values_are_shown(value, unit, expected) -> None:
    assert _shown(value, unit) == expected


@pytest.mark.parametrize(
    ("value", "unit", "expected"),
    [
        # Numbers that may be an ID, a phone number or a time
        (7637415034444211, None, "<long number>"),
        (7637415034444211, "bar", "<long number> (unit: bar)"),
        (-12345678, "kelvin", "<long number> (unit: kelvin)"),
        (1766900000, None, "<long number>"),
        (1.7669e12, None, "<long number>"),
        (12345, None, "<long number>"),
        (1234, None, "<long number>"),
        (12345.0, "", "<long number>"),
        (12345, "degree", "<long number> (unit: degree)"),
        pytest.param(10**5000, None, "<long number>", id="huge"),
        # ... or a coordinate
        (12.3456, None, "<number with decimals>"),
        (52.5, None, "<number with decimals>"),
        (7.123, None, "<number with decimals>"),
        (-0.1278, "degree", "<number with decimals> (unit: degree)"),
        (float("nan"), None, "nan"),
        (float("inf"), "bar", "inf (unit: bar)"),
        (float("-inf"), None, "-inf"),
        # Text
        ("7637415034444211", None, "<text>"),
        ("someone@example.org", None, "<text>"),
        ("192.0.2.17", None, "<text>"),
        ("2001:db8::17", None, "<text>"),
        ("02:00:5e:00:53:01", None, "<text>"),
        ("Musterstraße 12", None, "<text>"),
        ("erika", None, "<text>"),
        ("Heating", None, "<text>"),
        ("heating erika", None, "<text>"),
        ("heatingErika", None, "<text>"),
        ("heating\n# Title", None, "<text>"),
        ("heating```", None, "<text>"),
        ("level123", None, "<text>"),
        ("summer24", None, "<text>"),
        ("1234", None, "<text>"),
        ("١٢", None, "<text>"),
        ("Fußboden 🔥", None, "<text>"),
        ("x" * 100_000, None, "<text>"),
        ("heating" * 10, None, "<text>"),
        ("2026-12-28", None, "<date>"),
        ("2026-12-28T06:30:00.000Z", None, "<date>"),
        ("28.12.2026", None, "<date>"),
        ("06:30", None, "<date>"),
        # Lists: without a unit the numbers may be bytes
        ([192, 0, 2, 17], None, "<list of 4>"),
        ([12.3, 45.6], "degree", "<list of 2> (unit: degree)"),
        (["heating", 5], None, "<list of 2>"),
        ([{"name": "Erika"}], None, "<list of 1>"),
        (["1", "2", "3", "4"], None, "<list of 4>"),
        (["52", "13"], "bar", "<list of 2> (unit: bar)"),
        ([[1], [2]], "bar", "<list of 2> (unit: bar)"),
        # Objects: only names, only known words
        ({"mode": "Erika", "Erika": 5, 7: 1}, None, "<object of 3: mode>"),
        ({f"level{i}": i for i in range(9)}, None,
         "<object of 9: level0, level1, level2, level3, level4, level5, level6, level7>"),
        ({"Erika": 5, "12": 1}, None, "<object of 2>"),
        ({"mon": [{"start": "06:10", "end": "22:40"}], "sun": []}, None, "<schedule>"),
        # Not from JSON
        ({1, 2}, None, "<text>"),
        # The unit is text too
        (5, "Musterstraße", "5 (unit: <text>)"),
        (123456, "erika", "<long number> (unit: <text>)"),
        (5, 7, "5 (unit: <text>)"),
        (5, ["erika"], "5 (unit: <text>)"),
        (5, {"erika": 1}, "5 (unit: <text>)"),
        (5, "meter" * 20, "5 (unit: <text>)"),
    ],
)  # fmt: skip
def test_what_may_be_private_is_masked(value, unit, expected) -> None:
    assert _shown(value, unit) == expected


@pytest.mark.parametrize("prop", ["starts", "hours", "timeLastStops"])
def test_a_count_needs_no_unit(prop) -> None:
    assert _shown(123456, prop=prop) == "123456"
    assert _shown(1234.5, "", prop=prop) == "1234.5"
    assert _shown(12345678, prop=prop) == "<long number>"
    assert _shown("Erika", prop=prop) == "<text>"


def test_a_schedule_is_only_named() -> None:
    assert _shown({"active": True}, kind="Schedule") == "<schedule>"
    assert _shown(["heating"], kind="Schedule") == "<schedule>"
    assert _shown(None, kind="Schedule") == "null"


@pytest.mark.parametrize(
    ("name", "prop"),
    [
        (THING, prop)
        for prop in (
            "name", "roomName", "address", "homeaddress", "streetName", "city", "zip", "zipCode", "postalCode",
            "latitude", "lat", "longitude", "geoLocation", "serial", "serialNumber", "serialnumber", "id",
            "deviceID", "deviceId", "device_id", "uuid", "mac", "MACAddress", "macaddress", "ip", "ipv4", "IPv6",
            "ssid", "wifiStrength", "email", "eMailAddress", "token", "accessToken", "apiKey", "password", "pin",
            "phoneNumber", "installationNumber", "owner", "holidayActive", "presence", "id2",
            "occupied", "isOccupied", "atHome", "geofenceStatus", "motionDetected", "sleeping", "abwesend", "urlaub",
            "geolat", "breitengrad", "plz", "hausnummer", "houseNumber", "PINs", "accesscode", "passphrase", "psk",
            "apikey", "rssi", "MACs", "IPs", "ipaddr", "deviceid", "userid", "seriennummer", "firstname", "vorname",
            "children", "contractNumber", "errorCodeOwner",
        )
    ]
    + [("heating.boiler.serialNumber", "value"), ("device.wifi.signal", "value"), ("rooms.0.name", "text")]
    # A name the report does not show either
    + [("device.00124b0012ab34cd.state", "value"), (THING, "Straße")],
)  # fmt: skip
def test_a_field_that_sounds_private_is_hidden(name, prop) -> None:
    for value in (5, 1.5, True, "heating", [1], {"mode": 1}, {"mon": []}, ""):
        assert safe_value(name, prop, {"type": "Schedule", "value": value, "unit": "bar"}) == ("<hidden>", "")
    assert safe_value(name, prop, {"value": None}) == ("null", "")


@pytest.mark.parametrize(
    "prop", ["value", "status", "humidity", "capacity", "flowTemperature", "valid", "gridPower", "relation", "zone",
     "errorCode", "gridCode", "starts", "bypassLevel", "pressure", "stage", "voltage", "clip", "reports"]
)
def test_other_fields_are_not(prop) -> None:
    assert not is_private("heating.circuits.0.solar.hybrid", prop)


# ---------------------------------------------------------------- several devices and circuits


def _circuit(number: int, value: Any, unit: str = "celsius") -> dict[str, Any]:
    return feature(f"heating.circuits.{number}.sensors.temperature.floor", {"value": num(value, unit)})


FLOOR = "heating.circuits.{n}.sensors.temperature.floor value"


@pytest.mark.parametrize(
    ("features", "expected"),
    [
        ([_circuit(0, 24), _circuit(1, 23)], "24 / 23 (unit: celsius)"),
        ([_circuit(0, 24), _circuit(1, 24)], "24 (unit: celsius)"),
        ([_circuit(0, 24), _circuit(1, 23, "kelvin"), _circuit(2, 5, "")], "24 (unit: celsius) / 23 (unit: kelvin) / 5"),
        ([_circuit(i, 20 + i) for i in range(4)], "20 / 21 / 22 / ... (unit: celsius)"),
    ],
)
def test_circuits_share_a_line(features, expected) -> None:
    assert current_values([device(features)], [FLOOR]) == {FLOOR: expected}
    # The same on several devices of one model
    assert current_values([device([one]) for one in features], [FLOOR]) == {FLOOR: expected}


def test_only_what_was_asked_for_and_is_there() -> None:
    dev = device([_circuit(0, 24), feature(THING, {"value": num(5)}, isEnabled=False)])
    assert current_values([dev], []) == {}
    assert current_values([dev], [f"{THING} value"]) == {}
    assert current_values([], [FLOOR]) == {}


# ---------------------------------------------------------------- the report


def _report(*features: dict[str, Any]) -> tuple[str, str]:
    dev = device(list(features))
    found = {"Model": new_datapoints(dev, load_catalog())}
    values = {"Model": current_values([dev], found["Model"])}
    return report_text(found, "1.2.3", values), report_url(found, "1.2.3", values)


def _body(url: str) -> str:
    return parse_qs(urlsplit(url).query)["body"][0]


def test_the_report_with_values() -> None:
    text, url = _report(
        feature(THING, {"value": num(3.4), "limit": {"type": "any", "value": None}, "on": {"type": "boolean", "value": True}}),
        feature("heating.invented.hysteresis", {"activationThreshold": num(1.5, "kelvin"), "serial": num(5)}),
    )
    assert text.splitlines()[2:] == [
        "",
        "Model:",
        "  heating.invented.hysteresis: activationThreshold [number] = 1.5 (unit: kelvin), serial [number] = <hidden>",
        "  heating.invented.thing: limit [unknown] = null, on [boolean] = true, value [number] = 3.4",
        "```",
    ]
    assert _body(url) == text
    # It stands in a Markdown link.
    assert not set(url) & set(" ()[]{}<>\"'+\n")


def test_a_long_report_with_values_is_cut_in_the_address_only() -> None:
    text, url = _report(
        *(
            feature(f"heating.invented.{chr(97 + i % 26)}{'x' * (i // 26)}", {"value": {"type": "string", "value": "Erika"}})
            for i in range(100)
        )
    )
    assert text.count(" = <text>") == 100
    assert len(quote(url, safe="")) <= MAX_URL
    lines = _body(url).splitlines()
    assert lines[-1] == "```" and "more lines" in lines[-2]
    assert lines[:-2] == text.splitlines()[: len(lines) - 2]


PRIVATE = (
    "7637415034444211",
    "someone@example.org",
    "Musterstraße 12",
    "Musterstadt",
    "musterstadt",
    "Erika Mustermann",
    "erika",
    "12.345678",
    "-98.765432",
    "192.0.2.17",
    "2001:db8::17",
    "02:00:5e:00:53:01",
    "02005e005301",
    "FRITZ-Invented-WLAN",
    "+49 30 23125 000",
    "DE02120300000000202051",
    "1f0c2a34-5b6d-4e8f-9a0b-1c2d3e4f5a6b",
    "eyJhbGciOiJub25lIn0.eyJzdWIiOiJlcmlrYSJ9.c2ln",
    "2026-12-28T06:30:00.000Z",
)


def test_no_private_value_gets_into_the_report() -> None:
    features = []
    for i, secret in enumerate(PRIVATE):
        values: list[Any] = [secret, [secret], {secret: secret}, [{"value": secret}], {"value": [secret]}]
        if secret.lstrip("-").replace(".", "", 1).isdigit():
            values += [float(secret), [float(secret)], *([int(secret)] if secret.isdigit() else [])]
        properties: dict[str, Any] = {f"field{chr(97 + k)}": {"type": "any", "value": v} for k, v in enumerate(values)}
        properties["address"] = {"type": "string", "value": secret}
        properties["other"] = {"type": "number", "value": 5, "unit": secret}
        properties["kind"] = {"type": secret, "value": 5}
        features.append(feature(f"heating.invented.{chr(97 + i)}", properties))
    text, url = _report(*features)
    assert text.count("fielda [unknown] = <") == len(PRIVATE)
    for report in (text, url, _body(url)):
        for secret in PRIVATE:
            assert secret not in report
            assert quote(secret, safe="") not in report
        # Nor a part of the numbers
        for part in ("763741", "12.34", "98.76", "Muster", "2026-12-28"):
            assert part not in report


def _random_secrets(rng: random.Random) -> list[Any]:
    raw = rng.randbytes(rng.randrange(6, 40))
    digits = "".join(rng.choices(string.digits, k=rng.randrange(5, 20)))
    return [
        digits,
        int("1" + digits),
        raw.hex(),
        base64.b64encode(raw).decode(),
        base64.urlsafe_b64encode(raw).decode().rstrip("="),
        str(uuid.UUID(int=rng.getrandbits(128))),
        ":".join(f"{byte:02x}" for byte in raw[:6]),
        ".".join(str(byte) for byte in raw[:4]),
        "".join(rng.choices(string.ascii_letters + string.digits, k=rng.randrange(8, 33))),
        f"{''.join(rng.choices(string.ascii_lowercase, k=8))}@example.org",
        rng.uniform(-180, 180),
        rng.randrange(10**9, 2 * 10**9),
    ]


def test_random_secrets_are_masked() -> None:
    rng = random.Random(1)
    for _ in range(3000):
        for secret in _random_secrets(rng):
            for value in (secret, [secret], {"value": secret}, {secret: 1}):
                shown, _ = safe_value(THING, "value", {"value": value})
                assert str(secret) not in shown, secret
                assert shown.startswith("<"), secret


def test_the_values_are_json_and_url_safe() -> None:
    """Whatever comes in, one line of plain characters comes out."""
    for value in ("a\nb", "a`b", "\x00", "\ud800", {"a\nb": 1}, ["`"], {"a": {"b": "`"}}):
        shown = _shown(value)
        assert shown.isascii() and shown.isprintable() and "`" not in shown
        assert json.loads(json.dumps(shown)) == shown
