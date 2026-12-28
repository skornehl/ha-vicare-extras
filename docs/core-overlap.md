# Values that moved into the core integration

[README](../README.md) · [All pages](README.md)

Some values started here and were later added to the core ViCare integration.
At startup ViCare Extras checks, per device, whether the loaded `vicare`
integration (the built-in one or a custom copy) defines the value **and** has
actually created the entity for that device and it is enabled (entity
registry). Only then the
Extras entity is not created, its feature is not offered as a generic
diagnostic either, and an old Extras entity of it is removed from the entity
registry. With an older Home Assistant, or a device the core does not create
the value for, everything stays as before.

| Extras entity | Core entity | Core pull request | In Home Assistant |
|---|---|---|---|
| Internal boiler pump (`boiler_pump_internal`) | Internal pump (binary sensor) | [#193054](https://github.com/home-assistant/core/pull/193054) | 2026.12 |
| Boiler pump target output (`boiler_pump_internal_target`) | Internal pump target modulation | [#193054](https://github.com/home-assistant/core/pull/193054) | 2026.12 |
| generic `heating.boiler.pumps.internal.current` | Internal pump modulation | [#193054](https://github.com/home-assistant/core/pull/193054) | 2026.12 |
| Holiday (`holiday`) | Holiday (binary sensor), with Holiday start and end sensors | [#189621](https://github.com/home-assistant/core/pull/189621) | 2026.12 |
| Holiday at home (`holiday_at_home`) | Holiday at home (binary sensor), with its start and end sensors | [#189621](https://github.com/home-assistant/core/pull/189621) | 2026.12 |
| Heat produced heating today (`heat_production_heating_currentDay`) | Heating heat production today | [#192458](https://github.com/home-assistant/core/pull/192458) | 2026.12 |
| Heat produced hot water today (`heat_production_dhw_currentDay`) | DHW heat production today | [#192458](https://github.com/home-assistant/core/pull/192458) | 2026.12 |
| generic `heating.heat.production.current` | Heat production | [#192458](https://github.com/home-assistant/core/pull/192458) | 2026.12 |
| Hydraulic separator temperature (`hydraulic_separator_temperature`) | Hydraulic separator temperature (on gas boilers from PyViCare 2.66.0 on) | [#192703](https://github.com/home-assistant/core/pull/192703) | 2026.12 |
| generic `heating.heatingRod.runtime` | Heating rod runtime level 1 and 2 | [#191289](https://github.com/home-assistant/core/pull/191289) | 2026.12 |
| generic `fht.valve.state` (floor heating) | Valve (binary sensor) | [#154271](https://github.com/home-assistant/core/pull/154271) | 2025.11 |
| generic `water.softener.salt.level.days` | Salt supply | [#191742](https://github.com/home-assistant/core/pull/191742) | 2026.12 |
| generic `water.consumption.flow.current` | Water flow | [#191742](https://github.com/home-assistant/core/pull/191742) | 2026.12 |
| generic `water.consumption.summary`, `currentDay` and `total` | Water consumption today, Water consumption | [#191742](https://github.com/home-assistant/core/pull/191742) | 2026.12 |
| generic `rooms.N.sensors.humidity`, `value` | Humidity, per room | [#189617](https://github.com/home-assistant/core/pull/189617) | 2026.12 |
| generic `rooms.N.sensors.openWindow` | Window (binary sensor), per room | [#189839](https://github.com/home-assistant/core/pull/189839) | 2026.12 |
| generic `rooms.N.condensationRisk` | Condensation risk (binary sensor), per room | [#189839](https://github.com/home-assistant/core/pull/189839) | 2026.12 |
| Legionella protection running (`dhw_hygiene_active`) | DHW legionella protection | [#194939](https://github.com/home-assistant/core/pull/194939) | 2027.1 (merged, not in 2026.12.x) |
| Boiler target temperature (`boiler_target_temperature`) | Boiler target temperature | [#194940](https://github.com/home-assistant/core/pull/194940) | 2027.1 (merged, not in 2026.12.x) |
| Malfunction (`malfunction`) | Malfunction lock | [#194930](https://github.com/home-assistant/core/pull/194930) | not merged yet |
| External lock device (`device_external_lock`) | External lock | [#194930](https://github.com/home-assistant/core/pull/194930) | not merged yet |
| Target supply temperature circuit N (`circuit_N_target_supply_temperature`) | Target supply temperature, per heating circuit | [#192754](https://github.com/home-assistant/core/pull/192754) | 2027.1 (merged, not in 2026.12.x) |
| Burner stops by reason, total (`burner_stops_<reason>_allstops`) | One burner stop sensor per reason, such as Normal burner stops | [#195089](https://github.com/home-assistant/core/pull/195089) | 2027.1 (merged, not in 2026.12.x) |
| generic `heating.power.consumption.current` | Power consumption | [#195299](https://github.com/home-assistant/core/pull/195299) | 2027.1 (merged, not in 2026.12.x) |
| generic `photovoltaic.string.N.power` and `photovoltaic.string.N.voltage` | PV string N power, PV string N voltage | [#196136](https://github.com/home-assistant/core/pull/196136) | 2027.1 (merged, not in 2026.12.x) |
| Hold schedule program circuit N, switch (`circuit_N_hold_schedule_program`) | Extended heating (switch), per heating circuit | [#197124](https://github.com/home-assistant/core/pull/197124) | not merged yet |
| generic `heating.device.fuel.current`, `heating.configuration.fuel.capacity` and `heating.device.fuel.minimal` (pellet boilers) | Fuel level, Fuel capacity, Fuel minimum | [#196348](https://github.com/home-assistant/core/pull/196348) | not merged yet |
| Legionella protection, switch (`dhw_hygiene_enabled`) | DHW legionella protection (switch) | [#195475](https://github.com/home-assistant/core/pull/195475) | not merged yet |
| Legionella protection temperature (`dhw_hygiene_temperature`) | DHW legionella protection temperature | [#195475](https://github.com/home-assistant/core/pull/195475) | not merged yet |

A row whose pull request is not merged yet changes nothing until a Home
Assistant release has the core entity. The same goes for a merged row whose
release is still to come. Checked against Home Assistant 2026.12.2.
Each heating circuit, room and photovoltaic string is checked on its own: a
circuit the core has no entity for keeps its Extras entity.

A core entity that is disabled does not count. The core creates its burner stop
sensors disabled, so the Extras counters stay until you enable the core ones;
after the next start of Home Assistant, Extras leaves out each counter whose
core sensor is enabled. The voltage of a photovoltaic string works the same way.

Some values stay in Extras next to a core entity, because the core shows less:

- **Service messages:** core [#194930](https://github.com/home-assistant/core/pull/194930)
  adds a "Service message" binary sensor that only says whether there is one.
  The Extras sensor keeps the count and the entries.
- **Legionella protection:** the core shows whether it runs, and with core
  [#195475](https://github.com/home-assistant/core/pull/195475) it switches it on and
  off and sets its temperature. The start time and weekday, and *Start
  legionella protection now*, stay writable entities of Extras.
- **Heat production:** the core shows today's value. The last 7 days, the
  month and the year stay in Extras.
- **Burner stops:** the core counts the total of each reason in heating. The
  last stops, the burner runtime and the stops during hot water heating stay
  in Extras.
- **Water softener:** the core has today's water and the total. The last 7
  days (`water.consumption.summary`, `lastSevenDays`) stay in Extras.
- **Extended heating:** the core gets the switch. The Extras binary sensor that
  shows whether the program runs stays.

Some actions exist in the core as well. Those of Extras stay and work as before;
use whichever you like:

| Extras action | Core action | Core pull request | In Home Assistant |
|---|---|---|---|
| `vicare_extras.set_holiday` | `vicare.schedule_holiday` | [#189772](https://github.com/home-assistant/core/pull/189772) | 2027.1 (merged, not in 2026.12.x) |
| `vicare_extras.cancel_holiday` | `vicare.cancel_holiday` | [#189772](https://github.com/home-assistant/core/pull/189772) | 2027.1 (merged, not in 2026.12.x) |
| `vicare_extras.change_holiday_end` | none | | |
| `vicare_extras.get_schedule`, `set_schedule_day` with `schedule: circulation` | `vicare.get_circulation_schedule`, `vicare.set_circulation_schedule` | [#185711](https://github.com/home-assistant/core/pull/185711) | 2026.11 |
| the same with `schedule: dhw` | `vicare.get_hot_water_schedule`, `vicare.set_hot_water_schedule` | [#197252](https://github.com/home-assistant/core/pull/197252) | 2027.1 (merged, not in 2026.12.x) |
| `vicare_extras.copy_schedule_day`, `reset_schedule`, `reset_schedule_day` | none | | |

The core holiday actions take a climate entity as their target, the schedule
actions the water heater, not a device. The holiday dates are called
`start_date` and `end_date`. The core sets a whole week; days you leave out keep
their slots.

## Keeping the entity IDs

When ViCare Extras removes an entity that the core took over, it raises a
repair: Settings → System → Repairs → **ViCare Extras values moved into the
ViCare integration**. The repair lists each old Extras entity ID with the core
entity that has the value now, and the automations and scripts that use
either of them. **Hand on** gives each core entity the old Extras entity ID, so
automations, scripts and dashboards keep working without changes. Name, icon,
area and labels you gave the Extras entity go to the core entity, unless it
has its own.

Nothing is renamed without that click: the core entity ID may be one you
chose, and automations may already use it. If you ignore the repair, switch
your automations to the core entities yourself.

The history of the old entity ID goes on under the core entity. The few
values the core entity recorded under its own ID before the repair stay
there; the recorder logs that it cannot move them, because the old entity ID
already has a history. Disabled Extras entities and generic diagnostics are
not listed. A move is skipped, and stays in the repair, while the core entity
is missing or another entity uses the old entity ID.
