"""Rebuild the seven report figures using only the archived inputs and model results."""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "figures"
AUDIT = ROOT / "output"
PILOT = ROOT / "pilot_m1"
RESULTS = PILOT / "outputs"
CA = RESULTS / "half_hourly_ml_caiso"
BLUE, ORANGE, GREY = "#235478", "#AB4B12", "#506573"
plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9, "axes.labelsize": 9,
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.edgecolor": "#8999A4", "axes.linewidth": 0.65,
    "axes.axisbelow": True, "axes.labelcolor": "#172E3E",
    "xtick.major.size": 0, "ytick.major.size": 0, "legend.frameon": False,
    "grid.color": "#D5DEE3", "grid.linewidth": 0.6,
})


def chart(height, grid="y"):
    fig, ax = plt.subplots(figsize=(6.5, height))
    ax.grid(axis=grid)
    return fig, ax


def save(fig, name):
    fig.tight_layout(pad=0.45)
    fig.savefig(OUT / f"{name}.png", dpi=320, facecolor="white")
    plt.close(fig)


def regional_factors():
    df = pd.read_csv(PILOT / "data/public_demo/literature_region_panel.csv")
    df = df.sort_values("mef_kg_per_mwh")
    fig, ax = chart(2.55, "x")
    bars = ax.barh(df.region.str.replace("US ", "", regex=False), df.mef_kg_per_mwh,
                   color=BLUE, height=0.62)
    ax.bar_label(bars, padding=5, fmt="%.0f")
    ax.set(xlim=(0, 925), xlabel="Short-run emission factor (kg CO₂/MWh)")
    save(fig, "01-us-regions")


def sales():
    records = json.loads((AUDIT / "jamali_input_audit/demand_reconciliation.json").read_text())
    df = pd.DataFrame(records["annual_comparisons"])
    fig, ax = chart(2.75)
    for key, label, style, colour in (("sales", "Sales", "o-", BLUE),
                                      ("production", "Generation", "s--", ORANGE)):
        diff = df[f"regional_minus_system_{key}_gwh"]
        ax.plot(df.year, diff, style, lw=1.7, ms=4, color=colour, label=label)
        for i in [0, -1]:
            ax.annotate(str(int(diff.iloc[i])), (df.year.iloc[i], diff.iloc[i]),
                        xytext=(0, 7 if key == "production" else -14), color=colour,
                        textcoords="offset points", ha="center", weight="bold")
    ax.set(xticks=df.year, ylim=(175, 407), ylabel="Regional minus grid total (GWh)")
    ax.legend(loc="upper left", ncol=2)
    save(fig, "02-jamali-projections")


def inventory():
    counts = json.loads((AUDIT / "jamali_inventory/validation.json").read_text())
    values = [counts[key] for key in ("existing_named_rows", "planning_rows", "isolated_systems")]
    fig, ax = chart(2.15, "x")
    bars = ax.barh(["Existing entries", "Planned entries", "Isolated East Java grids"],
                   values, height=0.52, color=[BLUE, BLUE, GREY])
    ax.invert_yaxis()
    ax.bar_label(bars, padding=5, weight="bold")
    ax.set(xlim=(0, 335), xlabel="Number of entries or systems")
    save(fig, "03-jamali-inventory")


def geothermal():
    df = pd.read_csv(AUDIT / "jamali_inventory/sample_wayang_windu_monthly.csv")
    fig, ax = chart(2.85)
    for unit, colour, marker in [(1, BLUE, "o-"), (2, ORANGE, "s--")]:
        ax.plot(df.index, df[f"unit_{unit}_reported_mwh"] / 1000, marker, lw=1.4,
                ms=2.6, color=colour, label=f"Unit {unit}")
    ticks = [0, 6, 12, 18, 24, 30, 36, 41]
    ax.set_xticks(ticks, pd.to_datetime(df.month.iloc[ticks]).dt.strftime("%b\n%Y"))
    ax.set(ylabel="Monthly generation (GWh)", ylim=(51, 85))
    ax.legend(loc="lower right", ncol=2)
    save(fig, "04-wayang-windu")


def frequency():
    df = pd.read_csv(RESULTS / "data_gap/data_gap_summary.csv")
    table = df.pivot(index="ba", columns="frequency", values="beta_tco2_per_mwh")
    fig, ax = chart(2.7)
    for i, (area, label, colour) in enumerate([("MISO", "Midwest (MISO)", BLUE),
                                                ("CISO", "California (CISO)", ORANGE)]):
        bars = ax.bar(np.arange(3) + (i - 0.5) * 0.34,
                      table.loc[area, ["hourly", "daily", "monthly"]],
                      width=0.32, label=label, color=colour, hatch=None if i == 0 else "//",
                      edgecolor="white")
        ax.bar_label(bars, fmt="%.3f", padding=2, fontsize=8)
    ax.set_xticks(range(3), ["Hourly", "Daily", "Monthly"])
    ax.set(ylabel="Estimated MEF (t CO₂/MWh)", ylim=(0, 0.79))
    ax.legend(loc="upper center", ncol=2)
    save(fig, "05-time-intervals")


def errors():
    report = json.loads((CA / "summary.json").read_text())
    scores = pd.DataFrame(report["model_comparison"]).set_index("model")
    diag = report["shuffled_vs_chronological_diagnostic"]
    fig, (left, right) = plt.subplots(1, 2, figsize=(6.5, 2.85), sharey=True)
    for ax in (left, right):
        ax.grid(axis="y")
        ax.set_ylim(0, 138)
        ax.tick_params(axis="x", labelsize=8)
    models = scores.loc[["XGBoost (Overfit Control)", "XGBoost (Tuned Regularized)"]]
    for shift, field, col, label in [(-0.18, "train_rmse", BLUE, "Training"),
                                      (0.18, "test_rmse", ORANGE, "Test")]:
        bars = left.bar(np.arange(2) + shift, models[field], width=0.34, color=col, label=label)
        left.bar_label(bars, fmt="%.1f", padding=2, fontsize=8)
    left.set_xticks([0, 1], ["Unrestricted\nXGBoost", "Adjusted\nXGBoost"])
    left.legend(ncol=2, loc="upper center", fontsize=8, columnspacing=1)
    left.set_ylabel("RMSE (t CO₂ per half hour)")
    values = [diag[k] for k in ("shuffled_5fold_rmse_mean", "chronological_5fold_rmse_mean",
                                "heldout_test_rmse")]
    bars = right.bar(range(3), values, width=0.58, color=[GREY, BLUE, ORANGE])
    right.bar_label(bars, fmt="%.1f", padding=2, fontsize=8)
    right.set_xticks(range(3), ["Shuffled\nvalidation", "Time-ordered\nvalidation", "Final\ntest"])
    right.set_title("Adjusted XGBoost", y=0.85, fontsize=9)
    save(fig, "A1-prediction-errors")


def half_hours():
    df = pd.read_csv(CA / "slot_mef_profile.csv")
    stats = json.loads((CA / "summary.json").read_text())
    fig, ax = chart(3.35)
    x = df.hour_float
    beta, half_width = df.ols_slot_beta, 1.96 * df.ols_slot_se
    ax.fill_between(x, beta - half_width, beta + half_width, color=BLUE, alpha=0.14)
    ax.fill_between(x, df.xgb_mef_q25, df.xgb_mef_q75, color=ORANGE, alpha=0.18)
    ax.plot(x, beta, lw=1.7, color=BLUE, label="Half-hourly regression")
    ax.plot(x, df.xgb_mef_mean, lw=1.7, color=ORANGE, label="Adjusted XGBoost")
    ax.axhline(stats["global_ols_mef_train"]["beta"], color="#403158", ls="--",
               label="Standard regression")
    ax.axhline(df.static_aef_train.iloc[0], color="#1B6659", ls=":", label="Average factor")
    ax.axhline(df.static_cm_proxy.iloc[0], color="#615247", ls="-.", label="Illustrative CM")
    ax.set_xticks(range(0, 24, 3), [f"{h:02d}:00" for h in range(0, 24, 3)])
    ax.set(xlim=(0, 23.5), xlabel="California local time", ylabel="Emission factor (t CO₂/MWh)")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1), ncol=3, fontsize=8, columnspacing=1)
    save(fig, "A2-california-profile")


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    regional_factors()
    sales()
    inventory()
    geothermal()
    frequency()
    errors()
    half_hours()
