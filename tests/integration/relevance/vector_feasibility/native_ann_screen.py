"""Bounded native ANN experiment; credentials are read only from a private fixture file."""

import argparse
import hashlib
import json
import os
import resource
import sys
import time
from pathlib import Path

from .native_ann_data import CASES, EPOCH, QUERIES, SCOPES, assess, failures, population

FROZEN_CONTRACT = "5f1d1689787dccf8e4b3b55958c922b97af5eec1fd067f1cd22e46f80c01448c"


def save(path, report):
    temporary = path.with_suffix(".partial")
    temporary.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    temporary.chmod(0o600)
    os.replace(temporary, path)


def inspect_custody(gate, table, rows):
    for epoch in (0, 1, EPOCH):
        expected = {row.identity: row.payload for row in rows if row.member(epoch)}
        if gate.members(table, epoch) != expected:
            raise AssertionError("Cold pinned/current artifact membership differs")


def measure(gate, table, rows, query):
    identities, values, work = gate.query(table, query)
    expected = {row.identity: row.payload for row in rows}
    return {
        **work,
        **assess(rows, query, identities),
        "payload_correct": set(values) == set(identities)
        and all(expected.get(identity) == payload for identity, payload in values.items()),
    }


def run(engine, credentials, output, *, validate_control=False):
    report = {
        "candidate": "shared_artifacts_v3_ann",
        "engine": engine,
        "status": "starting",
        "frozen_contract_sha256": FROZEN_CONTRACT,
        "cases": [],
        "scope": "synthetic native ANN feasibility, not production qualification",
        "source_sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(Path(__file__).parent.glob("*.py"))
        },
        "unverified": [
            "production authority and effect receipts",
            "durable pin recovery",
            "real model corpus retrieval quality",
            "native internal distance evaluations",
        ],
    }
    save(output, report)
    start, cpu = time.monotonic(), time.process_time()
    gate = None
    try:
        if engine == "postgresql":
            from .native_ann_postgresql import PostgreSQLGate

            gate = PostgreSQLGate(credentials)
        else:
            from .native_ann_oracle import OracleGate

            gate = OracleGate(credentials)
        report["native_version"] = gate.version
        other = tuple(row for row in population(256, 0, SCOPES[1]) if row.category == "current")
        report["scope_b_build"] = gate.build("col_b", other)
        if validate_control:
            if engine != "oracle":
                raise ValueError("Exact control diagnostic requires Oracle")
            report["control_exact_validation"] = gate.validate_exact_control(other, QUERIES)
            report["status"] = "control_measurement_verified"
            report["not_run_cases"] = len(CASES)
            return report
        for n, historical in CASES:
            rows = population(n, historical)
            case = {"live": n, "historical": historical, "status": "building", "queries": []}
            report["cases"].append(case)
            save(output, report)
            case["build"] = gate.build("col_a", rows)
            inspect_custody(gate, "col_a", rows)
            case["cold_membership_and_bytes"] = "passed"
            case["scope_b_query"] = measure(gate, "col_b", other, QUERIES[0])
            rejected = failures(case["scope_b_query"], 256)
            for repetition in range(3):
                if rejected:
                    break
                recalls = []
                for index, query in enumerate(QUERIES):
                    result = measure(gate, "col_a", rows, query)
                    result.update(
                        query=index,
                        repetition=repetition,
                        window="first" if repetition == 0 else "warm",
                    )
                    case["queries"].append(result)
                    recalls.append(result["recall"])
                    rejected = failures(result, n)
                    save(output, report)
                    if rejected:
                        break
                if not rejected and sum(recalls) / len(recalls) < 0.95:
                    rejected = ["mean_recall"]
            if rejected:
                case.update(status="rejected", rejection=rejected)
                report["status"] = "rejected"
                break
            # Publication metadata advances between result acquisition and release.
            try:
                gate.query(
                    "col_a", QUERIES[0], before_release=lambda: gate.change_revision("col_a")
                )
            except ValueError as error:
                if str(error) != "Prototype release revision changed":
                    raise
            else:
                raise AssertionError("Changed source revision released stale candidates")
            case["release_fence"] = "passed"
            case["after_pin_release_reclamation"] = dict(gate.reclaim("col_a"))
            if case["after_pin_release_reclamation"] != {"current": n, "staged": 64, "unknown": 64}:
                raise AssertionError("Reclamation changed retained artifact custody")
            if gate.members("col_a", EPOCH) != {
                row.identity: row.payload for row in rows if row.category == "current"
            }:
                raise AssertionError("Reclamation changed current artifact bytes")
            case["status"] = "passed"
            save(output, report)
        else:
            report["status"] = "survived_bounded_gate"
        report["not_run_cases"] = len(CASES) - len(report["cases"])
    except BaseException as error:
        report.update(status="harness_failed", error_type=type(error).__name__)
        trace = error.__traceback__
        sites = []
        while trace is not None:
            filename = Path(trace.tb_frame.f_code.co_filename)
            if filename.parent == Path(__file__).parent:
                sites.append([filename.name, trace.tb_lineno])
            trace = trace.tb_next
        report["error_sites"] = sites
        # Native errors and connection details never enter artifacts. Fixed
        # driver error codes identify setup/query failures without their text.
        if getattr(error, "sqlstate", None):
            report["native_error_code"] = error.sqlstate
        if error.args and getattr(error.args[0], "full_code", None):
            report["native_error_code"] = error.args[0].full_code
        raise
    finally:
        primary = sys.exception()
        cleanup_error = None
        if gate is not None:
            try:
                gate.close()
                report["connection_closed"] = True
            except BaseException as error:
                cleanup_error = error
                report["connection_closed"] = False
                report["cleanup_error_type"] = type(error).__name__
                if primary is None:
                    report["status"] = "harness_failed"
        report["elapsed_seconds"] = time.monotonic() - start
        report["client_cpu_seconds"] = time.process_time() - cpu
        report["peak_client_rss_platform_units"] = resource.getrusage(
            resource.RUSAGE_SELF
        ).ru_maxrss
        save(output, report)
        if primary is None and cleanup_error is not None:
            raise cleanup_error
    return report


SLOT_CONTRACT = "b9ee7de0845f3bd33374e35b61dce7b59fc31b2c2282d606272be64b4835635a"


def slot_version(row, version):
    from .native_ann_data import Artifact, components, normalized

    values = components(row.payload)
    payload = normalized([values[0], *(value * (1 + version * 0.75) for value in values[1:])])
    identity = hashlib.sha256(
        b"slot-v5\0" + str(row.source).encode() + b"\0" + str(version).encode() + payload
    ).hexdigest()
    return Artifact(identity, row.source, "current", payload, EPOCH, None)


def slot_quality(gate, current, label, case, output, report):
    rows = tuple(current.values())
    expected = {row.identity: row.payload for row in rows}
    window = {"checkpoint": label, "live": len(rows), "queries": []}
    case["quality"].append(window)
    gate.begin_window()
    for repetition in range(3):
        recalls = []
        for index, query in enumerate(QUERIES):
            identities, values, work = gate.query_current(query)
            result = dict(
                **work,
                **assess(rows, query, identities),
                payload_correct=set(values) == set(identities)
                and all(expected.get(k) == v for k, v in values.items()),
                query=index,
                repetition=repetition,
            )
            window["queries"].append(result)
            recalls.append(result["recall"])
            rejected = failures(result, len(rows))
            if result["elapsed_seconds"] > 5:
                rejected.append("query_elapsed")
            save(output, report)
            if rejected:
                window.update(status="rejected", rejection=rejected, work=gate.end_window())
                return rejected
        if sum(recalls) / len(recalls) < 0.95:
            window.update(status="rejected", rejection=["mean_recall"], work=gate.end_window())
            return ["mean_recall"]
    window.update(status="passed", work=gate.end_window())
    return []


def run_slots(credentials, output):
    from .native_ann_postgresql import PostgreSQLSlotGate

    report = dict(
        candidate="two_slots_v5_pg",
        frozen_contract_sha256=SLOT_CONTRACT,
        status="starting",
        cases=[],
        native_version=None,
        source_sha256={
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(Path(__file__).parent.glob("*.py"))
        },
        unverified=[
            "production callback integration",
            "native uncertain-operation recovery",
            "internal HNSW graph visits and ghosts",
            "server peak per-query memory",
            "Oracle recipe feasibility",
            "production latency and I/O budgets",
        ],
    )
    save(output, report)
    start, cpu = time.monotonic(), time.process_time()
    gate = None
    try:
        gate = PostgreSQLSlotGate(credentials)
        report["native_version"] = gate.version
        for n in (256, 4096):
            rows = population(n, 32768)
            current = {row.source: row for row in rows if row.member(EPOCH)}
            original = dict(current)
            case = dict(live=n, new_outputs=0, status="initializing", quality=[], publications=[])
            report["cases"].append(case)
            case["initial_build"] = gate.build_slots(rows)
            case["initial_physical"] = gate.physical()
            rejected = slot_quality(gate, current, "control", case, output, report)
            if rejected:
                case.update(status="rejected", rejection=rejected)
                report["status"] = "rejected"
                break
            for version in (1, 2):
                for offset in range(0, n, 32):
                    sources = range(offset, offset + 32)
                    if version == 2:
                        tombstones = tuple((source, None) for source in sources)
                        work = gate.publish(tombstones)
                        case["publications"].append(
                            dict(kind="tombstone", new_outputs=0, work=work)
                        )
                        for source in sources:
                            del current[source]
                        if offset == 0:
                            rejected = slot_quality(
                                gate, current, "first_tombstone", case, output, report
                            )
                            if rejected:
                                break
                    new = tuple(slot_version(original[source], version) for source in sources)
                    work = gate.publish(tuple((row.source, row) for row in new), new_rows=new)
                    current.update((row.source, row) for row in new)
                    case["new_outputs"] += len(new)
                    case["publications"].append(
                        dict(
                            kind="replacement" if version == 1 else "restore",
                            new_outputs=len(new),
                            work=work,
                        )
                    )
                    if case["new_outputs"] in (n // 2, n, 2 * n):
                        rejected = slot_quality(
                            gate,
                            current,
                            "outputs_" + str(case["new_outputs"]),
                            case,
                            output,
                            report,
                        )
                        case.setdefault("physical_checkpoints", []).append(
                            dict(new_outputs=case["new_outputs"], state=gate.physical())
                        )
                    save(output, report)
                    if rejected:
                        break
                if rejected:
                    break
            if rejected:
                case.update(status="rejected", rejection=rejected)
                report["status"] = "rejected"
                break
            case["final_catch_up"] = gate.catch_up()
            case["before_maintenance"] = gate.physical()
            case["maintenance"] = gate.maintain(n)
            case["after_maintenance"] = gate.physical()
            rejected = slot_quality(gate, current, "after_maintenance", case, output, report)
            if rejected:
                case.update(status="rejected", rejection=rejected)
                report["status"] = "rejected"
                break
            gate.inspect_artifacts(rows)
            case["cold_original_custody"] = "passed"
            placed = (
                sum(item["work"]["serving_placements"] for item in case["publications"])
                + case["final_catch_up"]["serving_placements"]
            )
            case["placement_ledger"] = {
                "new_artifacts": case["new_outputs"],
                "serving_placements": placed,
                "rebuild_visits_floor": 2 * n,
                "amortized_logical_placements": (case["new_outputs"] + placed + 2 * n)
                / case["new_outputs"],
            }
            if (
                placed != 2 * case["new_outputs"]
                or case["placement_ledger"]["amortized_logical_placements"] > 4
            ):
                case.update(status="rejected", rejection=["placement_budget"])
                report["status"] = "rejected"
                break
            case["native_guard_barrier"] = gate.guard_barrier()
            windows = [item["work"] for item in case["publications"]]
            windows += [case["final_catch_up"], case["maintenance"]]
            windows += [item["work"] for item in case["quality"]]
            case["cycle_totals"] = {
                name: sum(item[name] for item in windows)
                for name in ("elapsed_seconds", "wal_lsn_bytes", *gate.COUNTERS)
            }
            case["status"] = "survived_bounded_case"
            save(output, report)
        else:
            report["status"] = "survived_quality_and_placement_gate_pending_work_review"
        report["not_run_cases"] = 2 - len(report["cases"])
    except BaseException as error:
        report.update(status="harness_failed", error_type=type(error).__name__)
        if getattr(error, "sqlstate", None):
            report["native_error_code"] = error.sqlstate
        trace = error.__traceback__
        report["error_sites"] = []
        while trace is not None:
            path = Path(trace.tb_frame.f_code.co_filename)
            if path.parent == Path(__file__).parent:
                report["error_sites"].append([path.name, trace.tb_lineno])
            trace = trace.tb_next
        raise
    finally:
        primary = sys.exception()
        close_error = None
        if gate is not None:
            try:
                gate.close()
                report["connection_closed"] = True
            except BaseException as error:
                close_error = error
                report["connection_closed"] = False
                report["cleanup_error_type"] = type(error).__name__
                if primary is None:
                    report["status"] = "harness_failed"
        report["elapsed_seconds"] = time.monotonic() - start
        report["client_cpu_seconds"] = time.process_time() - cpu
        report["peak_client_rss_platform_units"] = resource.getrusage(
            resource.RUSAGE_SELF
        ).ru_maxrss
        save(output, report)
        if primary is None and close_error is not None:
            raise close_error
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--engine", choices=("postgresql", "oracle"), required=True)
    parser.add_argument("--credentials", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--validate-control", action="store_true")
    parser.add_argument("--two-slot", action="store_true")
    args = parser.parse_args()
    try:
        if args.two_slot:
            if args.engine != "postgresql" or args.validate_control:
                raise ValueError("Two-slot gate requires its independent PostgreSQL fixture")
            report = run_slots(json.loads(args.credentials.read_text()), args.output)
        else:
            report = run(
                args.engine,
                json.loads(args.credentials.read_text()),
                args.output,
                validate_control=args.validate_control,
            )
    except BaseException as error:
        print(
            json.dumps({"status": "harness_failed", "error_type": type(error).__name__}), flush=True
        )
        return 1
    print(json.dumps({"status": report["status"], "cases": len(report["cases"])}), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
