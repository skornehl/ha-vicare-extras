"""Which data points count as new, and what the report about them says."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import pytest
import yaml

from custom_components.vicare_extras.const import COVERED_FEATURES, is_excluded
from custom_components.vicare_extras.datapoint_catalog import (
    KNOWN_FILE,
    Catalog,
    datapoint,
    library_features,
    load_catalog,
    new_datapoints,
    shown_datapoints,
)
from custom_components.vicare_extras.datapoint_report import (
    MAX_URL,
    TEMPLATE,
    report_text,
    report_url,
    safe_model,
)

from .common import device, feature, num

TEXT = {"type": "string", "value": "connected"}
FORM = Path(__file__).parent.parent / ".github" / "ISSUE_TEMPLATE" / TEMPLATE


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return load_catalog()


def _new(catalog: Catalog, *features: dict) -> dict[str, str]:
    return new_datapoints(device(list(features)), catalog)


def _query(url: str) -> dict[str, str]:
    return {name: values[0] for name, values in parse_qs(urlsplit(url).query).items()}


# ---------------------------------------------------------------- the list


def test_the_list_is_sorted_and_holds_names_only() -> None:
    data = json.loads(KNOWN_FILE.read_text(encoding="utf-8"))
    assert set(data) == {"pyvicare_commit", "triaged", "pyvicare"}
    assert len(data["pyvicare"]) > 500
    for part in ("pyvicare", "triaged"):
        assert list(data[part]) == sorted(data[part])
        for name, props in data[part].items():
            assert props == sorted(set(props)), name
            for prop in props:
                # Written the way the check looks a data point up.
                assert datapoint(name, prop) == f"{name} {prop}"


def test_everything_in_the_list_is_known(catalog) -> None:
    features = [
        feature(name.replace("{n}", "0"), {prop: num() for prop in props})
        for name, props in catalog.listed.items()
    ]
    assert _new(catalog, *features) == {}


def test_the_features_of_the_installed_core_are_known(catalog) -> None:
    """The code of PyViCare is still readable, and names what const.COVERED has."""
    assert len(catalog.library) > 200
    assert "heating.circuits.{n}.sensors.temperature.room" in catalog.library
    missing = COVERED_FEATURES - catalog.library
    # A few are put together from parts in PyViCare.
    assert len(missing) < len(COVERED_FEATURES) / 10, missing


# ---------------------------------------------------------------- what is new


def test_nothing_new(catalog) -> None:
    assert _new(catalog) == {}
    assert _new(
        catalog,
        feature("heating.circuits.1.sensors.temperature.room", {"status": TEXT, "value": num(20, "celsius")}),
        feature("heating.boiler.temperature", {"value": num(50, "celsius")}),
    ) == {}


def test_a_new_feature_and_a_new_property(catalog) -> None:
    assert _new(
        catalog,
        feature("heating.circuits.0.sensors.temperature.floor", {"value": num(24, "celsius"), "status": TEXT}),
        feature("heating.circuits.1.sensors.temperature.floor", {"value": num(23, "celsius")}),
        # The core reads this feature, but nobody this property.
        feature("heating.circuits.0.sensors.temperature.room", {"value": num(20), "battery": num(80)}),
    ) == {
        "heating.circuits.{n}.sensors.temperature.floor value": "number",
        "heating.circuits.{n}.sensors.temperature.floor status": "string",
        "heating.circuits.{n}.sensors.temperature.room battery": "number",
    }


def test_a_name_in_the_place_of_a_number_is_new(catalog) -> None:
    assert _new(
        catalog,
        feature("heating.burners.efficiency", {"value": num()}),
        feature("heating.circuits.0.operating.programs.invented", {"active": {"type": "boolean", "value": True}}),
    ) == {
        "heating.burners.efficiency value": "number",
        "heating.circuits.{n}.operating.programs.invented active": "boolean",
    }


def test_attributes_of_a_named_entity_are_known(catalog) -> None:
    assert _new(
        catalog, feature("heating.circuits.0.sensors.humidity.dewpoint", {"status": TEXT, "reason": TEXT})
    ) == {}


def test_a_named_entity_of_extras_makes_it_known() -> None:
    """Found out from the entities, so a new one needs no entry in the list."""
    empty = Catalog({})
    dev = device(
        [
            feature("heating.burners.0.errorStatus", {"status": TEXT}),
            feature("heating.configuration.pressure.total", {"defaultPressure": num(1.5), "other": num()}),
            feature("heating.sensors.pressure.supply", {"value": num(1.6)}),
            feature("heating.invented.thing", {"value": num()}),
        ]
    )
    assert "heating.burners.{n}.errorStatus status" in shown_datapoints(dev)
    # The generic diagnostic of a feature does not count.
    assert new_datapoints(dev, empty) == {
        "heating.configuration.pressure.total other": "number",
        "heating.invented.thing value": "number",
    }


def test_a_feature_only_the_core_knows() -> None:
    library = library_features(
        ['a = f"heating.fresh.{self.id}.power"\nb = "heating.fresh.0.state"\nc = "just text. really"\nd = 5']
    )
    assert library == {"heating.fresh.{n}.power", "heating.fresh.{n}.state"}
    assert _new(Catalog({}, frozenset(library)), feature("heating.fresh.3.power", {"value": num()})) == {}
    assert _new(Catalog({}), feature("heating.burners.0.modulation", {"value": num()})) == {}


@pytest.mark.parametrize(
    "odd",
    [
        feature("heating.invented.thing", {"value": num()}, isEnabled=False),
        feature("heating.invented.thing", {"value": num()}, deprecated={"info": "replaced"}),
        feature("heating.invented.thing", {"unit": num(), "dayValueReadAt": TEXT}),
        feature("heating.invented.thing", {"value": "no property", "other": None}),
        {"feature": "heating.invented.thing"},
        {"feature": "heating.invented.thing", "properties": None},
        {"feature": "heating.invented.thing", "properties": ["value"]},
        {"feature": 5, "properties": {"value": num()}},
        feature("heating.circuits.0.houseLocation", {"street": TEXT}),
    ],
)
def test_noise_and_odd_data(catalog, odd) -> None:
    assert _new(catalog, odd) == {}


def test_an_odd_value_does_not_stop_the_check(catalog) -> None:
    """A curated entity that fails on a value still leaves the others checked."""
    assert _new(
        catalog,
        feature("heating.boiler.pumps.internal", {"status": {"type": "string", "value": ["on"]}}),
        feature("heating.dhw.schedule", {"active": num(), "entries": {"type": "Schedule", "value": {"mon": 5, "sun": 5}}}),
        feature("heating.invented.thing", {"value": num()}),
    ) == {"heating.invented.thing value": "number"}


def test_an_unreadable_library_leaves_the_list(monkeypatch) -> None:
    monkeypatch.setattr(
        "custom_components.vicare_extras.datapoint_catalog._library_sources", lambda: ["not python ("]
    )
    assert load_catalog().library == frozenset()
    assert load_catalog().listed


# ---------------------------------------------------------------- privacy

SECRETS = (
    "7571381234567890",  # a serial number
    "00124b0012ab34cd",  # a Zigbee address
    "a4c138f0ab12",
    "someone@example.org",
    "1f0c2a34-5b6d-4e8f-9a0b-1c2d3e4f5a6b",
    "Zimmer von Erika",
    "52.5200",
    "geheim-value",
)


def test_nothing_private_gets_into_the_report(catalog) -> None:
    features = []
    for secret in SECRETS[:-1]:
        features.append(feature(f"device.invented.{secret}.state", {"value": {"type": "string", "value": SECRETS[-1]}}))
        features.append(feature("device.invented.state", {secret: num(), "kind": {"type": secret, "value": secret}}))
    features[-1]["uri"] = f"https://api.example.org/installations/1234567/gateways/{SECRETS[0]}"
    features[-1]["deviceId"] = SECRETS[1]
    dev = device(features, identifier=SECRETS[0])
    found = {safe_model(f"E3_Vitocal_{SECRETS[0]}".replace("_", " ")): new_datapoints(dev, catalog)}
    url = report_url(found, "1.2.3")
    for text in (report_text(found, "1.2.3"), json.dumps(found), json.dumps(_query(url)), url):
        assert "device.invented" in text
        for secret in SECRETS:
            assert secret not in text
        assert "example.org" not in text and "1234567" not in text


def test_the_model() -> None:
    assert safe_model("E3 Vitocal 250A 0821") == "E3 Vitocal 250A 0821"
    assert safe_model("E3_Vitodens_300_0419") == "E3 Vitodens 300 0419"
    assert safe_model("CU401B_[x](y)`*") == "CU401B x(y)"
    for secret in ("7571-3812-3456", "7571 3812 3456", "7571.3812.3456", "7571/3812", "a4c138f0ab12", "me@example.org"):
        assert safe_model(f"Vito {secret} W") == "Vito # W"
    assert safe_model("") == "unknown"
    assert len(safe_model("Vito" * 50)) == 60


# ---------------------------------------------------------------- the issue


def test_the_address_fills_in_the_form() -> None:
    found = {
        "E3 Vitocal 250A": {"heating.a.{n}.b value": "number", "heating.a.{n}.b status": "string"},
        "RoomControl": {"rooms.{n}.c active": "boolean"},
    }
    url = report_url(found, "1.2.3")
    assert url.startswith("https://github.com/skornehl/ha-vicare-extras/issues/new?template=new-datapoint.yml&")
    # It stands in a Markdown link.
    assert not set(url) & set(" ()[]{}<>\"'\n")
    query = _query(url)
    assert query["title"] == "New data points: E3 Vitocal 250A, RoomControl"
    assert query["extras_version"] == "1.2.3"
    assert query["datapoints"] == (
        "E3 Vitocal 250A:\n  heating.a.{n}.b: status [string], value [number]\n"
        "RoomControl:\n  rooms.{n}.c: active [boolean]"
    )
    assert query["datapoints"] in report_text(found, "1.2.3")

    form = yaml.safe_load(FORM.read_text(encoding="utf-8"))
    ids = {field["id"] for field in form["body"] if "id" in field}
    assert set(query) - {"template", "title"} == ids - {"notes"}
    assert "new-datapoint" in form["labels"]


def test_very_many_data_points_are_cut_in_the_address_only() -> None:
    points = {f"heating.invented.{chr(97 + i % 26)}{'x' * (i // 26)}.sensor value": "number" for i in range(800)}
    found = {f"Model {chr(65 + i)} {'long' * 12}": dict(points) for i in range(12)}
    url = report_url(found, "1.2.3")
    # As GitHub passes it on to the login page.
    assert MAX_URL - 400 < len(quote(url, safe="")) <= MAX_URL
    lines = _query(url)["datapoints"].splitlines()
    left_out = 12 * 801 - (len(lines) - 1)
    assert lines[-1].startswith(f"... {left_out} more lines")
    text = report_text(found, "1.2.3")
    assert all(key.partition(" ")[0] in text for key in points)


def test_private_features_stay_out(catalog) -> None:
    assert is_excluded("device.etn")
    assert _new(catalog, feature("device.etn", {"value": TEXT, "fresh": TEXT})) == {}
