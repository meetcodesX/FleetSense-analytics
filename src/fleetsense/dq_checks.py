"""Pre-feature data quality checks, quarantine logging, and client exclusion reporting."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import polars as pl


def apply_client_exclusion(
    df: pl.DataFrame,
    excluded_zones: list[int] | None = None,
) -> tuple[pl.DataFrame, pl.DataFrame]:
    """Exclude company-booked pickup zones (if supplied) and report share per zone/month."""
    excluded_zones = excluded_zones or []
    work = df.with_columns(
        pl.col("pickup_hour").dt.strftime("%Y-%m").alias("year_month"),
        pl.col("PULocationID").is_in(excluded_zones).alias("is_client_excluded"),
    )

    report = (
        work.group_by(["year_month", "PULocationID"])
        .agg(
            pl.col("trip_count").sum().alias("total_trips"),
            pl.col("trip_count")
            .filter(pl.col("is_client_excluded"))
            .sum()
            .fill_null(0)
            .alias("excluded_trips"),
        )
        .with_columns(
            pl.when(pl.col("total_trips") > 0)
            .then((pl.col("excluded_trips") / pl.col("total_trips")) * 100.0)
            .otherwise(0.0)
            .round(4)
            .alias("excluded_share_pct")
        )
        .sort(["year_month", "PULocationID"])
    )

    kept = work.filter(~pl.col("is_client_excluded")).drop(["is_client_excluded", "year_month"])
    return kept, report


def run_pre_feature_dq(
    input_path: Path,
    clean_out: Path,
    quarantine_out: Path,
    log_path: Path,
    excluded_report_out: Path | None = None,
    excluded_zones: list[int] | None = None,
) -> dict[str, int]:
    """Run DQ rules before feature generation, quarantine failures with reasons, log counts."""
    raw = pl.read_parquet(input_path)
    rows_in = raw.height

    # Flag failing rows with an explicit quarantine reason
    flagged = raw.with_columns(
        pl.when(pl.col("PULocationID").is_null())
        .then(pl.lit("null_zone_id"))
        .when(pl.col("pickup_hour").is_null())
        .then(pl.lit("null_pickup_hour"))
        .when(pl.col("trip_count").is_null() | (pl.col("trip_count") < 0))
        .then(pl.lit("invalid_trip_count"))
        .otherwise(pl.lit(None))
        .alias("quarantine_reason")
    )

    # Deduplicate exact (PULocationID, pickup_hour) keys
    is_dup = flagged.select(["PULocationID", "pickup_hour"]).is_duplicated()
    flagged = flagged.with_columns(
        pl.when(pl.col("quarantine_reason").is_null() & is_dup)
        .then(pl.lit("duplicate_zone_hour"))
        .otherwise(pl.col("quarantine_reason"))
        .alias("quarantine_reason")
    )

    quarantined = flagged.filter(pl.col("quarantine_reason").is_not_null())
    valid = flagged.filter(pl.col("quarantine_reason").is_null()).drop("quarantine_reason")

    kept, excl_report = apply_client_exclusion(valid, excluded_zones=excluded_zones)

    for path in (clean_out, quarantine_out, log_path):
        path.parent.mkdir(parents=True, exist_ok=True)

    kept.write_parquet(clean_out)
    quarantined.write_parquet(quarantine_out)
    if excluded_report_out is not None:
        excluded_report_out.parent.mkdir(parents=True, exist_ok=True)
        excl_report.write_parquet(excluded_report_out)

    counts = {
        "rows_in": rows_in,
        "rows_valid": valid.height,
        "rows_excluded_client": valid.height - kept.height,
        "rows_out": kept.height,
        "rows_quarantined": quarantined.height,
    }
    entry = {
        "timestamp": datetime.now(UTC).isoformat(),
        "stage": "pre_feature_dq",
        "source_file": str(input_path),
        **counts,
        "reasons": (
            quarantined.group_by("quarantine_reason").len().to_dicts()
            if quarantined.height > 0
            else []
        ),
    }
    with log_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")

    assert counts["rows_valid"] + counts["rows_quarantined"] == rows_in, (
        "DQ row reconciliation failed!"
    )
    return counts
