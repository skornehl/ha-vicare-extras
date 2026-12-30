# Actions and examples

[README](../README.md) · [All pages](README.md)

## Actions

All actions have the optional field `device_id`: the ViCare device to use.
It is required when several devices support the action; with one device
leave it out. Dates are `YYYY-MM-DD`, days are `mon`, `tue`, `wed`, `thu`,
`fri`, `sat` and `sun`.

Rooms, and from Home Assistant 2027.1 on heating circuits, are devices of their
own. Such a device stands for the ViCare device it belongs to. If you choose a
heating circuit, `heating` in the schedule actions means that circuit, and a
schedule or feature of another circuit is refused. The schedule actions do not
take a room.

The holiday and schedule actions are normal user actions, like the entities of
this integration. The others are for administrators only.

### Holiday actions

| Action | What it does | Fields |
|---|---|---|
| `vicare_extras.set_holiday` | schedules the holiday program for a date range | `program`, `start` (first day), `end` (last day, not before `start`) |
| `vicare_extras.change_holiday_end` | moves the end of a holiday program. While it runs, its end date is changed; one that has not started yet is scheduled again with its start and the new end | `program`, `end` (new last day, not before the start) |
| `vicare_extras.cancel_holiday` | ends a running holiday program or cancels a scheduled one | `program` |

All fields are required. `program` is `holiday` (away) or `holiday_at_home`. From
Home Assistant 2027.1 on the core has two of these actions as well, see
[Values that moved into the core integration](core-overlap.md).

### Schedule actions

| Action | What it does | Fields besides `schedule` |
|---|---|---|
| `vicare_extras.get_schedule` | returns the week, the allowed modes and the limits as response | |
| `vicare_extras.set_schedule_day` | replaces the time slots of one or more days | `days` (list of days), `entries` (list of slots) |
| `vicare_extras.copy_schedule_day` | copies the slots of one day to other days | `source_day`, `target_days` (list of days to overwrite) |
| `vicare_extras.reset_schedule_day` | resets one day to the device's default | `day` |
| `vicare_extras.reset_schedule` | resets the whole week to the device's default; save it with `get_schedule` first | |

All fields are required.

- **`schedule`** is `dhw` (hot water), `circulation` (hot water circulation
  pump), `heating_circuit_N` (heating circuit N, e.g. `heating_circuit_1`) or
  `heating`: the heating circuit whose device is chosen, otherwise the lowest
  one with an enabled schedule.
- **`entries`** are slots, each with `start` and `end` (`HH:MM`; `end` may be
  `24:00`, `start` may not) and an optional `mode`, for example
  `[{start: "05:30", end: "06:30"}]`. Without a mode the schedule's only mode or
  `normal` is used; a schedule with several modes and no `normal` needs one.
- The limits (slots per day, time steps, allowed modes, overlaps) come from the
  device; `get_schedule` shows them.
- The API only accepts a whole week, so the actions for single days read the
  current week, change the requested days and send it back.

The response of `get_schedule`:

| Key | Content |
|---|---|
| `feature` | the API feature, e.g. `heating.dhw.schedule` |
| `active` | whether the schedule is active |
| `entries` | the slots per day, each with `start`, `end`, `mode` and `position` |
| `summary` | each day as text, e.g. `05:30–06:30, 17:00–22:00 (comfort)`, `–` without slots |
| `modes` | the allowed modes |
| `default_mode` | the mode outside the slots |
| `max_entries_per_day` | the most slots a day may have |
| `resolution_minutes` | times must be in steps of this many minutes |

### `vicare_extras.execute_command`

Sends one command of any feature (blocked: factory reset). The diagnostics list
every feature with its commands and parameters.

- **Opt-in:** it can send any command of any feature, so it is off until you
  turn on *Allow raw API commands* in the [options](installation.md#options).
- **Admin only:** a non-admin user who runs a script that calls it gets
  "Unauthorized"; automations are not affected.
- **Validated:** the parameters are checked against the API's own definition of
  the command first. A parameter type the integration cannot validate, or a
  format rule (regEx) it cannot evaluate, is refused instead of sent.

| Field | Required | Description |
|---|---|---|
| `feature` | yes | feature name, e.g. `heating.dhw.temperature.hygiene` |
| `command` | yes | command name, e.g. `setTemperature` |
| `params` | no | parameters as an object, e.g. `{"targetTemperature": 65}`; default `{}` |

### `vicare_extras.import_gas_months`

Enters the gas of old months, see [Entering old months](gas-costs.md#entering-old-months).
Admin only.

| Field | Required | Description |
|---|---|---|
| `months` | yes | list with `month` (`2021-08`) and `heating`, `hot_water` or both, in the unit of the device (m³ or kWh). Only closed months. A month entered again replaces the old value |
| `dry_run` | no | only check, store nothing; default `true` |

```yaml
action: vicare_extras.import_gas_months
data:
  dry_run: true
  months:
    - {month: "2021-08", heating: 10.0, hot_water: 12.5}
    - {month: "2021-09", heating: 45.0, hot_water: 13.0}
```

The answer has

- `differences`: the months that are off by more than 5 % and more than 0.1 m³
  (1 kWh) per day, from Viessmann's month (`viessmann`) or from the measured
  days (`measured`). `difference` is the entered value minus the known one.
- `years`: for each closed year the total with the entered months, how many
  days are still missing, and Viessmann's year value if the device has it.
- `months`: every month with its `use`: `whole_month` (nothing else is known),
  `missing_days` (fills what was not measured) or `not_needed`.
- `writes_gas_statistic`: `false` if the gas import is switched off in the
  options; the months then only count for the costs.

### `vicare_extras.remove_imported_gas_months`

Takes entered months out again. Admin only. The answer lists them in the form
`import_gas_months` takes.

| Field | Required | Description |
|---|---|---|
| `first_month` | no | first month, e.g. `2021-08`; empty: from the oldest one |
| `last_month` | no | last month; empty: to the newest one |

## Examples

The entity IDs depend on your device's name; replace them with yours.

### Notification on a malfunction or low pressure

```yaml
automation:
  - alias: "Heating needs attention"
    triggers:
      - trigger: state
        entity_id:
          - binary_sensor.my_boiler_malfunction
          - binary_sensor.my_boiler_system_pressure_outside_normal_range
        to: "on"
        for: "00:10:00"
    actions:
      - action: notify.notify
        data:
          title: "Heating"
          message: "{{ trigger.to_state.name }}: please check the boiler."
```

### Notification when a device is offline

Uses the *Connection* sensor, for example of a wireless room control with empty
batteries. The message comes after 30 minutes offline, and a second one when the
device is back.

```yaml
automation:
  - alias: "Room control offline"
    mode: single
    max_exceeded: silent
    triggers:
      - trigger: state
        entity_id: binary_sensor.my_room_control_connection
        to: "off"
        for: "00:30:00"
    actions:
      - action: notify.notify
        data:
          title: "Heating"
          message: "The room control has been offline for 30 minutes."
      - wait_template: "{{ is_state('binary_sensor.my_room_control_connection', 'on') }}"
      - action: notify.notify
        data:
          title: "Heating"
          message: "The room control is connected again."
```

- Use one automation per device: while it waits for one device to come back, it
  does not report another.
- The 30 minutes are a guide value. Viessmann can report a device offline although
  it works, so do not leave the time out.
- Whether and how fast a lost connection is noticed depends on Viessmann. It has
  not been confirmed yet on a real device that the sensor changes while Home
  Assistant is running, so try it once, for example by taking the batteries out.
- When the gateway or the Viessmann cloud is not reachable, the sensor is
  unavailable, not off. That sends no message, and the 30 minutes start again
  afterwards.
- Restarting Home Assistant, or changing or switching off the automation, ends the
  waiting. If the device is offline at that moment, the message comes again after 30
  minutes or not at all; then "connected again" is not sent either. Home Assistant
  2026.10 leaves out a device that is offline at the start, so its sensor stays
  unavailable until you reload the ViCare integration while the device is online.
- Some devices have no *Connection* sensor, see [Sensors](entities.md#sensors).

#### As a blueprint

The same automation to fill in without YAML: choose the sensor, the time, the
action that sends the message and the texts.

[![Import the blueprint into Home Assistant](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Fskornehl%2Fha-vicare-extras%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fvicare_extras%2Fdevice_offline.yaml)

Enter `{{ message }}` as the message of the action, for example:

```yaml
action: notify.notify
data:
  title: "Heating"
  message: "{{ message }}"
```

The [blueprint](../blueprints/automation/vicare_extras/device_offline.yaml) is not
part of ViCare Extras as it is installed, and an update does not change it. To get
a newer one, import it again.

### Holiday program from an all-day calendar event

Schedules the program the day before an all-day event with "holiday" in its
title starts. The calendar's end is exclusive, so the last day is one day
earlier.

```yaml
automation:
  - alias: "Holiday program from the calendar"
    triggers:
      - trigger: calendar
        event: start
        offset: "-12:00:00"
        entity_id: calendar.family
    conditions:
      - condition: template
        value_template: "{{ 'holiday' in trigger.calendar_event.summary | lower }}"
    actions:
      - action: vicare_extras.set_holiday
        data:
          program: holiday
          start: "{{ trigger.calendar_event.start[:10] }}"
          end: >-
            {{ (strptime(trigger.calendar_event.end[:10], '%Y-%m-%d')
                - timedelta(days=1)).strftime('%Y-%m-%d') }}
```

### Weekend hot water plan, with the old one saved

```yaml
script:
  hot_water_weekend:
    alias: "Hot water: weekend plan"
    sequence:
      - action: vicare_extras.get_schedule
        data:
          schedule: dhw
        response_variable: saved
      - action: persistent_notification.create
        data:
          title: "Hot water schedule before the change"
          message: "{{ saved.summary.items() | map('join', ': ') | join(', ') }}"
      - action: vicare_extras.set_schedule_day
        data:
          schedule: dhw
          days: [sat, sun]
          entries:
            - start: "07:00"
              end: "10:00"
            - start: "18:00"
              end: "21:00"
```
