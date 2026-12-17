"""Tests for the dramatiq CLI arguments of ``worker.py``."""

# pylint: disable=missing-function-docstring

import sys
from argparse import Namespace
from typing import Any
from unittest import mock

import pytest

import worker
from contacts import health


def make_args(**overrides: Any) -> Namespace:
    """Return the parsed arguments of ``worker.py`` without options."""
    return Namespace(
        **{"concurrency": None, "verbosity": 1, "scheduler": True, **overrides}
    )


def run_main(*options: str) -> list[str]:
    """Run ``worker.py`` with *options* and return the dramatiq CLI arguments."""
    dramatiq_argv: list[str] = []
    with (
        mock.patch.object(sys, "argv", ["worker.py", *options]),
        mock.patch(
            "dramatiq.cli.main", side_effect=lambda: dramatiq_argv.extend(sys.argv)
        ),
    ):
        worker.main()
    return dramatiq_argv


def queues_of(argv: list[str]) -> list[str]:
    """Return the queues of the dramatiq CLI arguments."""
    return argv[argv.index("--queues") + 1 :]


def test_scheduler_is_forked_by_default() -> None:
    argv = worker.build_argv(make_args(), ["default"], [])

    assert argv[argv.index("--fork-function") + 1] == worker.SCHEDULER


def test_no_scheduler_omits_the_fork_function() -> None:
    argv = worker.build_argv(make_args(scheduler=False), ["default"], [])

    assert "--fork-function" not in argv


def test_ping_queue_is_always_consumed() -> None:
    argv = worker.build_argv(make_args(), ["import"], ["core.tasks"])

    assert queues_of(argv) == ["import", health.PING_QUEUE]
    assert argv.index("core.tasks") < argv.index("contacts.health")


def test_default_settings() -> None:
    argv = worker.build_argv(make_args(), ["default"], [])

    assert argv[:9] == [
        "dramatiq",
        "--path",
        ".",
        "--processes",
        "4",
        "--threads",
        "1",
        "--worker-shutdown-timeout",
        "600000",
    ]
    assert "-v" not in argv


def test_concurrency_and_verbosity() -> None:
    argv = worker.build_argv(make_args(concurrency=2, verbosity=2), ["default"], [])

    assert argv[argv.index("--processes") + 1] == "2"
    assert "-v" in argv


@pytest.mark.parametrize(
    ("options", "queues"),
    [
        ((), ["default", "import"]),
        (("--queues=import",), ["import"]),
        (("--exclude=import",), ["default"]),
        (("--queues=import,default", "--exclude=import"), ["default"]),
    ],
)
def test_queue_selection(options: tuple[str, ...], queues: list[str]) -> None:
    argv = run_main(*options)

    assert queues_of(argv) == [*queues, health.PING_QUEUE]
    assert argv[argv.index("--fork-function") + 1] == worker.SCHEDULER


@pytest.mark.parametrize(
    "options",
    [("--queues=unknown",), ("--exclude=unknown",), ("--exclude=default,import",)],
)
def test_invalid_queue_selection_exits(options: tuple[str, ...]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        run_main(*options)

    assert exit_info.value.code == 1


def test_main_passes_no_scheduler() -> None:
    assert "--fork-function" not in run_main("--no-scheduler")
