"""Seasonal-naive (t - 168h) rolling-origin baseline evaluator with MLflow tracking."""

from __future__ import annotations

import math
from pathlib import Path

import mlflow
import polars as pl


def compute_metrics(y_true: list[float], y_pred: list[float]) -> dict[str, float]:
    """Compute MAE, RMSE, and WAPE for a forecast fold."""
    n = len(y_true)
    if n == 0:
        return {"mae": 0.0, "rmse": 0.0, "wape": 0.0}
    abs_err = [abs(t - p) for t, p in zip(y_true, y_pred, strict=True)]
    sq_err = [(t - p) ** 2 for t, p in zip(y_true, y_pred, strict=True)]
    denom = sum(abs(t) for t in y_true)
    return {
        "mae": sum(abs_err) / n,
        "rmse": math.sqrt(sum(sq_err) / n),
        "wape": (sum(abs_err) / denom) * 100.0 if denom > 0 else 0.0,
    }


def evaluate_seasonal_naive_rolling(
    features_parquet_path: Path,
    fold_starts: list[str] | None = None,
    experiment_name: str = "FleetSense_Month2_Baseline",
) -> dict[str, float]:
    """Score seasonal-naive (lag_168h) on 7-day rolling-origin folds and log 1 MLflow run."""
    df = pl.read_parquet(features_parquet_path).drop_nulls(subset=["lag_168h", "trip_count"])

    if fold_starts is None:
        fold_starts = [
            "2024-11-04",
            "2024-11-11",
            "2024-11-18",
            "2024-11-25",
            "2024-12-02",
            "2024-12-09",
            "2024-12-16",
        ]

    mlflow.set_experiment(experiment_name)
    fold_results: list[dict[str, float]] = []

    with mlflow.start_run(run_name="seasonal_naive_lag168h"):
        mlflow.log_param("model", "seasonal_naive")
        mlflow.log_param("lag_hours", 168)
        mlflow.log_param("horizon_hours", 168)
        mlflow.log_param("num_folds", len(fold_starts))

        for idx, start_str in enumerate(fold_starts, start=1):
            start_dt = pl.lit(start_str).str.to_datetime("%Y-%m-%d")
            end_dt = start_dt + pl.duration(days=7)
            fold = df.filter((pl.col("pickup_hour") >= start_dt) & (pl.col("pickup_hour") < end_dt))
            if fold.height == 0:
                continue

            metrics = compute_metrics(
                fold["trip_count"].to_list(),
                fold["lag_168h"].to_list(),
            )
            fold_results.append(metrics)
            mlflow.log_metric("fold_mae", metrics["mae"], step=idx)
            mlflow.log_metric("fold_rmse", metrics["rmse"], step=idx)
            mlflow.log_metric("fold_wape", metrics["wape"], step=idx)

        avg = {
            "mean_mae": sum(r["mae"] for r in fold_results) / max(len(fold_results), 1),
            "mean_rmse": sum(r["rmse"] for r in fold_results) / max(len(fold_results), 1),
            "mean_wape": sum(r["wape"] for r in fold_results) / max(len(fold_results), 1),
        }
        mlflow.log_metrics(avg)

    return avg
