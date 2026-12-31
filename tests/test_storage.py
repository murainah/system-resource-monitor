"""Verify CSV coordination across independently running processes."""

import csv
import multiprocessing
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from unittest.mock import patch

import pytest

from system_resource_monitor.logger import append_measurement, save_measurement
from system_resource_monitor.report import generate_report, read_report
from system_resource_monitor.storage import csv_lock

SAMPLE = {"cpu_percent": 10, "memory_percent": 40, "disk_percent": 70}


def _record_samples(filename, count):
    for _ in range(count):
        append_measurement(SAMPLE, filename)


def _read_samples(filename, count):
    for _ in range(count):
        summary = read_report(filename)
        assert summary["sample_count"] >= 1
        assert summary["metrics"]["cpu_percent"]["average"] == 10


def _write_partial_sample(filename, ready, finish):
    with csv_lock(filename), open(filename, "a", encoding="utf-8") as file:
        file.write("20,")
        file.flush()
        ready.set()
        if not finish.wait(10):
            raise TimeoutError("Test did not release the writer")
        file.write("50,80\n")


def test_report_waits_for_an_in_progress_write(tmp_path):
    path = tmp_path / "metrics.csv"
    _record_samples(path, 1)
    context = multiprocessing.get_context("spawn")
    ready, finish = context.Event(), context.Event()
    writer = context.Process(target=_write_partial_sample, args=(path, ready, finish))
    writer.start()
    try:
        assert ready.wait(10)
        with ThreadPoolExecutor(max_workers=1) as pool:
            reading = pool.submit(read_report, path)
            try:
                with pytest.raises(TimeoutError):
                    reading.result(timeout=0.2)
            finally:
                finish.set()
            assert reading.result(timeout=10)["sample_count"] == 2
    finally:
        finish.set()
        writer.join(timeout=10)
        if writer.is_alive():
            writer.terminate()
            writer.join(timeout=5)
    assert writer.exitcode == 0


def test_cross_process_reading_and_writing(tmp_path):
    path = tmp_path / "metrics.csv"
    _record_samples(path, 1)

    with ProcessPoolExecutor(
        max_workers=3, mp_context=multiprocessing.get_context("spawn")
    ) as pool:
        tasks = [
            pool.submit(_record_samples, path, 20),
            pool.submit(_record_samples, path, 20),
            pool.submit(_read_samples, path, 20),
        ]
        for task in tasks:
            task.result(timeout=30)

    with path.open(newline="") as file:
        rows = list(csv.reader(file))
    assert rows[0] == list(SAMPLE)
    assert len(rows) == 42
    assert all(row == ["10", "40", "70"] for row in rows[1:])
    assert read_report(path)["sample_count"] == 41


def test_symlink_and_relative_paths_share_lock(tmp_path, monkeypatch):
    path = tmp_path / "metrics.csv"
    path.touch()
    alias = tmp_path / "alias.csv"
    alias.symlink_to(path)
    monkeypatch.chdir(tmp_path)

    assert csv_lock("metrics.csv").lock_file == csv_lock(path).lock_file
    assert csv_lock(alias).lock_file == csv_lock(path).lock_file


def test_cli_wrappers_keep_return_values_and_output(tmp_path, capsys):
    path = tmp_path / "metrics.csv"
    with patch("system_resource_monitor.logger.get_system_info", return_value=SAMPLE):
        assert save_measurement(path) is None
    assert capsys.readouterr().out == f"Measurement saved to {path.resolve()}\n"

    assert generate_report(path) is None
    assert "Total measurements: 1" in capsys.readouterr().out
