"""Tests for the multiprocess metrics of gunicorn and of the worker."""

import os
import runpy
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest

from contacts import multiprocess_metrics

from .test_worker import run_main

BACKEND = Path(__file__).resolve().parents[2]


@pytest.fixture(name="metrics_dir")
def fixture_metrics_dir(monkeypatch, tmp_path):
    """A metrics directory with a metric file and another file.

    The entry points set environment variables: the fixture restores the
    environment at the end of the test.
    """
    monkeypatch.setattr(multiprocess_metrics, "METRICS_DIR", tmp_path)
    (tmp_path / "counter_123.db").write_bytes(b"")
    (tmp_path / "notes.txt").write_text("not a metric file")
    with mock.patch.dict(os.environ):
        os.environ.pop("PROMETHEUS_MULTIPROC_DIR", None)
        os.environ.pop("dramatiq_prom_db", None)
        yield tmp_path


def _gunicorn_config() -> dict:
    return runpy.run_path(str(BACKEND / "gunicorn.conf.py"))


@pytest.mark.parametrize(
    ("value", "enabled"),
    [("True", True), (" yes ", True), ("1", True), ("False", False), ("", False)],
)
def test_the_flag_is_read_as_the_settings_read_it(monkeypatch, value, enabled):
    """The entry points read PROMETHEUS_METRICS_ENABLED before the settings load."""
    monkeypatch.setenv("PROMETHEUS_METRICS_ENABLED", value)
    assert multiprocess_metrics.is_enabled() is enabled


def test_gunicorn_does_nothing_when_the_metrics_are_off(monkeypatch, metrics_dir):
    """gunicorn keeps the single-process mode, and keeps all the files."""
    monkeypatch.delenv("PROMETHEUS_METRICS_ENABLED", raising=False)

    config = _gunicorn_config()
    config["on_starting"](None)

    assert "PROMETHEUS_MULTIPROC_DIR" not in os.environ
    assert sorted(p.name for p in metrics_dir.iterdir()) == [
        "counter_123.db",
        "notes.txt",
    ]


def test_gunicorn_removes_only_the_metric_files_at_start(monkeypatch, metrics_dir):
    """With the flag, the workers inherit the directory, emptied of the metric
    files of the previous run."""
    monkeypatch.setenv("PROMETHEUS_METRICS_ENABLED", "True")

    config = _gunicorn_config()
    config["on_starting"](None)

    assert os.environ["PROMETHEUS_MULTIPROC_DIR"] == str(metrics_dir)
    assert [p.name for p in metrics_dir.iterdir()] == ["notes.txt"]


def test_gunicorn_removes_the_live_gauges_of_a_stopped_worker(monkeypatch, metrics_dir):
    """The counters of the worker stay: they are part of the totals."""
    monkeypatch.setenv("PROMETHEUS_METRICS_ENABLED", "True")
    (metrics_dir / "gauge_livesum_123.db").write_bytes(b"")

    config = _gunicorn_config()
    config["child_exit"](None, SimpleNamespace(pid=123))

    assert sorted(p.name for p in metrics_dir.iterdir()) == [
        "counter_123.db",
        "notes.txt",
    ]


def test_a_stopped_worker_changes_no_file_when_the_metrics_are_off(
    monkeypatch, metrics_dir
):
    """Without the flag, the hook does not fail and keeps all the files."""
    monkeypatch.delenv("PROMETHEUS_METRICS_ENABLED", raising=False)
    (metrics_dir / "gauge_livesum_123.db").write_bytes(b"")

    config = _gunicorn_config()
    config["child_exit"](None, SimpleNamespace(pid=123))

    assert len(list(metrics_dir.iterdir())) == 3


def test_the_worker_removes_the_metric_files_when_it_starts(monkeypatch, metrics_dir):
    """The worker removes the files when it starts, after it reads its options."""
    monkeypatch.setenv("PROMETHEUS_METRICS_ENABLED", "True")

    run_main()

    assert [p.name for p in metrics_dir.iterdir()] == ["notes.txt"]


def test_the_worker_keeps_the_files_when_the_metrics_are_off(monkeypatch, metrics_dir):
    """The worker keeps even the metric files."""
    monkeypatch.delenv("PROMETHEUS_METRICS_ENABLED", raising=False)

    run_main()

    assert len(list(metrics_dir.iterdir())) == 2


def test_the_worker_help_keeps_the_files(tmp_path):
    """``worker.py --help`` starts no worker, so it removes no file."""
    metrics_dir = tmp_path / "contacts-prometheus"
    metrics_dir.mkdir()
    (metrics_dir / "counter_123.db").write_bytes(b"")

    result = subprocess.run(
        [sys.executable, "worker.py", "--help"],
        cwd=BACKEND,
        env={
            **os.environ,
            "PROMETHEUS_METRICS_ENABLED": "True",
            "TMPDIR": str(tmp_path),
        },
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert (metrics_dir / "counter_123.db").exists()
