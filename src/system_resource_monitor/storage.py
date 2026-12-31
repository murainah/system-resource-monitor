"""Coordinate CSV access between CLI commands and HTTP workers."""

from pathlib import Path

from filelock import FileLock


def csv_lock(filename):
    """Return a cross-process lock with a ten-second acquisition timeout.

    All cooperating readers and writers use the same sidecar lock. Resolving
    the path also coordinates relative paths and symlinks to the same CSV.
    """
    filepath = Path(filename).resolve()
    if not filepath.parent.is_dir():
        raise FileNotFoundError(f"CSV directory does not exist: {filepath.parent}")
    return FileLock(f"{filepath}.lock", timeout=10)
