"""Append resource measurements to CSV."""

import csv
import logging
from pathlib import Path

from .monitor import get_system_info
from .storage import csv_lock

logger = logging.getLogger(__name__)


def save_measurement(filename="system_metrics.csv"):
    """Collect one sample, append it to a CSV, and print a confirmation.

    Write column headers when the file is new or empty.

    `filename` accepts a string or path-like object. Relative paths are
    resolved from the current working directory.

    Raises `OSError` for an OS error during collection or writing, or
    `psutil.Error` for a failed sensor query.
    """

    data = get_system_info()
    append_measurement(data, filename)
    print(f"Measurement saved to {Path(filename).resolve()}")


def append_measurement(data, filename="system_metrics.csv"):
    """Persist a collected sample without printing CLI output.

    The parent directory must exist. CSV access is serialized across threads
    and processes; lock acquisition raises filelock.Timeout after ten seconds.
    Filesystem errors propagate to the caller.
    """
    filepath = Path(filename)

    try:
        with csv_lock(filepath):
            with filepath.open("a", newline="", encoding="utf-8") as file:
                writer = csv.DictWriter(file, fieldnames=data.keys())
                if file.tell() == 0:
                    writer.writeheader()
                writer.writerow(data)
    except OSError as error:
        logger.error("Cannot write measurement to %s: %s", filepath, error)
        raise

    logger.info("Appended measurement to %s", filepath)


if __name__ == "__main__":
    save_measurement()
