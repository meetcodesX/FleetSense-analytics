# FleetSense Month 2 — Forecasting & API Technical Design Document

## 1. Prediction Target & Granularity
- **Unit of Prediction:** `(PULocationID, pickup_hour)`
- **Target Variable (`y`):** `trip_count` (validated, non-company-booked pickups per zone per hour)
- **Forecast Horizon:** `H = 168` hours (7 days ahead)

## 2. Client Exclusion Rule & Governance
- Before building the `hourly_zone_demand` modeling table, join clean trips against the client-supplied company-booked account list.
- Exclude matching pickups from model training/evaluation and persist `excluded_trips`, `total_trips`, and `excluded_share_pct` grouped by `(year, month, PULocationID, Zone)` for audit reporting.

## 3. Feature Engineering Specification
- **Calendar & Shift Features:** `hour_of_day` (0–23), `day_of_week` (0–6), `is_weekend`, `month`, `shift_type` (`Night Shift` `22:00–05:59` vs. `Day Shift` `06:00–21:59`), and cyclical sine/cosine encodings for hour and day-of-week.
- **Lag Features (Leakage-Free for 168h Horizon):** `lag_168h` (same hour 1 week ago), `lag_336h` (2 weeks ago), `lag_504h` (3 weeks ago), and `lag_672h` (4 weeks ago).
- **Rolling Window Statistics (Shifted by 168h):** `rolling_mean_24h`, `rolling_std_24h`, `rolling_max_24h`, and `rolling_mean_168h` computed strictly from observations available at forecast origin `t_0`.
- **Spatial Metadata:** `Borough` and `service_zone` categorical encodings from `dim_zones`.

## 4. Time-Based Split & Backtesting Plan
Zero random shuffling is permitted. Data is partitioned strictly along the time axis:
- **Training Set:** `2024-01-01` to `2024-09-30` (9 months)
- **Validation Set:** `2024-10-01` to `2024-10-31` (1 month — hyperparameter tuning & feature selection)
- **Walk-Forward Test / Backtest Set:** `2024-11-01` to `2024-12-31` (rolling 7-day / 168h forecast windows evaluated across 8 weekly folds)

## 5. Seasonal-Naive Baseline & Evaluation Metrics
- **Baseline Formula:** `y_hat(z, t) = y(z, t - 168)` (previous week's exact hourly demand for zone `z`).
- **Metrics:** Primary: **WAPE** (Weighted Absolute Percentage Error, robust to zero-trip overnight hours) and **MAE**; Secondary: **RMSE** and **sMAPE**, segmented overall, by `Borough`, and by `Night Shift` vs. `Day Shift`.

## 6. FastAPI Serving Contract (`src/fleetsense/api.py`)
- **`GET /health`**: Returns `{"status": "ok", "model_version": "v2.0.0", "horizon_hours": 168}`.
- **`POST /predict`**:
  - **Request JSON:** `{"zone_id": 132, "start_datetime": "2024-12-01T00:00:00", "horizon_hours": 168}`
  - **Response JSON:** `{"zone_id": 132, "zone_name": "JFK Airport", "model_version": "v2.0.0", "predictions": [{"timestamp": "2024-12-01T00:00:00", "predicted_trips": 142.4, "seasonal_naive_trips": 138.0}, ...]}`