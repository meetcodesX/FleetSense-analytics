"""DuckDB warehouse builder -- executes SQL models and exports analytical marts.

Reads validated Parquet files, executes sql/*.sql scripts to build the
star schema, and exports pre-aggregated mart Parquet files for the
cloud Streamlit dashboard.

Implements: FR-1.03, FR-1.06 (marts < 5 MB)
"""

from __future__ import annotations

import logging
from pathlib import Path

import duckdb

from fleetsense.config import (
    DUCKDB_PATH,
    MARTS_DIR,
    REFERENCE_DIR,
    SQL_DIR,
    WAREHOUSE_DIR,
)

logger = logging.getLogger(__name__)


def _execute_sql_file(con: duckdb.DuckDBPyConnection, sql_path: Path) -> None:
    """Execute a SQL file against the DuckDB connection."""
    logger.info("Executing SQL: %s", sql_path.name)
    sql = sql_path.read_text(encoding="utf-8")

    # Split on semicolons and execute each statement (stripping pure comment lines)
    for stmt in sql.split(";"):
        lines = [line for line in stmt.splitlines() if not line.strip().startswith("--")]
        clean_stmt = "\n".join(lines).strip()
        if clean_stmt:
            con.execute(clean_stmt)


def build_warehouse() -> None:
    """Build the DuckDB star schema from validated data.

    Executes SQL scripts in order:
        01_dimensions.sql  -- dim_zones, dim_calendar
        02_fact_trips.sql  -- fact_trips with derived columns + CR-1 revenue
        03_marts.sql       -- hourly_zone_demand + dashboard marts
    """
    WAREHOUSE_DIR.mkdir(parents=True, exist_ok=True)

    logger.info("Building DuckDB warehouse at %s", DUCKDB_PATH)

    con = duckdb.connect(str(DUCKDB_PATH))

    try:
        # Make paths available to SQL scripts as DuckDB variables
        con.execute(f"SET VARIABLE reference_dir = '{REFERENCE_DIR.as_posix()}'")
        con.execute(
            f"SET VARIABLE validated_dir = '{(REFERENCE_DIR.parent / 'validated').as_posix()}'"
        )

        # Execute SQL files in order
        sql_files = sorted(SQL_DIR.glob("*.sql"))
        if not sql_files:
            logger.warning("No SQL files found in %s", SQL_DIR)
            return

        for sql_file in sql_files:
            _execute_sql_file(con, sql_file)

        # Log table row counts
        tables = con.execute("SHOW TABLES").fetchall()
        for (table_name,) in tables:
            count = con.execute(f"SELECT COUNT(*) FROM {table_name}").fetchone()[0]
            logger.info("  Table %-25s: %d rows", table_name, count)

    finally:
        con.close()

    logger.info("Warehouse build complete")


def export_marts() -> None:
    """Export pre-aggregated analytical marts as Parquet files.

    These compact files (target < 5 MB total) are committed to Git
    and power the cloud-deployed Streamlit dashboard with zero
    external database dependencies.
    """
    MARTS_DIR.mkdir(parents=True, exist_ok=True)

    logger.info("Exporting analytical marts to %s", MARTS_DIR)

    con = duckdb.connect(str(DUCKDB_PATH), read_only=True)

    try:
        mart_queries = {
            # --- KPI overview: single-row global + per-shift breakdown ---
            "overview_kpis.parquet": """
                SELECT
                    shift,
                    COUNT(*) as total_trips,
                    SUM(total_revenue) as total_revenue,
                    AVG(fare_amount) as avg_fare,
                    AVG(trip_distance) as avg_distance,
                    AVG(trip_duration_minutes) as avg_duration_minutes
                FROM fact_trips
                GROUP BY ROLLUP(shift)
            """,
            # --- Monthly trends with shift ---
            "monthly_trips.parquet": """
                SELECT
                    DATE_TRUNC('month', pickup_datetime) as month,
                    shift,
                    COUNT(*) as trip_count,
                    SUM(total_revenue) as total_revenue,
                    SUM(fare_revenue) as fare_revenue,
                    SUM(tip_revenue) as tip_revenue,
                    SUM(tolls_revenue) as tolls_revenue,
                    SUM(surcharges_revenue) as surcharges_revenue,
                    SUM(revenue_excl_tolls_surcharges) as revenue_excl_tolls_surcharges,
                    AVG(fare_amount) as avg_fare,
                    AVG(trip_distance) as avg_distance,
                    AVG(trip_duration_minutes) as avg_duration
                FROM fact_trips
                GROUP BY 1, 2
                ORDER BY 1, 2
            """,
            # --- Daily trends ---
            "daily_trips.parquet": """
                SELECT
                    CAST(pickup_datetime AS DATE) as trip_date,
                    shift,
                    COUNT(*) as trip_count,
                    SUM(total_revenue) as total_revenue,
                    SUM(fare_revenue) as fare_revenue,
                    AVG(trip_duration_minutes) as avg_duration
                FROM fact_trips
                GROUP BY 1, 2
                ORDER BY 1, 2
            """,
            # --- Compact hourly demand profile ---
            # Aggregated by (zone_id, borough, zone, month, day_of_week, hour, shift)
            # instead of full (zone_id, datetime) grain -- target < 3 MB
            "hourly_demand.parquet": """
                SELECT
                    h.location_id,
                    z.borough,
                    z.zone,
                    EXTRACT(MONTH FROM h.hour_start) AS month,
                    ISODOW(h.hour_start) AS day_of_week,
                    h.hour_of_day,
                    h.shift,
                    SUM(h.trip_count) AS trip_count,
                    ROUND(SUM(h.total_revenue), 2) AS total_revenue,
                    ROUND(SUM(h.fare_revenue), 2) AS fare_revenue,
                    ROUND(AVG(CASE WHEN h.trip_count > 0 THEN h.avg_fare END), 2) AS avg_fare,
                    ROUND(AVG(CASE WHEN h.trip_count > 0 THEN h.avg_duration_minutes END), 2) AS avg_duration,
                    ROUND(SUM(h.utilisation_proxy), 3) AS utilisation_proxy,
                    COUNT(*) AS num_hours
                FROM hourly_zone_demand h
                LEFT JOIN dim_zones z ON h.location_id = z.location_id
                GROUP BY 1, 2, 3, 4, 5, 6, 7
                HAVING SUM(h.trip_count) > 0
            """,
            # --- Zone summary ---
            "zone_summary.parquet": """
                SELECT
                    t.pickup_location_id as location_id,
                    z.borough,
                    z.zone,
                    z.service_zone,
                    t.shift,
                    COUNT(*) as trip_count,
                    SUM(t.total_revenue) as total_revenue,
                    SUM(t.fare_revenue) as fare_revenue,
                    SUM(t.tolls_revenue) as tolls_revenue,
                    SUM(t.surcharges_revenue) as surcharges_revenue,
                    SUM(t.revenue_excl_tolls_surcharges) as revenue_excl_tolls_surcharges,
                    AVG(t.fare_amount) as avg_fare,
                    AVG(t.trip_distance) as avg_distance,
                    AVG(t.trip_duration_minutes) as avg_duration
                FROM fact_trips t
                LEFT JOIN dim_zones z ON t.pickup_location_id = z.location_id
                GROUP BY 1, 2, 3, 4, 5
                ORDER BY trip_count DESC
            """,
            # --- CR-1 revenue breakdown by zone ---
            "revenue_breakdown_by_zone.parquet": """
                SELECT
                    t.pickup_location_id as location_id,
                    z.zone,
                    z.borough,
                    SUM(t.total_revenue) as total_revenue,
                    SUM(t.fare_revenue) as fare_revenue,
                    SUM(t.tip_revenue) as tip_revenue,
                    SUM(t.tolls_revenue) as tolls_revenue,
                    SUM(t.surcharges_revenue) as surcharges_revenue,
                    SUM(t.revenue_excl_tolls_surcharges) as revenue_excl_tolls_surcharges,
                    SUM(t.total_revenue) - SUM(t.revenue_excl_tolls_surcharges) as tolls_surcharges_delta
                FROM fact_trips t
                LEFT JOIN dim_zones z ON t.pickup_location_id = z.location_id
                GROUP BY 1, 2, 3
                ORDER BY total_revenue DESC
            """,
            # --- Zone reference dimension ---
            "dim_zones.parquet": """
                SELECT * FROM dim_zones
            """,
        }

        total_size = 0
        for filename, query in mart_queries.items():
            out_path = MARTS_DIR / filename
            con.execute(f"COPY ({query}) TO '{out_path.as_posix()}' (FORMAT PARQUET)")
            size = out_path.stat().st_size
            total_size += size
            logger.info("  Exported %-35s: %.1f KB", filename, size / 1024)

        total_mb = total_size / (1024 * 1024)
        logger.info("Total mart size: %.2f MB (target < 5 MB)", total_mb)

        if total_mb > 5:
            logger.warning(
                "Mart size %.2f MB exceeds 5 MB target! Consider aggregating further.", total_mb
            )

    finally:
        con.close()

    logger.info("Mart export complete")
