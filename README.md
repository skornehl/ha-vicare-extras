# ViCare Extras

[![Marketplace: custom repository](https://img.shields.io/badge/Marketplace-Custom-41BDF5?style=for-the-badge&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/integrations/marketplace/#custom-repositories)
[![Release](https://img.shields.io/github/v/release/skornehl/ha-vicare-extras?style=for-the-badge&color=6366F1)](https://github.com/skornehl/ha-vicare-extras/releases)
[![Home Assistant 2026.1+](https://img.shields.io/badge/Home%20Assistant-2026.1%2B-18BCF2?style=for-the-badge&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Tests](https://img.shields.io/github/actions/workflow/status/skornehl/ha-vicare-extras/tests.yml?branch=main&style=for-the-badge&label=tests)](https://github.com/skornehl/ha-vicare-extras/actions/workflows/tests.yml)
[![Hassfest and HACS](https://img.shields.io/github/actions/workflow/status/skornehl/ha-vicare-extras/validate.yml?branch=main&style=for-the-badge&label=hassfest%20%2B%20HACS)](https://github.com/skornehl/ha-vicare-extras/actions/workflows/validate.yml)
[![License](https://img.shields.io/github/license/skornehl/ha-vicare-extras?style=for-the-badge&color=9333EA)](LICENSE)
![AI assisted](https://img.shields.io/badge/AI-assisted-8B5CF6?style=for-the-badge)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-yellow?style=for-the-badge&logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/skornehl)
[![PayPal](https://img.shields.io/badge/PayPal-support-blue?style=for-the-badge&logo=paypal&logoColor=white)](https://paypal.me/Kornehl)

Home Assistant custom integration that adds what the core
[`vicare`](https://www.home-assistant.io/integrations/vicare/) integration does
not show of your Viessmann heating: more sensors and controls, gas and
electricity history, and costs. It is an add-on to the core integration, not a
replacement: it uses the core's login and the data the core already fetched, so
there is no polling of its own against the Viessmann API limit.

## Features

- **Sensors:** malfunction and device messages, system pressure, heat produced,
  burner stops, schedules and many more data points
- **Controls:** legionella protection, holding a schedule program
- **Actions** for holidays, schedules and, if you allow it, raw API commands
- **History:** gas and electricity per closed day, week, month and year, on
  request also for the Energy dashboard, and the COP of heat pumps
- **Gas costs** from your tariffs, with the factor of your gas bill if you like
- **Electricity costs** of the heat pump, also with a dynamic price and a meter
  of your own
- **Settings page** for tariffs, bills and old months
- English, German and Dutch

What you get depends on what your device reports, see
[supported devices](docs/supported-devices.md).

## Requirements

- Home Assistant 2026.1 or newer
- the core [ViCare integration](https://www.home-assistant.io/integrations/vicare/),
  set up and working

## Installation

<!-- ha-marketplace:exclude-start -->
[![Open in Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=skornehl&repository=ha-vicare-extras&category=integration)

1. Add this repository and install **ViCare Extras**:
   - **Home Assistant 2026.11 and later:** Settings → Marketplace → Add from
     link → `skornehl/ha-vicare-extras`, then Install
     (needs a GitHub connection)
   - **Before 2026.11:** HACS → three dots → Custom repositories →
     `https://github.com/skornehl/ha-vicare-extras`, type Integration
2. Restart Home Assistant if it asks for it (always with HACS).

<!-- ha-marketplace:exclude-end -->
Once it is installed, add it under Settings → Devices & services → Add
integration → **ViCare Extras**. The new entities appear on your existing ViCare
devices. The gear of ViCare Extras opens the settings page for options, tariffs
and old months. Details, options and removal: [Installation](docs/installation.md).

## Documentation

| Page | What is in it |
|---|---|
| [Installation](docs/installation.md) | installing, options, removal |
| [Supported devices](docs/supported-devices.md) | what is known to work |
| [Entities](docs/entities.md) | all sensors and controls |
| [Gas and electricity use](docs/consumption.md) | gas energy, history, COP, long-term statistics |
| [Gas tariffs and costs](docs/gas-costs.md) | tariffs, factor from the gas bill, old months |
| [Electricity tariffs and costs](docs/electricity-costs.md) | tariffs, price from a sensor, meter of the heat pump |
| [Settings page](docs/settings-page.md) | what the page does |
| [Actions and examples](docs/actions.md) | all actions, example automations |
| [How it works](docs/how-it-works.md) | where the data come from, availability, languages |

The [overview](docs/README.md) lists all pages with their topics.

## Values that moved into the core integration

Values that started here move to the core integration step by step. Once the core
shows one, ViCare Extras leaves it out, and a repair can hand the entity ID on:
[which values, and from which version](docs/core-overlap.md).

## Troubleshooting

[Troubleshooting](docs/troubleshooting.md) has the common problems and how to get
the diagnostics. If a repair says that your device has new data points, see
[Reporting new data points](docs/reporting-new-data-points.md).

## Good to know

- ViCare Extras reads internals of the core integration. A Home Assistant update
  can break that; it then raises a repair, and the core integration keeps
  working. This is also why it is not in the catalog of the Marketplace.
- Viessmann's gas and electricity values are not those of a meter. The costs are
  only as exact as these values, unless you use the factor from your gas bill or a
  meter of the heat pump.
- It follows the rules of Home Assistant's integration quality scale as far as it
  can; [`quality_scale.yaml`](custom_components/vicare_extras/quality_scale.yaml)
  shows where each rule stands.
- This is a private project, not connected to Viessmann, and comes without
  warranty ([license](LICENSE)).

## Changelog and contributing

The [changelog](CHANGELOG.md) lists what changed in every version,
[Versions](docs/versions.md) which feature came when. Bug reports and ideas are
welcome as
[issues](https://github.com/skornehl/ha-vicare-extras/issues); please attach the
diagnostics. For a pull request, install `requirements_test.txt` and run
`pytest` and `mypy`. The rules of the repository are in [AGENTS.md](AGENTS.md).

## Support

If this saves you time, you can
[buy me a coffee](https://buymeacoffee.com/skornehl) or send something with
[PayPal](https://paypal.me/Kornehl). Thank you!
