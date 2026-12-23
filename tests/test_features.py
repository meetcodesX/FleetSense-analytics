"""Unit tests for Week 2 DQ checks, feature engineering, leakage prevention, and baseline."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

import polars as pl
import pytest

from fleetsense.baseline import compute_metrics
from fleetsense.dq_checks import run_pre_feature_dq
from fleetsense.features import (
    add_calendar_and_holiday_features,
    assert_no_future_leakage,
    build_features_from_parquet,
)


def _make_synthetic_demand(hours: int = 400) -> pl.DataFrame:
    base = datetime(2024, 1, 1, 0, 0, 0)
    rows = [
        {
            "PULocationID": 132,
            "pickup_hour": base + timedelta(hours=h),
            "trip_count": float(10 + h),  # Strictly increasing so any future leak is obvious
        }
        for h in range(hours)
    ]
    return pl.DataFrame(rows)


def test_add_calendar_and_holiday_features() -> None:
    df = _make_synthetic_demand(hours=48)
    out = add_calendar_and_holiday_features(df)
    assert {
        "hour_of_day",
        "day_of_week",
        "is_weekend",
        "month",
        "is_night_shift",
        "is_public_holiday",
    }.issubset(set(out.columns))
    # 2024-01-01 00:00 is New Year's Day (holiday=1) and Night Shift (1)
    first = out.row(0, named=True)
    assert first["is_public_holiday"] == 1
    assert first["is_night_shift"] == 1
    # 2024-01-02 12:00 is not a holiday and is Day Shift (0)
    noon_day2 = out.row(36, named=True)
    assert noon_day2["is_public_holiday"] == 0
    assert noon_day2["is_night_shift"] == 0


def test_build_features_and_no_future_leakage(tmp_path: Path) -> None:
    src = tmp_path / "clean.parquet"
    dst = tmp_path / "features.parquet"
    _make_synthetic_demand(hours=400).write_parquet(src)

    feats = build_features_from_parquet(src, dst)
    assert dst.exists()
    assert feats.height == 400

    # At hour h=200 (trip_count=210), lag_168h must equal hour h=32 (trip_count=42), never future
    row_200 = feats.row(200, named=True)
    assert row_200["lag_168h"] == 42.0
    assert row_200["rolling_mean_24h"] < row_200["trip_count"]
    assert_no_future_leakage(feats)


def test_pre_feature_dq_quarantine_and_client_rule(tmp_path: Path) -> None:
    src = tmp_path / "raw_demand.parquet"
    df = pl.DataFrame(
        {
            "PULocationID": [132, 132, 999, None],
            "pickup_hour": [
                datetime(2024, 1, 1, 0),
                datetime(2024, 1, 1, 1),
                datetime(2024, 1, 1, 0),
                datetime(2024, 1, 1, 2),
            ],
            "trip_count": [50, -5, 10, 20],
        }
    )
    df.write_parquet(src)

    counts = run_pre_feature_dq(
        input_path=src,
        clean_out=tmp_path / "clean.parquet",
        quarantine_out=tmp_path / "quarantine.parquet",
        log_path=tmp_path / "dq_log.jsonl",
        excluded_report_out=tmp_path / "excluded.parquet",
        excluded_zones=[999],
    )
    assert counts["rows_in"] == 4
    assert counts["rows_quarantined"] == 2  # negative trip_count + null zone_id
    assert counts["rows_excluded_client"] == 1  # zone 999 client rule
    assert counts["rows_out"] == 1

    quarantined = pl.read_parquet(tmp_path / "quarantine.parquet")
    assert set(quarantined["quarantine_reason"].to_list()) == {
        "invalid_trip_count",
        "null_zone_id",
    }


def test_compute_metrics() -> None:
    res = compute_metrics([100.0, 200.0], [110.0, 190.0])
    assert res["mae"] == pytest.approx(10.0)
    assert res["rmse"] == pytest.approx(10.0)
    assert res["wape"] == pytest.approx((20.0 / 300.0) * 100.0)
