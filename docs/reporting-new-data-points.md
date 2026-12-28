# Reporting new data points

[README](../README.md) · [All pages](README.md)

When a device reports a data point that neither the core integration nor
ViCare Extras knows, the repair **new data points found** appears under
Settings → System → Repairs. It shows a report and a link that opens a
filled-in issue on GitHub, in the browser or in the GitHub app; you read it
there and submit it yourself. ViCare Extras sends nothing and makes no API call
for it. If the text is missing there, copy the report from the repair. A very
long report is cut in the link, and its last line says so.

- **In the report:** the names, types and current values of the data points, the
  model of the device and the versions of ViCare Extras and Home Assistant. For
  example:

  ```
  heating.circuits.{n}.sensors.temperature.floor: value [number] = 24 / 23 (unit: celsius)
  heating.invented.limit: max [unknown] = null, serial [string] = <hidden>
  ```

  Several circuits or rooms share one line, with up to three different values. A
  data point without `=` is not reported at the moment. A part of a name that
  looks like an ID is replaced by `{id}`.
- **Masked values:** the issue is public, so what may be personal is replaced,
  see the [table](#masked-values). Numbers with a unit are shown, also a
  consumption or a meter reading. Nobody has seen a new data point before, so
  please check the report in the repair before you open the link: the link
  already passes the text on to GitHub. To leave something out, copy the report
  by hand instead.
- **Once per data point:** after **Done** or *Ignore* it is not brought up
  again, also when it vanishes and comes back or its value changes. Only others
  raise the repair again. The values are read when you open the repair and are
  not stored.
- **Known** are the data points a named entity of ViCare Extras reads, and
  those that PyViCare, the library of the core integration, reads or has in its
  public test data. Not all of them have an entity of their own; you find most
  of the others among the disabled diagnostics.

## Masked values

| In the report | Instead of |
| --- | --- |
| `<hidden>` | any value of a field whose name sounds personal: serial number, ID, name, address, location, network, access data, presence and the like |
| `<text>` | text that is not made of known words for a state such as `connected` or `dhwAndHeating`; names of products and versions are masked too. Also a unit nobody knows |
| `<date>` | a date or a time |
| `<long number>` | a number of 10 million or more; without a unit already from 1000 on, unless the field counts something (`starts`, `hours`) |
| `<number with decimals>` | a number without a unit that has decimals and is 10 or more, or has more than two decimals: it could be a coordinate |
| `<list of 5>` | a list of objects, or of numbers without a unit; of other lists the first three values are shown |
| `<object of 3: mode, status>` | an object with three fields; only names made of known words are listed |
| `<schedule>` | a schedule |

An empty field is always shown as `null`.
