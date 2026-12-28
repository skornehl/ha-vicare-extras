# Supported devices

[README](../README.md) · [All pages](README.md)

ViCare Extras works with the devices the core
[ViCare integration](https://www.home-assistant.io/integrations/vicare/) sets
up: Viessmann gas boilers, heat pumps and the other devices connected to the
ViCare cloud. An entity is only created when the device reports the feature
behind it, so what you get depends on the model.

Known to work:

- Vitodens 200 (E3), gas condensing boiler: the device ViCare Extras is
  developed on
- Vitodens 111 on a Vitoconnect Heatbox2 (OpenTherm, API model
  `OT_Heating_System_69`), gas condensing boiler: values and
  `execute_command`
- Vitodens 300-W, gas condensing boiler: gas sensors
- Vitocal 250-A, heat pump: electricity history and COP
- Vitocal 200-A (CU401B S 64), heat pump: electricity costs with an external
  meter and a price sensor. It reports no electricity consumption of its own
- Vitocal 200-S, heat pump (may be shown as "E3 Vitocal 16"): additional
  sensors; it reports the SEER and the hysteresis of cooling

In use, not confirmed in detail: Vitocal 150-A.

Not supported:

- devices the core ViCare integration does not set up, for example Viessmann
  devices that are not connected to the ViCare cloud
- values the API does not report for a device; gas energy only for devices
  that report gas in m³, gas history only for the periods a device reports
  (a Vitodens 050-W reports no past days, weeks, months or years as lists),
  and COP only for devices without gas consumption (heat pumps)
