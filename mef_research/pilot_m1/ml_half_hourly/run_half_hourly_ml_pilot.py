#!/usr/bin/env python3
"""Half-hourly U.S. (CAISO) MEF pilot: Baselines, OLS, and Tuned XGBoost under Credibility Protocol.

PUBLIC NON-JAMALI METHOD DEMONSTRATION ONLY.
Demonstrates end-to-end ML engineering & credibility checks at 30-minute resolution:
  - Exact 30-minute calendar reindexing before differencing/lagging (zero gap artifacts)
  - Strict chronological 5-fold TimeSeriesSplit CV + untouched chronological held-out test set
  - Baselines: Zero-change, Persistence (t-30m), Yesterday (t-24h), Last Week (t-7d),
               28-Day Monthly-Slot Naive, Static CM/AEF Proxy, Global OLS (M1),
               48-Slot Diurnal OLS (M1), Ridge Regression, Unregularized XGBoost (overfit control),
               and Tuned Regularized XGBoost (with early stopping)
  - Overfitting audit & Shuffled-vs-Chronological CV leakage diagnostic
  - Implied marginal emission factor (MEF) extraction via finite differences + diurnal profile
  - Multi-dimensional sensitivity analysis (emission factors, imports boundary, specification,
    perturbation step size, and diurnal/weekday/temporal regimes)

Do not report any numbers from this script as a Jamali MEF or official policy factor.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, List, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import xgboost as xgb
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import KFold, TimeSeriesSplit
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

HERE = Path(__file__).resolve().parents[1]
DATA_PATH = HERE / "data" / "public_demo" / "caiso_2024H1_half_hourly.csv"
OUTDIR = HERE / "outputs" / "half_hourly_ml_caiso"

LABEL = "PUBLIC NON-JAMALI METHOD DEMONSTRATION (CAISO 30-MIN, H1 2024) — NOT A JAMALI MEF"
RANDOM_STATE = 42

FEATURE_COLS = [
    "delta_demand_mwh",
    "delta_demand_lag1",
    "delta_demand_lag2",
    "delta_demand_lag48",
    "delta_co2_lag1",
    "delta_co2_lag2",
    "delta_co2_lag48",
    "delta_co2_lag336",
    "demand_lag1_mwh",
    "net_demand_lag1_mwh",
    "solar_lag1_mwh",
    "wind_lag1_mwh",
    "imports_lag1_mwh",
    "batteries_lag1_mwh",
    "demand_roll48_mean_lag1",
    "co2_roll48_mean_lag1",
    "slot_of_day",
    "sin_slot",
    "cos_slot",
    "day_of_week",
    "is_weekend",
    "month",
]


def metrics(y_true: np.ndarray, y_pred: np.ndarray) -> Dict[str, float]:
    rmse = float(np.sqrt(mean_squared_error(y_true, y_pred)))
    mae = float(mean_absolute_error(y_true, y_pred))
    r2 = float(r2_score(y_true, y_pred))
    return {"rmse": rmse, "mae": mae, "r2": r2}


def fit_ols_1d(x: np.ndarray, y: np.ndarray) -> Dict[str, float]:
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    xm, ym = x.mean(), y.mean()
    xd, yd = x - xm, y - ym
    ss_xx = float(np.dot(xd, xd))
    if ss_xx <= 0:
        return {"alpha": float(ym), "beta": 0.0, "se_beta": float("nan"), "r2": 0.0, "n": int(len(x))}
    beta = float(np.dot(xd, yd) / ss_xx)
    alpha = float(ym - beta * xm)
    resid = y - (alpha + beta * x)
    dof = max(len(x) - 2, 1)
    sigma2 = float(np.dot(resid, resid) / dof)
    se_beta = float(np.sqrt(sigma2 / ss_xx))
    ss_tot = float(np.dot(yd, yd))
    r2 = float(1.0 - np.dot(resid, resid) / ss_tot) if ss_tot > 0 else float("nan")
    return {"alpha": alpha, "beta": beta, "se_beta": se_beta, "r2": r2, "n": int(len(x))}


def build_features(
    raw_df: pd.DataFrame,
    co2_col: str = "caiso_co2_total_tonnes",
    perturb_col: str = "demand_mwh",
) -> pd.DataFrame:
    """Reindex onto exact 30-min grid, compute strict non-leaking lags and targets."""
    df = raw_df.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.sort_values("timestamp").drop_duplicates("timestamp").set_index("timestamp")

    # Reindex to exact 30-min calendar grid so gaps (e.g. DST) never produce multi-hour diffs
    full_idx = pd.date_range(df.index.min(), df.index.max(), freq="30min")
    df = df.reindex(full_idx)
    df.index.name = "timestamp"

    df["co2_target_level"] = df[co2_col]
    df["perturb_level"] = df[perturb_col]

    # Exact 30-minute differences (NaN if either t or t-1 is missing)
    df["delta_co2_tonnes"] = df["co2_target_level"] - df["co2_target_level"].shift(1)
    df["delta_demand_mwh"] = df["perturb_level"] - df["perturb_level"].shift(1)

    # Strictly past lags (known before interval t)
    df["delta_demand_lag1"] = df["delta_demand_mwh"].shift(1)
    df["delta_demand_lag2"] = df["delta_demand_mwh"].shift(2)
    df["delta_demand_lag48"] = df["delta_demand_mwh"].shift(48)

    df["delta_co2_lag1"] = df["delta_co2_tonnes"].shift(1)
    df["delta_co2_lag2"] = df["delta_co2_tonnes"].shift(2)
    df["delta_co2_lag48"] = df["delta_co2_tonnes"].shift(48)
    df["delta_co2_lag336"] = df["delta_co2_tonnes"].shift(336)

    # Trailing 28-day (monthly) same-slot naive average (strictly past: shift(1) within slot)
    df["slot_of_day"] = df.index.hour * 2 + (df.index.minute // 30)
    df["naive_monthly_slot"] = (
        df.groupby("slot_of_day")["delta_co2_tonnes"]
        .transform(lambda s: s.shift(1).rolling(window=28, min_periods=7).mean())
    )

    # Strictly lagged system state entering interval t
    df["demand_lag1_mwh"] = df["demand_mwh"].shift(1)
    df["net_demand_lag1_mwh"] = df["net_demand_mwh"].shift(1)
    df["solar_lag1_mwh"] = df["gen_solar_mwh"].shift(1)
    df["wind_lag1_mwh"] = df["gen_wind_mwh"].shift(1)
    df["imports_lag1_mwh"] = df["gen_imports_mwh"].shift(1)
    df["batteries_lag1_mwh"] = df["gen_batteries_mwh"].shift(1)
    df["demand_roll48_mean_lag1"] = df["demand_mwh"].shift(1).rolling(48, min_periods=24).mean()
    df["co2_roll48_mean_lag1"] = df["co2_target_level"].shift(1).rolling(48, min_periods=24).mean()

    # Deterministic calendar features
    angle = 2.0 * math.pi * df["slot_of_day"] / 48.0
    df["sin_slot"] = np.sin(angle)
    df["cos_slot"] = np.cos(angle)
    df["day_of_week"] = df.index.dayofweek
    df["is_weekend"] = (df["day_of_week"] >= 5).astype(int)
    df["month"] = df.index.month

    needed = FEATURE_COLS + ["delta_co2_tonnes", "naive_monthly_slot", "co2_target_level", "demand_mwh"]
    clean = df.dropna(subset=needed).reset_index()
    return clean


def fit_slot_ols(train_df: pd.DataFrame) -> Dict[int, Dict[str, float]]:
    models: Dict[int, Dict[str, float]] = {}
    global_fit = fit_ols_1d(
        train_df["delta_demand_mwh"].to_numpy(), train_df["delta_co2_tonnes"].to_numpy()
    )
    for slot in range(48):
        part = train_df[train_df["slot_of_day"] == slot]
        if len(part) >= 10:
            models[slot] = fit_ols_1d(
                part["delta_demand_mwh"].to_numpy(), part["delta_co2_tonnes"].to_numpy()
            )
        else:
            models[slot] = global_fit
    return models


def predict_slot_ols(models: Dict[int, Dict[str, float]], df: pd.DataFrame) -> np.ndarray:
    preds = np.empty(len(df), dtype=float)
    slots = df["slot_of_day"].to_numpy()
    dx = df["delta_demand_mwh"].to_numpy()
    for i in range(len(df)):
        m = models[int(slots[i])]
        preds[i] = m["alpha"] + m["beta"] * dx[i]
    return preds


def compute_cm_aef_proxy(train_df: pd.DataFrame) -> Dict[str, float]:
    """Compute training-window static Average Emission Factor (AEF) and illustrative OM/BM proxy.

    Note: Per CREDIBILITY_PROTOCOL.md, CM is an accounting rule, not physical truth.
    Here AEF_train = sum(CO2) / sum(Demand) serves as the static constant-intensity baseline.
    """
    aef = float(train_df["co2_target_level"].sum() / train_df["demand_mwh"].sum())
    # Illustrative static OM (thermal-weighted) & BM (low-carbon build proxy) 50/50 blend for context
    thermal_mwh = float((train_df["gen_gas_mwh"] + train_df["gen_coal_mwh"]).sum())
    thermal_co2 = float((train_df["caiso_co2_gas_tonnes"] + train_df["caiso_co2_coal_tonnes"]).sum())
    om_proxy = thermal_co2 / thermal_mwh if thermal_mwh > 0 else aef
    # CAISO recent capacity additions are predominantly solar/storage/wind (~0.05 tCO2/MWh BM proxy)
    bm_proxy = 0.05
    cm_5050_proxy = 0.5 * om_proxy + 0.5 * bm_proxy
    return {
        "aef_train_tco2_per_mwh": aef,
        "om_thermal_proxy_tco2_per_mwh": om_proxy,
        "bm_low_carbon_proxy_tco2_per_mwh": bm_proxy,
        "cm_5050_proxy_tco2_per_mwh": cm_5050_proxy,
    }


def tune_xgboost_tscv(
    dev_df: pd.DataFrame, n_splits: int = 5
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Tune regularized XGBoost hyperparameters strictly on chronological TimeSeriesSplit CV."""
    X_dev = dev_df[FEATURE_COLS].to_numpy()
    y_dev = dev_df["delta_co2_tonnes"].to_numpy()
    tscv = TimeSeriesSplit(n_splits=n_splits)

    param_grid = [
        {"max_depth": 3, "min_child_weight": 20, "reg_lambda": 10.0, "reg_alpha": 1.0, "subsample": 0.8, "colsample_bytree": 0.8, "learning_rate": 0.03},
        {"max_depth": 4, "min_child_weight": 20, "reg_lambda": 10.0, "reg_alpha": 1.0, "subsample": 0.8, "colsample_bytree": 0.8, "learning_rate": 0.03},
        {"max_depth": 4, "min_child_weight": 40, "reg_lambda": 25.0, "reg_alpha": 2.0, "subsample": 0.75, "colsample_bytree": 0.75, "learning_rate": 0.03},
        {"max_depth": 5, "min_child_weight": 30, "reg_lambda": 15.0, "reg_alpha": 1.0, "subsample": 0.8, "colsample_bytree": 0.8, "learning_rate": 0.03},
        {"max_depth": 5, "min_child_weight": 50, "reg_lambda": 30.0, "reg_alpha": 5.0, "subsample": 0.75, "colsample_bytree": 0.75, "learning_rate": 0.03},
        {"max_depth": 6, "min_child_weight": 40, "reg_lambda": 25.0, "reg_alpha": 2.0, "subsample": 0.8, "colsample_bytree": 0.8, "learning_rate": 0.03},
    ]

    results: List[Dict[str, Any]] = []
    best_cfg: Dict[str, Any] = {}
    best_cv_rmse = float("inf")

    for idx, params in enumerate(param_grid):
        fold_rmses = []
        fold_train_rmses = []
        best_iters = []
        for tr_idx, va_idx in tscv.split(X_dev):
            # Use last 15% of each training fold chronologically for early stopping
            es_cut = int(len(tr_idx) * 0.85)
            inner_tr, inner_es = tr_idx[:es_cut], tr_idx[es_cut:]

            model = xgb.XGBRegressor(
                n_estimators=1200,
                objective="reg:squarederror",
                early_stopping_rounds=40,
                random_state=RANDOM_STATE,
                n_jobs=4,
                **params,
            )
            model.fit(
                X_dev[inner_tr],
                y_dev[inner_tr],
                eval_set=[(X_dev[inner_es], y_dev[inner_es])],
                verbose=False,
            )
            pred_va = model.predict(X_dev[va_idx])
            pred_tr = model.predict(X_dev[inner_tr])
            fold_rmses.append(float(np.sqrt(mean_squared_error(y_dev[va_idx], pred_va))))
            fold_train_rmses.append(float(np.sqrt(mean_squared_error(y_dev[inner_tr], pred_tr))))
            best_iters.append(int(model.best_iteration + 1))

        mean_va = float(np.mean(fold_rmses))
        mean_tr = float(np.mean(fold_train_rmses))
        mean_iter = int(round(float(np.mean(best_iters))))
        entry = {
            "config_id": idx + 1,
            **params,
            "mean_best_iteration": mean_iter,
            "cv_rmse_mean": mean_va,
            "cv_rmse_std": float(np.std(fold_rmses)),
            "train_rmse_mean": mean_tr,
            "overfit_ratio_cv_over_train": mean_va / mean_tr if mean_tr > 0 else float("nan"),
        }
        results.append(entry)
        if mean_va < best_cv_rmse:
            best_cv_rmse = mean_va
            best_cfg = {**params, "n_estimators": mean_iter}

    return best_cfg, results


def fit_final_xgb(
    train_df: pd.DataFrame, params: Dict[str, Any], use_early_stopping: bool = True
) -> xgb.XGBRegressor:
    X = train_df[FEATURE_COLS].to_numpy()
    y = train_df["delta_co2_tonnes"].to_numpy()
    if use_early_stopping:
        es_cut = int(len(X) * 0.88)
        fit_params = {k: v for k, v in params.items() if k != "n_estimators"}
        model = xgb.XGBRegressor(
            n_estimators=1500,
            objective="reg:squarederror",
            early_stopping_rounds=50,
            random_state=RANDOM_STATE,
            n_jobs=4,
            **fit_params,
        )
        model.fit(X[:es_cut], y[:es_cut], eval_set=[(X[es_cut:], y[es_cut:])], verbose=False)
        return model

    model = xgb.XGBRegressor(
        objective="reg:squarederror",
        random_state=RANDOM_STATE,
        n_jobs=4,
        **params,
    )
    model.fit(X, y, verbose=False)
    return model


def xgb_implied_mef(
    model: xgb.XGBRegressor, df: pd.DataFrame, delta_mwh: float = 100.0
) -> np.ndarray:
    """Central finite-difference marginal derivative d(Delta CO2)/d(Delta Demand) in tCO2/MWh."""
    X_plus = df[FEATURE_COLS].to_numpy(copy=True)
    X_minus = df[FEATURE_COLS].to_numpy(copy=True)
    idx = FEATURE_COLS.index("delta_demand_mwh")
    X_plus[:, idx] += delta_mwh
    X_minus[:, idx] -= delta_mwh
    return (model.predict(X_plus) - model.predict(X_minus)) / (2.0 * delta_mwh)


def evaluate_all_models(
    dev_df: pd.DataFrame,
    test_df: pd.DataFrame,
    best_xgb_params: Dict[str, Any],
    n_splits: int = 5,
) -> Tuple[pd.DataFrame, pd.DataFrame, Dict[str, Any]]:
    """Run all baselines + OLS + Ridge + Overfit XGB + Tuned XGB on 5-fold TimeSeriesSplit CV and Test."""
    tscv = TimeSeriesSplit(n_splits=n_splits)
    overfit_params = {
        "max_depth": 10,
        "min_child_weight": 1,
        "reg_lambda": 0.0,
        "reg_alpha": 0.0,
        "subsample": 1.0,
        "colsample_bytree": 1.0,
        "learning_rate": 0.1,
        "n_estimators": 400,
    }

    model_names = [
        "Naive: Zero Change",
        "Naive: Persistence (t-30m)",
        "Naive: Yesterday (t-24h)",
        "Naive: Last Week (t-7d)",
        "Naive: 28-Day Slot Mean",
        "Benchmark: Static AEF x dD",
        "Benchmark: Static CM Proxy x dD",
        "M1: Global OLS",
        "M1: 48-Slot Diurnal OLS",
        "Linear ML: Ridge Regression",
        "XGBoost (Overfit Control)",
        "XGBoost (Tuned Regularized)",
    ]

    fold_rows: List[Dict[str, Any]] = []
    X_dev = dev_df[FEATURE_COLS].to_numpy()
    y_dev = dev_df["delta_co2_tonnes"].to_numpy()

    for fold_id, (tr_idx, va_idx) in enumerate(tscv.split(dev_df), start=1):
        tr = dev_df.iloc[tr_idx]
        va = dev_df.iloc[va_idx]
        y_va = va["delta_co2_tonnes"].to_numpy()

        cm = compute_cm_aef_proxy(tr)
        ols_g = fit_ols_1d(tr["delta_demand_mwh"].to_numpy(), tr["delta_co2_tonnes"].to_numpy())
        ols_s = fit_slot_ols(tr)

        ridge = Pipeline([("scaler", StandardScaler()), ("ridge", Ridge(alpha=10.0))])
        ridge.fit(tr[FEATURE_COLS].to_numpy(), tr["delta_co2_tonnes"].to_numpy())

        xgb_over = fit_final_xgb(tr, overfit_params, use_early_stopping=False)
        xgb_tuned = fit_final_xgb(tr, best_xgb_params, use_early_stopping=True)

        preds = {
            "Naive: Zero Change": np.zeros(len(va)),
            "Naive: Persistence (t-30m)": va["delta_co2_lag1"].to_numpy(),
            "Naive: Yesterday (t-24h)": va["delta_co2_lag48"].to_numpy(),
            "Naive: Last Week (t-7d)": va["delta_co2_lag336"].to_numpy(),
            "Naive: 28-Day Slot Mean": va["naive_monthly_slot"].to_numpy(),
            "Benchmark: Static AEF x dD": cm["aef_train_tco2_per_mwh"] * va["delta_demand_mwh"].to_numpy(),
            "Benchmark: Static CM Proxy x dD": cm["cm_5050_proxy_tco2_per_mwh"] * va["delta_demand_mwh"].to_numpy(),
            "M1: Global OLS": ols_g["alpha"] + ols_g["beta"] * va["delta_demand_mwh"].to_numpy(),
            "M1: 48-Slot Diurnal OLS": predict_slot_ols(ols_s, va),
            "Linear ML: Ridge Regression": ridge.predict(va[FEATURE_COLS].to_numpy()),
            "XGBoost (Overfit Control)": xgb_over.predict(va[FEATURE_COLS].to_numpy()),
            "XGBoost (Tuned Regularized)": xgb_tuned.predict(va[FEATURE_COLS].to_numpy()),
        }

        for name in model_names:
            m = metrics(y_va, preds[name])
            fold_rows.append(
                {
                    "fold": fold_id,
                    "model": name,
                    "val_start": str(va["timestamp"].iloc[0]),
                    "val_end": str(va["timestamp"].iloc[-1]),
                    "n_val": int(len(va)),
                    "cv_rmse": m["rmse"],
                    "cv_mae": m["mae"],
                    "cv_r2": m["r2"],
                }
            )

    cv_df = pd.DataFrame(fold_rows)

    # Fit final models on full development window and evaluate on BOTH dev (train) and held-out test
    cm_full = compute_cm_aef_proxy(dev_df)
    ols_g_full = fit_ols_1d(dev_df["delta_demand_mwh"].to_numpy(), dev_df["delta_co2_tonnes"].to_numpy())
    ols_s_full = fit_slot_ols(dev_df)

    ridge_full = Pipeline([("scaler", StandardScaler()), ("ridge", Ridge(alpha=10.0))])
    ridge_full.fit(X_dev, y_dev)

    xgb_over_full = fit_final_xgb(dev_df, overfit_params, use_early_stopping=False)
    xgb_tuned_full = fit_final_xgb(dev_df, best_xgb_params, use_early_stopping=True)

    def _preds_for(df_part: pd.DataFrame) -> Dict[str, np.ndarray]:
        return {
            "Naive: Zero Change": np.zeros(len(df_part)),
            "Naive: Persistence (t-30m)": df_part["delta_co2_lag1"].to_numpy(),
            "Naive: Yesterday (t-24h)": df_part["delta_co2_lag48"].to_numpy(),
            "Naive: Last Week (t-7d)": df_part["delta_co2_lag336"].to_numpy(),
            "Naive: 28-Day Slot Mean": df_part["naive_monthly_slot"].to_numpy(),
            "Benchmark: Static AEF x dD": cm_full["aef_train_tco2_per_mwh"] * df_part["delta_demand_mwh"].to_numpy(),
            "Benchmark: Static CM Proxy x dD": cm_full["cm_5050_proxy_tco2_per_mwh"] * df_part["delta_demand_mwh"].to_numpy(),
            "M1: Global OLS": ols_g_full["alpha"] + ols_g_full["beta"] * df_part["delta_demand_mwh"].to_numpy(),
            "M1: 48-Slot Diurnal OLS": predict_slot_ols(ols_s_full, df_part),
            "Linear ML: Ridge Regression": ridge_full.predict(df_part[FEATURE_COLS].to_numpy()),
            "XGBoost (Overfit Control)": xgb_over_full.predict(df_part[FEATURE_COLS].to_numpy()),
            "XGBoost (Tuned Regularized)": xgb_tuned_full.predict(df_part[FEATURE_COLS].to_numpy()),
        }

    train_preds = _preds_for(dev_df)
    test_preds = _preds_for(test_df)
    y_test = test_df["delta_co2_tonnes"].to_numpy()

    summary_rows: List[Dict[str, Any]] = []
    for name in model_names:
        m_tr = metrics(y_dev, train_preds[name])
        m_te = metrics(y_test, test_preds[name])
        cv_part = cv_df[cv_df["model"] == name]
        summary_rows.append(
            {
                "model": name,
                "train_rmse": m_tr["rmse"],
                "train_r2": m_tr["r2"],
                "cv_rmse_mean": float(cv_part["cv_rmse"].mean()),
                "cv_rmse_std": float(cv_part["cv_rmse"].std()),
                "cv_r2_mean": float(cv_part["cv_r2"].mean()),
                "test_rmse": m_te["rmse"],
                "test_mae": m_te["mae"],
                "test_r2": m_te["r2"],
                "generalization_ratio_test_over_train": m_te["rmse"] / m_tr["rmse"] if m_tr["rmse"] > 0 else float("nan"),
            }
        )

    comp_df = pd.DataFrame(summary_rows)

    # Shuffled K-Fold diagnostic (demonstrating why CREDIBILITY_PROTOCOL forbids shuffled splits)
    kf = KFold(n_splits=n_splits, shuffle=True, random_state=RANDOM_STATE)
    shuf_rmses, shuf_r2s = [], []
    fit_params_no_n = {k: v for k, v in best_xgb_params.items() if k != "n_estimators"}
    for tr_idx, va_idx in kf.split(X_dev):
        m_shuf = xgb.XGBRegressor(
            n_estimators=best_xgb_params.get("n_estimators", 250),
            objective="reg:squarederror",
            random_state=RANDOM_STATE,
            n_jobs=4,
            **fit_params_no_n,
        )
        m_shuf.fit(X_dev[tr_idx], y_dev[tr_idx], verbose=False)
        p = m_shuf.predict(X_dev[va_idx])
        shuf_rmses.append(float(np.sqrt(mean_squared_error(y_dev[va_idx], p))))
        shuf_r2s.append(float(r2_score(y_dev[va_idx], p)))

    artifacts = {
        "cm_full": cm_full,
        "ols_g_full": ols_g_full,
        "ols_s_full": ols_s_full,
        "xgb_over_full": xgb_over_full,
        "xgb_tuned_full": xgb_tuned_full,
        "test_preds": test_preds,
        "shuffled_kfold_diagnostic": {
            "shuffled_5fold_rmse_mean": float(np.mean(shuf_rmses)),
            "shuffled_5fold_r2_mean": float(np.mean(shuf_r2s)),
            "chronological_5fold_rmse_mean": float(comp_df.loc[comp_df["model"] == "XGBoost (Tuned Regularized)", "cv_rmse_mean"].iloc[0]),
            "chronological_5fold_r2_mean": float(comp_df.loc[comp_df["model"] == "XGBoost (Tuned Regularized)", "cv_r2_mean"].iloc[0]),
            "heldout_test_rmse": float(comp_df.loc[comp_df["model"] == "XGBoost (Tuned Regularized)", "test_rmse"].iloc[0]),
            "heldout_test_r2": float(comp_df.loc[comp_df["model"] == "XGBoost (Tuned Regularized)", "test_r2"].iloc[0]),
        },
    }
    return comp_df, cv_df, artifacts


def run_sensitivity_analysis(
    raw_df: pd.DataFrame,
    dev_df: pd.DataFrame,
    test_df: pd.DataFrame,
    xgb_model: xgb.XGBRegressor,
    best_xgb_params: Dict[str, Any],
) -> pd.DataFrame:
    """Comprehensive sensitivity checks per CREDIBILITY_PROTOCOL.md §4B."""
    rows: List[Dict[str, Any]] = []

    # 1. Emission Factor & Boundary Sensitivities (re-fit OLS & Tuned XGB on modified CO2 targets)
    raw_mod = raw_df.copy()
    raw_mod["constructed_co2_low"] = (
        raw_mod["gen_coal_mwh"] * 0.90
        + raw_mod["gen_gas_mwh"] * (0.42 * 0.90)
        + raw_mod["gen_imports_mwh"].clip(lower=0.0) * (0.428 * 0.90)
        + raw_mod["gen_biogas_mwh"] * 0.45
        + raw_mod["gen_biomass_mwh"] * 0.40
        + raw_mod["gen_geo_mwh"] * 0.01
        + raw_mod["gen_other_mwh"] * 0.05
    )
    raw_mod["constructed_co2_high"] = (
        raw_mod["gen_coal_mwh"] * 1.10
        + raw_mod["gen_gas_mwh"] * (0.42 * 1.10)
        + raw_mod["gen_imports_mwh"].clip(lower=0.0) * (0.428 * 1.10)
        + raw_mod["gen_biogas_mwh"] * 0.45
        + raw_mod["gen_biomass_mwh"] * 0.40
        + raw_mod["gen_geo_mwh"] * 0.01
        + raw_mod["gen_other_mwh"] * 0.05
    )

    ef_specs = [
        ("Emissions Source / Boundary", "CAISO Reported Total CO2 (Base)", "caiso_co2_total_tonnes", "demand_mwh"),
        ("Emissions Source / Boundary", "Fuel-Factor Constructed CO2 (Base)", "constructed_co2_tonnes", "demand_mwh"),
        ("Emissions Source / Boundary", "Constructed CO2 (-10% Thermal/Imports)", "constructed_co2_low", "demand_mwh"),
        ("Emissions Source / Boundary", "Constructed CO2 (+10% Thermal/Imports)", "constructed_co2_high", "demand_mwh"),
        ("Emissions Source / Boundary", "In-BA Only (Excl. Imports CO2)", "caiso_co2_in_ba_tonnes", "demand_mwh"),
        ("Perturbation Specification", "Total Demand (dD, Base)", "caiso_co2_total_tonnes", "demand_mwh"),
        ("Perturbation Specification", "Net Demand (d(D - Solar - Wind))", "caiso_co2_total_tonnes", "net_demand_mwh"),
        ("Perturbation Specification", "Fossil Generation (dG_fossil)", "caiso_co2_total_tonnes", "fossil_gen_mwh"),
    ]

    for dim, label, co2_col, pert_col in ef_specs:
        sub = build_features(raw_mod, co2_col=co2_col, perturb_col=pert_col)
        cut = int(len(sub) * 0.75)
        tr, te = sub.iloc[:cut], sub.iloc[cut:]
        ols_fit = fit_ols_1d(tr["delta_demand_mwh"].to_numpy(), tr["delta_co2_tonnes"].to_numpy())
        m_xgb = fit_final_xgb(tr, best_xgb_params, use_early_stopping=True)
        mef_x = xgb_implied_mef(m_xgb, te, delta_mwh=100.0)
        te_r2 = float(r2_score(te["delta_co2_tonnes"].to_numpy(), m_xgb.predict(te[FEATURE_COLS].to_numpy())))
        rows.append(
            {
                "dimension": dim,
                "scenario": label,
                "ols_mef_tco2_per_mwh": ols_fit["beta"],
                "ols_se": ols_fit["se_beta"],
                "xgb_mef_mean_tco2_per_mwh": float(np.mean(mef_x)),
                "xgb_mef_iqr_low": float(np.percentile(mef_x, 25)),
                "xgb_mef_iqr_high": float(np.percentile(mef_x, 75)),
                "xgb_test_r2": te_r2,
            }
        )

    # 2. Perturbation step-size sensitivity for XGBoost finite-difference derivative
    base_ols = fit_ols_1d(dev_df["delta_demand_mwh"].to_numpy(), dev_df["delta_co2_tonnes"].to_numpy())
    for d_mwh in (25.0, 50.0, 100.0, 250.0, 500.0):
        mef_x = xgb_implied_mef(xgb_model, test_df, delta_mwh=d_mwh)
        rows.append(
            {
                "dimension": "XGBoost Perturbation Step (dD)",
                "scenario": f"delta = +/-{int(d_mwh)} MWh",
                "ols_mef_tco2_per_mwh": base_ols["beta"],
                "ols_se": base_ols["se_beta"],
                "xgb_mef_mean_tco2_per_mwh": float(np.mean(mef_x)),
                "xgb_mef_iqr_low": float(np.percentile(mef_x, 25)),
                "xgb_mef_iqr_high": float(np.percentile(mef_x, 75)),
                "xgb_test_r2": float(r2_score(test_df["delta_co2_tonnes"], xgb_model.predict(test_df[FEATURE_COLS].to_numpy()))),
            }
        )

    # 3. Regime stability on held-out test window
    test_mef_base = xgb_implied_mef(xgb_model, test_df, delta_mwh=100.0)
    regimes = [
        ("Overnight (00:00-05:00)", (test_df["slot_of_day"] >= 0) & (test_df["slot_of_day"] < 10)),
        ("Solar Midday (10:00-15:00)", (test_df["slot_of_day"] >= 20) & (test_df["slot_of_day"] < 30)),
        ("Evening Ramp (17:00-21:00)", (test_df["slot_of_day"] >= 34) & (test_df["slot_of_day"] < 42)),
        ("Weekday (Mon-Fri)", test_df["is_weekend"] == 0),
        ("Weekend (Sat-Sun)", test_df["is_weekend"] == 1),
    ]
    for r_label, mask in regimes:
        part = test_df.loc[mask]
        ols_r = fit_ols_1d(part["delta_demand_mwh"].to_numpy(), part["delta_co2_tonnes"].to_numpy())
        mef_r = test_mef_base[mask.to_numpy()]
        r2_r = float(r2_score(part["delta_co2_tonnes"], xgb_model.predict(part[FEATURE_COLS].to_numpy())))
        rows.append(
            {
                "dimension": "Regime Stability (Held-Out Test)",
                "scenario": r_label,
                "ols_mef_tco2_per_mwh": ols_r["beta"],
                "ols_se": ols_r["se_beta"],
                "xgb_mef_mean_tco2_per_mwh": float(np.mean(mef_r)),
                "xgb_mef_iqr_low": float(np.percentile(mef_r, 25)),
                "xgb_mef_iqr_high": float(np.percentile(mef_r, 75)),
                "xgb_test_r2": r2_r,
            }
        )

    return pd.DataFrame(rows)


def build_slot_profile(
    dev_df: pd.DataFrame,
    test_df: pd.DataFrame,
    ols_s_full: Dict[int, Dict[str, float]],
    xgb_model: xgb.XGBRegressor,
    cm_full: Dict[str, float],
) -> pd.DataFrame:
    mef_xgb = xgb_implied_mef(xgb_model, test_df, delta_mwh=100.0)
    tmp = test_df[["slot_of_day"]].copy()
    tmp["xgb_mef"] = mef_xgb
    rows = []
    for slot in range(48):
        hh = slot // 2
        mm = 30 if (slot % 2) else 0
        m = ols_s_full[slot]
        s_vals = tmp.loc[tmp["slot_of_day"] == slot, "xgb_mef"].to_numpy()
        rows.append(
            {
                "slot": slot,
                "time_label": f"{hh:02d}:{mm:02d}",
                "hour_float": slot / 2.0,
                "ols_slot_beta": m["beta"],
                "ols_slot_se": m["se_beta"],
                "xgb_mef_mean": float(np.mean(s_vals)) if len(s_vals) else float("nan"),
                "xgb_mef_median": float(np.median(s_vals)) if len(s_vals) else float("nan"),
                "xgb_mef_q25": float(np.percentile(s_vals, 25)) if len(s_vals) else float("nan"),
                "xgb_mef_q75": float(np.percentile(s_vals, 75)) if len(s_vals) else float("nan"),
                "static_aef_train": cm_full["aef_train_tco2_per_mwh"],
                "static_cm_proxy": cm_full["cm_5050_proxy_tco2_per_mwh"],
            }
        )
    return pd.DataFrame(rows)


# ------------------------ PLOTTING ------------------------

def _style_ax(ax: plt.Axes) -> None:
    ax.spines["top"].set_visible(False)
    ax.spines["right"].set_visible(False)
    ax.grid(True, alpha=0.25, linestyle="--")


def plot_model_benchmark(comp_df: pd.DataFrame, outdir: Path) -> None:
    labels = {
        "Naive: Zero Change": "Zero change",
        "Naive: Persistence (t-30m)": "Previous half hour",
        "Naive: Yesterday (t-24h)": "Same slot yesterday",
        "Naive: Last Week (t-7d)": "Same slot last week",
        "Naive: 28-Day Slot Mean": "28 day mean for the same slot",
        "Benchmark: Static AEF x dD": "Static AEF",
        "Benchmark: Static CM Proxy x dD": "Static CM proxy",
        "M1: Global OLS": "Global OLS",
        "M1: 48-Slot Diurnal OLS": "OLS by half hour",
        "Linear ML: Ridge Regression": "Ridge regression",
        "XGBoost (Overfit Control)": "XGBoost control",
        "XGBoost (Tuned Regularized)": "Regularized XGBoost",
    }
    scores = comp_df.set_index("model").loc[list(labels)]
    ink, muted, blue = "#182D42", "#516475", "#276DA1"
    fig = plt.figure(figsize=(11, 7.1), facecolor="white")
    chart = fig.add_axes([0.335, 0.114, 0.367, 0.667])
    rows = np.arange(len(scores), dtype=float)
    for start in (5, 7, 10):
        rows[start:] += 0.42
    chart.set_ylim(rows[-1] + 0.54, -0.54)
    max_error = scores[["cv_rmse_mean", "test_rmse"]].max().max()
    chart.set_xlim(0, max(210, max_error * 1.03))
    chart.set_xticks(np.arange(0, chart.get_xlim()[1], 50))
    chart.tick_params(axis="x", length=0, pad=5, labelsize=11, colors=muted)
    chart.set_yticks([])
    chart.set_axisbelow(True)
    chart.grid(axis="x", color="#DFE6EC", linewidth=0.8)
    for spine in chart.spines.values():
        spine.set_visible(False)
    chart.barh(rows, scores["test_rmse"], height=0.42, color=blue)
    for color, width in [("white", 4.8), (ink, 2.5)]:
        chart.vlines(scores["cv_rmse_mean"], rows - 0.31, rows + 0.31,
                     linewidth=width, color=color, zorder=3)

    row_transform = matplotlib.transforms.blended_transform_factory(fig.transFigure, chart.transData)
    for start in (5, 7, 10):
        midpoint = (rows[start - 1] + rows[start]) / 2
        chart.plot([0.02, 0.98], [midpoint, midpoint], transform=row_transform,
                   clip_on=False, color="#D3DEE6", linewidth=0.9)
    for position, result in zip(rows, scores.itertuples()):
        chart.text(0.02, position, labels[result.Index], transform=row_transform,
                   va="center", fontsize=12.3, color=ink)
        values = [f"{result.cv_rmse_mean:.1f}", f"{result.test_rmse:.1f}",
                  f"{result.test_r2:.3f}" if abs(result.test_r2) >= 0.0005 else "0.000"]
        for column, value, color in zip((0.79, 0.88, 0.98), values, (muted, blue, ink)):
            chart.text(column, position, value, transform=row_transform, ha="right",
                       va="center", color=color, fontsize=12.3)

    fig.text(0.02, 0.936, "Predicting changes in CAISO emissions", fontsize=20,
             color=ink, weight="bold")
    fig.text(0.02, 0.878, "Lower RMSE (tonnes of CO₂ per half hour) and higher R² indicate better predictions.",
             fontsize=12.5, color=muted)
    fig.text(0.02, 0.806, "Model", fontsize=12, weight="bold", color=ink)
    for column, heading in [(0.79, "Validation"), (0.88, "Test"), (0.98, "Test R²")]:
        fig.text(column, 0.806, heading, fontsize=11.5, weight="bold", ha="right", color=ink)
    chart.plot([0.335, 0.363], [0.816, 0.816], color=blue, linewidth=7,
               solid_capstyle="butt", transform=fig.transFigure, clip_on=False)
    fig.text(0.373, 0.806, "Test", fontsize=12, color=ink)
    chart.plot([0.46, 0.46], [0.8, 0.832], color=ink, linewidth=2.5,
               transform=fig.transFigure, clip_on=False)
    fig.text(0.473, 0.806, "Validation", fontsize=12, color=ink)
    chart.plot([0.02, 0.98], [0.785, 0.785], color="#A5B6C5", linewidth=1,
               transform=fig.transFigure, clip_on=False)
    fig.text(0.02, 0.026, "Five chronological validation splits   ·   Test from May 18 to June 30, 2024   ·   CAISO only, not Jamali",
             fontsize=11, color=muted)
    fig.savefig(outdir / "01_model_benchmark_rmse_r2.png", dpi=300, facecolor="white")
    plt.close(fig)


def plot_overfitting_and_cv(comp_df: pd.DataFrame, shuf_diag: Dict[str, float], outdir: Path) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12.2, 4.8))

    # Left: Train vs CV vs Test RMSE for key models (overfitting audit)
    focus = [
        "M1: Global OLS",
        "M1: 48-Slot Diurnal OLS",
        "Linear ML: Ridge Regression",
        "XGBoost (Overfit Control)",
        "XGBoost (Tuned Regularized)",
    ]
    sub = comp_df.set_index("model").loc[focus].reset_index()
    x = np.arange(len(sub))
    w = 0.25
    ax = axes[0]
    ax.bar(x - w, sub["train_rmse"], width=w, color="#8ecae6", label="Train RMSE")
    ax.bar(x, sub["cv_rmse_mean"], width=w, color="#219ebc", label="5-Fold Chron. CV RMSE")
    ax.bar(x + w, sub["test_rmse"], width=w, color="#023047", label="Held-Out Test RMSE")
    ax.set_xticks(x)
    ax.set_xticklabels(["Global\nOLS", "48-Slot\nOLS", "Ridge\nLinear", "XGB\n(Overfit)", "XGB\n(Tuned)"], fontsize=8.5)
    ax.set_ylabel("RMSE (tonnes CO₂ / 30 min)")
    ax.set_title("A. Overfitting Audit: Train vs CV vs Held-Out Test")
    ax.legend(fontsize=8)
    _style_ax(ax)

    # Annotate overfit ratio
    for i, row in sub.iterrows():
        ratio = row["generalization_ratio_test_over_train"]
        ax.text(i + w, row["test_rmse"] + 2.5, f"{ratio:.2f}x", ha="center", fontsize=7.5, color="#9e2a2b" if ratio > 2.0 else "#1d3557")

    # Right: Shuffled K-Fold vs Chronological TimeSeriesSplit vs Held-out Test
    ax = axes[1]
    labels = ["Shuffled 5-Fold CV\n(LEAKY — Forbidden)", "Chronological 5-Fold\nTimeSeriesSplit CV", "Untouched Held-Out\nChronological Test"]
    vals = [
        shuf_diag["shuffled_5fold_rmse_mean"],
        shuf_diag["chronological_5fold_rmse_mean"],
        shuf_diag["heldout_test_rmse"],
    ]
    r2s = [
        shuf_diag["shuffled_5fold_r2_mean"],
        shuf_diag["chronological_5fold_r2_mean"],
        shuf_diag["heldout_test_r2"],
    ]
    cols = ["#c8553d", "#2a9d8f", "#1f4e78"]
    bars = ax.bar(labels, vals, color=cols, width=0.52)
    ax.set_ylabel("RMSE (tonnes CO₂ / 30 min)")
    ax.set_title("B. Why Credibility Protocol Forbids Shuffled CV (Tuned XGBoost)")
    for b, v, r2v in zip(bars, vals, r2s):
        ax.text(b.get_x() + b.get_width() / 2, v + 2.5, f"RMSE {v:.1f}\nR² {r2v:.3f}", ha="center", fontsize=8.2)
    ax.set_ylim(0, max(vals) * 1.25)
    _style_ax(ax)

    fig.suptitle("Overfitting Control & Chronological Validation Diagnostics", fontsize=11, fontweight="bold")
    fig.text(0.01, 0.01, LABEL, fontsize=7.5, color="#9e2a2b")
    fig.tight_layout(rect=[0, 0.03, 1, 0.94])
    fig.savefig(outdir / "02_overfitting_and_cv_diagnostics.png", dpi=170)
    plt.close(fig)


def plot_diurnal_mef(slot_df: pd.DataFrame, ols_g: Dict[str, float], cm_full: Dict[str, float], outdir: Path) -> None:
    fig, ax = plt.subplots(figsize=(10.5, 5.2))
    hrs = slot_df["hour_float"].to_numpy()

    # Slot OLS with 95% CI
    ax.plot(hrs, slot_df["ols_slot_beta"], color="#1f4e78", lw=2.0, label="48-Slot Diurnal OLS β (train)")
    ax.fill_between(
        hrs,
        slot_df["ols_slot_beta"] - 1.96 * slot_df["ols_slot_se"],
        slot_df["ols_slot_beta"] + 1.96 * slot_df["ols_slot_se"],
        color="#1f4e78",
        alpha=0.16,
        label="Slot OLS 95% CI",
    )

    # XGBoost finite-difference MEF mean & IQR
    ax.plot(hrs, slot_df["xgb_mef_mean"], color="#2a9d8f", lw=2.2, linestyle="-", label="Tuned XGBoost Implied MEF (mean, test)")
    ax.fill_between(
        hrs,
        slot_df["xgb_mef_q25"],
        slot_df["xgb_mef_q75"],
        color="#2a9d8f",
        alpha=0.22,
        label="XGBoost Implied MEF IQR (25th–75th pct)",
    )

    # Global OLS & Static AEF / CM proxy
    ax.axhline(ols_g["beta"], color="#e76f51", lw=1.6, linestyle="--", label=f"Global OLS β = {ols_g['beta']:.3f} tCO₂/MWh")
    ax.axhline(cm_full["aef_train_tco2_per_mwh"], color="#6c757d", lw=1.5, linestyle=":", label=f"Static AEF (train) = {cm_full['aef_train_tco2_per_mwh']:.3f} tCO₂/MWh")
    ax.axhline(cm_full["cm_5050_proxy_tco2_per_mwh"], color="#9e2a2b", lw=1.3, linestyle="-.", label=f"Static CM 50/50 Proxy = {cm_full['cm_5050_proxy_tco2_per_mwh']:.3f} tCO₂/MWh")

    # Shade solar midday duck-curve window
    ax.axvspan(10.0, 15.0, color="#f4a261", alpha=0.10, label="Solar Midday Window (10:00–15:00)")

    ax.set_xlim(0, 23.5)
    ax.set_xticks(range(0, 24, 2))
    ax.set_xticklabels([f"{h:02d}:00" for h in range(0, 24, 2)])
    ax.set_xlabel("Time of Day (30-minute intervals, CAISO local time)")
    ax.set_ylabel("Marginal Emission Factor (tCO₂ / MWh)")
    ax.set_title("Half-Hourly Diurnal MEF Profile: 48-Slot OLS vs Tuned XGBoost Implied Derivative vs Static Benchmarks")
    ax.legend(loc="upper right", fontsize=7.8, ncol=2)
    _style_ax(ax)

    fig.text(0.01, 0.01, LABEL, fontsize=7.5, color="#9e2a2b")
    fig.tight_layout(rect=[0, 0.03, 1, 0.98])
    fig.savefig(outdir / "03_diurnal_mef_profile_30min.png", dpi=170)
    plt.close(fig)


def plot_sensitivity(sens_df: pd.DataFrame, outdir: Path) -> None:
    dims = [
        "Emissions Source / Boundary",
        "Perturbation Specification",
        "XGBoost Perturbation Step (dD)",
        "Regime Stability (Held-Out Test)",
    ]
    fig, axes = plt.subplots(2, 2, figsize=(13, 8.2))
    for ax, dim in zip(axes.flat, dims):
        part = sens_df[sens_df["dimension"] == dim].reset_index(drop=True)
        y = np.arange(len(part))
        h = 0.34
        ax.barh(y + h / 2, part["ols_mef_tco2_per_mwh"], height=h, color="#1f4e78", label="OLS MEF β")
        ax.barh(y - h / 2, part["xgb_mef_mean_tco2_per_mwh"], height=h, color="#2a9d8f", label="XGBoost Implied MEF (mean)")
        ax.set_yticks(y)
        ax.set_yticklabels(part["scenario"], fontsize=8.2)
        ax.set_xlabel("MEF (tCO₂ / MWh)")
        ax.set_title(dim, fontsize=9.8, fontweight="bold")
        ax.legend(loc="lower right", fontsize=7.5)
        _style_ax(ax)

    fig.suptitle("Sensitivity & Stability Analysis (Credibility Protocol §4B)", fontsize=11.5, fontweight="bold")
    fig.text(0.01, 0.01, LABEL, fontsize=7.5, color="#9e2a2b")
    fig.tight_layout(rect=[0, 0.03, 1, 0.95])
    fig.savefig(outdir / "04_sensitivity_analysis.png", dpi=170)
    plt.close(fig)


def plot_feature_importance_and_residuals(
    xgb_model: xgb.XGBRegressor, test_df: pd.DataFrame, test_pred: np.ndarray, outdir: Path
) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12.2, 4.9))

    # Left: Top 12 features by gain
    imp = pd.Series(xgb_model.feature_importances_, index=FEATURE_COLS).sort_values(ascending=True).tail(12)
    ax = axes[0]
    ax.barh(imp.index, imp.values, color="#2a9d8f")
    ax.set_xlabel("Relative Feature Importance (Gain)")
    ax.set_title("A. Top 12 Features in Tuned XGBoost")
    _style_ax(ax)

    # Right: Held-out test Observed vs Predicted ΔCO2
    y_te = test_df["delta_co2_tonnes"].to_numpy()
    ax = axes[1]
    ax.scatter(y_te, test_pred, s=7, alpha=0.3, color="#1f4e78", label="Held-out 30-min intervals")
    lims = [min(y_te.min(), test_pred.min()), max(y_te.max(), test_pred.max())]
    ax.plot(lims, lims, color="#c8553d", lw=1.6, linestyle="--", label="45° perfect fit")
    m = metrics(y_te, test_pred)
    ax.set_xlabel("Observed ΔCO₂ (tonnes / 30 min)")
    ax.set_ylabel("Predicted ΔCO₂ (tonnes / 30 min)")
    ax.set_title(f"B. Held-Out Test Fit (RMSE={m['rmse']:.1f}, MAE={m['mae']:.1f}, R²={m['r2']:.3f})")
    ax.legend(fontsize=8)
    _style_ax(ax)

    fig.suptitle("Tuned XGBoost Diagnostics: Feature Importance & Held-Out Chronological Fit", fontsize=11, fontweight="bold")
    fig.text(0.01, 0.01, LABEL, fontsize=7.5, color="#9e2a2b")
    fig.tight_layout(rect=[0, 0.03, 1, 0.94])
    fig.savefig(outdir / "05_feature_importance_and_residuals.png", dpi=170)
    plt.close(fig)


def main() -> None:
    if not DATA_PATH.exists():
        raise SystemExit(f"Missing {DATA_PATH}. Run fetch_caiso_half_hourly.py first.")

    OUTDIR.mkdir(parents=True, exist_ok=True)
    raw_df = pd.read_csv(DATA_PATH, parse_dates=["timestamp"])
    df = build_features(raw_df, co2_col="caiso_co2_total_tonnes", perturb_col="demand_mwh")

    split_idx = int(len(df) * 0.75)
    dev_df = df.iloc[:split_idx].copy().reset_index(drop=True)
    test_df = df.iloc[split_idx:].copy().reset_index(drop=True)

    print(f"Dataset ready: {len(df)} exact 30-min intervals after lag warmup & gap filtering")
    print(f"  Dev  (Train+CV): {dev_df['timestamp'].iloc[0]} -> {dev_df['timestamp'].iloc[-1]} (n={len(dev_df)})")
    print(f"  Test (Held-out): {test_df['timestamp'].iloc[0]} -> {test_df['timestamp'].iloc[-1]} (n={len(test_df)})")

    print("Tuning regularized XGBoost on 5-fold chronological TimeSeriesSplit CV...")
    best_xgb_params, tuning_grid = tune_xgboost_tscv(dev_df, n_splits=5)
    print(f"  Best XGBoost params: {best_xgb_params}")

    print("Evaluating all 12 baselines & models on 5-fold TimeSeriesSplit CV and held-out test...")
    comp_df, cv_df, artifacts = evaluate_all_models(dev_df, test_df, best_xgb_params, n_splits=5)

    print("Computing 48-slot diurnal MEF profile and multi-dimensional sensitivity analysis...")
    slot_df = build_slot_profile(
        dev_df, test_df, artifacts["ols_s_full"], artifacts["xgb_tuned_full"], artifacts["cm_full"]
    )
    sens_df = run_sensitivity_analysis(
        raw_df, dev_df, test_df, artifacts["xgb_tuned_full"], best_xgb_params
    )

    # Save tables
    comp_df.to_csv(OUTDIR / "model_comparison.csv", index=False)
    cv_df.to_csv(OUTDIR / "cv_fold_results.csv", index=False)
    slot_df.to_csv(OUTDIR / "slot_mef_profile.csv", index=False)
    sens_df.to_csv(OUTDIR / "sensitivity_analysis.csv", index=False)

    # Save figures
    plot_model_benchmark(comp_df, OUTDIR)
    plot_overfitting_and_cv(comp_df, artifacts["shuffled_kfold_diagnostic"], OUTDIR)
    plot_diurnal_mef(slot_df, artifacts["ols_g_full"], artifacts["cm_full"], OUTDIR)
    plot_sensitivity(sens_df, OUTDIR)
    plot_feature_importance_and_residuals(
        artifacts["xgb_tuned_full"], test_df, artifacts["test_preds"]["XGBoost (Tuned Regularized)"], OUTDIR
    )

    # Implied MEF summary
    test_mef_xgb = xgb_implied_mef(artifacts["xgb_tuned_full"], test_df, delta_mwh=100.0)
    summary = {
        "disclaimer": LABEL,
        "jamali_mef_claim_allowed": False,
        "dataset": {
            "source": "CAISO Today's Outlook 5-min CSVs aggregated to 30-min intervals (H1 2024)",
            "n_valid_intervals": int(len(df)),
            "dev_start": str(dev_df["timestamp"].iloc[0]),
            "dev_end": str(dev_df["timestamp"].iloc[-1]),
            "n_dev": int(len(dev_df)),
            "test_start": str(test_df["timestamp"].iloc[0]),
            "test_end": str(test_df["timestamp"].iloc[-1]),
            "n_test": int(len(test_df)),
            "n_features": len(FEATURE_COLS),
            "features": FEATURE_COLS,
        },
        "static_benchmarks_train": artifacts["cm_full"],
        "global_ols_mef_train": artifacts["ols_g_full"],
        "xgb_implied_mef_test_delta100": {
            "mean_tco2_per_mwh": float(np.mean(test_mef_xgb)),
            "median_tco2_per_mwh": float(np.median(test_mef_xgb)),
            "q25_tco2_per_mwh": float(np.percentile(test_mef_xgb, 25)),
            "q75_tco2_per_mwh": float(np.percentile(test_mef_xgb, 75)),
            "std_tco2_per_mwh": float(np.std(test_mef_xgb)),
        },
        "best_xgb_params": best_xgb_params,
        "tuning_grid_results": tuning_grid,
        "shuffled_vs_chronological_diagnostic": artifacts["shuffled_kfold_diagnostic"],
        "model_comparison": comp_df.to_dict(orient="records"),
    }
    (OUTDIR / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    (OUTDIR / "NOT_JAMALI_MEF.txt").write_text(
        LABEL + "\n"
        "This directory contains a public U.S. (CAISO) 30-minute methodological pilot.\n"
        "It demonstrates chronological TimeSeriesSplit CV, baseline benchmarking, XGBoost\n"
        "regularization/overfitting controls, marginal-response extraction, and sensitivity\n"
        "analysis. Do NOT report these values as a Jamali MEF or official policy factor.\n",
        encoding="utf-8",
    )

    print("\n=== MODEL COMPARISON (5-Fold Chronological CV & Held-Out Test) ===")
    print(
        comp_df[
            ["model", "train_rmse", "cv_rmse_mean", "test_rmse", "test_mae", "test_r2", "generalization_ratio_test_over_train"]
        ].to_string(index=False, float_format=lambda x: f"{x:.3f}")
    )
    print("\n=== IMPLIED MEF SUMMARY (tCO2 / MWh) ===")
    print(f"  Static AEF (train):        {artifacts['cm_full']['aef_train_tco2_per_mwh']:.3f}")
    print(f"  Static CM 50/50 Proxy:     {artifacts['cm_full']['cm_5050_proxy_tco2_per_mwh']:.3f}")
    print(f"  Global OLS beta (train):   {artifacts['ols_g_full']['beta']:.3f} (SE {artifacts['ols_g_full']['se_beta']:.4f})")
    print(f"  Tuned XGB Implied MEF:     mean={np.mean(test_mef_xgb):.3f}, median={np.median(test_mef_xgb):.3f}, IQR=[{np.percentile(test_mef_xgb, 25):.3f}, {np.percentile(test_mef_xgb, 75):.3f}]")
    print(f"\nSaved all outputs and 5 figures to: {OUTDIR}")


if __name__ == "__main__":
    main()
