"""Time the people & group search on benchmark data (see seed_benchmark).

The command runs a fixed list of queries as the benchmark user. Some
queries search all the card kinds, and some search one card kind.

It calls ``core.services.search.search`` directly. Thus the times do not
include HTTP or authentication.

For each query, it shows the p50 and the p95 times. It also shows them for
all the counted queries together. The ``kind=org`` queries are not counted:
they show a known limit. The target is 50 ms (docs/resource_server.md,
"Performance"). When the p95 of the counted queries is more than the target,
the command fails. The weekly CI run uses this failure.
"""

import statistics
import time

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from core import models
from core.services import jscontact
from core.services.search import search

from .seed_benchmark import BENCHMARK_EMAIL

TARGET_MS = 50

QUERIES = {
    "empty (top picks)": "",
    "1 letter": "m",
    "2 letters": "ma",
    "common prefix": "mar",
    "common name": "martin",
    "two words": "jean dup",
    "inside a word": "ichel",
    "rare token": "fontaine1a2",
    "no match": "zzzqqq",
    "phone digits": "0612",
    "group word": "service",
}
# Queries with kind=individual: (text, kinds). With this kind, the search
# adds a kind filter to its SQL queries. These queries time the filter.
KIND_QUERIES = {
    "individual: empty": ("", (jscontact.INDIVIDUAL,)),
    "individual: 2 let.": ("ma", (jscontact.INDIVIDUAL,)),
    "individual: name": ("martin", (jscontact.INDIVIDUAL,)),
}
# Queries with kind=org alone: (text, kinds). No caller sends this kind alone,
# and no index serves it. The table shows these queries, but the overall p95
# does not count them.
INFO_QUERIES = {
    "org: 1 letter": ("m", (jscontact.ORG,)),
    "org: 2 letters": ("ma", (jscontact.ORG,)),
    "org: common name": ("martin", (jscontact.ORG,)),
    "org: no structure": ("jean", (jscontact.ORG,)),
}


def _queries():
    """All the queries: ``(label, (text, kinds), counted)``.

    The overall p95 counts only the queries with *counted* true.
    """
    return [
        *((label, (text, jscontact.KINDS), True) for label, text in QUERIES.items()),
        *((label, query, True) for label, query in KIND_QUERIES.items()),
        *((label, query, False) for label, query in INFO_QUERIES.items()),
    ]


def _time(user, text, kinds, *, runs, limit):
    """Run one search *runs* times after a warm-up.

    Returns the timings in ms, then the SQL queries and the results of a run.
    """
    timings, sql_count, found = [], 0, 0
    for run in range(runs + 1):
        counter = _QueryCounter()
        with transaction.atomic(), connection.execute_wrapper(counter):
            started = time.perf_counter()
            results = search(user, text, kinds=kinds, limit=limit)
            elapsed = (time.perf_counter() - started) * 1000
        if run == 0:
            continue  # warm-up
        timings.append(elapsed)
        sql_count, found = counter.count, len(results)
    return timings, sql_count, found


class _QueryCounter:
    """``connection.execute_wrapper`` counting the SQL queries run."""

    def __init__(self):
        self.count = 0

    # The signature is Django's (connection.execute_wrapper).
    def __call__(self, execute, sql, params, many, context):  # pylint: disable=too-many-arguments,too-many-positional-arguments
        self.count += 1
        return execute(sql, params, many, context)


def _percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))]


class Command(BaseCommand):
    """Run the search benchmark."""

    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument("--runs", type=int, default=30)
        parser.add_argument("--limit", type=int, default=10)
        parser.add_argument("--email", default=BENCHMARK_EMAIL)
        parser.add_argument(
            "--target-ms",
            type=float,
            default=TARGET_MS,
            help="Fail when the p95 of the counted queries reaches it.",
        )

    def handle(self, *args, **options):
        try:
            user = models.User.objects.get(email=options["email"])
        except models.User.DoesNotExist as exc:
            raise CommandError(
                f"No user {options['email']}: run seed_benchmark first."
            ) from exc

        counts = (
            models.Contact.objects.count(),
            models.Contact.objects.filter(organization=user.organization).count(),
            models.Interaction.objects.count(),
        )
        self.stdout.write(
            f"{counts[0]} contacts, {counts[1]} in the user's organization, "
            f"{counts[2]} interactions; {options['runs']} runs per query\n"
        )
        self.stdout.write(
            f"{'query':<20} {'results':>7} {'SQL':>4} {'p50 ms':>8} {'p95 ms':>8}"
        )

        target = options["target_ms"]
        everything = []
        for label, (text, kinds), counted in _queries():
            timings, sql_count, found = _time(
                user, text, kinds, runs=options["runs"], limit=options["limit"]
            )
            p95 = _percentile(timings, 0.95)
            if counted:
                everything += timings
                flag = "" if p95 < target else "  ← over target"
            else:
                flag = "  (not counted)"
            self.stdout.write(
                f"{label:<20} {found:>7} {sql_count:>4} "
                f"{statistics.median(timings):>8.1f} {p95:>8.1f}{flag}"
            )

        p95 = _percentile(everything, 0.95)
        self.stdout.write(
            f"\nCounted queries: p50 {statistics.median(everything):.1f} ms, "
            f"p95 {p95:.1f} ms (target < {target:g} ms)"
        )
        if p95 >= target:
            raise CommandError(f"p95 {p95:.1f} ms is over the {target:g} ms target.")
        self.stdout.write("OK")
