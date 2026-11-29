"""Unit tests for FleetSense DuckDB warehouse and marts (FR-1.03, CR-1, FR-1.08)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import duckdb
import polars as pl

from fleetsense.warehouse import build_warehouse, export_marts


def test_warehouse_models_end_to_end(
    sample_raw_trips_df: pl.DataFrame,
    sample_zones_csv: Path,
    tmp_path: Path,
):
    """Test DuckDB warehouse build from sample validated data and SQL scripts."""
    db_path = tmp_path / "test_warehouse.duckdb"
    warehouse_dir = tmp_path / "warehouse"
    reference_dir = tmp_path / "reference"
    validated_dir = tmp_path / "validated"
    marts_dir = tmp_path / "marts"

    warehouse_dir.mkdir(parents=True)
    reference_dir.mkdir(parents=True)
    validated_dir.mkdir(parents=True)
    marts_dir.mkdir(parents=True)

    # 1. Copy sample zones CSV
    (reference_dir / "taxi_zone_lookup.csv").write_text(
        sample_zones_csv.read_text(encoding="utf-8"), encoding="utf-8"
    )

    # 2. Filter sample data to valid rows and write to validated_dir
    # Valid trips from sample_raw_trips_df: rows 0, 1, 2, 3, 4
    valid_df = sample_raw_trips_df.slice(0, 5)
    valid_df.write_parquet(validated_dir / "yellow_tripdata_2024-01.parquet")

    with (
        patch("fleetsense.warehouse.DUCKDB_PATH", db_path),
        patch("fleetsense.warehouse.WAREHOUSE_DIR", warehouse_dir),
        patch("fleetsense.warehouse.REFERENCE_DIR", reference_dir),
        patch("fleetsense.warehouse.MARTS_DIR", marts_dir),
    ):
        build_warehouse()
        export_marts()

    assert db_path.exists(), "DuckDB file should be created"

    # Query the resulting DuckDB database to verify tables and schema
    con = duckdb.connect(str(db_path), read_only=True)
    try:
        # 1. Verify dim_zones
        zones_res = con.execute("SELECT COUNT(*) FROM dim_zones").fetchone()
        assert zones_res[0] > 0

        # 2. Verify dim_calendar: exactly 8,784 hours in leap year 2024
        cal_count = con.execute("SELECT COUNT(*) FROM dim_calendar").fetchone()[0]
        assert cal_count == 8784

        # Verify dim_calendar has shift column (FR-1.08)
        shifts = con.execute("SELECT DISTINCT shift FROM dim_calendar ORDER BY shift").fetchall()
        assert [s[0] for s in shifts] == ["Day", "Night"]

        # 3. Verify fact_trips: 5 valid rows
        trips_count = con.execute("SELECT COUNT(*) FROM fact_trips").fetchone()[0]
        assert trips_count == 5

        # Verify CR-1 columns exist in fact_trips
        fact_cols = [c[0] for c in con.execute("DESCRIBE fact_trips").fetchall()]
        assert "revenue_excl_tolls_surcharges" in fact_cols
        assert "surcharges_revenue" in fact_cols
        assert "shift" in fact_cols

        # 4. Verify hourly_zone_demand: contains zero-demand hours
        h_demand = con.execute(
            "SELECT COUNT(*), SUM(trip_count) FROM hourly_zone_demand"
        ).fetchone()
        assert h_demand[0] > 0
        assert h_demand[1] == 5  # Total trips must match fact_trips

        # Verify zero-demand hours are present (rows with trip_count = 0)
        zero_rows = con.execute(
            "SELECT COUNT(*) FROM hourly_zone_demand WHERE trip_count = 0"
        ).fetchone()[0]
        assert zero_rows > 0

        # 5. Verify exported marts (7 analytical marts)
        expected_marts = [
            "overview_kpis.parquet",
            "monthly_trips.parquet",
            "daily_trips.parquet",
            "hourly_demand.parquet",
            "zone_summary.parquet",
            "revenue_breakdown_by_zone.parquet",
            "dim_zones.parquet",
        ]
        for mart_name in expected_marts:
            assert (marts_dir / mart_name).exists(), f"Mart {mart_name} should exist"
        exported_files = list(marts_dir.glob("*.parquet"))
        assert len(exported_files) == len(expected_marts)

    finally:
        con.close()
