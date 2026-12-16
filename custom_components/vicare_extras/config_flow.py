"""Config flow for ViCare Extras - reuses ViCare, only optional settings."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.config_entries import (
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
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    BooleanSelector,
    DateSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
)

from .const import (
    CONF_ALLOW_RAW_COMMANDS,
    CONF_CALORIFIC_VALUE,
    CONF_IMPORT_ELECTRICITY,
    CONF_IMPORT_GAS,
    DOMAIN,
    SUBENTRY_GAS_TARIFF,
    VICARE_DOMAIN,
)
from .coordinator import ViCareExtrasConfigEntry
from .gas_costs import (
    CONF_CALORIFIC,
    CONF_PRICE,
    CONF_STANDING_CHARGE,
    CONF_VALID_FROM,
    CONF_Z_NUMBER,
    KWH,
    conversion_factor,
)
from .gas_diary import gas_unit
from .schema import vol

CALORIFIC_SELECTOR = NumberSelector(
    NumberSelectorConfig(
        min=5, max=15, step=0.001, mode=NumberSelectorMode.BOX, unit_of_measurement="kWh/m³"
    )
)

# kWh per m³ a gas can have; outside of it a number was mistyped.
FACTOR_MIN, FACTOR_MAX = 5, 15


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


class GasTariffFlow(ConfigSubentryFlow):
    """Add or change a gas tariff: the prices from a date on."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Add a tariff, filled in with the values of the latest one."""
        latest = max(
            (dict(subentry.data) for subentry in self._tariffs()),
            key=lambda data: str(data[CONF_VALID_FROM]),
            default={},
        )
        # The date is what differs.
        latest.pop(CONF_VALID_FROM, None)
        return self._step("user", user_input, latest)

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Change a tariff; the costs since its date are worked out again."""
        return self._step("reconfigure", user_input, self._get_reconfigure_subentry().data)

    def _tariffs(self) -> list[ConfigSubentry]:
        return [
            subentry
            for subentry in self._get_entry().subentries.values()
            if subentry.subentry_type == SUBENTRY_GAS_TARIFF
        ]

    def _step(
        self, step_id: str, user_input: dict[str, Any] | None, suggested: Mapping[str, Any]
    ) -> SubentryFlowResult:
        entry: ViCareExtrasConfigEntry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entry_not_loaded")
        coordinator = entry.runtime_data
        units = {unit for dev in coordinator.data.values() if (unit := gas_unit(dev.features))}
        if coordinator.gas is not None:
            units |= {device.unit for device in coordinator.gas.diary.devices.values()}
        if not units:
            stale = any(not dev.features for dev in coordinator.data.values())
            return self.async_abort(reason="no_current_data" if stale else "no_gas_device")

        current = None if step_id == "user" else self._get_reconfigure_subentry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {key: value for key, value in user_input.items() if value is not None}
            valid_from = data[CONF_VALID_FROM] = cv.date(data[CONF_VALID_FROM]).isoformat()
            if any(
                tariff.data[CONF_VALID_FROM] == valid_from
                for tariff in self._tariffs()
                if current is None or tariff.subentry_id != current.subentry_id
            ):
                errors[CONF_VALID_FROM] = "date_exists"
            factor = conversion_factor(data)
            if factor is not None and not FACTOR_MIN <= factor <= FACTOR_MAX:
                errors[CONF_CALORIFIC] = "factor_out_of_range"
            if not errors:
                # ISO date first, so the tariffs are listed in order.
                title = f"{valid_from}: {data[CONF_PRICE]:g} {self.hass.config.currency}/kWh"
                if current is None:
                    return self.async_create_entry(title=title, data=data, unique_id=valid_from)
                # The update listener of the entry reloads it.
                return self.async_update_and_abort(
                    entry, current, title=title, data=data, unique_id=valid_from
                )
            suggested = user_input
        currency = self.hass.config.currency
        fields: dict[vol.Marker, Any] = {vol.Required(CONF_VALID_FROM): DateSelector()}
        if units != {KWH}:
            fields[vol.Required(CONF_CALORIFIC)] = _number("kWh/m³")
            fields[vol.Optional(CONF_Z_NUMBER)] = _number(low=0.5, high=1.2)
        fields[vol.Required(CONF_PRICE)] = _number(f"{currency}/kWh")
        fields[vol.Optional(CONF_STANDING_CHARGE)] = _number(currency)
        return self.async_show_form(
            step_id=step_id,
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), suggested),
            errors=errors,
            description_placeholders={"currency": currency},
        )
