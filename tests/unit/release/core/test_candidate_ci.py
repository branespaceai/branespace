from __future__ import annotations

import contextlib
import io
import os
import re
import sys
import unittest
from unittest.mock import patch

import yaml

from tools.development import candidate_ci

_ROOT = candidate_ci.REPOSITORY_ROOT


class CandidateCITests(unittest.TestCase):
    def test_workflow_selects_the_candidate_commit_and_both_lanes_only(self):
        content = (_ROOT / ".github/workflows/candidate.yml").read_text()
        workflow = yaml.safe_load(content)
        # GitHub uses 'on' as a key; PyYAML's default schema parses it as True.
        self.assertEqual(
            workflow[True], {"push": {"branches": ["candidate/**"]}, "workflow_dispatch": None}
        )
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        self.assertEqual(set(workflow["jobs"]), {"candidate"})
        job = workflow["jobs"]["candidate"]
        self.assertIn("github.event.deleted == false", job["if"])
        self.assertNotIn("environment", job)
        self.assertNotIn("secrets.", content)
        self.assertNotIn("pull_request_target", content)
        steps = job["steps"]
        actions = [step["uses"] for step in steps if "uses" in step]
        self.assertEqual(
            [action.split("@")[0] for action in actions],
            ["actions/checkout", "actions/setup-python"],
        )
        self.assertTrue(all(re.fullmatch(r".+@[0-9a-f]{40}", action) for action in actions))
        self.assertEqual(
            steps[0]["with"],
            {
                "ref": "${{ github.sha }}",
                "path": "branespace",
                "fetch-depth": 0,
                "persist-credentials": False,
            },
        )
        self.assertIn(
            'git -C ../branespace_plugins checkout --quiet --detach "$PLUGINS_SHA"', content
        )
        self.assertIn("official-plugin-archives.json", content)
        commands = [s["run"] for s in steps if "tools.development.candidate_ci" in s.get("run", "")]
        self.assertEqual(
            commands,
            [f"python -B -m tools.development.candidate_ci {lane}" for lane in candidate_ci.LANES],
        )
        self.assertIn("steps.install.outcome == 'success'", steps[-1]["if"])
        self.assertNotIn("release.py", content)

    @unittest.skipUnless(
        os.name == "posix", "the candidate job uses the POSIX test-worker environment"
    )
    def test_actual_runner_reports_skip_failure_and_missing_completion_separately(self):
        fixture = """
import os, sys, unittest
from tools.release_gate_runner import nonlive_tests as workers
from tools.repository import test_tiers as tiers
assert workers.has_closed_environment()
assert "BRANESPACE_CI_TEST_MARKER" not in os.environ
class Cases(unittest.TestCase):
    def test_case(self):
        if sys.argv[1] == "fail":
            self.fail("controlled failure")
    @unittest.skip("controlled skip")
    def test_skip(self):
        pass
suite = unittest.defaultTestLoader.loadTestsFromTestCase(Cases)
success = workers.run_selection({__name__: suite}, tuple(tiers._test_ids(suite)), 2, 1, eligible=set())
raise SystemExit(0 if success else 1)
"""
        cases = (
            (
                [sys.executable, "-B", "-c", fixture, "pass"],
                0,
                "passed",
                "2 tests run · 1 skip reports",
                " ... ok",
            ),
            (
                [sys.executable, "-B", "-c", fixture, "fail"],
                1,
                "failed",
                "2 tests run · 1 skip reports",
                "FAIL",
            ),
            (
                [sys.executable, "-B", "-c", "pass"],
                1,
                "failed",
                "before reporting complete coverage",
                "",
            ),
        )
        for command, status, outcome, totals, logged in cases:
            with (
                self.subTest(outcome=outcome, totals=totals),
                contextlib.redirect_stdout(io.StringIO()) as log,
                patch.dict(os.environ, {"BRANESPACE_CI_TEST_MARKER": "isolated"}),
            ):
                summary = io.StringIO()
                self.assertEqual(candidate_ci.report_lane("fast", command, summary), status)
                self.assertIn(f"**fast {outcome}**", summary.getvalue())
                self.assertIn(totals, summary.getvalue())
                self.assertIn(logged, log.getvalue())
                if logged:
                    self.assertIn("skipped 'controlled skip'", log.getvalue())
