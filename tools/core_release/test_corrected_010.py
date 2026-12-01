"""Portable controls for the separately versioned first-stable reader, using synthetic data."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.compatibility import corrected_010 as fixed
from tools.compatibility import corrected_010_nonlive as blocking
from tools.compatibility import corrected_010_report as reader
from tools.compatibility.corrected_010_close import validate_clean


class CorrectedVerifierControls(unittest.TestCase):
    def test_substituted_original_bytes_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "original"
            path.write_bytes(b"fixture")
            self.assertEqual(fixed.read(path, fixed.sha(b"fixture")), b"fixture")
            with self.assertRaisesRegex(fixed.VerificationError, "digest mismatch"):
                fixed.read(path, fixed.sha(b"replacement"))
            alias = path.with_suffix(".link")
            alias.symlink_to(path)
            with self.assertRaisesRegex(fixed.VerificationError, "regular file"):
                fixed.read(alias, fixed.sha(b"fixture"))

    def test_duplicate_status_keys_are_refused(self):
        with self.assertRaisesRegex(fixed.VerificationError, "duplicate JSON key"):
            fixed.json_value(b'{"case":{"x":"failed","x":"passed"}}')

    def test_incomplete_extended_outcome_cannot_be_promoted(self):
        from tools.compatibility.corrected_010_capture import validate_remaining

        counts = {
            "failedAtLeast": 1,
            "erroredAtLeast": 0,
            "unexpectedSuccessesAtLeast": 0,
            "skipReportsObserved": 1,
        }
        first = {"as_of_utc": "2026-12-01T10:00:00Z", "observed": counts}
        state = {
            "as_of_utc": "2026-12-01T11:00:00Z",
            "status": "in_progress",
            "capacity": 25434,
            "observed": counts,
            "evidence_sha256": "a" * 64,
            "log_sha256": "b" * 64,
            "stock_exit": None,
            "stock_process_open": True,
            "stock_pass": False,
        }
        validate_remaining(state, first)
        for changes in (
            {"stock_pass": True},
            {"stock_exit": 0},
            {"status": "passed", "stock_pass": True, "stock_exit": 0, "stock_process_open": False},
            {"capacity": 1},
        ):
            with self.subTest(changes=changes), self.assertRaises(fixed.VerificationError):
                validate_remaining({**state, **changes}, first)

    def test_substituted_or_missing_attested_baseline_refused(self):
        inp = self._report({"procedures": {}})
        for field in ("baseline", "product", "schema", "installation", "verifier_sources"):
            with self.subTest(field=field), self.assertRaises(fixed.VerificationError):
                reader.summarize({**inp, field: {}}, {}, {}, self._sources())
        with self.assertRaisesRegex(fixed.VerificationError, "unexpected verification report"):
            reader.summarize({**inp, "result": "passed"}, {}, {}, self._sources())

    def test_stock_status_is_never_promoted_by_a_correction_without_the_originals(self):
        rows = self._rows()
        source = self._sources()
        original = {
            "procedures": rows,
            "corrections": {k: {"verifier": v} for k, v in fixed.APPROVED.items()},
            "nonblocking_snapshot": {},
        }
        inp = self._report(original)
        registry = {"procedures": {k: {"evidence_source": "direct"} for k in rows}}
        with patch.object(reader, "BASELINE", fixed.sha(fixed.canonical(original))):
            result = reader.summarize(inp, {}, registry, source)
            self.assertEqual(result["stock_records"], 0)
            self.assertFalse(result["blocking_fast_focused_verified"])
            self.assertFalse(result["coverage_complete"])
            self.assertEqual(result["counts"]["corrected_case_pass"], 4)
            self.assertEqual(result["counts"]["separately_composited_case_coverage"], 2)
            self.assertIn(reader.FINAL, result["unverified"])
            for subject in ("wrong", next(iter(rows))):
                with self.subTest(subject=subject), self.assertRaises(fixed.VerificationError):
                    reader.summarize(
                        {**inp, "subsequent_stock": {subject: {"sha256": "0" * 64, "record": {}}}},
                        {},
                        registry,
                        source,
                    )

    def test_stock_derived_cannot_be_submitted_without_both_genuine_inputs(self):
        rows = self._rows()
        original = {"procedures": rows, "corrections": {}, "nonblocking_snapshot": {}}
        inp = self._report(original)
        gate = "fixture_gate_0"
        registry = {"procedures": {k: {"evidence_source": "four_role_derived"} for k in rows}}
        inp["subsequent_stock"] = {gate: {"sha256": fixed.sha(b"{}"), "record": {}}}
        with (
            patch.object(reader, "BASELINE", fixed.sha(fixed.canonical(original))),
            self.assertRaisesRegex(fixed.VerificationError, "both original live records"),
        ):
            reader.summarize(inp, {}, registry, self._sources())

    def test_dropped_case_new_skip_changed_skip_and_failed_case_refuse(self):
        cases = {"a": "passed", "b": {"skipped": "supported fixture absent"}}
        previous = {"b": "supported fixture absent"}
        with (
            patch.dict(blocking.ROSTERS, focused=blocking.roster(set(cases))),
            patch.dict(blocking.PRIOR_SKIPS, focused=fixed.sha(fixed.canonical(previous))),
        ):
            self.assertEqual(
                blocking.check_lane("focused", cases, previous),
                {"run": 2, "passed": 1, "skipped": 1},
            )
            self.assertEqual(
                blocking.check_lane("focused", {"a": "passed", "b": "passed"}, previous)["passed"],
                2,
            )
            for ledger in (
                {"a": "passed"},
                {"a": "passed", "c": "passed"},
                {**cases, "a": {"skipped": "timeout"}},
                {**cases, "b": {"skipped": "another reason"}},
                {**cases, "a": "failed"},
            ):
                with self.subTest(ledger=ledger), self.assertRaises(fixed.VerificationError):
                    blocking.check_lane("focused", ledger, previous)
            with self.assertRaisesRegex(fixed.VerificationError, "skip control changed"):
                blocking.check_lane("focused", cases, {**previous, "a": "timeout"})

    def test_fast_whole_original_roster_and_two_passing_controls(self):
        old = {"original": "passed"}
        cases = {**old, **dict.fromkeys(blocking.EXTRA, "passed")}
        with (
            patch.dict(
                blocking.ROSTERS,
                fast=blocking.roster(set(cases)),
                original_fast=blocking.roster(set(old)),
            ),
            patch.dict(blocking.PRIOR_SKIPS, fast=fixed.sha(fixed.canonical({}))),
        ):
            self.assertEqual(blocking.check_lane("fast", cases, {})["passed"], 3)
            for name in blocking.EXTRA:
                with self.subTest(name=name), self.assertRaises(fixed.VerificationError):
                    blocking.check_lane("fast", {**cases, name: {"skipped": "unavailable"}}, {})
            with self.assertRaises(fixed.VerificationError):
                blocking.check_lane(
                    "fast", {"changed": "passed", **dict.fromkeys(blocking.EXTRA, "passed")}, {}
                )

    def test_binding_of_source_changes_and_verifier_commit_is_required(self):
        repo = Path("unused")

        def fake_git(_, *args):
            if args[0] == "merge-base":
                return b""
            if args[0] == "rev-parse":
                return fixed.PACKAGE_TREE.encode()
            if "--name-only" in args:
                return b"branespace/kernel/runtime.py\0"
            self.fail("unsafe delta read")

        with (
            patch.object(fixed, "git", side_effect=fake_git),
            self.assertRaisesRegex(fixed.VerificationError, "unapproved difference"),
        ):
            fixed.verify_sources([repo])
        with (
            patch.object(fixed, "git", side_effect=subprocess.CalledProcessError(1, ["git"])),
            self.assertRaisesRegex(fixed.VerificationError, "missing reviewed history"),
        ):
            fixed.verify_sources([repo])

    def test_final_source_observation_binds_all_47_exact_prior_dispositions(self):
        report = {"fixture": "first", "final_clean": None}
        final = {
            "core": fixed.CORE,
            "plugins": fixed.PLUGINS,
            "command": "verify-clean-pins",
            "exit_code": 0,
            "started_at_utc": "2026-12-01T10:00:00+00:00",
            "completed_at_utc": "2026-12-01T10:00:03+00:00",
            "prerequisite_report_sha256": fixed.sha(fixed.canonical(report)),
            "stdout_sha256": "a" * 64,
            "stderr_sha256": "b" * 64,
        }
        report["final_clean"] = final
        validate_clean(report, [reader.FINAL])
        with self.assertRaisesRegex(fixed.VerificationError, "other 47"):
            validate_clean(report, [reader.FINAL, "missing"])
        for k, value in (
            ("exit_code", False),
            ("core", "0" * 40),
            ("prerequisite_report_sha256", "0" * 64),
        ):
            with self.subTest(k=k), self.assertRaises(fixed.VerificationError):
                validate_clean({**report, "final_clean": {**final, k: value}}, [reader.FINAL])
        with self.assertRaises(fixed.VerificationError):
            validate_clean({**report, "fixture": "different evidence"}, [reader.FINAL])

    def test_failed_installed_and_process_postconditions_do_not_pass(self):
        data = {
            "core": fixed.CORE,
            "verifier": fixed.G,
            "wheel_sha256": fixed.WHEEL,
            "lock_sha256": fixed.LOCK,
            "commands": blocking.COMMANDS,
            "phase_seconds": dict.fromkeys(blocking.PHASES, 1),
            "exit_code": 1,
            "source_before": {},
            "source_after": {},
            "installed_before": {},
            "installed_after": {"changed": True},
        }
        for patch_data, reason in (
            ({}, "dispatcher failed"),
            ({"exit_code": 0}, "postcondition failed"),
            ({"commands": [["validate"]]}, "phase execution"),
            ({"verifier": fixed.CORE}, "combined subject"),
        ):
            with (
                self.subTest(patch_data=patch_data),
                self.assertRaisesRegex(fixed.VerificationError, reason),
            ):
                blocking.validate_nonlive({**data, **patch_data})

    def _rows(self):
        required = set(reader.CORRECTED) | reader.COMPOSITES | {reader.FINAL, reader.NONLIVE}
        names = required | {f"fixture_gate_{index}" for index in range(48 - len(required))}
        return {name: {"original": "no completed stock record"} for name in names}

    def _sources(self):
        return {role: {"commit": pin} for role, pin in fixed.APPROVED.items()}

    def _report(self, baseline):
        return {
            "schema": fixed.RULE,
            "product": fixed.SUBJECT,
            "installation": {
                "package_files": fixed.INSTALLED_FILES,
                "inventory_sha256": fixed.INSTALLED_INVENTORY,
            },
            "verifier_sources": self._sources(),
            "baseline": baseline,
            "subsequent_stock": {},
            "remaining_latest": None,
            "blocking": None,
            "final_clean": None,
        }


if __name__ == "__main__":
    unittest.main()
