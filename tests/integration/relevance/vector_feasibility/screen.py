"""Run the frozen SQLite representation screen without product/model/remote I/O."""

import argparse
import hashlib
import json
import math
import sqlite3
import struct
import tempfile
import time
from collections import Counter
from pathlib import Path

from .prototypes import Database, FourSegments, Representation, SharedMembership

SIZES = (256, 1024, 4096)
UPDATES = 64
FROZEN_DOCUMENT_SHA256 = "e92731dbea495b2079c6859f5146f681aa316c844217beff00eef0e821799662"
STRATEGIES = (Representation, SharedMembership, FourSegments)


def vector(item):
    # Reproducible independent inputs, with no PRNG/environment dependency.
    values = [((item + 1) * (axis + 3) % 101) - 50 for axis in range(16)]
    norm = math.sqrt(sum(value * value for value in values))
    return item, struct.pack("<16f", *(value / norm for value in values))


def exact_nearest(rows, query):
    query_values = struct.unpack("<16f", query)
    return sorted(
        rows,
        key=lambda row: (
            -sum(a * b for a, b in zip(struct.unpack("<16f", row[1]), query_values, strict=True)),
            row[0],
        ),
    )[0][0]


def check_view(store, generation, expected):
    actual = store.read_view(generation)
    assert actual == tuple(sorted(expected.items())), "Membership or payload changed"
    assert exact_nearest(actual, expected[min(expected)]) == exact_nearest(
        tuple(expected.items()), expected[min(expected)]
    ), "Exact local ranking differs"


def combine(*reports):
    counts = Counter()
    for report in reports:
        counts.update(report)
    return dict(counts)


def aggregate(reports):
    totals = Counter()
    peaks = Counter()
    for report in reports:
        totals.update(report)
        for key, value in report.items():
            peaks[key] = max(peaks[key], value)
    return {"total": dict(totals), "peak": dict(peaks)}


def metadata_writes(report):
    return sum(report.get("metadata_" + action, 0) for action in ("insert", "update", "delete"))


def run_case(strategy, size, directory):
    database = Database(directory / f"{strategy.name}-{size}.sqlite3")
    store = strategy(database)
    initial = dict(vector(item) for item in range(size))
    expected = dict(initial)
    ordinary, compaction, reclamation = [], [], []
    failures = []
    first_rejection = None
    peak_fanout = 1
    peak_generations = 1
    started = time.monotonic()
    try:
        with database.window() as build:
            store.initialize(tuple(initial.items()))
        store.pin(0)
        second_pin = None
        for step in range(1, UPDATES + 1):
            added = vector(size + step - 1)
            with database.window() as stage:
                generation = store.stage((added,))
            with database.window() as compact:
                store.compact(generation)
            with database.window() as publish:
                store.publish(generation)
            work = combine(stage.report(), publish.report())
            ordinary.append(work)
            compaction.append(compact.report())
            if first_rejection is None and (
                work.get("payload_insert", 0) != 1
                or work.get("payload_rows_returned", 0)
                or metadata_writes(work) > 8
            ):
                first_rejection = step
            expected[added[0]] = added[1]
            if step == 32:
                store.pin(generation)
                second_pin = generation, dict(expected)
            # Custody checks must reread SQLite: a warm copy could hide premature
            # deletion or mutation of the physical state backing a pinned view.
            store.cache.clear()
            check_view(store, generation, expected)
            check_view(store, 0, initial)
            if second_pin is not None:
                check_view(store, *second_pin)
            peak_fanout = max(peak_fanout, store.fanout(generation))
            with database.window() as reclaimed:
                store.reclaim()
            reclamation.append(reclaimed.report())
            peak_generations = max(peak_generations, store.live_counts()["generations"])

        # Pin capacity must reject an existing third publication before any write.
        try:
            store.pin(store.current)
        except ValueError:
            pass
        else:
            raise AssertionError("Pin capacity was not enforced")

        with database.window() as warm:
            first_warm = store.read_view(store.current)
            second_warm = store.read_view(store.current)
        assert first_warm == second_warm == tuple(sorted(expected.items()))
        with database.window() as abandon_stage_work:
            abandoned = store.stage((vector(size + UPDATES),))
        store.cache.clear()
        check_view(store, store.current, expected)
        check_view(store, 0, initial)
        with database.window() as abandon_work:
            store.abandon(abandoned)
        store.cache.clear()
        check_view(store, store.current, expected)
        with database.window() as unknown_work:
            unknown = store.stage((vector(size + UPDATES + 1),))
            store.unknown(unknown)
        store.cache.clear()
        check_view(store, store.current, expected)
        try:
            store.stage((vector(size + UPDATES + 2),))
        except ValueError:
            pass
        else:
            raise AssertionError("Unknown operation did not fence new work")
        assert database.read("SELECT state FROM generations WHERE id=?", (unknown,)) == [
            ("unknown",)
        ]
        store.release(0)
        store.release(second_pin[0])
        with database.window() as cleanup:
            store.reclaim()
        store.cache.clear()
        check_view(store, store.current, expected)
        assert database.read("SELECT data FROM payloads WHERE item=?", (size + UPDATES + 1,)) == [
            (vector(size + UPDATES + 1)[1],)
        ], "Unknown payload was erased"
        counts = store.live_counts()
        totals = aggregate(ordinary)
        compact_totals = aggregate(compaction)
        inserts = totals["total"].get("payload_insert", 0) + compact_totals["total"].get(
            "payload_insert", 0
        )
        if first_rejection is not None:
            failures.append("ordinary_publication_work")
        if inserts > 4 * UPDATES:
            failures.append("payload_write_amplification")
        if peak_fanout > 4:
            failures.append("query_fanout")
        if warm.counts["payload_bytes_returned"]:
            failures.append("warm_payload_acquisition")
        if counts["payloads"] > len(expected) + 1 or peak_generations > 5:
            failures.append("retained_representation_bound")
        return {
            "strategy": strategy.name,
            "initial_count": size,
            "updates": UPDATES,
            "correctness": "passed",
            "status": "rejected" if failures else "passed_sqlite_append_screen",
            "rejections": failures,
            "first_ordinary_rejection_step": first_rejection,
            "initial_build": build.report(),
            "ordinary": totals,
            "compaction": compact_totals,
            "reclamation": aggregate(reclamation),
            "warm_two_reads": warm.report(),
            "stage_and_abandon": combine(abandon_stage_work.report(), abandon_work.report()),
            "stage_and_mark_unknown": unknown_work.report(),
            "final_cleanup": cleanup.report(),
            "payload_inserts_per_new_vector": inserts / UPDATES,
            "peak_query_fanout": peak_fanout,
            "peak_live_generation_rows": peak_generations,
            "retained_after_pin_release": counts,
            "screen_seconds_including_oracle": round(time.monotonic() - started, 6),
        }
    finally:
        database.close()


def run_screen():
    with tempfile.TemporaryDirectory(prefix="brane-vector-feasibility-") as directory:
        cases = [
            run_case(strategy, size, Path(directory)) for strategy in STRATEGIES for size in SIZES
        ]
    # Work proportional to necessary cleanup deletes is separate from discovering no work.
    shared = [case for case in cases if case["strategy"] == "shared"]
    for phase in ("ordinary", "reclamation"):
        steps = [case[phase]["total"]["vm_steps"] for case in shared]
        if len(set(steps)) != 1:
            for case in shared:
                case["status"] = "rejected"
                case["rejections"].append(phase + "_vm_growth_requires_investigation")
    directory = Path(__file__).parent
    return {
        "scope": "SQLite exact append/custody prototype; no native ANN or production conformance",
        "sqlite_version": sqlite3.sqlite_version,
        "frozen_document_sha256_before_implementation": FROZEN_DOCUMENT_SHA256,
        "source_sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(directory.glob("*.py"))
        },
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    arguments = parser.parse_args()
    result = run_screen()
    arguments.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    for case in result["cases"]:
        print(
            f"{case['strategy']} N={case['initial_count']}: {case['status']}; "
            f"payload insert amplification={case['payload_inserts_per_new_vector']:.2f}; "
            f"rejections={','.join(case['rejections']) or 'none'}",
            flush=True,
        )


if __name__ == "__main__":
    main()
