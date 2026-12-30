# ViCare Extras documentation

[README](../README.md) · [Changelog](../CHANGELOG.md)

## Pages

- [Installation](installation.md): requirements, installing,
  [options](installation.md#options), [removal](installation.md#removal)
- [Supported devices](supported-devices.md)
- [Entities](entities.md): [sensors](entities.md#sensors),
  [more data points](entities.md#more-data-points),
  [other data points](entities.md#other-data-points),
  [controls](entities.md#controls)
- [Gas and electricity use](consumption.md):
  [gas energy](consumption.md#gas-energy), [gas history](consumption.md#gas-history),
  [electricity history and COP](consumption.md#electricity-history-and-heat-pump-cop),
  [lists that stand still](consumption.md#lists-that-stand-still),
  [long-term statistics](consumption.md#daily-values-in-the-long-term-statistics-opt-in)
- [Gas tariffs and costs](gas-costs.md):
  [factor from the gas bill](gas-costs.md#factor-from-the-gas-bill),
  [entering old months](gas-costs.md#entering-old-months),
  [gas statistic from the diary](gas-costs.md#gas-statistic-from-the-diary)
- [Electricity tariffs and costs](electricity-costs.md):
  [which days are estimated](electricity-costs.md#which-days-are-estimated),
  [price from a sensor](electricity-costs.md#price-from-a-sensor),
  [meter of the heat pump](electricity-costs.md#meter-of-the-heat-pump)
- [Settings page](settings-page.md)
- [Actions and examples](actions.md): [holidays](actions.md#holiday-actions),
  [schedules](actions.md#schedule-actions),
  [any API command](actions.md#vicare_extrasexecute_command),
  [old gas months](actions.md#vicare_extrasimport_gas_months),
  [examples](actions.md#examples),
  [blueprint for an offline device](actions.md#as-a-blueprint)
- [Values that moved into the core integration](core-overlap.md):
  [keeping the entity IDs](core-overlap.md#keeping-the-entity-ids)
- [Reporting new data points](reporting-new-data-points.md)
- [How it works](how-it-works.md):
  [devices, data and availability](how-it-works.md#devices-data-and-availability),
  [languages](how-it-works.md#languages), [caveat](how-it-works.md#caveat)
- [Troubleshooting](troubleshooting.md)
- [Versions](versions.md): which feature came with which version

## Use cases

- **Know when the boiler needs you.** *Malfunction* and the status messages
  show when the boiler locks out or reports an error, *System pressure
  outside normal range* when the water needs topping up. A notification
  tells you before the house gets cold.
- **Legionella protection from Home Assistant.** Switch it on, set the
  temperature, the day and the start time, or start a run right away, for
  example after a holiday.
- **Holidays from your calendar.** An automation schedules the holiday
  program when the calendar says you are away, and moves its end when you
  come back early.
- **How efficient is the heat pump?** The COP per month and year, and the
  daily electricity in the Energy dashboard, come from Viessmann's own
  values.
- **Gas energy that matches your bill.** With the calorific value from your
  gas bill, gas use is shown in kWh instead of Viessmann's 10 kWh/m³
  estimate.
- **How much gas did we use last month?** Gas per previous day, week, month
  and year, with the dated values Viessmann still keeps, and on request as
  daily values in the Energy dashboard.
- **What did the gas cost, and the electricity of the heat pump?** Enter your
  tariffs with the date they start, and see the cost per day, month and year,
  also for the past.
- **A dynamic electricity tariff and a meter of your own.** The price can come
  from a sensor with the price of every hour or quarter of an hour, and the
  quantities from a meter of the heat pump in Home Assistant instead of
  Viessmann's values.
- **Schedules without the app.** Set, copy or reset days of the heating, hot
  water and circulation schedules from scripts, for example a different hot
  water plan for the weekend.
