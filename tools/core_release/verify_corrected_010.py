"""Independently verify the separately named 0.1.0 corrected-verifier sidecar."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.compatibility.corrected_010 import (
    RULE,
    SUBJECT,
    canonical,
    frozen_inputs,
    installed_inventory,
    json_value,
    read,
    require,
    sha,
    verify_sources,
)
from tools.compatibility.corrected_010_capture import capture, remaining_status
from tools.compatibility.corrected_010_close import run_clean
from tools.compatibility.corrected_010_nonlive import capture_nonlive
from tools.compatibility.corrected_010_report import summarize


def main(args: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for mode in ("capture", "inspect", "verify", "close"):
        command = sub.add_parser(mode)
        command.add_argument("--lock", required=True, type=Path)
        command.add_argument("--wheel", required=True, type=Path)
        command.add_argument("--sdist", required=True, type=Path)
        command.add_argument("--source-repo", required=True, type=Path, action="append")
        command.add_argument("--installed-site", required=mode == "capture", type=Path)
        if mode == "capture":
            command.add_argument("--index", required=True, type=Path)
            command.add_argument("--original-root", required=True, type=Path)
            command.add_argument("--additional-originals", required=True, type=Path)
            command.add_argument(
                "--stock-record",
                nargs=3,
                metavar=("GATE", "SHA256", "FILE"),
                action="append",
                default=[],
            )
            command.add_argument("--blocking-summary", type=Path)
            command.add_argument("--blocking-sha256")
            command.add_argument("--prior-case-logs", type=Path)
            command.add_argument("--remaining-status", type=Path)
            command.add_argument("--remaining-sha256")
            command.add_argument("--output", type=Path, required=True)
        else:
            command.add_argument("--report", type=Path, required=True)
            command.add_argument("--expected-sha256", required=True)
        if mode == "close":
            command.add_argument("--frozen-core", required=True, type=Path)
            command.add_argument("--frozen-plugins", required=True, type=Path)
            command.add_argument("--output", required=True, type=Path)
        if mode == "verify":
            command.add_argument("--require-all", action="store_true")
    options = parser.parse_args(args)
    try:
        lock, registry = frozen_inputs(options.lock, options.wheel, options.sdist)
        sources = verify_sources(options.source_repo)
        if options.action == "capture":
            entries = {}
            for gate, expected, filename in options.stock_record:
                require(gate not in entries, "duplicate stock record input")
                raw = read(Path(filename), expected)
                value = json_value(raw)
                require(
                    canonical(value) == raw,
                    "additional record is not an original canonical stock record",
                )
                entries[gate] = {"sha256": expected, "record": value}
            requested = (options.blocking_summary, options.blocking_sha256, options.prior_case_logs)
            require(
                all(requested) or not any(requested),
                "all three blocking evidence inputs are required",
            )
            blocking = capture_nonlive(*requested) if all(requested) else None
            require(
                bool(options.remaining_status) == bool(options.remaining_sha256),
                "separate status requires an independently measured SHA",
            )
            remaining = (
                remaining_status(options.remaining_status, options.remaining_sha256)
                if options.remaining_status
                else None
            )
            report = {
                "schema": RULE,
                "product": SUBJECT,
                "installation": installed_inventory(options.wheel, options.installed_site),
                "verifier_sources": sources,
                "baseline": capture(
                    options.index, options.original_root, options.additional_originals
                ),
                "subsequent_stock": entries,
                "remaining_latest": remaining,
                "blocking": blocking,
                "final_clean": None,
            }
            result = summarize(report, lock, registry, sources)
            payload = canonical(report)
            with options.output.open("xb") as stream:
                stream.write(payload)
            result["report_sha256"] = sha(payload)
        else:
            raw = read(options.report, options.expected_sha256)
            report = json_value(raw)
            require(canonical(report) == raw, "sidecar is not canonical JSON")
            if options.installed_site:
                require(
                    installed_inventory(options.wheel, options.installed_site)
                    == report["installation"],
                    "installed product mismatch",
                )
            result = summarize(report, lock, registry, sources)
            if options.action == "close":
                require(
                    result["unverified"] == ["pre_closeout_clean_source_worktrees"]
                    and result["blocking_fast_focused_verified"],
                    "other 47 procedures must be covered before final clean-source verification",
                )
                report["final_clean"] = run_clean(
                    raw, options.lock, options.frozen_core, options.frozen_plugins
                )
                result = summarize(report, lock, registry, sources)
                raw = canonical(report)
                with options.output.open("xb") as stream:
                    stream.write(raw)
            result["report_sha256"] = sha(raw)
        print(json.dumps(result, indent=2, sort_keys=True))
        if options.action == "verify":
            return int(
                not result["blocking_fast_focused_verified"]
                or (options.require_all and not result["coverage_complete"])
            )
        return 0
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        subprocess.SubprocessError,
        RuntimeError,
    ) as exc:
        print(f"Verification refused: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
