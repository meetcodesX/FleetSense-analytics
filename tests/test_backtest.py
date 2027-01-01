"""Tests for Week 3 segmented error breakdown and Top-10 4-hour shift ranking check."""

from __future__ import annotations

from datetime import datetime

import polars as pl

from fleetsense.train_backtest import compute_segmented_errors, evaluate_top10_shift_ranking


def test_evaluate_top10_shift_ranking_perfect_match() -> None:
    rows = [
        {
            "pickup_hour": datetime(2024, 11, 11, 20),
            "shift_4h_start": 20,
            "PULocationID": z,
            "trip_count": float(z * 10),
            "pred_lightgbm": float(z * 10),
        }
        for z in range(1, 15)
    ]
    overlap = evaluate_top10_shift_ranking(pl.DataFrame(rows), "pred_lightgbm", k=10)
    assert overlap == 1.0


def test_compute_segmented_errors_detects_losing_segment() -> None:
    df = pl.DataFrame(
        {
            "zone_group": ["Low Volume", "Low Volume", "High Volume", "High Volume"],
            "hour_band": ["Night (22-05)", "Night (22-05)", "Morning (06-10)", "Morning (06-10)"],
            "trip_count": [10.0, 12.0, 100.0, 110.0],
            "pred_seasonal_naive": [10.0, 12.0, 80.0, 90.0],
            "pred_lightgbm": [25.0, 25.0, 98.0, 108.0],  # Loses on Low Volume / Night
        }
    )
    _, losing = compute_segmented_errors(df, ["pred_lightgbm"])
    losing_names = {entry["segment"] for entry in losing}
    assert "zone_group=Low Volume" in losing_names
    assert "hour_band=Night (22-05)" in losing_names
