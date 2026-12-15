# M1 pilot input schema

Expected columns for the historical-regression short-run MEF pilot.
Real PLN UIP2B files should be mapped into this schema before running `run_pilot.py`.

## Required interval table (`interval_operations.csv`)

| Column | Type | Definition |
|---|---|---|
| `timestamp` | datetime | Interval start, timezone-aware or documented as WIB |
| `demand_mwh` | float | System demand for the interval (MWh). Prefer net of auxiliaries if that matches generation. |
| `gen_coal_mwh` | float | Coal generation in the interval (MWh) |
| `gen_gas_mwh` | float | Gas generation in the interval (MWh) |
| `gen_oil_mwh` | float | Oil / diesel generation (MWh); use 0 if unused |
| `gen_geo_mwh` | float | Geothermal generation (MWh) |
| `gen_other_mwh` | float | Other generation (hydro, solar, wind, imports allocated to system, etc.) |
| `interchange_mwh` | float | Net imports into the study boundary (+ = import). Optional but recommended. |

Interval length must be constant (30 minutes preferred; hourly acceptable). Missing intervals should be flagged rather than silently interpolated.

## Optional emissions table

If measured CO₂ is available, add:

| Column | Type | Definition |
|---|---|---|
| `co2_tonnes` | float | Measured or official interval CO₂ for the same boundary |

Otherwise the pilot constructs emissions from generation × emission factors.

## Plant / fuel factors (`emission_factors.csv`)

| Column | Type | Definition |
|---|---|---|
| `fuel` | string | One of: coal, gas, oil, geo, other |
| `tco2_per_mwh` | float | Average CO₂ intensity used when measured emissions are absent |

These are placeholders for annual heat-rate × fuel-carbon constructions. Replace with unit-specific factors when UIP2B / APPLE-GATRIK data arrive.

## What the pilot measures

The fitted line includes an intercept. The slope describes how many tonnes of CO₂
typically accompany one additional MWh of demand. Estimating the savings from
a geothermal project requires a separate comparison with and without the project.

- Fit the model to the first 75% of observations and test it on the last 25%.
- Estimate a separate slope for each hour of the day on the training data.
- Check for missing and duplicate timestamps before running the main pilot.
  It subtracts adjacent rows, which may span a gap in an incomplete file.
- Replace the demonstration factors before analysing local generation records.
- Keep simulated results separate from Jamali evidence.
