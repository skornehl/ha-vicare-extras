# Installation

[README](../README.md) · [All pages](README.md)

## Requirements

- Home Assistant 2026.1 or newer
- the core [ViCare integration](https://www.home-assistant.io/integrations/vicare/),
  set up and working

## Installing

ViCare Extras is not in the catalog of the Marketplace and will not get there
while it reads the core integration's internals
([hacs/default#14913](https://github.com/hacs/default/pull/14913)). Add it as a
custom repository instead:

[![Open in Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=skornehl&repository=ha-vicare-extras&category=integration)

1. Add the repository and install **ViCare Extras**:
   - **Home Assistant 2026.11 and later (Marketplace):** Settings →
     Marketplace → Add from link, enter `skornehl/ha-vicare-extras`, select
     Add, then open the repository and select Install. Repositories added from
     a link need a GitHub connection, also for finding updates.
   - **Before 2026.11 (HACS):** HACS → three dots → Custom repositories →
     `https://github.com/skornehl/ha-vicare-extras`, type Integration, install
2. Restart Home Assistant if it asks for it (always with HACS)
3. Settings → Devices & services → Add integration → **ViCare Extras**
4. Optionally enter the calorific value of your gas (*Brennwert*, kWh/m³,
   from your gas bill) to get gas energy in kWh. You can add it later in the
   options; read [Gas energy](consumption.md#gas-energy) before changing it.

## Options

Settings → Devices & services → ViCare Extras → the gear. It opens the
[settings page](settings-page.md) with these options under *More*; *⋮ →
Reconfigure* gives the gear back to the options dialog.

| Option | Default | What it does |
|---|---|---|
| Calorific value | empty | gas energy sensors in kWh, see [Gas energy](consumption.md#gas-energy) |
| Allow raw API commands | off | allows [`execute_command`](actions.md#vicare_extrasexecute_command) |
| Import daily electricity into long-term statistics | off | see [Daily electricity in the long-term statistics](consumption.md#daily-electricity-in-the-long-term-statistics-opt-in) |
| Import daily gas consumption into long-term statistics | off | see [Daily gas in the long-term statistics](consumption.md#daily-gas-in-the-long-term-statistics-opt-in) |

Prices are not an option but entries of their own, see
[Gas tariffs and costs](gas-costs.md) and
[Electricity tariffs and costs](electricity-costs.md).

## Removal

1. Settings → Devices & services → ViCare Extras → three dots → Delete.
   This removes its entities from the ViCare devices; the core integration
   and its devices stay.
2. Uninstall it in the Marketplace (or in HACS) and restart Home Assistant.
