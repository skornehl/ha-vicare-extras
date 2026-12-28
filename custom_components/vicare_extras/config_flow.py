"""Config flow for ViCare Extras - reuses ViCare, only optional settings."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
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
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ALLOW_RAW_COMMANDS,
    CONF_CALORIFIC_VALUE,
    CONF_IMPORT_ELECTRICITY,
    CONF_IMPORT_GAS,
    CONF_SEASON_START,
    CONF_SETTINGS_PAGE,
    DOMAIN,
    SEASON_STARTS,
    SUBENTRY_ELECTRICITY_METER,
    SUBENTRY_ELECTRICITY_TARIFF,
    SUBENTRY_GAS_TARIFF,
    VICARE_DOMAIN,
)
from .coordinator import ViCareExtrasConfigEntry, ViCareExtrasCoordinator
from .cost_kinds import ELECTRICITY_COSTS, GAS_COSTS, CostKind
from .costs import (
    CONF_BILL,
    CONF_BILL_FACTOR,
    CONF_BILL_FROM,
    CONF_BILL_KWH,
    CONF_BILL_TO,
    CONF_CALORIFIC,
    CONF_PRICE,
    CONF_PRICE_ENTITY,
    CONF_STANDING_CHARGE,
    CONF_VALID_FROM,
    CONF_Z_NUMBER,
    KWH,
    BillCheck,
)
from .meter import CONF_DEVICE, CONF_METER, CONF_ROD_IN_METER, CONF_ROD_METER, CONF_SINCE
from .schema import vol
from .tariffs import (
    async_check_bill,
    check_conversion,
    check_meter,
    check_price_entity,
    kind_units,
    number,
    tariff_title,
    tariff_unique_id,
)

CALORIFIC_SELECTOR = NumberSelector(
    NumberSelectorConfig(
        min=5, max=15, step=0.001, mode=NumberSelectorMode.BOX, unit_of_measurement="kWh/m³"
    )
)
SEASON_SELECTOR = SelectSelector(
    SelectSelectorConfig(
        options=[str(month) for month in SEASON_STARTS],
        translation_key=CONF_SEASON_START,
        mode=SelectSelectorMode.DROPDOWN,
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
    """Drop what was emptied: without a value there are no sensors of it."""
    options = dict(user_input)
    for key in (CONF_CALORIFIC_VALUE, CONF_SEASON_START):
        if options.get(key) in (None, ""):
            options.pop(key, None)
    if CONF_SEASON_START in options:
        options[CONF_SEASON_START] = int(options[CONF_SEASON_START])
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

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """What the gear opens: the settings page or the options dialog.

        Here, because the gear itself opens the page: this form does not need it.
        """
        entry = self._get_reconfigure_entry()
        if user_input is not None:
            result = self.async_update_and_abort(
                entry, data_updates={CONF_SETTINGS_PAGE: bool(user_input[CONF_SETTINGS_PAGE])}
            )
            # The update listener loads the entry again; without a finished setup there is none.
            if not entry.update_listeners:
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return result
        schema = vol.Schema(
            {vol.Required(CONF_SETTINGS_PAGE, default=entry.data.get(CONF_SETTINGS_PAGE, True)): BooleanSelector()}
        )
        return self.async_show_form(step_id="reconfigure", data_schema=schema)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ViCareExtrasConfigEntry) -> OptionsFlow:
        return ViCareExtrasOptionsFlow()

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        return {
            SUBENTRY_GAS_TARIFF: GasTariffFlow,
            SUBENTRY_ELECTRICITY_TARIFF: ElectricityTariffFlow,
            SUBENTRY_ELECTRICITY_METER: ElectricityMeterFlow,
        }


class ViCareExtrasOptionsFlow(OptionsFlow):
    """Change the calorific value, raw commands, the statistics imports and the heating season."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=_clean(user_input))
        options = self.config_entry.options
        season = options.get(CONF_SEASON_START)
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
            vol.Optional(
                CONF_SEASON_START,
                description={"suggested_value": str(season) if season is not None else None},
            ): SEASON_SELECTOR,
        }
        return self.async_show_form(step_id="init", data_schema=vol.Schema(schema))


class _TariffFlow(ConfigSubentryFlow):
    """Add or change a tariff: the prices of one kind of energy from a date on."""

    kind: CostKind

    def __init__(self) -> None:
        # What the form held
        self._data: dict[str, Any] = {}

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

    async def _async_step(
        self, user_input: dict[str, Any] | None, suggested: Mapping[str, Any]
    ) -> SubentryFlowResult:
        raise NotImplementedError

    def _tariffs(self) -> list[ConfigSubentry]:
        return [
            subentry
            for subentry in self._get_entry().subentries.values()
            if subentry.subentry_type == self.kind.subentry_type
        ]

    def _current(self) -> ConfigSubentry | None:
        """The tariff that is changed, None for a new one."""
        return self._get_reconfigure_subentry() if self.source == SOURCE_RECONFIGURE else None

    def _date_exists(self, valid_from: str) -> bool:
        """Whether another tariff of this kind starts on this day."""
        current = self._current()
        return any(
            tariff.data[CONF_VALID_FROM] == valid_from
            for tariff in self._tariffs()
            if current is None or tariff.subentry_id != current.subentry_id
        )

    def _no_device(self, coordinator: ViCareExtrasCoordinator) -> SubentryFlowResult:
        stale = any(not dev.features for dev in coordinator.data.values())
        return self.async_abort(reason="no_current_data" if stale else f"no_{self.kind.name}_device")

    def _form(
        self,
        fields: dict[vol.Marker, Any],
        suggested: Mapping[str, Any],
        errors: dict[str, str],
        placeholders: dict[str, str],
    ) -> SubentryFlowResult:
        return self.async_show_form(
            step_id="user" if self.source == SOURCE_USER else "reconfigure",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), suggested),
            errors=errors,
            description_placeholders=placeholders,
        )

    def _save(self) -> SubentryFlowResult:
        data, current = self._data, self._current()
        title = tariff_title(data, self.hass.config.currency)
        unique_id = tariff_unique_id(data, self.kind.subentry_type)
        if current is None:
            return self.async_create_entry(title=title, data=data, unique_id=unique_id)
        # The update listener of the entry reloads it.
        return self.async_update_and_abort(
            self._get_entry(), current, title=title, data=data, unique_id=unique_id
        )


class ElectricityTariffFlow(_TariffFlow):
    """An electricity tariff is one price per kWh, fixed or from a sensor."""

    kind = ELECTRICITY_COSTS

    async def _async_step(
        self, user_input: dict[str, Any] | None, suggested: Mapping[str, Any]
    ) -> SubentryFlowResult:
        entry: ViCareExtrasConfigEntry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entry_not_loaded")
        if not kind_units(entry.runtime_data, self.kind):
            return self._no_device(entry.runtime_data)
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {key: value for key, value in user_input.items() if value not in (None, "")}
            valid_from = data[CONF_VALID_FROM] = cv.date(data[CONF_VALID_FROM]).isoformat()
            if self._date_exists(valid_from):
                errors[CONF_VALID_FROM] = "date_exists"
            if (sensor := data.get(CONF_PRICE_ENTITY)) and (wrong := check_price_entity(self.hass, sensor)):
                errors[CONF_PRICE_ENTITY] = wrong
            if not errors:
                self._data = data
                return self._save()
            suggested = user_input
        currency = self.hass.config.currency
        fields: dict[vol.Marker, Any] = {
            vol.Required(CONF_VALID_FROM): DateSelector(),
            vol.Required(CONF_PRICE): number(f"{currency}/kWh"),
            vol.Optional(CONF_PRICE_ENTITY): EntitySelector(EntitySelectorConfig(domain="sensor")),
        }
        return self._form(fields, suggested, errors, {"currency": currency})


class ElectricityMeterFlow(ConfigSubentryFlow):
    """The meter of a heat pump: what it counted replaces Viessmann's own electricity values."""

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return await self._async_step(user_input, {})

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        return await self._async_step(user_input, self._get_reconfigure_subentry().data)

    async def _async_step(
        self, user_input: dict[str, Any] | None, suggested: Mapping[str, Any]
    ) -> SubentryFlowResult:
        entry: ViCareExtrasConfigEntry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entry_not_loaded")
        coordinator = entry.runtime_data
        current = self._get_reconfigure_subentry() if self.source == SOURCE_RECONFIGURE else None
        taken = {
            subentry.data[CONF_DEVICE]
            for subentry in entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_ELECTRICITY_METER
            and (current is None or subentry.subentry_id != current.subentry_id)
        }
        # Also a device that reports no electricity itself, like an older heat
        # pump: the meter is all there is then. Those that do come first.
        devices = {
            identifier: device.model
            for identifier, device in sorted(
                coordinator.data.items(), key=lambda item: (not ELECTRICITY_COSTS.unit(item[1].features), item[0])
            )
            if device.features and identifier not in taken
        }
        if current is not None:
            # Its device may have no data right now.
            devices.setdefault(current.data[CONF_DEVICE], current.title)
        if not devices:
            if taken:
                return self.async_abort(reason="every_device_has_a_meter")
            return self.async_abort(reason="no_current_data")
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {key: value for key, value in user_input.items() if value not in (None, "", False)}
            if wrong := check_meter(self.hass, data[CONF_METER]):
                errors[CONF_METER] = wrong
            if rod := data.get(CONF_ROD_METER):
                if data.get(CONF_ROD_IN_METER):
                    errors[CONF_ROD_IN_METER] = "rod_twice"
                elif rod == data[CONF_METER]:
                    errors[CONF_ROD_METER] = "rod_is_the_meter"
                elif wrong := check_meter(self.hass, rod):
                    errors[CONF_ROD_METER] = wrong
            if not errors:
                same = current is not None and current.data[CONF_DEVICE] == data[CONF_DEVICE]
                # It counts from the first whole day. Another sensor for the same
                # device goes on: the days counted so far are kept by device.
                tomorrow = (dt_util.now().date() + timedelta(days=1)).isoformat()
                data[CONF_SINCE] = current.data[CONF_SINCE] if current is not None and same else tomorrow
                title = devices[data[CONF_DEVICE]]
                unique_id = f"{SUBENTRY_ELECTRICITY_METER}_{data[CONF_DEVICE]}"
                if current is None:
                    return self.async_create_entry(title=title, data=data, unique_id=unique_id)
                # The update listener of the entry reloads it.
                return self.async_update_and_abort(entry, current, title=title, data=data, unique_id=unique_id)
            suggested = user_input
        sensor = EntitySelector(EntitySelectorConfig(domain="sensor"))
        fields: dict[vol.Marker, Any] = {
            vol.Required(CONF_DEVICE, default=next(iter(devices))): SelectSelector(
                SelectSelectorConfig(
                    options=[SelectOptionDict(value=identifier, label=name) for identifier, name in devices.items()],
                    mode=SelectSelectorMode.DROPDOWN,
                )
            ),
            vol.Required(CONF_METER): sensor,
            vol.Optional(CONF_ROD_METER): sensor,
            vol.Optional(CONF_ROD_IN_METER, default=False): BooleanSelector(),
        }
        return self.async_show_form(
            step_id="user" if self.source == SOURCE_USER else "reconfigure",
            data_schema=self.add_suggested_values_to_schema(vol.Schema(fields), suggested),
            errors=errors,
        )


class GasTariffFlow(_TariffFlow):
    """A gas tariff also has the way from m³ to kWh and a standing charge."""

    kind = GAS_COSTS

    def __init__(self) -> None:
        super().__init__()
        # The bill while its factor is shown
        self._check: BillCheck | None = None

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

    async def _async_step(
        self, user_input: dict[str, Any] | None, suggested: Mapping[str, Any]
    ) -> SubentryFlowResult:
        entry: ViCareExtrasConfigEntry = self._get_entry()
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entry_not_loaded")
        coordinator = entry.runtime_data
        units = kind_units(coordinator, self.kind)
        if not units:
            return self._no_device(coordinator)

        errors: dict[str, str] = {}
        currency = self.hass.config.currency
        placeholders = {"currency": currency, "missing": "", "factor": "", "gas": ""}
        if user_input is not None:
            data = {key: value for key, value in user_input.items() if value is not None}
            valid_from = data[CONF_VALID_FROM] = cv.date(data[CONF_VALID_FROM]).isoformat()
            current = self._current()
            if self._date_exists(valid_from):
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
                before = current.data.get(CONF_BILL) if current is not None else None
                answer = await async_check_bill(self.hass, coordinator, entry, bill, before)
                placeholders |= answer.placeholders
                if answer.error is not None:
                    errors["base"] = answer.error
                else:
                    data[CONF_BILL] = answer.stored
                    if answer.check is not None and answer.check.factor is not None:
                        self._check = answer.check
            else:
                errors |= check_conversion(data, units)
            if not errors:
                self._data = data
                return await self.async_step_bill()
            suggested = user_input
        fields: dict[vol.Marker, Any] = {vol.Required(CONF_VALID_FROM): DateSelector()}
        if units != {KWH}:
            fields[vol.Optional(CONF_CALORIFIC)] = number("kWh/m³")
            fields[vol.Optional(CONF_Z_NUMBER)] = number(low=0.5, high=1.2)
        fields[vol.Required(CONF_PRICE)] = number(f"{currency}/kWh")
        fields[vol.Optional(CONF_STANDING_CHARGE)] = number(currency)
        if units != {KWH}:
            fields[vol.Optional(CONF_BILL)] = section(
                vol.Schema(
                    {
                        vol.Optional(CONF_BILL_KWH): number("kWh"),
                        vol.Optional(CONF_BILL_FROM): DateSelector(),
                        vol.Optional(CONF_BILL_TO): DateSelector(),
                    }
                ),
                {"collapsed": not suggested.get(CONF_BILL)},
            )
        return self._form(fields, suggested, errors, placeholders)

