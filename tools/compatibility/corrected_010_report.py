"""Compute first-stable coverage from separately bound evidence without issuing a stock audit."""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from tools.compatibility.compatibility_lock import validate_acceptance_evidence_bytes
from tools.compatibility.corrected_010 import (
    APPROVED,
    BASELINE,
    INSTALLED_FILES,
    INSTALLED_INVENTORY,
    RULE,
    SUBJECT,
    canonical,
    require,
    sha,
)
from tools.compatibility.corrected_010_capture import validate_remaining
from tools.compatibility.corrected_010_close import validate_clean
from tools.compatibility.corrected_010_nonlive import validate_nonlive
from tools.release_gate_runner.publication import inventory_audit, validate_direct_contents

CORRECTED = {
    "computer_t1_process_crash": "sigkill",
    "sqlite_full_post_effect": "sqlite",
    "sqlite_full_pre_effect": "sqlite",
    "server_sigterm": "sigterm",
}
COMPOSITES = {"metadata_only_fresh_process", "restart_no_resumption_matrix"}
FINAL = "pre_closeout_clean_source_worktrees"
LIVE_PAIR = ("four_role_cli_live", "four_role_http_live")
NONLIVE = "core_non_live_test_suite"
CLAIMS = {
    "original_stock_pass",
    "subsequent_stock_pass",
    "corrected_case_pass",
    "separately_composited_case_coverage",
    "corrected_blocking_dispatch_pass",
    "subsequent_clean_source_readback",
}


def summarize(report: dict, lock: dict, registry: dict, sources: dict) -> dict:
    require(
        set(report)
        == {
            "schema",
            "product",
            "installation",
            "verifier_sources",
            "baseline",
            "subsequent_stock",
            "remaining_latest",
            "blocking",
            "final_clean",
        },
        "unexpected verification report fields",
    )
    require(
        report["schema"] == RULE and report["product"] == SUBJECT,
        "wrong release or acceptance rule",
    )
    require(
        report["installation"]
        == {"package_files": INSTALLED_FILES, "inventory_sha256": INSTALLED_INVENTORY},
        "wrong package installation",
    )
    require(report["verifier_sources"] == sources, "verifier Git comparison differs")
    baseline = report["baseline"]
    require(
        sha(canonical(baseline)) == BASELINE,
        "original results or corrected native observations changed",
    )
    if report["remaining_latest"] is not None:
        validate_remaining(report["remaining_latest"], baseline["nonblocking_snapshot"])
    rows = baseline["procedures"]
    require(
        set(rows) == set(registry["procedures"]) and len(rows) == 48,
        "original 48 procedures required",
    )
    records, disposition = {}, {}
    for gate, baseline_row in rows.items():
        disposition[gate] = "unverified"
        if "stock_record" in baseline_row:
            raw = canonical(baseline_row["stock_record"])
            require(
                sha(raw) == baseline_row["stock_record_sha256"], "changed original stock record"
            )
            records[gate] = raw
            disposition[gate] = "original_stock_pass"
    for gate, item in report["subsequent_stock"].items():
        require(gate in rows and gate not in records, "unknown or duplicate stock record")
        require(set(item) == {"sha256", "record"}, "unexpected subsequent stock fields")
        records[gate] = canonical(item["record"])
        require(sha(records[gate]) == item["sha256"], "changed subsequent stock record")
        disposition[gate] = "subsequent_stock_pass"

    audit = inventory_audit(records)
    for gate, raw in records.items():
        if registry["procedures"][gate]["evidence_source"] == "four_role_derived":
            require(
                all(name in records for name in LIVE_PAIR),
                "derived evidence needs both original live records",
            )
            validate_acceptance_evidence_bytes(
                raw, gate_id=gate, lock=lock, procedures=registry, audit=audit
            )
        else:
            validate_direct_contents(
                raw, gate_id=gate, lock=lock, procedures=registry, final_inventory=None
            )
    if all(name in records for name in LIVE_PAIR):
        catalogs = {
            (report["subsequent_stock"].get(name, {}).get("record") or rows[name]["stock_record"])[
                "four_role_details"
            ]["combined_catalog_sha256"]
            for name in LIVE_PAIR
        }
        require(len(catalogs) == 1, "live surfaces used different catalogs")
    if FINAL in records:
        # The old stock final row is evidence for its own original 47 prerequisites only.
        require(set(records) == set(rows), "stock final row needs all original stock prerequisites")
        import json

        originals = {gate: json.loads(raw) for gate, raw in records.items()}
        when = datetime.fromisoformat(originals[FINAL]["started_at_utc"])
        require(
            all(
                datetime.fromisoformat(item["completed_at_utc"]) <= when
                for gate, item in originals.items()
                if gate != FINAL
            ),
            "stock source verification ran too early",
        )

    for gate, correction in CORRECTED.items():
        require(
            baseline["corrections"][correction]["verifier"] == APPROVED[correction],
            "wrong corrective source",
        )
        if gate not in report["subsequent_stock"]:
            disposition[gate] = "corrected_case_pass"
    for gate in COMPOSITES:
        if gate not in report["subsequent_stock"]:
            disposition[gate] = "separately_composited_case_coverage"
    blocking = None
    if report["blocking"] is not None:
        blocking = validate_nonlive(report["blocking"])
        if NONLIVE not in records:
            disposition[NONLIVE] = "corrected_blocking_dispatch_pass"
    if report["final_clean"] is not None:
        require(blocking is not None, "final observation requires completed blocking tests")
        validate_clean(
            report, sorted(gate for gate, state in disposition.items() if state not in CLAIMS)
        )
        disposition[FINAL] = "subsequent_clean_source_readback"
    status = Counter(disposition.values())
    missing = sorted(gate for gate, state in disposition.items() if state not in CLAIMS)
    return {
        "schema": RULE,
        "core": SUBJECT["core"],
        "procedure_count": len(rows),
        "stock_records": len(records),
        "blocking_fast_focused_verified": blocking is not None,
        "blocking_cases": blocking,
        "counts": dict(sorted(status.items())),
        "unverified": missing,
        "coverage_complete": not missing and blocking is not None,
        "procedure_dispositions": disposition,
        "remaining_extended_as_of": report["remaining_latest"] or baseline["nonblocking_snapshot"],
    }
