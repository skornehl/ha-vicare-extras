# AGENTS.md

Home Assistant custom integration (Marketplace custom repository) that adds
what the core `vicare` integration does not show. It reuses the core config
entry and the data the core already fetched: no login and no API calls of its
own, except the commands a user sends.

## Shared rules

The same in all of Sebastian's repositories.

- **Branches and commits:** Conventional Commits, branch `<type>/<slug>`,
  never push to the default branch. Every change is a pull request.
- **Author:** commits are authored and committed as Sebastian Kornehl with
  his private address. The address is not written in any file of the
  repository: set `user.name` and `user.email` repo-locally from your own
  configuration before the first commit, and ask if you do not have it.
- **No agent lines:** no `Co-Authored-By`, "Generated with" or session link
  in commits, pull request descriptions or comments. The "AI assisted" badge
  in the README says it once for the whole project.
- **Language:** English in code, comments, docs, commits and pull requests;
  other languages only in the translation files. Short, plain sentences: a
  pull request description says what changes and why, not the diff again.
- **Data:** tests, fixtures, examples, screenshots and docs use invented
  values only. Never real names, addresses, meter readings, prices, bills,
  serial numbers, MAC addresses or entity IDs of his home, not even rounded.
- **Automated code reviewers:** judge each finding. Fix real bugs and risks,
  decline the rest with one line, one round. Before a merge, read every
  review, comment and thread, also the ones that came in late.
- **Merge, release, install:** merge only when Sebastian allows it, after
  the checks are green and every review is read. A release, an install into
  his Home Assistant and anything posted in his name (comments, issues, pull
  requests in other repositories) need his explicit word every time.
- **Before pushing:** run the checks CI runs (see below).
- **Any machine:** the work moves between Linux and Windows. Line endings are
  LF (`.gitattributes`), paths in docs and scripts use forward slashes, and
  scripts are Python rather than shell-only tools. No absolute paths of one
  machine.

## This repository

- **Checks:** `pip install -r requirements_test.txt`, then `pytest` and
  `mypy`; `pip install -r requirements_lint.txt`, then `ruff check .` and
  `zizmor .` (no `ruff format`). CI also runs pytest against the oldest supported
  Home Assistant (`.github/workflows/tests.yml`), hassfest and HACS.
- **Pinned versions:** Dependabot proposes updates once a week, except for
  PyViCare: it has the version Home Assistant installs and is changed by hand.
- **Docs:** `README.md` is the short version (what it is, installation, links):
  no data point tables, no explanations of costs, no configuration examples. The
  details are in `docs/`, one page per topic, listed in `docs/README.md`. A
  change of a feature updates its page in the same pull request; a new page is
  linked there and in the README. Both describe how ViCare Extras is now: no
  "since v1.x", no former behaviour, no migration notes. The only place for
  versions is the table in `docs/versions.md`; a new feature gets its row there.
  History belongs in `CHANGELOG.md` (Keep a Changelog): a change users notice
  adds its line under `[Unreleased]` in the same pull request. The release notes
  stay on GitHub. No quality scale tier is claimed anywhere: refer to
  `quality_scale.yaml`. The part of the README between the
  `ha-marketplace:exclude` comments is hidden in the Marketplace.
- **Links into the docs:** repairs link to `docs/core-overlap.md` and
  `docs/troubleshooting.md` on `main`, and older versions to the README headings
  "Values that moved into the core integration" and "Troubleshooting". Keep these
  files and headings. Links between the pages are relative. `release.yml` copies
  the two support badges from the README, so each stays on a line of its own.
- **Release:** a pull request that only changes `version` in `manifest.json` and
  turns `[Unreleased]` in `CHANGELOG.md` into the version with its date (and
  adapts the compare links at the end of that file), squash-merged. When the
  checks on the merge commit are green, start `release.yml` with its full SHA:

  ```
  gh workflow run release.yml --ref main -f version=X.Y.Z -f target_sha=<sha> -F notes=@notes.md
  ```

  It checks version, checks, ZIP and notes, adds the `## Support` section with its
  paragraph and the badges (leave them out of the notes), attaches
  `vicare_extras.zip` to a draft and publishes it as the last step.
  `-f dry_run=true` stops before the draft; the final notes are in the summary
  of the run, and with the ZIP in its artifact. When it fails before publishing
  it deletes its draft and the version can be used again; when publishing itself
  fails, it says what to look at.
- **Published is final:** with immutable releases the tag and the ZIP of a
  published release cannot be changed, only its title and notes, and the
  version number stays used even when the release is deleted. A mistake needs a
  new version. Never publish a release by hand: it has no ZIP, and none can be
  added.
- **Workflow files must be those of `main`:** GitHub refuses the workflow's
  token otherwise. When they changed on `main` after the version, release the
  current commit of `main`. Only for an old release branch create a draft by
  hand with `--target <sha>` (a beta with `--prerelease`) and the `## Support`
  section with the badges in its notes, attach the ZIP, then publish with
  `--latest=false`.
- **Beta:** the same way and with the same command, but `[Unreleased]` stays.
  `release.yml` makes it a pre-release because of its version, which is
  `X.Y.Z-beta<YYYYMMDDHHMM>-<short hash>`, for example `1.10.0-beta202612210930-62e8d0f`: the time in UTC, the hash of the
  last change before the version. Home Assistant orders such versions by the
  time and below `X.Y.Z`; without `beta` before the time, or with the date
  alone, it cannot tell two betas apart.
- **Values that moved into the core:** `core_overlap.py` (`CORE_TAKEOVER*`)
  leaves an Extras entity out once the core has it enabled, and a repair hands
  its entity ID on. Keep it and the table in `docs/core-overlap.md` in step.
  Never refer to open core pull requests as `home-assistant/core#N` in a
  description: GitHub adds a reference there.
- **New data points:** `known_datapoints.json` holds the data points that are
  not reported to the user as new (`datapoint_catalog.py`). Its part `pyvicare`
  is written by `python scripts/known_datapoints.py <PyViCare checkout>`; CI
  compares it with the commit named in the file. Every data point that somebody
  reports gets a named entity, also when Sebastian's own devices do not have it;
  it then needs no entry in the file. Only one that cannot be an entity is
  entered by hand under `triaged`. `report_url()` fills in title and body, no issue
  form: the GitHub app leaves the text empty for a form. The form
  `.github/ISSUE_TEMPLATE/new-datapoint.yml` is for reports by hand.
- **Values in that report** become public, so `datapoint_values.py` masks all
  that is not known to be harmless. Text is shown only when it is made of its
  `_STATE_WORDS`; add a word there when a state is worth showing, but no word
  that can be a name or says whether somebody is at home. Values are never stored.
- **Blueprint:** `blueprints/` is not in the ZIP. Users import it from `main`, so a
  change counts from the merge on, not from a release; its path stays. Keep it in
  step with the example in `docs/actions.md`.
- **Settings page:** `www/vicare-extras-settings.js`; bump `PAGE_VERSION` in
  `settings_page.py` with every change to it, or an open page stays the old one.
- **Gas diary, tariffs and costs:** bills, months and prices in tests are
  invented. Sebastian's real values must never reach the repository.
- **Electricity costs** (`cost_kinds.ELECTRICITY_COSTS`) work like gas, but
  `careful`: Viessmann's electricity lists stop for days, so a day is only sure
  when a running list or a closed month of a running list confirms it
  (`costs.py`, `diary.py`). There are no real electricity data of Sebastian's,
  only invented ones. A release needs a test on a real heat pump.
- `strings.json` and `translations/en.json` stay identical; `de.json` and
  `nl.json` have the same keys.
