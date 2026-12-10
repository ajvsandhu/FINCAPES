# FINCAPES: Jamali Marginal Emission Factor (MEF) Readiness

## Research question

**What data and modelling approaches would be needed to estimate the short- and long-run marginal emissions effects of geothermal development in Jamali, and how could these inform assessment of the combined-margin (CM) approach?**

No numerical Jamali MEF has been estimated or validated here. Published CM factors remain an accounting benchmark, not an observed MEF. Carbon crediting is treated as policy motivation for assessing CM, not as credit eligibility or issuance.

## Repository layout

```text
mef_research/
├── REPORT.md                 # Main working report
├── MISSION.md                # Research scope and boundaries
├── FINAL_READINESS.md        # Method-by-method readiness & draft UIP2B data request
├── CREDIBILITY_PROTOCOL.md   # Criteria before a future MEF may inform CM assessment
├── REFERENCES.md             # Consolidated bibliography
├── pilot_m1/                 # Ready-to-run M1 historical-regression pilot scaffold & demos
│   ├── README.md
│   ├── schema.md
│   ├── run_pilot.py
│   ├── data/                 # Synthetic toy grid & public U.S. EIA-930 demo inputs
│   ├── demos/                # Method demonstration & illustration scripts
│   └── outputs/              # Demo outputs (illustrative only — not Jamali MEFs)
├── docs/                     # Detailed literature reviews and Jamali data/fleet audits
├── scripts/                  # Reproducible audit and inventory scripts
├── manifests/                # Source checksum manifests and evidence JSONs
├── output/                   # Reproducible tabular audit outputs
├── figures/                  # Audit figure generation script and PNGs
├── report_draft/             # Draft report HTML/PDF and embedded figure assets
├── supporting_inputs/        # RUPTL extracts and Wayang Windu plant samples
└── raw/                      # Archived official PDFs, HTML snapshots, and literature
```

## Start here

1. [Working report](mef_research/REPORT.md)
2. [Final readiness assessment](mef_research/FINAL_READINESS.md)
3. [Credibility protocol (MEF vs CM)](mef_research/CREDIBILITY_PROTOCOL.md)
4. [Pilot M1 scaffold and demos](mef_research/pilot_m1/README.md) (method illustrations — not Jamali MEFs)
5. [Detailed reviews and audits](mef_research/docs/)

## Offline verification

Verify archived source checksums (hashes only, not model accuracy):

```bash
python3 -B mef_research/scripts/audit_review_sources.py
```

Run the M1 pilot scaffold on synthetic toy data:

```bash
python3 -B mef_research/pilot_m1/run_pilot.py
```
