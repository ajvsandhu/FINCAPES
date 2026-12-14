#!/usr/bin/env python3
"""Fetch official CAISO 5-minute Today's Outlook CSVs and aggregate to 30-minute intervals.

PUBLIC NON-JAMALI METHOD DEMONSTRATION ONLY.
Source: California ISO (CAISO) Today's Outlook historical 5-minute CSVs
        (https://www.caiso.com/outlook/history/YYYYMMDD/{demand,fuelsource,co2}.csv)
Window: 2024-01-01 to 2024-06-30 (matches the H1 2024 EIA-930 hourly demo window).

Do not report any outputs from this dataset as a Jamali MEF or official policy factor.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import io
import json
import socket
from datetime import date, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

HERE = Path(__file__).resolve().parents[1]
OUT_DIR = HERE / "data" / "public_demo"
OUT_CSV = OUT_DIR / "caiso_2024H1_half_hourly.csv"
OUT_META = OUT_DIR / "caiso_2024H1_half_hourly_meta.json"

# Transparent fuel emission intensities (tCO2 / MWh) for constructed CO2 series.
# Imports use the California CARB unspecified import default (~0.428 tCO2/MWh).
BASE_FACTORS = {
    "coal": 1.00,
    "natural_gas": 0.42,
    "imports": 0.428,
    "biogas": 0.45,
    "biomass": 0.40,
    "geothermal": 0.01,
    "other": 0.05,
}


def resolve_caiso_ip_if_needed() -> Optional[str]:
    """Return an IPv4 address via DNS-over-HTTPS if local DNS cannot resolve www.caiso.com."""
    try:
        socket.getaddrinfo("www.caiso.com", 443)
        return None
    except socket.gaierror:
        pass

    r = requests.get(
        "https://dns.google/resolve",
        params={"name": "www.caiso.com", "type": "A"},
        timeout=10,
    )
    r.raise_for_status()
    data = r.json()
    for ans in data.get("Answer", []):
        if ans.get("type") == 1 and ans.get("data"):
            return str(ans["data"])
    raise RuntimeError("Could not resolve www.caiso.com via system DNS or dns.google")


def install_dns_override(host: str, ip: str) -> None:
    """Monkey-patch socket.getaddrinfo for a single host when local DNS fails."""
    orig_getaddrinfo = socket.getaddrinfo

    def _patched(h, port, *args, **kwargs):
        if h == host:
            return orig_getaddrinfo(ip, port, *args, **kwargs)
        return orig_getaddrinfo(h, port, *args, **kwargs)

    socket.getaddrinfo = _patched  # type: ignore[assignment]


def build_session() -> requests.Session:
    session = requests.Session()
    retries = Retry(total=3, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504])
    adapter = HTTPAdapter(max_retries=retries, pool_connections=16, pool_maxsize=16)
    session.mount("https://", adapter)
    session.headers.update({"User-Agent": "Mozilla/5.0 (FINCAPES-MEF-Research)"})
    return session


def _clean_time_index(df: pd.DataFrame, day_str: str) -> pd.DataFrame:
    df = df.copy()
    df.columns = [c.strip() for c in df.columns]
    if "Time" not in df.columns:
        return pd.DataFrame()
    t = df["Time"].astype(str).str.strip()
    # Keep valid HH:MM rows (drop 24:00 or blank footer rows)
    valid = t.str.match(r"^\d{2}:\d{2}$") & (t != "24:00")
    df = df.loc[valid].copy()
    if df.empty:
        return pd.DataFrame()
    df["timestamp"] = pd.to_datetime(day_str + " " + t.loc[valid], format="%Y%m%d %H:%M")
    for col in df.columns:
        if col not in ("Time", "timestamp"):
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.drop(columns=["Time"]).drop_duplicates("timestamp").set_index("timestamp")


def fetch_one_day(
    session: requests.Session, d: date
) -> Tuple[str, Optional[pd.DataFrame], Optional[str]]:
    day_str = d.strftime("%Y%m%d")
    base = f"https://www.caiso.com/outlook/history/{day_str}"
    frames: Dict[str, pd.DataFrame] = {}

    for name in ("demand", "fuelsource", "co2"):
        url = f"{base}/{name}.csv"
        try:
            resp = session.get(url, timeout=15)
            if resp.status_code != 200 or "Time," not in resp.text[:200]:
                return day_str, None, f"{name}: HTTP {resp.status_code}"
            raw = pd.read_csv(io.StringIO(resp.text))
            cleaned = _clean_time_index(raw, day_str)
            if cleaned.empty:
                return day_str, None, f"{name}: empty after cleaning"
            frames[name] = cleaned
        except Exception as exc:
            return day_str, None, f"{name}: {exc}"

    merged = frames["demand"].join(frames["fuelsource"], how="inner").join(frames["co2"], how="inner")
    if merged.empty:
        return day_str, None, "empty after inner join"

    # Aggregate 5-minute power (MW) and CO2 rate (tCO2/h) to 30-minute energy (MWh) and tonnes CO2.
    # Each 30-minute interval is 0.5 hours: MWh = mean(MW) * 0.5, tCO2 = mean(tCO2/h) * 0.5.
    counts = merged["Current demand"].resample("30min").count()
    means = merged.resample("30min").mean(numeric_only=True)
    # Require at least 4 of 6 five-minute observations per 30-minute slot
    means = means.loc[counts >= 4].copy()
    if means.empty:
        return day_str, None, "no complete 30-min slots"

    def col(name: str) -> pd.Series:
        return means[name].fillna(0.0) if name in means.columns else pd.Series(0.0, index=means.index)

    out = pd.DataFrame(index=means.index)
    out["demand_mwh"] = col("Current demand") * 0.5
    out["day_ahead_forecast_mwh"] = col("Day ahead forecast") * 0.5
    out["gen_solar_mwh"] = col("Solar").clip(lower=0.0) * 0.5
    out["gen_wind_mwh"] = col("Wind").clip(lower=0.0) * 0.5
    out["gen_geo_mwh"] = col("Geothermal").clip(lower=0.0) * 0.5
    out["gen_biomass_mwh"] = col("Biomass").clip(lower=0.0) * 0.5
    out["gen_biogas_mwh"] = col("Biogas").clip(lower=0.0) * 0.5
    out["gen_hydro_mwh"] = (col("Small hydro") + col("Large Hydro")) * 0.5
    out["gen_coal_mwh"] = col("Coal").clip(lower=0.0) * 0.5
    out["gen_nuclear_mwh"] = col("Nuclear").clip(lower=0.0) * 0.5
    out["gen_gas_mwh"] = col("Natural Gas").clip(lower=0.0) * 0.5
    out["gen_batteries_mwh"] = col("Batteries") * 0.5
    out["gen_imports_mwh"] = col("Imports") * 0.5
    out["gen_other_mwh"] = col("Other").clip(lower=0.0) * 0.5

    # CAISO-reported 5-min CO2 rates (tCO2/h) integrated over 0.5 h -> tCO2
    out["caiso_co2_gas_tonnes"] = col("Natural Gas CO2") * 0.5
    out["caiso_co2_coal_tonnes"] = col("Coal CO2") * 0.5
    out["caiso_co2_imports_tonnes"] = col("Imports CO2") * 0.5
    out["caiso_co2_bio_tonnes"] = (col("Biogas CO2") + col("Biomass CO2")) * 0.5
    out["caiso_co2_geo_tonnes"] = col("Geothermal CO2") * 0.5
    out["caiso_co2_total_tonnes"] = (
        out["caiso_co2_gas_tonnes"]
        + out["caiso_co2_coal_tonnes"]
        + out["caiso_co2_imports_tonnes"]
        + out["caiso_co2_bio_tonnes"]
        + out["caiso_co2_geo_tonnes"]
    )
    out["caiso_co2_in_ba_tonnes"] = out["caiso_co2_total_tonnes"] - out["caiso_co2_imports_tonnes"]

    # Transparent fuel-factor constructed CO2 (mirrors pilot_m1 methodology)
    out["constructed_co2_tonnes"] = (
        out["gen_coal_mwh"] * BASE_FACTORS["coal"]
        + out["gen_gas_mwh"] * BASE_FACTORS["natural_gas"]
        + out["gen_imports_mwh"].clip(lower=0.0) * BASE_FACTORS["imports"]
        + out["gen_biogas_mwh"] * BASE_FACTORS["biogas"]
        + out["gen_biomass_mwh"] * BASE_FACTORS["biomass"]
        + out["gen_geo_mwh"] * BASE_FACTORS["geothermal"]
        + out["gen_other_mwh"] * BASE_FACTORS["other"]
    )
    out["constructed_co2_in_ba_tonnes"] = (
        out["constructed_co2_tonnes"]
        - out["gen_imports_mwh"].clip(lower=0.0) * BASE_FACTORS["imports"]
    )

    out["net_demand_mwh"] = out["demand_mwh"] - out["gen_solar_mwh"] - out["gen_wind_mwh"]
    out["fossil_gen_mwh"] = out["gen_coal_mwh"] + out["gen_gas_mwh"]
    out = out.reset_index()
    return day_str, out, None


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--start", default="2024-01-01")
    p.add_argument("--end", default="2024-06-30")
    p.add_argument("--workers", type=int, default=12)
    p.add_argument("--out", type=Path, default=OUT_CSV)
    return p.parse_args()


def main() -> None:
    args = parse_args()
    ip = resolve_caiso_ip_if_needed()
    if ip:
        print(f"Using DNS-over-HTTPS fallback for www.caiso.com -> {ip}")
        install_dns_override("www.caiso.com", ip)

    start_d = date.fromisoformat(args.start)
    end_d = date.fromisoformat(args.end)
    days: List[date] = []
    cur = start_d
    while cur <= end_d:
        days.append(cur)
        cur += timedelta(days=1)

    print(f"Fetching {len(days)} days of CAISO 5-minute data ({start_d} to {end_d})...")
    session = build_session()
    dfs: List[pd.DataFrame] = []
    failures: List[Tuple[str, str]] = []

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures = [pool.submit(fetch_one_day, session, d) for d in days]
        for fut in concurrent.futures.as_completed(futures):
            day_str, df_day, err = fut.result()
            if df_day is not None:
                dfs.append(df_day)
            else:
                failures.append((day_str, err or "unknown"))

    if not dfs:
        raise SystemExit("Failed to fetch any CAISO days.")

    full = (
        pd.concat(dfs, ignore_index=True)
        .sort_values("timestamp")
        .drop_duplicates("timestamp")
        .reset_index(drop=True)
    )
    # Remove any invalid demand intervals
    full = full[full["demand_mwh"] > 0].reset_index(drop=True)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    full.to_csv(args.out, index=False)

    meta = {
        "disclaimer": "PUBLIC NON-JAMALI METHOD DEMONSTRATION ONLY — NOT A JAMALI MEF",
        "source": "CAISO Today's Outlook historical 5-minute CSVs (demand, fuelsource, co2)",
        "aggregation": "5-minute MW and tCO2/h averaged per 30-minute slot and multiplied by 0.5 h",
        "start_date": args.start,
        "end_date": args.end,
        "days_requested": len(days),
        "days_succeeded": len(dfs),
        "days_failed": len(failures),
        "failed_days": sorted(failures),
        "n_half_hourly_intervals": int(len(full)),
        "base_emission_factors_tco2_per_mwh": BASE_FACTORS,
        "first_timestamp": str(full["timestamp"].iloc[0]),
        "last_timestamp": str(full["timestamp"].iloc[-1]),
    }
    OUT_META.write_text(json.dumps(meta, indent=2), encoding="utf-8")

    print(f"Wrote {args.out} ({len(full)} half-hourly intervals from {len(dfs)}/{len(days)} days)")
    if failures:
        print(f"Failed days ({len(failures)}): {failures[:5]}")


if __name__ == "__main__":
    main()
