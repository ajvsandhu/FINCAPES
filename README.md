# FINCAPES · Geothermal power and emissions on the Jamali grid

This project examines how to estimate the change in CO₂ emissions when geothermal
plants supply more electricity to Indonesia’s interconnected Jawa–Madura–Bali
(Jamali) grid.

**Current finding** — The available records do not support a reliable Jamali
marginal emission factor (MEF). We still need demand, generation by plant or fuel,
and emissions or fuel use for the same time intervals. The proposed first test
uses at least one year of half-hourly records from PLN’s Java–Bali dispatch centre.

## Start here

| Question | Evidence |
| --- | --- |
| Which plants and projects are covered? | [Inventory checks](mef_research/output/jamali_inventory/validation.json) and [source tables](mef_research/output/jamali_inventory/) |
| How do regional and grid projections differ? | [Annual comparison of electricity sales and generation](mef_research/output/jamali_input_audit/demand_reconciliation.json) |
| What does the proposed regression require? | [Input columns, units and limitations](mef_research/pilot_m1/schema.md) |
| How did the models perform in California? | [Comparison chart](mef_research/pilot_m1/outputs/half_hourly_ml_caiso/01_model_benchmark_rmse_r2.png), [model results](mef_research/pilot_m1/outputs/half_hourly_ml_caiso/model_comparison.csv) and [sensitivity tests](mef_research/pilot_m1/outputs/half_hourly_ml_caiso/sensitivity_analysis.csv) |

The simulated grid and U.S. data illustrate how the methods work. They cannot
establish emissions savings in Indonesia. A model that predicts emissions
accurately may still miss the effect of adding geothermal electricity.

## Figures

| Figure | Chart | Source |
| --- | --- | --- |
| 1 | [Short-run marginal emissions in six U.S. regions](mef_research/figures/01-us-regions.png) | [Siler-Evans (2012)](mef_research/pilot_m1/data/public_demo/literature_region_panel.csv) |
| 2 | [Regional and Jamali grid projections](mef_research/figures/02-jamali-projections.png) | [PLN supply plan, 2025–2034](mef_research/output/jamali_input_audit/demand_reconciliation.json) |
| 3 | [Power plant inventory](mef_research/figures/03-jamali-inventory.png) | [Existing and planned entries and isolated grids](mef_research/output/jamali_inventory/validation.json) |
| 4 | [Wayang Windu monthly generation](mef_research/figures/04-wayang-windu.png) | [Two geothermal units, 2018–2021](mef_research/output/jamali_inventory/sample_wayang_windu_monthly.csv) |
| 5 | [Effect of the time interval on U.S. estimates](mef_research/figures/05-time-intervals.png) | [Midwest and California results](mef_research/pilot_m1/outputs/data_gap/data_gap_summary.csv) |
| A1 | [XGBoost prediction errors](mef_research/figures/A1-prediction-errors.png) | [California model tests](mef_research/pilot_m1/outputs/half_hourly_ml_caiso/summary.json) |
| A2 | [California estimates by time of day](mef_research/figures/A2-california-profile.png) | [Half-hourly estimates](mef_research/pilot_m1/outputs/half_hourly_ml_caiso/slot_mef_profile.csv) |

## Reproduce the analysis

Run these commands from the repository root. The archived inputs and results are
included. The [dependencies](requirements.txt) were tested with Python 3.9.

### Set up Python and rebuild the seven figures

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
python3 mef_research/scripts/build_report_figures.py
```

### Check sources and rebuild the Jamali inventory

```bash
python3 mef_research/scripts/audit_review_sources.py
python3 mef_research/scripts/audit_jamali_planning_inputs.py
python3 mef_research/scripts/build_jamali_inventory.py
python3 mef_research/scripts/audit_ip_roster.py
python3 mef_research/scripts/audit_ipp_aliases.py
```

### Run the simulated and U.S. tests

The first command uses a simulated grid. The next two use hourly U.S. records.
The final command compares 12 models using California data from January to June
2024. These commands regenerate the saved results. Run the figure script again
to reflect any changes.

```bash
python3 mef_research/pilot_m1/run_pilot.py
python3 mef_research/pilot_m1/demos/run_public_comparisons.py
python3 mef_research/pilot_m1/demos/run_data_gap_simulation.py
python3 mef_research/pilot_m1/ml_half_hourly/run_half_hourly_ml_pilot.py
```

## Repository guide

All research files are under [mef_research](mef_research/).

| Folder | Contents |
| --- | --- |
| [raw](mef_research/raw/) | Archived publications, public datasets and web pages |
| [manifests](mef_research/manifests/) | Source records and checksums for verifying the archived files |
| [supporting_inputs](mef_research/supporting_inputs/) | Extracts from planning tables and plant records |
| [scripts](mef_research/scripts/) | Source checks, inventory builders and plotting scripts |
| [output](mef_research/output/) | Jamali data checks, tables and inventory |
| [pilot_m1](mef_research/pilot_m1/) | Regression code, test datasets, model comparisons and results |
| [figures](mef_research/figures/) | Seven numbered charts |
