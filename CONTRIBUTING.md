# Contributing

Bug reports, ideas and pull requests are welcome. For a new feature or a larger
change, please open an [issue](https://github.com/skornehl/ha-vicare-extras/issues/new/choose)
first, so we can agree on it before you put work into it. Small fixes can come as
a pull request right away.

## Pull requests

- Name the branch `<type>/<slug>`, for example `fix/pressure-unit`, and write
  commits as [Conventional Commits](https://www.conventionalcommits.org/), for
  example `fix: show the pressure in bar`.
- Run the checks before you push. The commands are under *Checks* in
  [AGENTS.md](AGENTS.md#this-repository). CI also tests the oldest supported Home
  Assistant and runs hassfest and the HACS check.
- Add or change a test when the behaviour changes. Tests and examples use
  invented values: no real serial numbers, addresses, meter readings or prices.
- Texts live in `strings.json` and `translations/`. `en.json` is a copy of
  `strings.json`; `de.json` and `nl.json` need the same keys. If you do not speak
  German or Dutch, put in the English text and say so in the pull request.
- When users notice the change, add a line under `[Unreleased]` in
  [CHANGELOG.md](CHANGELOG.md) and update the page in [docs/](docs/README.md). A
  new feature also gets a row in [docs/versions.md](docs/versions.md).
- The version in `manifest.json` stays as it is; it changes with the release.

`custom_components/vicare_extras/quality_scale.yaml` lists the rules of the Home
Assistant quality scale and how the integration meets them. Please keep to them,
and update the file when a change affects a rule.

[AGENTS.md](AGENTS.md) has the details, for people as well as for coding agents.
