"""Print summary statistics from recorded resource measurements."""

import logging
from pathlib import Path

import pandas as pd
from rich.console import Console
from rich.table import Table

from .storage import csv_lock

console = Console()
logger = logging.getLogger(__name__)
METRICS = {"CPU": "cpu_percent", "Memory": "memory_percent", "Disk": "disk_percent"}


def generate_report(filename="system_metrics.csv"):
    """Print the mean, minimum, and maximum usage and the sample count.

    `filename` is the input CSV path, relative to the current working
    directory unless absolute. The CSV must contain `cpu_percent`,
    `memory_percent`, and `disk_percent` columns.

    Returns `None`. Missing or empty files produce a message instead of a table.

    Raises `OSError` if reading fails, `ValueError` if pandas cannot parse
    the CSV, `KeyError` if a required column is missing from a nonempty file,
    or `TypeError` if column values cannot be summarized numerically.
    """

    try:
        summary = read_report(filename)
    except FileNotFoundError:
        console.print("[red]No metrics file found.[/red]")
        return

    if not summary["sample_count"]:
        console.print("[yellow]No measurements available.[/yellow]")
        return

    table = Table(title="System Resource Usage Report")
    table.add_column("Resource", style="cyan")
    table.add_column("Average (%)", justify="right")
    table.add_column("Minimum (%)", justify="right")
    table.add_column("Maximum (%)", justify="right")

    for name, column in METRICS.items():
        stats = summary["metrics"][column]
        table.add_row(
            name,
            f"{stats['average']:.2f}",
            f"{stats['minimum']:.2f}",
            f"{stats['maximum']:.2f}",
        )

    console.print(table)
    console.print(f"\nTotal measurements: {summary['sample_count']}")


def read_report(filename="system_metrics.csv"):
    """Return sample_count and per-resource average, minimum, and maximum.

    Empty CSVs return zero samples and an empty metrics mapping. Missing files,
    invalid CSVs, nonnumeric columns, and filesystem errors propagate. Reading
    uses the same cross-process lock as recording and may raise filelock.Timeout.
    """
    filepath = Path(filename)

    if not filepath.exists():
        logger.error("Metrics file not found: %s", filepath)
        raise FileNotFoundError(f"Metrics file not found: {filepath}")

    try:
        with csv_lock(filepath):
            data = pd.read_csv(filepath)
    except pd.errors.EmptyDataError:
        data = None
    except (OSError, ValueError) as error:
        logger.error("Cannot read metrics CSV %s: %s", filepath, error)
        raise

    if data is None or data.empty:
        return {"sample_count": 0, "metrics": {}}

    try:
        metrics = {
            column: {
                "average": float(data[column].mean()),
                "minimum": float(data[column].min()),
                "maximum": float(data[column].max()),
            }
            for column in METRICS.values()
        }
    except (KeyError, TypeError, ValueError) as error:
        logger.error("Cannot summarize metrics CSV %s: %s", filepath, error)
        raise

    return {"sample_count": len(data), "metrics": metrics}


if __name__ == "__main__":
    generate_report()
