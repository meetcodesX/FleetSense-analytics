# Week 3 Decision Log — Model Selection & CR-2 Impact Estimate

**Date:** 2027-01-01  
**Owner:** Meet Sahu (`@meetcodesX`)  
**Dataset:** `data/marts/hourly_zone_demand.parquet` (`1,001,808` zone-hour rows, `0` quarantined)

## 1. Models Evaluated (3 Rolling-Origin 7-Day Folds: `2024-11-11`, `2024-11-18`, `2024-11-25`)

| Model Family | MAE | RMSE | WAPE | Top-10 Shift Overlap@10 |
| :--- | ---: | ---: | ---: | ---: |
| Seasonal-Naive (`lag_168h` baseline) | 14.59 | 35.13 | 38.49% | 70.08% |
| **LightGBM (`LGBMRegressor`, `seed=42`)** | **11.23** | **26.64** | **29.61%** | **76.03%** |
| statsmodels (`OLS`) | 14.94 | 31.41 | 39.41% | 70.71% |

All three runs were logged in MLflow (`FleetSense_Month2_Models`) with parameters, `data_version`, `seed=42`, metrics, and model artifacts.

## 2. Selected Best Model & Losing Segments
- **Selected Model:** **`LightGBM` (`LGBMRegressor`)** — reduces MAE by **23.1%** (`14.59 → 11.23`), RMSE by **24.2%** (`35.13 → 26.64`), WAPE by **8.88 pp** (`38.49% → 29.61%`), and improves 4-hour shift Top-10 ranking overlap from **70.08% → 76.03%**.
- **Segments Where Models Lose to Seasonal-Naive:**
  - `pred_lightgbm`: `zone_group=Low Volume` (`0.7238` vs. `0.5402` baseline MAE, `+0.1836`)
  - `pred_statsmodels_ols`: `zone_group=Low Volume` (`3.3493` vs. `0.5402`, `+2.8091`), `zone_group=Medium Volume` (`4.5776` vs. `2.5054`, `+2.0722`), `hour_band=Evening (16-21)` (`20.4174` vs. `18.6953`, `+1.7221`), `hour_band=Midday (11-15)` (`12.5551` vs. `11.9571`, `+0.5980`)

## 3. Client Business Question & CR-2 Impact Estimate
- **Business Question:** *Can rolling peak-hour rankings identify the top 10 highest-demand NYC taxi zones per 4-hour shift to guide fleet repositioning?*
- **Target & Evaluation:** Top-10 zone ranking per 4-hour shift evaluated via `Overlap@10` against actual pickups in `src/fleetsense/train_backtest.py` and `tests/test_backtest.py`.
- **CR-2 Impact Estimate:** Deploying LightGBM raises average 4-hour shift Top-10 zone capture to **76.03%** (`+5.95 pp` over seasonal-naive), meaning dispatch planners reliably cover ~7–8 of the 10 busiest zones ahead of each shift without static schedules, reducing idle cruising across lower-demand zones.