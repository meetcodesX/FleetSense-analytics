# Changelog

All notable changes to FleetSense are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [1.0.0] — 2024-XX-XX

### Added
- Idempotent data ingestion pipeline for 12 months of 2024 NYC Yellow Taxi data
- Pandera-based validation with quarantine pipeline and structured run logs
- DuckDB star schema warehouse (dim_zones, dim_calendar, fact_trips, hourly_zone_demand)
- Canonical metric definitions (fare_revenue, tip_revenue, tolls, surcharges, total_revenue)
- Pre-aggregated analytical marts for cloud Streamlit deployment (< 25 MB)
- Multi-tab Streamlit operations dashboard with Plotly charts
- Night-shift analytics (22:00–05:59, classified by pickup time)
- GitHub Actions CI with ruff linting, pytest, and secret scanning
- Full documentation: data dictionary, technical design, findings report, runbook

### CR-1 — Finance Revenue Breakdown
**Requirement:** Report revenue with and without tolls and surcharges; show per-zone
difference on a dedicated dashboard tab.

**Impact estimate:**
- **What changed:** Added `fare_only_revenue` and `revenue_excl_tolls_surcharges` computed
  columns to `fact_trips` and mart aggregations. New "Revenue Breakdown" tab in Streamlit
  dashboard showing per-zone component split.
- **Effort:** ~4 hours (SQL column additions, mart re-export, one dashboard tab)
- **Risk:** Low — additive change, no existing metric definitions altered. `total_revenue`
  remains `total_amount` as before.

### Fixed
- Midnight-crossing trips correctly retained (classified by pickup hour only)
- `passenger_count == 0` treated as "unknown" (not quarantined)
- Toll-inclusive amounts never labeled as "driver earnings"
