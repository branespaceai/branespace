"""Reopen the original private observations and project a content-free public baseline."""

from __future__ import annotations

import json
import re
from pathlib import Path

from tools.compatibility.corrected_010 import (
    APPROVED,
    AUDITED_INDEX,
    LOCK,
    SDIST,
    WHEEL,
    json_value,
    read,
    require,
    sha,
)

_ORDERED = ("metadata_only_fresh_process", "restart_no_resumption_matrix")
_CASE = re.compile(r"(?m)^test_\w+ \((tests\.[\w.]+)\)(?: \.\.\.(?: (ok|FAIL|ERROR))?$|$)")


def _roster(ids: list[str], *, sort: bool = True) -> str:
    values = sorted(ids) if sort else ids
    return sha("".join(name + "\n" for name in values).encode())


def capture(index: Path, root: Path, additional: Path) -> dict:
    src = json_value(read(index, AUDITED_INDEX))
    files = src["integrity"]["files"]
    require(len(files) == 165, "wrong initial evidence inventory")
    for name, anchor in files.items():
        path = root / name
        require(
            not Path(name).is_absolute() and ".." not in Path(name).parts,
            "invalid private source path",
        )
        raw = read(path, anchor["sha256"])
        require(len(raw) == anchor["bytes"], "wrong original length")

    def anchor(name: str) -> dict:
        return files[name]

    def original(name: str) -> bytes:
        return read(root / name, anchor(name)["sha256"])

    # Prove the retained outputs of the two independent build locations again.
    subject = src["subject"]
    require(subject["verified_rebuild_wheel"] != subject["original_wheel"], "same build location")
    require(
        original(subject["verified_rebuild_wheel"]) == original(subject["original_wheel"]),
        "rebuild mismatch",
    )
    original_sdist = Path(subject["original_wheel"]).parent / "branespace-0.1.0.tar.gz"
    require(
        sha(original(subject["lock"])) == LOCK
        and sha(original(subject["original_wheel"])) == WHEEL,
        "wrong subject",
    )
    require(
        read(root / original_sdist, SDIST) == original(subject["sdist"]), "sdist rebuild mismatch"
    )
    rows = {}
    for gate, item in src["stock_procedures"].items():
        row = {"original": item["stock"], "disposition": item["status"]}
        if "record" in item:
            record = original(item["record"])
            row["stock_record"] = json.loads(record)
            row["stock_record_sha256"] = sha(record)
        row["failed_attempts"] = [
            {
                "exit": failure["exit"],
                "child": anchor(failure["child"]),
                "coordinator": anchor(failure["coordinator"]),
            }
            for failure in item.get("original_failures", [])
        ]
        rows[gate] = row

    obs = src["observations"]
    corrections = {}
    for key in ("sigkill", "sqlite", "sigterm"):
        item = obs[key]
        require(item["verifier"] == APPROVED[key], f"wrong reviewed {key} source")
        log = original(item["log"]).decode()
        ids = re.findall(r"(?m)^test_\w+ \((tests\.[\w.]+)\)(?:\s*\.\.\.|\s*$)", log)
        require(
            len(set(ids)) == len(ids) == item["run"] and _roster(ids) == item["test_ids_sha256"],
            "case-set mismatch",
        )
        require(set(item["required_test_ids"]) <= set(ids), "required corrected case missing")
        require(
            re.search(r"(?m)^OK$", log) and not re.search(r"(?m)^(?:FAILED|OK \(skipped=)", log),
            "case run failed or skipped",
        )
        total = sum(map(int, re.findall(r"(?m)^Ran (\d+) tests? in ", log)))
        require(total == len(ids), "incorrect case count")
        corrections[key] = {
            "verifier": item["verifier"],
            "fact": item["fact"],
            "required_test_ids": item["required_test_ids"],
            "run": total,
            "test_ids_sha256": _roster(ids),
            "original_log": anchor(item["log"]),
        }
    negative = json.loads(original(obs["sqlite"]["negative_controls"]))
    required_sql = {s.rsplit(".", 1)[-1] for s in obs["sqlite"]["required_test_ids"]}
    require(
        set(negative) == required_sql
        and all(
            v == {"failureAtMissingNativeSqliteFull": True, "fixtureTriggerRemoved": True}
            for v in negative.values()
        ),
        "disk fault control disagrees",
    )
    corrections["sqlite"]["native_negative_controls"] = negative
    corrections["sqlite"]["original_pre_effect_fault_observed"] = json.loads(
        original(obs["sqlite"]["original_pre"])
    )["nativeSqliteFullObserved"]
    require(
        corrections["sqlite"]["original_pre_effect_fault_observed"] is False,
        "original fault disposition changed",
    )
    crash = corrections["sigkill"]["required_test_ids"][0]
    for gate in _ORDERED:
        item = src["stock_procedures"][gate]
        raw = original(item["original_failures"][0]["child"]).decode()
        sequence = _CASE.findall(raw)
        ids = [name for name, _ in sequence]
        require(
            len(set(ids)) == len(ids) == 19
            and _roster(ids) == item["ids_sha256"]
            and _roster(ids, sort=False) == item["original_order_sha256"]
            and [name for name, status in sequence if status != "ok"] == [crash]
            and "FAILED (failures=1)" in raw,
            "original order or the independently exercised case changed",
        )
        rows[gate]["original_order"] = ids
        rows[gate]["corrected_case"] = crash

    failed_digest = "e9ad75e110ba9c6f7386128761b0b6dd037887e0e74f8126f755a15ff4a24951"
    failed = json_value(read(additional / failed_digest, failed_digest))
    read(additional / failed["stock_log_sha256"], failed["stock_log_sha256"])
    require(
        failed["original_aggregate"]["passed"] is False and failed["stock_dispatcher_exit"] == 2,
        "original failed verifier changed",
    )
    later_digest = "a4fb235dd1509ff4d9549b002c21d9b4e4770d9dcc6f80c80de5882f2cfeac8b"
    later = json_value(read(additional / later_digest, later_digest))
    for digest in later["source_sha256"].values():
        read(additional / digest, digest)
    original_fast = obs["nonlive_original"]
    presenter = obs["presenter"]
    return {
        "original_index_sha256": AUDITED_INDEX,
        "procedures": rows,
        "corrections": corrections,
        "original_artifacts": sorted(
            files.values(), key=lambda item: (item["sha256"], item["bytes"])
        ),
        "original_blocking_run": {
            "original_fast_timeout_seconds": original_fast["fast_timeout_seconds"],
            "original_fast_observed": original_fast["outcomes_with_immediately_adjacent_status"],
            "original_fast_without_outcome": original_fast["without_adjacent_status"],
            "original_focused_in_blocking_run": original_fast["focused_in_blocking_run"],
            "separate_original_focused_failures": original_fast["focused_failures"],
            "separate_original_focused_log": anchor(original_fast["focused_log"]),
            "previous_corrected_fast_postcheck": obs["corrected_fast"][
                "installed_environment_postcheck"
            ],
            "previous_corrected_fast_log": anchor(obs["corrected_fast"]["log"]),
            "source_acl_attempt": {
                "original_sha256": failed_digest,
                "verifier": failed["verifier"],
                "stock_log_sha256": failed["stock_log_sha256"],
                "stock_exit": failed["stock_dispatcher_exit"],
                "outer_exit": failed["wrapper_exit"],
                "stop_signal": failed["intentional_stop"]["signal"],
                "case_errors": failed["exact_failed_ids_and_subtest_counts"],
                "registered_ids_before_stop": failed["registered_ids_emitted_before_stop"],
            },
        },
        "original_presenter": {
            "completed_phases": presenter["first_native_passes"],
            "failed_phase": presenter["failed_phase"],
            "subsequent_attempt": {
                "original_sha256": later_digest,
                "disposition": later["disposition"],
                "failed_phase": later["failed_phase"],
                "completed_phases": later["six_original_passed_phases"],
                "reported_by_stock_gate": later["reported_by_stock_gate"],
                "nested_originals_sha256": later["nested_originals_sha256"],
            },
            "attempt": anchor(presenter["original_full_attempt"]),
            "native_failure_sha256": presenter["raw_phase_failure_sha256"],
            "separate_chrome_sha256": presenter["chrome_row_sha256"],
            "separate_onboarding": anchor(presenter["separate_unchanged_stock_onboarding"]),
        },
        "original_live": {
            "status": obs["four_role"]["status"],
            "outcome": anchor(obs["four_role"]["outcome"]),
        },
        "nonblocking_snapshot": {
            key: value
            for key, value in src["reported_remaining_nonblocking"].items()
            if key != "snapshot"
        }
        | {"evidence": anchor(src["reported_remaining_nonblocking"]["snapshot"])},
    }


def remaining_status(path: Path, expected_digest: str) -> dict:
    """Project the operator's separately selected, dated nonblocking run."""
    from tools.compatibility.corrected_010 import CORE, PLUGINS, WEB

    doc = json_value(read(path, expected_digest))
    require(
        doc["schema"] == "separate-extended-status-v1"
        and doc["pins"] == {"core": CORE, "plugins": PLUGINS, "web": WEB}
        and doc["wheelSha256"] == "sha256:" + WHEEL
        and doc["lockSha256"] == "sha256:" + LOCK
        and doc["sdistSha256"] == "sha256:" + SDIST
        and doc["selection"]["first-stable-remaining"]
        == {
            "test_count": 25434,
            "test_id_sha256": "9328e8aa12423faa380096002fd3bca2dc4469fcd2757859dfd624f2e5ba3083",
        },
        "separate extended observation has the wrong subject or roster",
    )
    stock_exit = doc["stockExit"]["exitCode"] if doc["stockExit"] is not None else None
    status = doc["status"]
    if status == "passed":
        require(
            stock_exit == 0
            and doc["stockCommandPassed"] is True
            and doc["phaseMarkers"] == ["start", "passed"]
            and doc["selectedLaneMatches"] is True
            and doc["stockCoverage"]["accountedIds"] == 25434
            and not doc["failureIds"]
            and not doc["fixtureFailureIds"]
            and not doc["stockProcessOpen"],
            "separate extended pass lacks full stock evidence",
        )
    return {
        "as_of_utc": doc["asOfUtc"],
        "status": status,
        "capacity": 25434,
        "observed": doc["observedCases"],
        "evidence_sha256": expected_digest,
        "log_sha256": doc["observedLogSha256"],
        "stock_exit": stock_exit,
        "stock_process_open": doc["stockProcessOpen"],
        "stock_pass": status == "passed",
    }


def validate_remaining(data: dict, first: dict) -> None:
    from datetime import UTC, datetime

    states = {
        "not_started",
        "in_progress",
        "starting_or_collecting_exit",
        "launch_or_exit_unconfirmed",
        "unconfirmed_end_with_live_process",
        "unverified",
        "interrupted",
        "launch_error",
        "timed_out",
        "failed",
        "passed",
    }
    require(
        set(data)
        == {
            "as_of_utc",
            "status",
            "capacity",
            "observed",
            "evidence_sha256",
            "log_sha256",
            "stock_exit",
            "stock_process_open",
            "stock_pass",
        }
        and data["capacity"] == 25434
        and data["status"] in states,
        "wrong nonblocking observation",
    )
    require(
        set(data["observed"]) == set(first["observed"])
        and all(
            type(v) is int and 0 <= v <= 25434
            for key, v in data["observed"].items()
            if key != "skipReportsObserved"
        )
        and type(data["observed"]["skipReportsObserved"]) is int
        and data["observed"]["skipReportsObserved"] >= 0,
        "invalid nonblocking counts",
    )
    for key in ("evidence_sha256", "log_sha256"):
        require(
            isinstance(data[key], str) and re.fullmatch(r"[a-f0-9]{64}", data[key]),
            "invalid nonblocking original digest",
        )
    time = datetime.fromisoformat(data["as_of_utc"])
    require(
        time.tzinfo == UTC and time >= datetime.fromisoformat(first["as_of_utc"]),
        "nonblocking observation predates original status",
    )
    require(
        type(data["stock_process_open"]) is bool
        and type(data["stock_pass"]) is bool
        and (data["stock_exit"] is None or type(data["stock_exit"]) is int)
        and data["stock_pass"] == (data["status"] == "passed"),
        "nonblocking terminal status disagrees",
    )
    if data["stock_pass"]:
        require(
            data["stock_exit"] == 0
            and not data["stock_process_open"]
            and not any(
                data["observed"][k]
                for k in ("failedAtLeast", "erroredAtLeast", "unexpectedSuccessesAtLeast")
            ),
            "failed or running nonblocking suite cannot be a pass",
        )
    if data["status"] == "in_progress":
        require(
            data["stock_process_open"] and data["stock_exit"] is None,
            "nonblocking process state differs",
        )
