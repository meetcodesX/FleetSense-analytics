"""Week 3: LightGBM & statsmodels training, rolling-origin backtesting, and MLflow logging."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import lightgbm as lgb
import mlflow
import mlflow.lightgbm
import mlflow.statsmodels
import numpy as np
import polars as pl
import statsmodels.api as sm

from fleetsense.baseline import compute_metrics

SEED = 42
FEATURE_COLS = [
    "hour_of_day",
    "day_of_week",
    "is_weekend",
    "month",
    "is_night_shift",
    "is_public_holiday",
    "lag_168h",
    "lag_336h",
    "rolling_mean_24h",
    "rolling_std_24h",
    "rolling_mean_168h",
]
TARGET_COL = "trip_count"


def add_segment_labels(df: pl.DataFrame) -> pl.DataFrame:
    """Attach hour-band and zone volume-tier labels for segmented error analysis."""
    zone_totals = (
        df.group_by("PULocationID")
        .agg(pl.col(TARGET_COL).mean().alias("zone_mean_trips"))
        .with_columns(
            pl.when(pl.col("zone_mean_trips") >= pl.col("zone_mean_trips").quantile(0.75))
            .then(pl.lit("High Volume"))
            .when(pl.col("zone_mean_trips") >= pl.col("zone_mean_trips").quantile(0.40))
            .then(pl.lit("Medium Volume"))
            .otherwise(pl.lit("Low Volume"))
            .alias("zone_group")
        )
        .select(["PULocationID", "zone_group"])
    )

    return df.join(zone_totals, on="PULocationID", how="left").with_columns(
        pl.when((pl.col("hour_of_day") >= 22) | (pl.col("hour_of_day") < 6))
        .then(pl.lit("Night (22-05)"))
        .when(pl.col("hour_of_day") < 11)
        .then(pl.lit("Morning (06-10)"))
        .when(pl.col("hour_of_day") < 16)
        .then(pl.lit("Midday (11-15)"))
        .otherwise(pl.lit("Evening (16-21)"))
        .alias("hour_band"),
        ((pl.col("hour_of_day") // 4) * 4).alias("shift_4h_start"),
    )


def evaluate_top10_shift_ranking(
    preds_df: pl.DataFrame,
    pred_col: str,
    target_col: str = TARGET_COL,
    k: int = 10,
) -> float:
    """Check rolling peak-hour rank: average Overlap@K for top-K zones per 4-hour shift."""
    grouped = (
        preds_df.with_columns(pl.col("pickup_hour").dt.date().alias("shift_date"))
        .group_by(["shift_date", "shift_4h_start", "PULocationID"])
        .agg(
            pl.col(target_col).sum().alias("actual_sum"),
            pl.col(pred_col).sum().alias("pred_sum"),
        )
    )

    overlaps: list[float] = []
    for _, grp in grouped.group_by(["shift_date", "shift_4h_start"]):
        actual_top = set(grp.sort("actual_sum", descending=True).head(k)["PULocationID"].to_list())
        pred_top = set(grp.sort("pred_sum", descending=True).head(k)["PULocationID"].to_list())
        if actual_top:
            overlaps.append(len(actual_top & pred_top) / k)

    return float(np.mean(overlaps)) if overlaps else 0.0


def compute_segmented_errors(
    preds_df: pl.DataFrame,
    model_cols: list[str],
    baseline_col: str = "pred_seasonal_naive",
) -> tuple[dict[str, dict[str, float]], list[dict[str, str | float]]]:
    """Compute error by zone_group and hour_band, and list segments losing to baseline."""
    segments: dict[str, dict[str, float]] = {}
    losing_segments: list[dict[str, str | float]] = []

    for dim in ("zone_group", "hour_band"):
        for seg_val in sorted(preds_df[dim].unique().to_list()):
            sub = preds_df.filter(pl.col(dim) == seg_val)
            base_m = compute_metrics(sub[TARGET_COL].to_list(), sub[baseline_col].to_list())
            key = f"{dim}={seg_val}"
            segments[key] = {"baseline_mae": base_m["mae"], "baseline_wape": base_m["wape"]}

            for col in model_cols:
                m = compute_metrics(sub[TARGET_COL].to_list(), sub[col].to_list())
                segments[key][f"{col}_mae"] = m["mae"]
                segments[key][f"{col}_wape"] = m["wape"]
                if m["mae"] > base_m["mae"]:
                    losing_segments.append(
                        {
                            "model": col,
                            "segment": key,
                            "model_mae": round(m["mae"], 4),
                            "baseline_mae": round(base_m["mae"], 4),
                            "delta_mae": round(m["mae"] - base_m["mae"], 4),
                        }
                    )

    return segments, losing_segments


def _file_short_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()[:12]


def run_week3_training(
    features_parquet: Path,
    report_out: Path = Path("data/quality_reports/week3_backtest_summary.json"),
    experiment_name: str = "FleetSense_Month2_Models",
) -> dict:
    """Train LightGBM & statsmodels OLS across 3 rolling-origin folds and log to MLflow."""
    df = pl.read_parquet(features_parquet).drop_nulls(subset=FEATURE_COLS + [TARGET_COL])
    df = add_segment_labels(df)
    data_version = f"{features_parquet.name}:{_file_short_hash(features_parquet)}"

    # 3 rolling-origin 7-day folds
    fold_starts = ["2024-11-11", "2024-11-18", "2024-11-25"]

    mlflow.set_experiment(experiment_name)
    all_fold_preds: list[pl.DataFrame] = []
    final_lgb = None
    final_ols = None

    for fold_idx, start_str in enumerate(fold_starts, start=1):
        start_dt = pl.lit(start_str).str.to_datetime("%Y-%m-%d")
        end_dt = start_dt + pl.duration(days=7)
        train = df.filter(pl.col("pickup_hour") < start_dt)
        test = df.filter((pl.col("pickup_hour") >= start_dt) & (pl.col("pickup_hour") < end_dt))
        if train.height == 0 or test.height == 0:
            continue

        x_tr = train.select(FEATURE_COLS).to_numpy()
        y_tr = train[TARGET_COL].to_numpy()
        x_te = test.select(FEATURE_COLS).to_numpy()

        # 1. LightGBM Regressor
        final_lgb = lgb.LGBMRegressor(
            n_estimators=200,
            learning_rate=0.05,
            num_leaves=31,
            random_state=SEED,
            n_jobs=-1,
            verbose=-1,
        )
        final_lgb.fit(x_tr, y_tr)
        pred_lgb = np.clip(final_lgb.predict(x_te), 0.0, None)

        # 2. statsmodels OLS
        x_tr_sm = sm.add_constant(x_tr, has_constant="add")
        x_te_sm = sm.add_constant(x_te, has_constant="add")
        final_ols = sm.OLS(y_tr, x_tr_sm).fit()
        pred_ols = np.clip(final_ols.predict(x_te_sm), 0.0, None)

        fold_df = test.select(
            ["PULocationID", "pickup_hour", "zone_group", "hour_band", "shift_4h_start", TARGET_COL]
        ).with_columns(
            pl.col(TARGET_COL).alias("y_true"),
            test["lag_168h"].alias("pred_seasonal_naive"),
            pl.Series("pred_lightgbm", pred_lgb),
            pl.Series("pred_statsmodels_ols", pred_ols),
            pl.lit(fold_idx).alias("fold"),
        )
        all_fold_preds.append(fold_df)

    combined = pl.concat(all_fold_preds)
    model_cols = ["pred_lightgbm", "pred_statsmodels_ols"]
    overall = {}
    for col in ["pred_seasonal_naive", *model_cols]:
        m = compute_metrics(combined[TARGET_COL].to_list(), combined[col].to_list())
        m["top10_shift_overlap"] = evaluate_top10_shift_ranking(combined, col, k=10)
        overall[col] = m

    segments, losing = compute_segmented_errors(combined, model_cols)

    # Log 1 run per model family in MLflow with params, data_version, seed, metrics & artifact
    for run_name, col, model_obj in [
        ("seasonal_naive_lag168h", "pred_seasonal_naive", None),
        ("lightgbm_regressor", "pred_lightgbm", final_lgb),
        ("statsmodels_ols", "pred_statsmodels_ols", final_ols),
    ]:
        with mlflow.start_run(run_name=run_name):
            mlflow.log_params(
                {
                    "model_family": run_name,
                    "data_version": data_version,
                    "seed": SEED,
                    "num_folds": len(fold_starts),
                    "features": ",".join(FEATURE_COLS),
                }
            )
            mlflow.log_metrics(
                {
                    "mae": overall[col]["mae"],
                    "rmse": overall[col]["rmse"],
                    "wape": overall[col]["wape"],
                    "top10_shift_overlap": overall[col]["top10_shift_overlap"],
                }
            )
            if run_name == "lightgbm_regressor" and model_obj is not None:
                mlflow.lightgbm.log_model(model_obj, name="model")
            elif run_name == "statsmodels_ols" and model_obj is not None:
                mlflow.statsmodels.log_model(model_obj, name="model")

    summary = {
        "data_version": data_version,
        "seed": SEED,
        "folds": fold_starts,
        "overall": overall,
        "segments": segments,
        "losing_segments": losing,
    }
    report_out.parent.mkdir(parents=True, exist_ok=True)
    report_out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary
