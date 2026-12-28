# Settings page

[README](../README.md) · [All pages](README.md)

The gear of ViCare Extras (*Settings → Devices & services → ViCare Extras*)
opens a page for administrators with everything about the gas and electricity
costs in one place. It stores exactly what the dialogs and actions store, with
the same checks, and only what you changed.

![The tariffs and bills on the settings page](settings-gas.png)

- **Overview:** the costs of yesterday, last month, this year and last year,
  and what is missing: days inside a tariff without a gas value, a bill that no
  longer gives a factor, no tariff at all. Electricity costs are shown once
  there is an electricity tariff. Only a device without gas is asked for one:
  the auxiliary power of a gas boiler needs none.
- **Gas:** the tariffs with their prices (in cents where the currency has them)
  and their costs so far. A **bill** is entered once and goes into every tariff
  of its time; the page shows the factor while you type, and before saving which
  tariffs get it. If a tariff that runs on already has an older bill of its own,
  it keeps it: a new tariff with the same prices begins on the first day of the
  new bill instead, so the years before do not change. The page says so before
  saving; delete that new tariff to undo it.
- **Electricity** (for devices that report their electricity or have a meter):
  the [electricity tariffs](electricity-costs.md), a date and a price
  or [price sensor](electricity-costs.md#price-from-a-sensor) each, as in their dialog. It
  also shows the [meters](electricity-costs.md#meter-of-the-heat-pump); they are changed in their
  dialog.
- **Old months:** paste month, heating and hot water from a spreadsheet (tab,
  semicolon or spaces; decimal comma or point; 2021-08, 08/2021 or 08.2021; a
  first line with headers is understood). It is checked like
  [`import_gas_months`](actions.md#vicare_extrasimport_gas_months) before anything is
  saved. Below are all known months by year with where they come from; entered
  ones can be changed and taken out.
- **More:** the options of the integration.

![Old months on the settings page](settings-months.png)

If somebody else changed something in the meantime, nothing is saved and the
page says so; your changes stay. Changes you did not save are kept when you
leave the page. After an update the page says when it is not the same version as
ViCare Extras: reload it then.

To have the gear open the options dialog again, choose *⋮ → Reconfigure* and
switch off *Settings page*. The page stays at `/vicare-extras-settings`.
