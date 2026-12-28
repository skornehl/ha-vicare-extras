# Troubleshooting

[README](../README.md) · [All pages](README.md)

- **Entities unavailable:** check *API data from* on the device. If it is
  old, the core ViCare integration is not fetching (rate limit, login,
  polling disabled); ViCare Extras only shows what the core fetched.
- **"ViCare Extras cannot read the ViCare integration" repair:** a Home
  Assistant update changed the core internals; update ViCare Extras.
- **"Old ViCare copy detected" repair, or only a gateway (for example a
  Heatbox2) without values:** an old ViCare integration copied into
  `custom_components/vicare` (Home Assistant 2024.6 or older) gives its
  devices no serial, so a gateway and its boiler look like one device, and
  ViCare Extras shows the one with the most data. Make a backup, remove the
  folder `custom_components/vicare` and restart Home Assistant; the built-in
  ViCare integration takes over the existing entry. Old Extras entities that
  stay unavailable afterwards can be deleted.
- **An action says several devices support it:** pass `device_id`.
- **`execute_command` is switched off:** allow raw API commands in the options.
- **Costs are missing or look wrong:** `missing_days` and `estimated_days` of
  the sensor tell how much is known. The diagnostics show under `gas_costs` and
  `electricity_costs` which source the days come from.
- **"The meter of the heat pump has no values" repair:** the meter or the
  meter of the heating rod has no five-minute statistics, or none for more than
  three hours. Check that the sensor exists, has a state class and is not
  excluded from the recorder. Until it is back, the costs use Viessmann's
  values as an estimate. See
  [Meter of the heat pump](electricity-costs.md#meter-of-the-heat-pump).
- **"The price sensor ... does not exist" in the log:** the sensor of an
  electricity tariff was renamed or removed. Choose the new one in the tariff;
  until then its replacement price counts.
- **"The stored electricity prices and meter values cannot be read" in the
  log:** usually after going back to an older version. The file
  `.storage/vicare_extras.<entry>.electricity_meter` is left as it is, and the
  costs use Viessmann's values and the replacement price.
- **"The gas diary cannot be read" in the log** (or the electricity diary): usually after going
  back to an older release. The file is left as it is and no cost is changed; update
  ViCare Extras again.
- **Going back to an older version:** that version leaves files alone that it
  does not know, named `.storage/vicare_extras.<entry>.*`. If you delete ViCare
  Extras there, delete them by hand. What an older version does with the newer
  settings is in the [changelog](../CHANGELOG.md).
- **Diagnostics:** Settings → Devices & services → ViCare Extras → three
  dots → Download diagnostics. Contains the feature payload with serials,
  installation/gateway IDs, URLs, network data and coordinates removed -
  please attach it to issues. Your prices are not in it; Viessmann's gas
  and electricity lists are part of the payload.
- **Debug logging:**

  ```yaml
  logger:
    logs:
      custom_components.vicare_extras: debug
  ```
