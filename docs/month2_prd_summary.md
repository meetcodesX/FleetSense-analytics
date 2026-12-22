# FleetSense Month 2 — PRD Summary & Scope

## 1. Forecast Goal
Build an automated, zone-level hourly ride-demand forecasting pipeline capable of predicting NYC Yellow Taxi pickup demand across a **7-day (168-hour) horizon** for all active NYC TLC taxi zones.

## 2. Data Window & Client Exclusion Rule
- **Historical Data Window:** 12 months of 2024 NYC TLC Yellow Taxi trip records (`41,169,720` raw rows; `39,192,169` validated baseline trips across `265` taxi zones and `8,784` hourly intervals).
- **Client's Account Exclusion Rule:** Trips whose pickup (`PULocationID`) falls on the client-supplied **company-booked account list** (`data/reference/company_booked_accounts.csv`) are excluded prior to demand aggregation and model training. The pipeline computes and reports the **excluded trip share (%) per zone and month** in `data/marts/excluded_account_share.parquet` and on the dashboard.

## 3. Core Business Question
*How accurately can historical lag, rolling-window, and shift-aware calendar features forecast 7-day-ahead hourly taxi demand per zone—especially during high-yield Night Shift (`22:00–05:59`) and airport/Midtown peak windows—compared to a 168-hour seasonal-naive baseline?*

## 4. Execution Ownership (Solo Execution)
All 16 Month 2 deliverables across Data Engineering, Feature Engineering, Modeling/Backtesting, FastAPI Serving, and Streamlit BI are owned and executed end-to-end by **Meet Sahu** (`@meetcodesX`).