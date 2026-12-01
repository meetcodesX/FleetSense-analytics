"""Automated KPI reconciliation check comparing exported marts to audit logs."""

from __future__ import annotations

import json
import math
from pathlib import Path

import polars as pl


def verify_marts_exist(marts_dir: Path) -> list[Path]:
    """Ensure pre-aggregated Parquet marts exist and are non-empty."""
    mart_files = sorted(marts_dir.glob("*.parquet"))
    if not mart_files:
        raise FileNotFoundError(f"No Parquet marts found in {marts_dir}")

    for mart_path in mart_files:
        df = pl.read_parquet(mart_path)
        if df.height == 0:
            raise ValueError(f"Mart {mart_path.name} is empty (0 rows)")
        print(f"[OK] Mart {mart_path.name}: {df.height:,} rows x {df.width} cols")

    return mart_files


def verify_audit_reconciliation(run_log_path: Path) -> int:
    """Verify rows_in == rows_loaded + rows_quarantined across all run_log entries."""
    if not run_log_path.exists():
        print(f"[WARN] Audit log not found at {run_log_path}, skipping log check.")
        return 0

    total_loaded = 0
    entries_checked = 0

    for raw_line in run_log_path.read_text(encoding="utf-8").splitlines():
        if not raw_line.strip():
            continue
        entry = json.loads(raw_line)
        if {"rows_in", "rows_loaded", "rows_quarantined"}.issubset(entry):
            rows_in = int(entry["rows_in"])
            rows_loaded = int(entry["rows_loaded"])
            rows_quarantined = int(entry["rows_quarantined"])

            if rows_in != rows_loaded + rows_quarantined:
                raise AssertionError(
                    f"Reconciliation mismatch: {rows_in} != {rows_loaded} + {rows_quarantined}"
                )
            total_loaded += rows_loaded
            entries_checked += 1

    print(
        f"[OK] Audit log verified ({entries_checked} entries, "
        f"{total_loaded:,} clean rows accounted for)"
    )
    return total_loaded


def verify_cross_mart_kpis(marts_dir: Path) -> None:
    """Reconcile trip counts and CR-1 clean revenue across zone and shift marts."""
    zone_marts = list(marts_dir.glob("*zone*.parquet"))
    shift_marts = list(marts_dir.glob("*shift*.parquet"))

    if not zone_marts or not shift_marts:
        print("[INFO] Skipping cross-mart comparison (zone/shift marts not paired).")
        return

    zone_df = pl.read_parquet(zone_marts[0])
    shift_df = pl.read_parquet(shift_marts[0])

    trip_cols = [
        c for c in ("total_trips", "trip_count") if c in zone_df.columns and c in shift_df.columns
    ]
    rev_cols = [
        c
        for c in ("total_clean_revenue", "clean_revenue")
        if c in zone_df.columns and c in shift_df.columns
    ]

    if trip_cols:
        col = trip_cols[0]
        zone_trips = int(zone_df[col].sum())
        shift_trips = int(shift_df[col].sum())
        if zone_trips != shift_trips:
            raise AssertionError(
                f"Trip count drift between zone mart ({zone_trips:,}) "
                f"and shift mart ({shift_trips:,})"
            )
        print(f"[OK] Cross-mart trip total reconciled: {zone_trips:,} trips")

    if rev_cols:
        col = rev_cols[0]
        zone_rev = float(zone_df[col].sum())
        shift_rev = float(shift_df[col].sum())
        if not math.isclose(zone_rev, shift_rev, rel_tol=1e-6):
            raise AssertionError(
                f"CR-1 revenue drift between zone mart (${zone_rev:,.2f}) "
                f"and shift mart (${shift_rev:,.2f})"
            )
        print(f"[OK] Cross-mart CR-1 clean revenue reconciled: ${zone_rev:,.2f}")


def verify_kpis(
    marts_dir: Path = Path("data/marts"),
    run_log_path: Path = Path("data/quality_reports/run_log.jsonl"),
) -> None:
    """Run all FleetSense KPI and data-lineage checks."""
    verify_marts_exist(marts_dir)
    verify_audit_reconciliation(run_log_path)
    verify_cross_mart_kpis(marts_dir)
    print("[SUCCESS] All FleetSense KPI reconciliation checks passed.")


if __name__ == "__main__":
    verify_kpis()
