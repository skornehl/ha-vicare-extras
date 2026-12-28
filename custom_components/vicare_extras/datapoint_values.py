"""The current value of a new data point, written so that it can be published.

The report about new data points (datapoint_report.py) becomes a public issue
on GitHub. A value helps to tell what a data point is, but nobody has looked at
the field yet: it can just as well hold a serial number, an address or a name
somebody typed in. So a value is only shown when it is known to be harmless,
and everything else is replaced by its kind, for example <text>:

- The names of the feature and the property decide first: a field that sounds
  personal (_PRIVATE_WORDS, _PRIVATE_PARTS) is <hidden>, whatever it holds.
- Text is shown only when it is made of words Viessmann uses for states
  (_STATE_WORDS). A pattern is not enough: "erika" looks like "heating".
- A number is shown, but not one that may be an ID, a phone number, a time or a
  coordinate. A number with a physical unit, or one the property calls a count,
  is none of these, so it may have more digits than others.

An empty value (null) is always shown: that says nothing about anybody, and
that a field is empty is often all one needs to know.

The values are read when the repair is opened. They are never stored.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
import math
import re
from typing import Any

from .coordinator import ExtrasDevice
from .datapoint_catalog import MASKED, datapoint, properties_of

HIDDEN = "<hidden>"
TEXT = "<text>"
DATE = "<date>"
SCHEDULE = "<schedule>"
LONG_NUMBER = "<long number>"
EXACT_NUMBER = "<number with decimals>"

# Several circuits or rooms share one line of the report.
_MAX_VALUES = 3
_MAX_ITEMS = 3
_MAX_KEYS = 8
_MAX_TEXT = 32

# "dhwAndHeating" -> dhw, And, Heating; "deviceID" -> device, ID
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
_STATE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*|[0-9]{1,2}")
_DATE = re.compile(r"\d{4}-\d\d-\d\d([T ].*)?|\d\d?\.\d\d?\.\d{4}|\d\d?:\d\d(:\d\d)?", re.DOTALL)
_WEEKDAYS = frozenset({"mon", "tue", "wed", "thu", "fri", "sat", "sun"})

# Words of a field name that make its value private ...
_PRIVATE_WORDS = frozenset(
    """
    age alias altitude area arrival auth away bedtime birthday bssid children city code comment coord
    coordinate coordinates coords country departure description dns ean elevation etn eui fax geo gps
    guest guid holiday home host household iban iccid id ids imei ip key label lan lat latitude lng lon
    long longitude mac mail message mobile motion name note notes otp owner pin place plz port psk pwd
    region residents rssi sim sleeping sn snr subnet tel tenant title town uid uri url user vacation vin
    vlan wan wpa zip
    """.split()
)
# ... and parts of it, also where the name is written without capitals ("macaddress").
_PRIVATE_PARTS = (
    "absen", "abwesen", "accesscode", "account", "address", "anwesen", "apikey", "birth", "breitengrad",
    "certificate", "contact", "contract", "coordinates", "credential", "customer", "deviceid",
    "devicenumber", "doorcode", "email", "ethernet", "firstname", "gateway", "geburt", "geofenc", "geolat",
    "geolon", "gpslat", "gpslon", "hausnummer", "hostname", "housenumber", "hwadd", "identif",
    "installation", "installer", "ipadd", "ips", "ipv", "kennwort", "keycode", "kunden", "laengengrad",
    "lastname", "latitude", "location", "longitude", "macad", "macs", "meternumber", "nachname", "network",
    "occup", "passcode", "passphrase", "passw", "person", "phone", "pincode", "pins", "postal", "postcode",
    "postleit", "presen", "secret", "serial", "serien", "ssid", "street", "surname", "telefon", "token",
    "urlaub", "userid", "username", "uuid", "vertrag", "vorname", "wifi", "wlan", "zaehlernummer", "zigbee",
    "zipcode",
)  # fmt: skip

# A code of the device, not of a person or a door.
_DEVICE_CODE = re.compile(r"(error|fault|grid|status)[._-]?codes?", re.IGNORECASE)

# The words of the states Viessmann has so far, and of similar ones. No word that
# is also a first name (max, till, kelvin) or says whether somebody is at home. A state
# with another word is shown as <text>; add the word when it is worth it.
_STATE_WORDS = frozenset(
    """
    abnormal active actuator air alarm all and auto automatic autonomous auxiliary available avoidance
    backup balanced basic bathroom battery bedroom blocked blocking boiler boost buffer burner bypass
    calibrating calibration celsius central charge charged charging circuit circulation climate closed closing
    cold collector comfort commissioning complete completed compressor condensate condensation
    connected connecting connection continuous control controlled controller cool cooling critical
    current cycle daily day deactivated default defect defrost defrosting degraded delayed demand
    desired detected dhcp dhw disabled discharge discharging disconnected domestic done driven
    dry drying dynamic eco economy efficient eight electric electrical electricity empty enabled energy
    error external extended failed failure fan fault filter finished five fixed flame floor flow flue
    forced four fri full fuel function gas generation grid hallway hardware heartbeat heat heater
    heating high hot hour humidity hybrid hygiene idle ignition inactive increased init initial
    initializing inlet input installed interface internal invalid inverter kitchen level limited
    livingroom load loading lock locked low maintenance malfunction manual maximum medium
    middle min minimum missing mixer mode modul modulating modulation mon mono month monthly natural nine
    night no none normal normally not nothing of off office ok on one open opening operating
    operation optimized or other outdoor output outside overheating override paired parallel passive
    pause paused peak pending permanent phase photovoltaic position power preheating preparing pressure
    primary production program protection pump purge quick ready recharge recovery reduced reduction
    refill regulation released remaining remote required reserve reset restart return reverse room
    running safety sat saving schedule scheduled screed secondary self sensor service setpoint seven
    short shutdown silent single six slightly soft solar space split stable standard standby
    start started starting startup state static status stop stopped stopping storage suction summer sun
    supply support supported suppressed switch system tank target temperature temporary ten test
    thermal three thu toilet too trailing transition tue two unavailable unblocked unknown unlimited
    unlocked unspecified unsupported use valid valve ventilation volume waiting warm warmup warning
    water wed week weekly winter with year zero
    """.split()
)

# A number with one of these is a measurement. Not "degree": coordinates have it too.
_UNIT_WORDS = frozenset(
    """
    ampere bar celsius cubic cubicmeter day days decibel fahrenheit gram gramms hertz hour hours joule kelvin kg kilo
    kilogram kilojoule kilowatt kilowatthour kilowattpeak liter litre mbar mega meter micro microgramms milli
    milliampere million minute minutes month parts pascal peak per percent revolutions rotation second
    seconds square var volt watt week year
    """.split()
)
# So is one the property calls a count or a time: "starts" has no unit.
_COUNT_WORDS = frozenset({"count", "counter", "starts", "stops", "cycles", "hours", "minutes", "seconds", "runtime", "duration"})
_UNIT_SIGNS = frozenset(
    {"%", "°C", "K", "Wh", "kWh", "W", "kW", "kWp", "A", "mA", "V", "dBm", "dB",
     "m³", "l/h", "l/min", "MWh", "Hz", "ppm", "°F"}
)  # fmt: skip
_DEGREE = frozenset({"degree", "degrees"})


def _words(text: str) -> list[str]:
    return [word.lower() for word in _WORD.findall(text)]


def is_private(feature: str, prop: str) -> bool:
    """Whether the names say that the value may be about the user, the home or the network."""
    if MASKED in datapoint(feature, prop):
        return True  # the report does not even show the name
    name = _DEVICE_CODE.sub("", f"{feature}.{prop}")
    lower = re.sub(r"[^a-z.]", "", name.lower())
    return not _PRIVATE_WORDS.isdisjoint(_words(name)) or any(part in lower for part in _PRIVATE_PARTS)


def _text(value: str) -> str:
    if value in ("", "null"):
        return f'"{value}"'  # not to be taken for no value
    if len(value) <= _MAX_TEXT and _DATE.fullmatch(value):
        return DATE
    if (
        len(value) <= _MAX_TEXT
        and _STATE.fullmatch(value)
        # Viessmann writes "heating" or "OK"; "Heating" is rather typed in.
        and not (value[0].isupper() and not value.isupper())
        and (value.isdigit() or sum(char.isdigit() for char in value) <= 1)
        and _STATE_WORDS.issuperset(_words(value))
    ):
        return value
    return TEXT


def _number(value: float, measured: bool) -> str:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if abs(value) >= 10**7:
        return LONG_NUMBER
    if measured:
        return str(round(value, 3))
    if value == int(value):
        # From four digits on it may be a PIN or a postal code.
        return str(value) if abs(value) < 1000 else LONG_NUMBER
    # A coefficient such as a COP is small; 52.5 would already name a region.
    return str(value) if abs(value) < 10 and value == round(value, 2) else EXACT_NUMBER


def _list(value: list[Any], measured: bool) -> str:
    size = f"<list of {len(value)}"
    items = [_value(item, measured) for item in value[:_MAX_ITEMS] if not isinstance(item, (list, dict))]
    # Without a unit the numbers may be the bytes of an address, of a text or the digits of a PIN.
    if len(items) < min(len(value), _MAX_ITEMS) or not measured and any(_is_number(item) for item in value):
        return f"{size}>"
    if any(isinstance(item, str) and item.isdigit() for item in value):
        return f"{size}>"
    more = ", ..." if len(value) > _MAX_ITEMS else ""
    return f"{size}: {', '.join(items)}{more}>" if items else "[]"


def _object(value: dict[Any, Any]) -> str:
    """How many fields, and the names of those that are certainly not typed in."""
    if not value:
        return "{}"
    if _WEEKDAYS.issuperset(map(str, value)):
        return SCHEDULE
    names = [key for key in value if isinstance(key, str) and not key.isdigit() and _text(key) == key][:_MAX_KEYS]
    return f"<object of {len(value)}{': ' if names else ''}{', '.join(names)}>"


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _value(value: Any, measured: bool) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _number(value, measured)
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, list):
        return _list(value, measured)
    return _object(value) if isinstance(value, dict) else TEXT


def _unit(content: dict[str, Any]) -> tuple[str, bool]:
    """The unit as it may be shown, and whether it makes the number a measurement."""
    unit = content.get("unit")
    if not unit:
        return "", False
    if not isinstance(unit, str) or len(unit) > _MAX_TEXT:
        return TEXT, False
    if unit in _DEGREE:
        return unit, False
    known = unit in _UNIT_SIGNS or (
        re.fullmatch(r"[A-Za-z]+(/[A-Za-z]+)?", unit) and _UNIT_WORDS.issuperset(_words(unit))
    )
    return (unit, True) if known else (TEXT, False)


def safe_value(feature: str, prop: str, content: dict[str, Any]) -> tuple[str, str]:
    """The value of a property as it may be published, and its unit ("" without)."""
    value = content.get("value")
    if value is not None and is_private(feature, prop):
        return HIDDEN, ""
    if value is not None and content.get("type") == "Schedule":
        return SCHEDULE, ""
    unit, measured = _unit(content)
    return _value(value, measured or not _COUNT_WORDS.isdisjoint(_words(prop))), unit


def _joined(values: Iterable[tuple[str, str]]) -> str:
    """24 / 23 (unit: celsius)"""
    different = list(dict.fromkeys(values))
    shown = different[:_MAX_VALUES]
    units = {unit for _, unit in shown}
    if len(units) == 1:
        text = " / ".join(value for value, _ in shown)
        end = f" (unit: {unit})" if (unit := units.pop()) else ""
    else:
        text = " / ".join(f"{value} (unit: {unit})" if unit else value for value, unit in shown)
        end = ""
    return f"{text}{' / ...' if len(different) > _MAX_VALUES else ''}{end}"


def current_values(devices: Iterable[ExtrasDevice], keys: Collection[str]) -> dict[str, str]:
    """What the devices report right now for these data points, safe to publish.

    A data point stands for all circuits, rooms and so on that have it; their
    values are listed one after the other. One that no device reports at the
    moment is left out.
    """
    found: dict[str, list[tuple[str, str]]] = {}
    for device in devices:
        for name, prop, content in properties_of(device):
            if (key := datapoint(name, prop)) in keys:
                found.setdefault(key, []).append(safe_value(name, prop, content))
    return {key: _joined(values) for key, values in found.items()}
