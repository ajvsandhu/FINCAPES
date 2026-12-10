# M1 Historical-Regression Pilot Scaffold

Ready-to-run short-run MEF pilot recommended in the Jamali readiness assessment.

## Important

- Default inputs under `data/toy/` are **synthetic**.
- Outputs under `outputs/` are **illustrative / method demonstrations only**.
- **Do not report toy or U.S. demo β values as a Jamali MEF.**
- When PLN UIP2B interval data arrive, map them to [schema.md](schema.md) and run `run_pilot.py --input ...`.

## Folder structure

```text
pilot_m1/
├── README.md       # This guide
├── schema.md       # Expected input schema for interval demand, generation, and CO₂
├── run_pilot.py    # Main historical-regression pilot script
├── data/
│   ├── toy/        # Synthetic grid inputs
│   └── public_demo/# Public U.S. EIA-930 hourly demo inputs (Jan–Jun 2024)
├── demos/          # Scripts for synthetic, public U.S., and data-gap demonstrations
└── outputs/        # Demo outputs (not Jamali MEFs)
```

## Quick start (synthetic toy grid)

```bash
# from repository root
python3 -B mef_research/pilot_m1/demos/generate_toy_data.py
python3 -B mef_research/pilot_m1/run_pilot.py
```

### What `run_pilot.py` does

1. Loads interval demand, generation by fuel, and CO₂ (measured or constructed).
2. Computes interval changes ΔDemand and ΔCO₂.
3. Fits ΔCO₂ = α + β ΔDemand on a chronological training window.
4. Evaluates the fitted β on a later test window.
5. Estimates an hour-of-day MEF profile on the training window.

## Public non-Jamali demonstrations (U.S. EIA-930)

Uses public U.S. EIA Form EIA-930 hourly balance data for CISO, ERCO, MISO, and PJM (Jan–Jun 2024). CO₂ is constructed from fuel generation × constant intensities. Do not report these β values as Jamali MEFs or official U.S. policy factors.

```bash
# assumes EIA930_BALANCE_2024_Jan_Jun.csv is in data/public_demo/raw/
python3 -B mef_research/pilot_m1/demos/prepare_eia930_demo.py
python3 -B mef_research/pilot_m1/demos/build_literature_panel.py
python3 -B mef_research/pilot_m1/demos/run_public_comparisons.py
```

Additional method illustrations:

```bash
python3 -B mef_research/pilot_m1/demos/run_data_gap_simulation.py
python3 -B mef_research/pilot_m1/demos/run_toy_geothermal_counterfactual.py
python3 -B mef_research/pilot_m1/demos/run_jamali_merit_order_illustration.py
```

## Running on real PLN UIP2B data (when available)

```bash
python3 -B mef_research/pilot_m1/run_pilot.py \
  --input path/to/mapped_uip2b.csv \
  --factors path/to/emission_factors.csv \
  --outdir mef_research/pilot_m1/outputs/jamali_pilot \
  --label "PROVISIONAL JAMALI PILOT — REVIEW BEFORE PUBLICATION"
```
