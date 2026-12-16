"""Config flow for ViCare Extras - reuses ViCare, only optional settings."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, timedelta
from typing import Any

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    SOURCE_USER,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentry,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    BooleanSelector,
    DateSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ALLOW_RAW_COMMANDS,
    CONF_CALORIFIC_VALUE,
    CONF_IMPORT_ELECTRICITY,
    CONF_IMPORT_GAS,
    DOMAIN,
    SUBENTRY_GAS_TARIFF,
    VICARE_DOMAIN,
)
from .coordinator import ViCareExtrasConfigEntry, ViCareExtrasCoordinator
from .cost_kinds import GAS_COSTS
from .costs import (
    CONF_BILL,
    CONF_BILL_FACTOR,
    CONF_BILL_FROM,
    CONF_BILL_KWH,
    CONF_BILL_TO,
    CONF_CALORIFIC,
    CONF_PRICE,
    CONF_STANDING_CHARGE,
    CONF_VALID_FROM,
    CONF_Z_NUMBER,
    FACTOR_MAX,
    FACTOR_MIN,
    KWH,
    BillCheck,
    conversion_factor,
    read_bill,
)
from .schema import vol

CALORIFIC_SELECTOR = NumberSelector(
    NumberSelectorConfig(
        min=5, max=15, step=0.001, mode=NumberSelectorMode.BOX, unit_of_measurement="kWh/m³"
    )
)


def _calorific_schema(current: float | None) -> dict[vol.Marker, Any]:
    # suggested_value, not default: a default would be filled in again when
    # the user empties the field, so the value could never be removed.
    return {
        vol.Optional(
            CONF_CALORIFIC_VALUE, description={"suggested_value": current}
        ): CALORIFIC_SELECTOR
    }


def _clean(user_input: dict[str, Any]) -> dict[str, Any]:
    """Drop an emptied calorific value: no value means no gas energy sensors."""
    options = dict(user_input)
    if options.get(CONF_CALORIFIC_VALUE) in (None, ""):
        options.pop(CONF_CALORIFIC_VALUE, None)
    return options


class ViCareExtrasConfigFlow(ConfigFlow, domain=DOMAIN):
    """Single-step flow: requires a configured core ViCare integration."""

    VERSION = 1
    # 1.2 (release 1.0.0): option allow_raw_commands, see async_migrate_entry
    MINOR_VERSION = 2

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if not self.hass.config_entries.async_entries(VICARE_DOMAIN):
            return self.async_abort(reason="no_vicare")
        if user_input is not None:
            options = {CONF_ALLOW_RAW_COMMANDS: False, **_clean(user_input)}
            return self.async_create_entry(title="ViCare Extras", data={}, options=options)
        return self.async_show_form(
            step_id="user", data_schema=vol.Schema(_calorific_schema(None))
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ViCareExtrasConfigEntry) -> OptionsFlow:
        return ViCareExtrasOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_GAS_TARIFF: GasTariffFlow}


class ViCareExtrasOptionsFlow(OptionsFlow):
    """Change the calorific value, raw commands and the statistics imports."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=_clean(user_input))
        options = self.config_entry.options
        schema = {
            **_calorific_schema(options.get(CONF_CALORIFIC_VALUE)),
            vol.Optional(
                CONF_ALLOW_RAW_COMMANDS,
                default=bool(options.get(CONF_ALLOW_RAW_COMMANDS, False)),
            ): BooleanSelector(),
            vol.Optional(
                CONF_IMPORT_ELECTRICITY,
                default=bool(options.get(CONF_IMPORT_ELECTRICITY, False)),
            ): BooleanSelector(),
            vol.Optional(
                CONF_IMPORT_GAS,
                default=bool(options.get(CONF_IMPORT_GAS, False)),
            ): BooleanSelector(),
        }
        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema))


def _number(unit: str | None = None, low: float = 0, high: float | None = None) -> NumberSelector:
    config = NumberSelectorConfig(min=low, step="any", mode=NumberSelectorMode.BOX)
    if high is not None:
        config["max"] = high
    if unit is not None:
        config["unit_of_measurement"] = unit
    return NumberSelector(config)


def _day_ranges(days: list[date]) -> str:
    """Days as ranges, at most three of them: 2025-03-01 - 2025-03-12, 2025-04-02."""
    ranges: list[list[date]] = []
    for day in sorted(days):
        if ranges and day == ranges[-1][1] + timedelta(days=1):
            ranges[-1][1] = day
        else:
            ranges.append([day, day])
    shown = [first.isoformat() if first == last else f"{first} – {last}" for first, last in ranges[:3]]
    return ", ".join([*shown, "…"] if len(ranges) > 3 else shown)


class GasTariffFlow(ConfigSubentryFlow):
    """Add or change a gas tariff: the prices from a date on."""

    def __init__(self) -> None:
        # What the form held, while the factor of the bill is shown
        self._data: dict[str, Any] = {}
        self._check: BillCheck | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Add a tariff, filled in with the values of the latest one."""
        latest = max(
            (dict(subentry.data) for subentry in self._tariffs()),
            key=lambda data: str(data[CONF_VALID_FROM]),
            default={},
        )
        # The date is what differs.
        latest.pop(CONF_VALID_FROM, None)
        return await self._async_step(user_input, latest)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a tariff; the costs since its date are worked out again."""
        return await self._async_step(user_input, self._get_reconfigure_subentry().data)

    async def async_step_bill(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Show the factor that follows from the bill, before it is saved."""
        check = self._check
        if user_input is not None or check is None:
            return self._save()
        return self.async_show_form(
            step_id="bill",
            data_schema=vol.Schema({}),
            description_placeholders={
                "kwh": f"{check.bill.kwh:g}",
                "gas": f"{check.quantity:.1f}",
                "factor": f"{self._data[CONF_BILL][CONF_BILL_FACTOR]:.3f}",
                "days": str(check.days),
                "estimated": str(check.estimated_days),
            },
            last_step=True,
        )

    def _tariffs(self) -> list[ConfigSubentry]:
        return [
            subentry
            for subentry in self._get_entry().subentries.values()
            if subentry.subentry_type == SUBENTRY_GAS_TARIFF
        ]

    def _current(self) -> ConfigSubentry | None:
        """The tariff that is changed, None for a new one."""
        return self._get_reconfigure_subentry() if self.source == SOURCE_RECONFIGURE else None

    def _save(self) -> SubentryFlowResult:
        data, current = self._data, self._current()
        valid_from = data[CONF_VALID_FROM]
        # ISO date first, so the tariffs are listed in order.
        title = f"{valid_from}: {data[CONF_PRICE]:g} {self.hass.config.currency}/kWh"
        # With the type: it has to be unique among all kinds of subentries.
        unique_id = f"{SUBENTRY_GAS_TARIFF}_{valid_from}"
        if current is None:
            return self.async_create_entry(title=title, data=data, unique_id=unique_id)
        # The update listener of the entry reloads it.
        return self.async_update_and_abort(
            self._get_entry(), current, title=title, data=data, unique_id=unique_id
        )

    async def _async_step(
        self, user_input: dict[str, Any] | None, suggested: Mapping[str, Any]
    ) -> SubentryFlowResult:
        entry: ViCareExtrasConfigEntry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entry_not_loaded")
        coordinator = entry.runtime_data
        units = {unit for dev in coordinator.data.values() if (unit := GAS_COSTS.unit(dev.features))}
        if coordinator.gas is not None:
            units |= {device.unit for device in coordinator.gas.diary.devices.values()}
        if not units:
            stale = any(not dev.features for dev in coordinator.data.values())
            return self.async_abort(reason="no_current_data" if stale else "no_gas_device")

        errors: dict[str, str] = {}
        currency = self.hass.config.currency
        placeholders = {"currency": currency, "missing": "", "factor": "", "gas": ""}
        if user_input is not None:
            data = {key: value for key, value in user_input.items() if value is not None}
            valid_from = data[CONF_VALID_FROM] = cv.date(data[CONF_VALID_FROM]).isoformat()
            current = self._current()
            if any(
                tariff.data[CONF_VALID_FROM] == valid_from
                for tariff in self._tariffs()
                if current is None or tariff.subentry_id != current.subentry_id
            ):
                errors[CONF_VALID_FROM] = "date_exists"
            bill = {key: value for key, value in data.pop(CONF_BILL, {}).items() if value is not None}
            if CONF_BILL_KWH not in bill:
                # Home Assistant's form cannot empty a date, so dates alone are no bill.
                bill = {}
            self._check = None
            if units == {KWH}:
                pass  # nothing to convert
            elif bill and CONF_CALORIFIC in data:
                errors[CONF_CALORIFIC] = "choose_one"
            elif bill:
                data.pop(CONF_Z_NUMBER, None)  # belongs to the calorific value
                errors |= await self._async_check_bill(coordinator, bill, data, placeholders)
            elif CONF_CALORIFIC not in data:
                errors[CONF_CALORIFIC] = "conversion_missing"
            elif not FACTOR_MIN <= (conversion_factor(data) or 0) <= FACTOR_MAX:
                errors[CONF_CALORIFIC] = "factor_out_of_range"
            if not errors:
                self._data = data
                return await self.async_step_bill()
            suggested = user_input
        fields: dict[vol.Marker, Any] = {vol.Required(CONF_VALID_FROM): DateSelector()}
        if units != {KWH}:
            fields[vol.Optional(CONF_CALORIFIC)] = _number("kWh/m³")
            fields[vol.Optional(CONF_Z_NUMBER)] = _number(low=0.5, high=1.2)
        fields[vol.Required(CONF_PRICE)] = _number(f"{currency}/kWh")
        fields[vol.Optional(CONF_STANDING_CHARGE)] = _number(currency)
        if units != {KWH}:
            fields[vol.Optional(CONF_BILL)] = section(
                vol.Schema(
                    {
                        vol.Optional(CONF_BILL_KWH): _number("kWh"),
                        vol.Optional(CONF_BILL_FROM): DateSelector(),
                        vol.Optional(CONF_BILL_TO): DateSelector(),
                    }
                ),
                {"collapsed": not suggested.get(CONF_BILL)},
            )
        return self.async_show_form(
            step_id="user" if self.source == SOURCE_USER else "reconfigure",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), suggested),
            errors=errors,
            description_placeholders=placeholders,
        )

    async def _async_check_bill(
        self,
        coordinator: ViCareExtrasCoordinator,
        entered: dict[str, Any],
        data: dict[str, Any],
        placeholders: dict[str, str],
    ) -> dict[str, str]:
        """Put the bill with its factor into `data`, or return what is wrong with it."""
        if not {CONF_BILL_KWH, CONF_BILL_FROM, CONF_BILL_TO} <= entered.keys():
            return {"base": "bill_incomplete"}
        for key in (CONF_BILL_FROM, CONF_BILL_TO):
            entered[key] = cv.date(entered[key]).isoformat()
        bill = read_bill(entered)
        if bill.last < bill.first:
            return {"base": "bill_period"}
        if bill.last >= dt_util.now().date():
            return {"base": "bill_not_over"}
        current = self._current()
        if current is not None and (before := current.data.get(CONF_BILL)) and read_bill(before) == bill:
            # Unchanged: a price can be corrected also when its days are gone.
            data[CONF_BILL] = dict(before)
            return {}
        # Imported here: it needs the recorder.
        from .cost_tracker import CostTracker, TrackerStopped

        tracker = coordinator.gas or CostTracker(
            self.hass, self._get_entry(), GAS_COSTS, [], None, preview=True
        )
        if not tracker.readable:
            return {"base": "gas_diary_unreadable"}
        try:
            check = await tracker.async_check_bill(coordinator.data, bill)
        except TrackerStopped:
            return {"base": "reloaded"}
        if check.missing and not check.mixed:
            for other in tracker.current_tariffs:
                if other.bill == bill and other.factor is not None:
                    # Another tariff has the same bill: its last factor is as good here.
                    data[CONF_BILL] = {**entered, CONF_BILL_FACTOR: other.factor}
                    return {}
        if check.mixed:
            return {"base": "bill_mixed_units"}
        if check.missing:
            placeholders["missing"] = _day_ranges(check.missing)
            return {"base": "bill_days_missing"}
        placeholders["gas"] = f"{check.quantity:.1f}"
        if check.factor is None:
            placeholders["factor"] = f"{check.raw_factor:.2f}" if check.raw_factor is not None else "–"
            return {"base": "bill_factor_out_of_range"}
        # While the bill ends in the running month, another tariff with it may
        # have settled on a slightly different factor: that one applies.
        data[CONF_BILL] = {**entered, CONF_BILL_FACTOR: tracker.factor(check)}
        self._check = check
        return {}
