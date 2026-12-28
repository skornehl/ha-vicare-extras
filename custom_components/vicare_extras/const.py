"""Constants for ViCare Extras."""

from __future__ import annotations

from datetime import timedelta
import re

DOMAIN = "vicare_extras"
VICARE_DOMAIN = "vicare"

# Calorific value of the gas (kWh per m³, "Brennwert" on the gas bill).
# Optional; when set, gas energy sensors in kWh are created.
CONF_CALORIFIC_VALUE = "calorific_value"
# Allow the generic `execute_command` service (any command of any feature).
# Off for new installations; entries created before 1.0.0 are migrated with
# it switched on so existing automations keep working.
CONF_ALLOW_RAW_COMMANDS = "allow_raw_commands"
# Write the closed days of the heat pump electricity arrays as external
# long-term statistics (statistics_import.py). Off by default.
CONF_IMPORT_ELECTRICITY = "import_electricity_statistics"
# The same for the gas arrays. An option of its own: gas boilers also report
# electricity, so whoever imports that already must not get gas unasked.
CONF_IMPORT_GAS = "import_gas_statistics"
# Month a heating season begins with, 2 to 12; without it no cost sensors of a
# season. Not January: that is the calendar year, which has its own sensors.
CONF_SEASON_START = "season_start"
SEASON_STARTS = range(2, 13)
# Config subentries with the prices from a date on (costs.py).
SUBENTRY_GAS_TARIFF = "gas_tariff"
# Entry data: whether the gear opens the settings page (default) or the dialog.
CONF_SETTINGS_PAGE = "settings_page"
SUBENTRY_ELECTRICITY_TARIFF = "electricity_tariff"
# Config subentry with the meter of a heat pump (meter.py).
SUBENTRY_ELECTRICITY_METER = "electricity_meter"
# Repair issue while such a meter has no values, with the entry ID behind it.
ISSUE_METER_UNAVAILABLE = "meter_unavailable"

# How often the already-fetched PyViCare cache is re-read. This never
# touches the network - the core integration owns all API traffic.
SCAN_INTERVAL = timedelta(seconds=30)

# The cache is considered stale (entities unavailable) when the core
# integration's last fetch is older than STALE_FACTOR x its update interval,
# but never sooner than STALE_MIN (users may disable core polling and refresh
# it from an automation at a slower pace).
STALE_FACTOR = 3
STALE_MIN = timedelta(minutes=5)
CORE_DEFAULT_INTERVAL = timedelta(seconds=60)

# Features the core `vicare` integration already turns into entities.
# Derived from the PyViCare getters the core integration calls (HA 2026.9,
# PyViCare 2.62; extended for HA 2026.11.3, PyViCare 2.63). Compared with
# HA 2026.12.2: what the core reads beyond this is in core_overlap.py. `{x}`
# stands for an index (circuit, burner, ...).
# Anything matching here is skipped by the generic entity builder so we
# do not duplicate core entities. Curated descriptions below may still
# use a covered feature on purpose (see hydraulicSeparator).
_COVERED_TEMPLATES = (
    "device.identification",
    "device.messages.errors.raw",
    "device.name",
    "device.power.battery",
    "device.sensors.humidity",
    "device.sensors.temperature",
    "device.serial",
    "device.zigbee.lqi",
    "device.zigbee.parent.id",
    "gateway.devices",
    "gateway.wifi",
    "tcu.wifi",
    "heating.boiler.sensors.temperature.commonSupply",
    "heating.boiler.sensors.temperature.main",
    "heating.burners.{x}",
    "heating.burners.{x}.modulation",
    "heating.burners.{x}.statistics",
    "heating.circuits.{x}",
    "heating.circuits.{x}.circulation.pump",
    "heating.circuits.{x}.frostprotection",
    "heating.circuits.{x}.heating.curve",
    "heating.circuits.{x}.operating.modes.active",
    "heating.circuits.{x}.operating.programs.active",
    "heating.circuits.{x}.operating.programs.{x}",
    "heating.circuits.{x}.sensors.temperature.room",
    "heating.circuits.{x}.sensors.temperature.supply",
    # heating.circuits.{x}.temperature is NOT covered: core reads it only via
    # the device-level getTargetTemperature(), which has no circuit.
    "heating.dhw",
    "heating.dhw.charging",
    "heating.dhw.oneTimeCharge",
    "heating.dhw.operating.modes.active",
    "heating.dhw.pumps.circulation",
    "heating.dhw.pumps.primary",
    "heating.dhw.sensors.temperature.dhwCylinder",
    "heating.dhw.sensors.temperature.outlet",
    "heating.dhw.temperature.main",
    "heating.gas.consumption.dhw",
    "heating.gas.consumption.heating",
    "heating.gas.consumption.summary.dhw",
    "heating.gas.consumption.summary.heating",
    "heating.gas.consumption.total",
    "heating.power.consumption.dhw",
    "heating.power.consumption.heating",
    "heating.power.consumption.summary.dhw",
    "heating.power.consumption.summary.heating",
    "heating.power.consumption.total",
    "heating.sensors.pressure.supply",
    "heating.sensors.temperature.outside",
    "heating.sensors.temperature.return",
    "rooms.{x}.sensors.temperature",
    # Added 2026-12 from HA 2026.11.3 (PyViCare 2.63.0): every feature a
    # getter the core integration calls reads. Mostly heat pumps, buffers,
    # ventilation, solar, ESS and TRVs.
    "ess.operationState",
    "ess.power",
    "ess.stateOfCharge",
    "ess.transfer.charge.cumulated",
    "ess.transfer.discharge.cumulated",
    "fht.operating.modes.active",
    "fht.sensors.temperature.supply",
    "heating.boiler.airflaps.{x}.position.current",
    "heating.boiler.ash.level.current",
    "heating.boiler.pumps.circuit.power.current",
    "heating.bufferCylinder.sensors.temperature.bottom",
    "heating.bufferCylinder.sensors.temperature.main",
    "heating.bufferCylinder.sensors.temperature.midBottom",
    "heating.bufferCylinder.sensors.temperature.midTop",
    "heating.bufferCylinder.sensors.temperature.middle",
    "heating.bufferCylinder.sensors.temperature.top",
    "heating.compressors.{x}",
    "heating.compressors.{x}.power",
    "heating.compressors.{x}.power.consumption.cooling",
    "heating.compressors.{x}.power.consumption.heating",
    "heating.compressors.{x}.sensors.power",
    "heating.compressors.{x}.sensors.pressure.inlet",
    "heating.compressors.{x}.sensors.pressure.outlet",
    "heating.compressors.{x}.sensors.temperature.inlet",
    "heating.compressors.{x}.sensors.temperature.outlet",
    "heating.compressors.{x}.sensors.temperature.overheat",
    "heating.compressors.{x}.statistics",
    "heating.compressors.{x}.statistics.load",
    "heating.condensors.{x}.sensors.temperature.liquid",
    "heating.condensors.{x}.sensors.temperature.subcooling",
    "heating.configuration.fuel.need",
    "heating.cop.cooling",
    "heating.cop.dhw",
    "heating.cop.heating",
    "heating.cop.total",
    "heating.dhw.sensors.temperature.dhwCylinder.bottom",
    "heating.dhw.sensors.temperature.dhwCylinder.middle",
    "heating.dhw.sensors.temperature.dhwCylinder.top",
    "heating.dhw.temperature.hysteresis",
    "heating.dhw.temperature.temp2",
    "heating.evaporators.{x}.sensors.temperature.liquid",
    "heating.evaporators.{x}.sensors.temperature.overheat",
    "heating.gas.consumption.fuelCell",
    "heating.heatingRod.statistics",
    "heating.inverters.{x}.sensors.power.current",
    "heating.inverters.{x}.sensors.power.output",
    "heating.inverters.{x}.sensors.temperature.powerModule",
    "heating.power.consumption.cooling",
    "heating.primaryCircuit.sensors.rotation",
    "heating.primaryCircuit.sensors.temperature.return",
    "heating.primaryCircuit.sensors.temperature.supply",
    "heating.secondaryCircuit.sensors.temperature.return",
    "heating.secondaryCircuit.sensors.temperature.supply",
    "heating.sensors.pressure.hotGas",
    "heating.sensors.pressure.suctionGas",
    "heating.sensors.temperature.hotGas",
    "heating.sensors.temperature.liquidGas",
    "heating.sensors.temperature.suctionGas",
    "heating.sensors.volumetricFlow.allengra",
    "heating.solar.power.production",
    "heating.solar.pumps.circuit",
    "heating.solar.sensors.temperature.collector",
    "heating.solar.sensors.temperature.dhw",
    "heating.spf.dhw",
    "heating.spf.heating",
    "heating.spf.total",
    "pcc.transfer.consumption.total",
    "pcc.transfer.feedIn.total",
    "pcc.transfer.power.exchange",
    "photovoltaic.production.cumulated",
    "photovoltaic.production.current",
    "photovoltaic.status",
    "trv.childLock",
    "trv.mountingMode",
    "trv.temperature",
    "trv.valve.position",
    "ventilation.fan.supply",
    "ventilation.fan.supply.runtime",
    "ventilation.filter.runtime",
    "ventilation.heatExchanger.frostprotection",
    "ventilation.operating.modes.active",
    "ventilation.operating.modes.permanent",
    "ventilation.operating.programs.{x}",
    "ventilation.operating.programs.active",
    "ventilation.operating.state",
    "ventilation.quickmodes.{x}",
    "ventilation.sensors.airBorneDust.pm1",
    "ventilation.sensors.airBorneDust.pm10",
    "ventilation.sensors.airBorneDust.pm2d5",
    "ventilation.sensors.airBorneDust.pm4",
    "ventilation.sensors.humidity.exhaust",
    "ventilation.sensors.humidity.extract",
    "ventilation.sensors.humidity.outdoor",
    "ventilation.sensors.humidity.supply",
    "ventilation.sensors.temperature.exhaust",
    "ventilation.sensors.temperature.extract",
    "ventilation.sensors.temperature.outside",
    "ventilation.sensors.temperature.supply",
    "ventilation.volumeFlow.current.input",
    "ventilation.volumeFlow.current.output",
)
COVERED = tuple(
    re.compile("^" + re.escape(t).replace(re.escape("{x}"), r"[^.]+") + "$")
    for t in _COVERED_TEMPLATES
)
# The same, as datapoint_catalog.py writes a feature: an index is a number there.
COVERED_FEATURES = frozenset(t.replace("{x}", "{n}") for t in _COVERED_TEMPLATES)

# Never exposed: write-dangerous, irrelevant, or private.
EXCLUDED = (
    re.compile(r"^device\.setDefaultValues$"),  # factory reset
    re.compile(r"^device\.time\.daylightSaving$"),
    re.compile(r"^.*\.houseLocation$"),  # latitude/longitude
    re.compile(r"^heating\.circuits\.[^.]+\.name$"),
    re.compile(r"^heating\.boiler\.serial$"),
    re.compile(r"^device\.etn$"),
    re.compile(r"^device\.parameterIdentification\.version$"),
    re.compile(r"^rooms\.features"),
)

UNITS = {
    "celsius": "°C",
    "kelvin": "K",
    "kilowattHour": "kWh",
    "wattHour": "Wh",
    "kilowatt": "kW",
    "watt": "W",
    "cubicMeter": "m³",
    "liter": "L",
    "bar": "bar",
    "percent": "%",
    "hour": "h",
    "minute": "min",
    "second": "s",
    "milliAmpere": "mA",
}

# Recorder skips state attributes above 16 KiB; keep list attributes short.
MAX_LIST_ATTRIBUTE = 20

BURNER_STOP_REASONS = {
    "normalStop": "Normal shutdown",
    "flameLossDuringOperation": "Flame loss during operation",
    "noGasAtStart": "No gas at start",
    "noIgnitionAtStart": "No ignition at start",
    "noIonizationAtStart": "No ionization at start",
    "safetyShutdown": "Safety shutdown",
    "safetyShutdownErrorShutdown": "Fault shutdown",
    "safetyTime": "Safety time",
    "undervoltage": "Undervoltage",
    "flueGasTemperatureSensor": "Flue gas temperature sensor",
    "ionizationAlignment": "Ionization calibration",
    "stabilisationProcess": "Stabilisation",
    "temperatureMonitor": "Temperature monitor",
    "temperatureMonitorIonizationComparison": "Temperature monitor ionization",
}
# Not a stop reason: `timeAllStops` / `timeLastStops` in the same feature is
# the burner runtime in seconds over the same stops (see descriptions.py).
BURNER_RUNTIME = "time"
# Enabled by default (heating only); the rest is created disabled.
BURNER_STOP_DEFAULT_ON = {
    "normalStop",
    "flameLossDuringOperation",
    "noGasAtStart",
    "noIgnitionAtStart",
    "safetyShutdown",
    "safetyShutdownErrorShutdown",
    "undervoltage",
}

def is_covered(feature: str) -> bool:
    """Return True if the core integration already exposes this feature."""
    return any(p.match(feature) for p in COVERED)


def is_excluded(feature: str) -> bool:
    """Return True if this feature must never become an entity."""
    return any(p.match(feature) for p in EXCLUDED)
