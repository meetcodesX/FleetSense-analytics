"""DuckDB-over-Parquet feature engineering pipeline for 168h zone-level demand forecasting."""

from __future__ import annotations

from pathlib import Path

import duckdb
import polars as pl

US_HOLIDAYS_2024: tuple[str, ...] = (
    "2024-01-01",  # New Year's Day
    "2024-01-15",  # MLK Jr. Day
    "2024-02-19",  # Presidents' Day
    "2024-05-27",  # Memorial Day
    "2024-06-19",  # Juneteenth
    "2024-07-04",  # Independence Day
    "2024-09-02",  # Labor Day
    "2024-10-14",  # Columbus Day
    "2024-11-11",  # Veterans Day
    "2024-11-28",  # Thanksgiving
    "2024-12-25",  # Christmas Day
)


def add_calendar_and_holiday_features(df: pl.DataFrame) -> pl.DataFrame:
    """Add calendar, Day/Night shift, and 2024 public-holiday flags."""
    holiday_dates = pl.Series("d", list(US_HOLIDAYS_2024)).str.to_date()
    return df.with_columns(
        pl.col("pickup_hour").dt.hour().alias("hour_of_day"),
        pl.col("pickup_hour").dt.weekday().alias("day_of_week"),
        (pl.col("pickup_hour").dt.weekday() >= 6).cast(pl.Int8).alias("is_weekend"),
        pl.col("pickup_hour").dt.month().alias("month"),
        ((pl.col("pickup_hour").dt.hour() >= 22) | (pl.col("pickup_hour").dt.hour() < 6))
        .cast(pl.Int8)
        .alias("is_night_shift"),
        pl.col("pickup_hour")
        .dt.date()
        .is_in(holiday_dates)
        .cast(pl.Int8)
        .alias("is_public_holiday"),
    )


def build_features_from_parquet(
    clean_parquet_path: Path,
    output_parquet_path: Path,
) -> pl.DataFrame:
    """Build lag, rolling, calendar, and holiday features directly via DuckDB over Parquet."""
    holiday_sql = ", ".join(f"DATE '{d}'" for d in US_HOLIDAYS_2024)
    src = clean_parquet_path.as_posix()

    query = f"""
    WITH ordered AS (
        SELECT
            PULocationID,
            CAST(pickup_hour AS TIMESTAMP) AS pickup_hour,
            CAST(trip_count AS DOUBLE) AS trip_count
        FROM read_parquet('{src}')
    )
    SELECT
        PULocationID,
        pickup_hour,
        trip_count,
        EXTRACT(HOUR FROM pickup_hour)::INT AS hour_of_day,
        EXTRACT(ISODOW FROM pickup_hour)::INT AS day_of_week,
        CASE WHEN EXTRACT(ISODOW FROM pickup_hour) >= 6 THEN 1 ELSE 0 END AS is_weekend,
        EXTRACT(MONTH FROM pickup_hour)::INT AS month,
        CASE WHEN EXTRACT(HOUR FROM pickup_hour) >= 22
               OR EXTRACT(HOUR FROM pickup_hour) < 6 THEN 1 ELSE 0 END AS is_night_shift,
        CASE WHEN CAST(pickup_hour AS DATE) IN ({holiday_sql}) THEN 1 ELSE 0 END AS is_public_holiday,
        -- Leakage-free lags for 168h (7-day) forecast horizon
        LAG(trip_count, 168) OVER w AS lag_168h,
        LAG(trip_count, 336) OVER w AS lag_336h,
        -- Leakage-free rolling stats ending strictly at t - 168h
        AVG(trip_count) OVER (
            PARTITION BY PULocationID ORDER BY pickup_hour
            ROWS BETWEEN 191 PRECEDING AND 168 PRECEDING
        ) AS rolling_mean_24h,
        STDDEV_SAMP(trip_count) OVER (
            PARTITION BY PULocationID ORDER BY pickup_hour
            ROWS BETWEEN 191 PRECEDING AND 168 PRECEDING
        ) AS rolling_std_24h,
        AVG(trip_count) OVER (
            PARTITION BY PULocationID ORDER BY pickup_hour
            ROWS BETWEEN 335 PRECEDING AND 168 PRECEDING
        ) AS rolling_mean_168h
    FROM ordered
    WINDOW w AS (PARTITION BY PULocationID ORDER BY pickup_hour)
    ORDER BY PULocationID, pickup_hour
    """

    output_parquet_path.parent.mkdir(parents=True, exist_ok=True)
    dst = output_parquet_path.as_posix()

    con = duckdb.connect()
    try:
        con.execute(f"COPY ({query}) TO '{dst}' (FORMAT PARQUET)")
    finally:
        con.close()

    return pl.read_parquet(output_parquet_path)


def assert_no_future_leakage(features_df: pl.DataFrame) -> None:
    """Confirm no lag/rolling feature matches future rows (sanity check against shift direction)."""
    sample = (
        features_df.sort(["PULocationID", "pickup_hour"])
        .with_columns(pl.col("trip_count").shift(-168).over("PULocationID").alias("future_168h"))
        .drop_nulls(subset=["lag_168h", "future_168h"])
    )
    if sample.height == 0:
        return
    # Confirm lag_168h equals t-168h rather than t+168h
    past_check = (
        features_df.sort(["PULocationID", "pickup_hour"])
        .with_columns(pl.col("trip_count").shift(168).over("PULocationID").alias("past_168h"))
        .drop_nulls(subset=["lag_168h", "past_168h"])
    )
    max_past_diff = (
        (past_check["lag_168h"] - past_check["past_168h"]).abs().max()
        if past_check.height > 0
        else 0.0
    )
    assert max_past_diff == 0.0, f"Leakage check failed: lag_168h mismatch ({max_past_diff})"
