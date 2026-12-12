from __future__ import annotations

import contextlib
import hashlib
import io
import os
import re
import select
import stat
import subprocess
import sys
import tempfile
import types
import unittest
import venv
from pathlib import Path
from unittest.mock import patch

import yaml

from tests.unit.release.web_shell_delivery.posix.fixtures import (
    await_fixture_startup_line,
    settle_fixture_process,
)
from tools.development import candidate_ci, hosted_ci_lanes
from tools.release_foundation.python_wheel import (
    QUALIFIED_PIP_VERSION,
    QUALIFIED_PIP_WHEEL_SHA256,
)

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


class HostedCILanesTests(unittest.TestCase):
    def test_ci_workflow_isolates_core_fast_golden_smoke_darwin_fast_and_macos_packages(self):
        content = (_ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        workflow = yaml.safe_load(content)
        jobs = workflow["jobs"]
        for job_id, job in jobs.items():
            if "uses" in job:
                self.assertTrue(
                    job["uses"].startswith("./.github/workflows/"),
                    f"unexpected reusable workflow in {job_id}: {job['uses']}",
                )
            for step in job.get("steps", ()):
                if "uses" in step:
                    self.assertRegex(step["uses"], r"^.+@[0-9a-f]{40}$")

        expected_if = "${{ inputs.focused_check == '' || inputs.focused_check == 'all' }}"
        for lane_id in ("core-fast", "core-golden-smoke", "core-darwin-fast"):
            self.assertIn(lane_id, jobs)
            self.assertNotIn("needs", jobs[lane_id])
            self.assertEqual(jobs[lane_id]["if"], expected_if)

        fast_steps = "\n".join(s.get("run", "") for s in jobs["core-fast"]["steps"])
        self.assertIn('venv="$RUNNER_TEMP/core-fast-venv"', fast_steps)
        self.assertIn("--require-hashes", fast_steps)
        self.assertIn("set -uo pipefail", fast_steps)
        self.assertIn('test "$run_status" -eq 0 && test -n "$receipt"', fast_steps)

        golden_job = jobs["core-golden-smoke"]
        self.assertEqual(golden_job["runs-on"], "ubuntu-24.04")
        golden_setup_py = [
            s for s in golden_job["steps"] if s.get("uses", "").startswith("actions/setup-python@")
        ]
        self.assertEqual(len(golden_setup_py), 1)
        self.assertIn(
            "branespace/tools/web_shell/linux/python_input.py",
            golden_setup_py[0]["with"]["cache-dependency-path"],
        )
        fast_setup_py = [
            s
            for s in jobs["core-fast"]["steps"]
            if s.get("uses", "").startswith("actions/setup-python@")
        ]
        self.assertNotIn(
            "python_input.py",
            fast_setup_py[0]["with"]["cache-dependency-path"],
        )
        golden_steps = "\n".join(s.get("run", "") for s in golden_job["steps"])
        self.assertIn("bootstrap-portable-linux-python", golden_steps)
        self.assertIn(
            '"$PORTABLE_PYTHON" -I -B -c "import branespace, numpy, pyodbc, usearch', golden_steps
        )
        self.assertIn("run-golden-smoke", golden_steps)
        self.assertIn("--require-linux-portable", golden_steps)

        darwin_job = jobs["core-darwin-fast"]
        self.assertEqual(darwin_job["runs-on"], "macos-15")
        diag_steps = [
            s for s in darwin_job["steps"] if "diagnose-darwin-rename" in s.get("run", "")
        ]
        self.assertEqual(len(diag_steps), 1)
        self.assertIs(diag_steps[0].get("continue-on-error"), True)
        darwin_runs = "\n".join(s.get("run", "") for s in darwin_job["steps"])
        self.assertIn('venv="$RUNNER_TEMP/core-darwin-venv"', darwin_runs)
        self.assertIn("run-darwin-fast", darwin_runs)

        macos_pkg_runs = "\n".join(s.get("run", "") for s in jobs["macos-packages"]["steps"])
        self.assertIn("'.[server]'", macos_pkg_runs)
        self.assertNotIn("hosted_ci_lanes", macos_pkg_runs)
        self.assertNotIn("test_macos_updates", macos_pkg_runs)

    def test_prepare_fast_and_golden_selections_enforce_lock_and_pip_hashes(self):
        expected_pip = f"pip=={QUALIFIED_PIP_VERSION} --hash=sha256:{QUALIFIED_PIP_WHEEL_SHA256}\n"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fast_req = root / "fast.txt"
            fast_pip = root / "fast-pip.txt"
            golden_req = root / "golden.txt"
            golden_pip = root / "golden-pip.txt"
            with (
                patch.object(hosted_ci_lanes.sys, "platform", "linux"),
                patch.object(hosted_ci_lanes.sys, "version_info", (3, 14, 5, "final", 0)),
            ):
                hosted_ci_lanes.prepare_fast_requirements(output=fast_req, pip_output=fast_pip)
                plugins_sha = hosted_ci_lanes.prepare_golden_selection(
                    requirements_output=golden_req, pip_output=golden_pip
                )
            self.assertRegex(plugins_sha, r"^[0-9a-f]{40}$")
            self.assertEqual(fast_pip.read_text(encoding="utf-8"), expected_pip)
            self.assertEqual(golden_pip.read_text(encoding="utf-8"), expected_pip)
            fast_names = {
                line.split("==", 1)[0].lower()
                for line in fast_req.read_text(encoding="utf-8").splitlines()
            }
            golden_names = {
                line.split("==", 1)[0].lower()
                for line in golden_req.read_text(encoding="utf-8").splitlines()
            }
            self.assertTrue(fast_names.isdisjoint(hosted_ci_lanes.PLUGIN_ONLY_PACKAGES))
            self.assertEqual(golden_names - fast_names, set(hosted_ci_lanes.PLUGIN_ONLY_PACKAGES))
            self.assertIn("setuptools", fast_names)
            self.assertIn("pyodbc", fast_names)

            with (
                patch.object(hosted_ci_lanes.sys, "platform", "darwin"),
                self.assertRaises(RuntimeError),
            ):
                hosted_ci_lanes.prepare_fast_requirements(output=fast_req, pip_output=fast_pip)
            with (
                patch.object(hosted_ci_lanes.sys, "platform", "linux"),
                self.assertRaises(RuntimeError),
            ):
                hosted_ci_lanes.main(["prepare-darwin-lock", "--pip-output", str(fast_pip)])

    def test_portable_linux_archive_cache_verifies_digest_and_evicts_corrupt_or_hardlinked_entries(
        self,
    ):
        payload = b"synthetic-portable-cpython-archive"
        digest = hashlib.sha256(payload).hexdigest()
        fake_target = types.SimpleNamespace(
            source_url="https://invalid.example/cpython.tar.zst",
            source_sha256=digest,
        )
        downloads = 0

        def fake_urlopen(url: str, *, timeout: int = 60):
            nonlocal downloads
            self.assertEqual(url, fake_target.source_url)
            self.assertEqual(timeout, 60)
            downloads += 1
            return io.BytesIO(payload)

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(hosted_ci_lanes, "input_for_architecture", return_value=fake_target),
            patch.object(hosted_ci_lanes.urllib.request, "urlopen", side_effect=fake_urlopen),
        ):
            cache_dir = Path(tmp) / "cache"
            cached = hosted_ci_lanes.ensure_portable_linux_python_archive(cache_dir=cache_dir)
            self.assertEqual(downloads, 1)
            self.assertEqual(cached.read_bytes(), payload)
            self.assertEqual(stat.S_IMODE(cached.lstat().st_mode), 0o600)

            cached.chmod(0o644)
            reused = hosted_ci_lanes.ensure_portable_linux_python_archive(cache_dir=cache_dir)
            self.assertEqual(reused, cached)
            self.assertEqual(downloads, 1)
            self.assertEqual(stat.S_IMODE(cached.lstat().st_mode), 0o600)

            cached.write_bytes(b"corrupted")
            repaired = hosted_ci_lanes.ensure_portable_linux_python_archive(cache_dir=cache_dir)
            self.assertEqual(repaired.read_bytes(), payload)
            self.assertEqual(downloads, 2)

            hardlink = Path(tmp) / "extra.link"
            os.link(repaired, hardlink)
            unlinked_repaired = hosted_ci_lanes.ensure_portable_linux_python_archive(
                cache_dir=cache_dir
            )
            self.assertEqual(unlinked_repaired.lstat().st_nlink, 1)
            self.assertEqual(downloads, 3)

            with (
                patch.object(
                    hosted_ci_lanes.urllib.request,
                    "urlopen",
                    return_value=io.BytesIO(b"wrong-bytes"),
                ),
                self.assertRaises(ValueError),
            ):
                unlinked_repaired.unlink()
                hosted_ci_lanes.ensure_portable_linux_python_archive(cache_dir=cache_dir)
            self.assertEqual(list(cache_dir.iterdir()), [])

    def test_target_inventories_resolve_and_darwin_rename_diagnostic_is_structured(self):
        self.assertEqual(len(hosted_ci_lanes.GOLDEN_SMOKE_TARGETS), 7)
        self.assertEqual(len(set(hosted_ci_lanes.GOLDEN_SMOKE_TARGETS)), 7)
        golden_loader = unittest.TestLoader()
        golden_suite = golden_loader.loadTestsFromNames(hosted_ci_lanes.GOLDEN_SMOKE_TARGETS)
        self.assertEqual(golden_loader.errors, [])
        self.assertEqual(golden_suite.countTestCases(), 7)

        darwin_loader = unittest.TestLoader()
        darwin_suite = darwin_loader.loadTestsFromNames(hosted_ci_lanes.DARWIN_FAST_TARGETS)
        self.assertEqual(darwin_loader.errors, [])
        self.assertGreater(darwin_suite.countTestCases(), 0)

        if sys.platform == "darwin":
            with tempfile.TemporaryDirectory() as tmp:
                summary = Path(tmp) / "summary.md"
                with (
                    contextlib.redirect_stdout(io.StringIO()) as out,
                    patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(summary)}),
                ):
                    report = hosted_ci_lanes.diagnose_darwin_rename()
                self.assertIn("DARWIN_RENAME_DIAGNOSTIC=", out.getvalue())
                self.assertIn("renameatx_np_probes", report)
                self.assertIn("stage_plugin_runtime_artifacts", report)
                self.assertIn("rename diagnostic", summary.read_text(encoding="utf-8"))

    def test_verify_installed_core_isolation_and_checkout_worker_origin(self):
        with tempfile.TemporaryDirectory() as tmp:
            venv_dir = Path(tmp).resolve() / "noneditable-venv"
            venv.EnvBuilder(with_pip=False).create(venv_dir)
            venv_python = (
                venv_dir / "Scripts" / "python.exe"
                if os.name == "nt"
                else venv_dir / "bin" / "python"
            )
            purelib = Path(
                subprocess.check_output(
                    [
                        str(venv_python),
                        "-I",
                        "-B",
                        "-c",
                        "import sysconfig; print(sysconfig.get_path('purelib'))",
                    ],
                    text=True,
                ).strip()
            ).resolve()
            installed_pkg = purelib / "branespace"
            installed_pkg.mkdir(parents=True)
            (installed_pkg / "__init__.py").write_text("__version__ = '0.1.0'\n", encoding="utf-8")
            for wheel_name in ("pyodbc", "numpy", "usearch"):
                (purelib / f"{wheel_name}.py").write_text("X = 1\n", encoding="utf-8")

            env = {"PATH": os.environ.get("PATH", ""), "LC_ALL": "C"}
            hosted_ci_lanes.verify_installed_core_isolation(
                str(venv_python),
                cwd=_ROOT,
                env=env,
                require_plugin_wheels=True,
            )

            # In the non-isolated (-B) worker context from REPOSITORY_ROOT, checkout wins for Core
            # while third-party packages resolve under sys.prefix.
            worker_probe = (
                "import branespace, numpy, pyodbc, usearch, sys\n"
                "from pathlib import Path\n"
                "checkout_root = Path.cwd().resolve()\n"
                "prefix = Path(sys.prefix).resolve()\n"
                "assert Path(branespace.__file__).resolve() == checkout_root / 'branespace' / '__init__.py'\n"
                "for mod in (numpy, pyodbc, usearch):\n"
                "    assert Path(mod.__file__).resolve().is_relative_to(prefix)\n"
            )
            completed = subprocess.run(
                [str(venv_python), "-B", "-c", worker_probe],
                cwd=_ROOT,
                env=env,
                stdin=subprocess.DEVNULL,
                check=False,
            )
            self.assertEqual(completed.returncode, 0)

            # Removing installed branespace must fail -I check even when cwd is REPOSITORY_ROOT.
            (installed_pkg / "__init__.py").unlink()
            installed_pkg.rmdir()
            with self.assertRaises(RuntimeError):
                hosted_ci_lanes.verify_installed_core_isolation(
                    str(venv_python),
                    cwd=_ROOT,
                    env=env,
                    require_plugin_wheels=True,
                )

    def test_portable_workspace_parent_rejects_existing_and_symlinked_paths_without_deletion(self):
        helper_src = (_ROOT / "tools/development/hosted_ci_lanes.py").read_text(encoding="utf-8")
        self.assertNotIn("rmtree", helper_src)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            occupied = root / "occupied"
            occupied.mkdir(mode=0o700)
            sentinel = occupied / "sentinel.txt"
            sentinel.write_text("keep", encoding="utf-8")

            with self.assertRaises(FileExistsError):
                hosted_ci_lanes.prepare_portable_workspace_parent(occupied)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")

            link_to_occupied = root / "link-occupied"
            link_to_occupied.symlink_to(occupied)
            with self.assertRaises(FileExistsError):
                hosted_ci_lanes.prepare_portable_workspace_parent(link_to_occupied)
            self.assertTrue(link_to_occupied.is_symlink())
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")

            link_parent = root / "link-parent"
            link_parent.symlink_to(occupied)
            with self.assertRaises(ValueError):
                hosted_ci_lanes.prepare_portable_workspace_parent(link_parent / "fresh-child")
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")

            created = hosted_ci_lanes.prepare_portable_workspace_parent(root / "fresh-workspace")
            self.assertEqual(created, root / "fresh-workspace")
            self.assertEqual(stat.S_IMODE(created.lstat().st_mode), 0o700)

    @unittest.skipUnless(os.name == "posix", "POSIX signal escalation and select semantics")
    def test_fixture_startup_wait_and_settlement_redact_stderr_and_reap_unresponsive_children(self):
        # 1. Early-exit child emitting synthetic private text + structured inner failure
        early_code = (
            "import sys\n"
            "sys.stderr.write('SYNTHETIC_PRIVATE_SECRET_ALPHA\\n')\n"
            'sys.stderr.write("RuntimeError: installed_pair Core ready failed '
            "(init=0.42s, total=25.43s, exit=1, exc=TimeoutError, markers=['PermissionError', 'EACCES'])\\n\")\n"
            "sys.stderr.flush()\n"
            "raise SystemExit(1)\n"
        )
        early_proc = subprocess.Popen(
            [sys.executable, "-B", "-c", early_code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(settle_fixture_process, early_proc)
        with self.assertRaises(AssertionError) as early_ctx:
            await_fixture_startup_line(
                self,
                early_proc,
                timeout_seconds=5.0,
                timeout_label="timed out",
                early_exit_label="exited early",
            )
        early_msg = str(early_ctx.exception)
        self.assertNotIn("SYNTHETIC_PRIVATE_SECRET_ALPHA", early_msg)
        self.assertIn("phase=early_exit", early_msg)
        self.assertIn("child_phase=core_ready_wait", early_msg)
        self.assertIn("inner=init=0.42s,total=25.43s,core_exit=1", early_msg)
        self.assertIn("TimeoutError", early_msg)
        self.assertIn("EACCES", early_msg)
        self.assertEqual(early_proc.poll(), 1)

        # 2. Cooperative child timing out after writing synthetic private text
        coop_code = (
            "import sys, time\n"
            "sys.stderr.write('SYNTHETIC_PRIVATE_SECRET_BETA\\nOSError: EACCES\\n')\n"
            "sys.stderr.flush()\n"
            "time.sleep(30)\n"
        )
        coop_proc = subprocess.Popen(
            [sys.executable, "-B", "-c", coop_code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self.addCleanup(settle_fixture_process, coop_proc)
        self.assertTrue(select.select([coop_proc.stderr], [], [], 5.0)[0], "no stderr marker")
        with self.assertRaises(AssertionError) as coop_ctx:
            await_fixture_startup_line(
                self,
                coop_proc,
                timeout_seconds=0.2,
                term_timeout=1.5,
                timeout_label="timed out",
                early_exit_label="exited early",
            )
        coop_msg = str(coop_ctx.exception)
        self.assertNotIn("SYNTHETIC_PRIVATE_SECRET_BETA", coop_msg)
        self.assertIn("phase=startup_timeout", coop_msg)
        self.assertIn("OSError", coop_msg)
        self.assertIsNotNone(coop_proc.poll())

        # 3. Unresponsive SIGTERM-ignoring child must be SIGKILLed and reaped cleanly
        r_fd, w_fd = os.pipe()
        unresp_code = (
            "import os, signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "sys.stderr.write('SYNTHETIC_PRIVATE_SECRET_GAMMA\\nPermissionError\\n')\n"
            "sys.stderr.flush()\n"
            f"os.write({w_fd}, b'1')\n"
            f"os.close({w_fd})\n"
            "time.sleep(30)\n"
        )
        try:
            unresp_proc = subprocess.Popen(
                [sys.executable, "-B", "-c", unresp_code],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                pass_fds=(w_fd,),
            )
        finally:
            os.close(w_fd)
        self.addCleanup(settle_fixture_process, unresp_proc)
        try:
            self.assertTrue(select.select([r_fd], [], [], 5.0)[0], "no readiness signal")
            self.assertEqual(os.read(r_fd, 1), b"1")
        finally:
            os.close(r_fd)
        unresp_pid = unresp_proc.pid
        with self.assertRaises(AssertionError) as unresp_ctx:
            await_fixture_startup_line(
                self,
                unresp_proc,
                timeout_seconds=0.1,
                term_timeout=0.15,
                timeout_label="timed out",
                early_exit_label="exited early",
            )
        unresp_msg = str(unresp_ctx.exception)
        self.assertNotIn("SYNTHETIC_PRIVATE_SECRET_GAMMA", unresp_msg)
        self.assertIn("phase=startup_timeout", unresp_msg)
        self.assertIn("exit=-9", unresp_msg)
        self.assertIn("PermissionError", unresp_msg)
        self.assertEqual(unresp_proc.poll(), -9)
        with self.assertRaises(ProcessLookupError):
            os.kill(unresp_pid, 0)
        settle_fixture_process(unresp_proc)
