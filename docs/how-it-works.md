# How it works

[README](../README.md) · [All pages](README.md)

ViCare Extras exposes the Viessmann ViCare API features the core
[`vicare`](https://www.home-assistant.io/integrations/vicare/) integration does
not turn into entities, for example heat production, malfunction state and device
messages, burner stop reasons, DHW hygiene (legionella protection), holiday
programs and schedules. It is an **add-on to the core integration, not a
replacement**:

- no login of its own - it reuses the core ViCare config entry
- **no API calls of its own** - it reads the feature payload the core
  integration already fetched into PyViCare's cache. The free Viessmann API
  tier allows roughly 1450 calls per day, which the core integration
  can use up almost completely with several devices, so any extra polling
  would hit the rate limit
- entities are attached to the existing ViCare devices

## Devices, data and availability

- **Pushed updates:** ViCare Extras listens to the core coordinators and
  re-reads the cache right after each core fetch; its own 30-second cache
  read is only a fallback.
- **Stale data is unavailable:** when the core's last fetch is older than
  3× its update interval (at least 5 minutes) or the core fetch failed, the
  entities go unavailable instead of showing old values. *API data from*
  stays available and shows the time of the last fetch.
- **Several ViCare accounts:** devices of all loaded ViCare config entries
  are used.
- **New devices and features** get their entities without a restart. At
  startup, entities that are no longer provided (option changed, value moved
  to the core, feature gone) are removed from the entity registry - only for
  devices whose data is present at that moment. A device the core no longer
  reports can be deleted from the device page.

## Languages

Entity names, options, actions and error messages are translated (English,
German, Dutch) and follow the language set in Home Assistant. Attribute names
are English (`note`, `entries`, `entries_total`, ...); long lists in
attributes are cut to 20 entries so the recorder keeps them. Entity IDs of new
installations are generated from the English names, so YAML examples work for
everyone. Existing entities keep their entity IDs. Generic diagnostic entities
keep their technical feature names. Translations for more languages are welcome:
`custom_components/vicare_extras/translations/`.

## Caveat

The integration reads internals of the core integration
(`entry.runtime_data.devices`, PyViCare's `service._cache`). If a Home
Assistant update changes them, ViCare Extras raises a repair issue and goes
unavailable; the core integration keeps working.
This is also why it is not in the catalog of the Marketplace. The values that fit
the core integration move there step by step instead (see
[Values that moved into the core integration](core-overlap.md)).
