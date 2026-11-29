"""FleetSense CLI â€” unified command-line interface.

Usage:
    python -m fleetsense.cli all             # Full pipeline
    python -m fleetsense.cli ingest          # Download raw data
    python -m fleetsense.cli validate        # Validate & quarantine
    python -m fleetsense.cli build-warehouse # Build DuckDB + export marts
    python -m fleetsense.cli add-month --month 2024-01  # Ingest single month
"""

from __future__ import annotations

import logging
import re
import sys
import time

import click

from fleetsense import __version__
from fleetsense.config import LOG_LEVEL

# Logging setup
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("fleetsense")


@click.group()
@click.version_option(version=__version__, prog_name="FleetSense")
def cli() -> None:
    """FleetSense -- NYC Taxi Analytics & Operations Dashboard."""


@cli.command(name="all")
def run_all() -> None:
    """Run the full pipeline: ingest -> validate -> build-warehouse -> export marts."""
    start = time.time()
    logger.info("Starting full FleetSense pipeline v%s", __version__)

    ctx = click.get_current_context()

    # Stage 1: Ingest
    ctx.invoke(ingest)

    # Stage 2: Validate
    ctx.invoke(validate)

    # Stage 3: Build warehouse & export marts
    ctx.invoke(build_warehouse)

    elapsed = time.time() - start
    logger.info("Full pipeline completed in %.1f seconds", elapsed)
    click.echo(f"[OK] Full pipeline finished in {elapsed:.1f}s")


@cli.command()
def ingest() -> None:
    """Download and verify raw data files (idempotent)."""
    from fleetsense.ingest import ingest_all

    logger.info("Starting ingestion...")
    ingest_all()
    click.echo("[OK] Ingestion complete.")


@cli.command()
def validate() -> None:
    """Validate raw data and quarantine invalid rows."""
    from fleetsense.validate import validate_all

    logger.info("Starting validation...")
    validate_all()
    click.echo("[OK] Validation complete.")


@cli.command(name="build-warehouse")
def build_warehouse() -> None:
    """Build DuckDB warehouse from validated data and export analytical marts."""
    from fleetsense.warehouse import build_warehouse as _build_wh
    from fleetsense.warehouse import export_marts

    logger.info("Building DuckDB warehouse...")
    _build_wh()
    logger.info("Exporting analytical marts...")
    export_marts()
    click.echo("[OK] Warehouse built and analytical marts exported.")


@cli.command(name="add-month")
@click.option(
    "--month",
    required=True,
    type=str,
    help="Month to ingest in YYYY-MM format (e.g. 2024-01).",
)
def add_month(month: str) -> None:
    """Ingest a single new month idempotently."""
    match = re.match(r"^(\d{4})-(\d{2})$", month)
    if not match:
        click.echo(f"[ERROR] Invalid month format: {month!r}. Expected YYYY-MM.", err=True)
        sys.exit(1)

    year, m = int(match.group(1)), int(match.group(2))
    logger.info("Adding month %04d-%02d...", year, m)

    from fleetsense.ingest import download_month, download_zone_lookup
    from fleetsense.validate import validate_month
    from fleetsense.warehouse import build_warehouse as _build_wh
    from fleetsense.warehouse import export_marts

    # 1. Ensure zone lookup is present
    download_zone_lookup()

    # 2. Download single month
    download_month(year, m)

    # 3. Validate single month
    validate_month(year, m)

    # 4. Rebuild warehouse & marts
    _build_wh()
    export_marts()
    click.echo(f"[OK] Month {month} successfully added and warehouse refreshed.")


if __name__ == "__main__":
    cli()
