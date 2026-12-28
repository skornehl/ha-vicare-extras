# Reporting new data points

[README](../README.md) · [All pages](README.md)

When a device reports a data point that neither the core integration nor
ViCare Extras knows, the repair **new data points found** appears under
Settings → System → Repairs. It shows a report and a link that opens a
filled-in issue on GitHub, in the browser or in the GitHub app; you read it
there and submit it yourself. ViCare Extras sends nothing and makes no API call
for it. If the text is missing there, copy the report from the repair. A very
long report is cut in the link, and its last line says so.

- **In the report:** the names and types of the data points (for example
  `heating.circuits.{n}.sensors.temperature.floor: value [number]`), the model
  of the device and the versions of ViCare Extras and Home Assistant. No
  values, serial numbers, installation or gateway IDs; a part of a name that
  looks like an ID is replaced by `{id}`.
- **Once per data point:** after **Done** or *Ignore* it is not brought up
  again, also when it vanishes and comes back. Only others raise the repair
  again.
- **Known** are the data points a named entity of ViCare Extras reads, and
  those that PyViCare, the library of the core integration, reads or has in its
  public test data. Not all of them have an entity of their own; you find most
  of the others among the disabled diagnostics.
