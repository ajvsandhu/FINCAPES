# FINCAPES

Supporting code, data, scripts, and figures for the Jamali marginal emission factor (MEF) research project.

## Repository Structure

```text
mef_research/
├── pilot_m1/
│   ├── run_pilot.py         # Historical-regression (OLS) pilot script
│   ├── schema.md            # Input CSV column format
│   ├── demos/               # Synthetic and public U.S. EIA-930 demo scripts
│   ├── ml_half_hourly/      # CAISO 30-min data fetcher and XGBoost/OLS benchmark
│   ├── data/                # Toy and public U.S. demo datasets
│   └── outputs/             # Model tables, JSON summaries, and plots
├── scripts/                 # Data inventory and audit scripts
├── output/                  # Tabular CSV/JSON outputs from audit scripts
├── figures/
│   ├── audit/               # Audit charts
│   ├── report_figures/      # Main figures
│   └── half_hourly_ml/      # Half-hourly CAISO benchmark figures
├── manifests/               # Source checksum manifests
├── supporting_inputs/       # RUPTL extracts and Wayang Windu plant samples
└── raw/                     # Archived public PDFs, HTML snapshots, and datasets
```

## Running the Scripts

Synthetic OLS pilot:

```bash
python3 -B mef_research/pilot_m1/demos/generate_toy_data.py
python3 -B mef_research/pilot_m1/run_pilot.py
```

Half-hourly CAISO benchmark (OLS, Ridge, XGBoost, and baselines):

```bash
python3 -B mef_research/pilot_m1/ml_half_hourly/fetch_caiso_half_hourly.py
python3 -B mef_research/pilot_m1/ml_half_hourly/run_half_hourly_ml_pilot.py
```

Verify archived source checksums:

```bash
python3 -B mef_research/scripts/audit_review_sources.py
```
