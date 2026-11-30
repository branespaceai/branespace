"""Isolation and failure settlement for native package CI, without a Docker host."""

import json
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools.development import linux_package_rehearsal as runner

IMAGE = "sha256:" + "a" * 64
CONTAINER = "b" * 64


class LinuxPackageRehearsalTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.output = self.root / "output"

    def test_build_context_contains_only_declared_dependency_inputs(self):
        (self.root / "tools/development").mkdir(parents=True)
        (self.root / "docs/release/locks/0.1.0").mkdir(parents=True)
        (self.root / "pyproject.toml").write_text(
            '[project.optional-dependencies]\nserver=["fastapi"]\n'
        )
        (self.root / "docs/release/locks/0.1.0/pylock.dev-macos-arm64-py314.toml").write_text(
            '[[packages]]\nname="fastapi"\nversion="1.2.3"\n'
        )
        (self.root / "tools/development/linux-package-apt.Dockerfile").write_text("FROM fixture\n")
        (self.root / ".env").write_text("not a build input")
        runner.prepare_context(self.root, "apt", self.output)
        self.assertEqual(
            {p.name for p in self.output.iterdir()},
            {"Dockerfile", "requirements.txt", "constraints.txt"},
        )
        self.assertEqual((self.output / "constraints.txt").read_text(), "fastapi==1.2.3\n")
        with self.assertRaises(FileExistsError):
            runner.prepare_context(self.root, "apt", self.output)

    def test_source_snapshot_is_tracked_regular_source_without_repository_metadata(self):
        sources = ["branespace/source.py", "shell/package_managers/dnf4/rpm.py"]
        for name in [*sources, "shell/unrelated/file.txt"]:
            path = self.root / name
            path.parent.mkdir(parents=True)
            path.write_text("source")
        subprocess.run(["git", "init", "--quiet"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "--", "branespace", "shell"], cwd=self.root, check=True)
        (self.root / "branespace/private.txt").write_text("untracked")
        digest = runner.source_snapshot(self.root, self.root / "source.tar")
        self.assertEqual(len(digest), 64)
        with tarfile.open(self.root / "source.tar") as archive:
            self.assertEqual(archive.getnames(), sources)
            self.assertEqual(archive.getmembers()[0].uid, 0)

    def test_source_snapshot_rejects_symlinked_parent_and_hidden_path(self):
        elsewhere = self.root / "private"
        elsewhere.mkdir()
        (elsewhere / "source.py").write_text("not tracked source")
        (self.root / "branespace").symlink_to(elsewhere, target_is_directory=True)
        for index, name in enumerate((b"branespace/source.py\0", b".env\0")):
            with (
                self.subTest(name=name),
                patch.object(runner.subprocess, "check_output", return_value=name),
                self.assertRaises(ValueError),
            ):
                runner.source_snapshot(self.root, self.root / f"refused-{index}.tar")

    def test_container_has_private_cgroups_without_network_host_mounts_or_credentials(self):
        command = runner.container_command(IMAGE, "fixture")
        for value in (
            "--network=none",
            "--init=false",
            "--tty",
            "--log-driver=local",
            "--cgroupns=private",
            "--pull=never",
            "/run:rw,nosuid,nodev,noexec",
        ):
            self.assertIn(value, command)
        self.assertFalse(
            any(
                value.startswith(("--mount", "--volume", "--privileged", "--pid=host"))
                for value in command
            )
        )
        self.assertFalse(any("TOKEN" in value or "SECRET" in value for value in command))
        self.assertFalse(any(value.startswith("--security-opt") for value in command))
        explicit = runner.container_command(IMAGE, "fixture", apparmor_unconfined=True)
        self.assertEqual(
            [value for value in explicit if value not in command],
            ["--security-opt=apparmor=unconfined"],
        )
        with self.assertRaises(ValueError):
            runner.container_command("mutable:latest", "fixture")

    def test_boot_readiness_retries_observation_before_any_service_start(self):
        observed = []
        replies = iter(
            [
                SimpleNamespace(returncode=1, stdout="", stderr="No such file or directory"),
                SimpleNamespace(returncode=0, stdout="260.1\n", stderr=""),
            ]
        )

        def run(*args, **kwargs):
            observed.append((args, kwargs))
            return next(replies)

        with patch.object(runner.time, "sleep") as pause:
            runner.wait_for_system_manager(run, CONTAINER)
        self.assertEqual(len(observed), 2)
        self.assertTrue(
            all(
                args == ("exec", CONTAINER, "systemctl", "show", "--property=Version", "--value")
                for args, _ in observed
            )
        )
        self.assertTrue(all(options == {"timeout": 5, "check": False} for _, options in observed))
        pause.assert_called_once_with(0.1)

    def test_boot_readiness_is_bounded_and_retains_the_last_manager_error(self):
        from unittest.mock import Mock

        run = Mock(
            return_value=SimpleNamespace(returncode=1, stdout="", stderr="system bus unavailable")
        )
        with (
            patch.object(runner.time, "monotonic", side_effect=[0, 15]),
            patch.object(runner.time, "sleep") as pause,
            self.assertRaises(subprocess.CalledProcessError) as failure,
        ):
            runner.wait_for_system_manager(run, CONTAINER)
        self.assertEqual(failure.exception.stderr, "system bus unavailable")
        self.assertEqual(run.call_count, 1)
        pause.assert_not_called()

    def failed_run(
        self,
        *,
        create_timeout=False,
        diagnostics_timeout=False,
        removal_failure=False,
        login_prerequisite_failure=False,
        archive_failure=False,
    ):
        calls = []

        def run(command, **kwargs):
            calls.append(command)
            operation = command[1]
            if operation == "image":
                return SimpleNamespace(stdout=IMAGE + "\n")
            if operation == "create":
                (self.output / "container.id").write_text(CONTAINER)
                if create_timeout:
                    raise subprocess.TimeoutExpired(command, kwargs["timeout"])
                return SimpleNamespace(stdout=CONTAINER + "\n")
            if "systemctl" in command and "show" in command:
                return SimpleNamespace(returncode=0, stdout="260.1\n", stderr="")
            if not archive_failure and (
                (operation == "start" and not login_prerequisite_failure) or "systemctl" in command
            ):
                raise subprocess.CalledProcessError(1, command, output="bounded failure", stderr="")
            if archive_failure and "unittest" in command:
                self.assertIn("--user=10001:10001", command)
                kwargs["stdout"].write("native package fixture rejected\n")
                return SimpleNamespace(returncode=1)
            if operation == "cp" and diagnostics_timeout:
                raise subprocess.TimeoutExpired(command, kwargs["timeout"])
            return SimpleNamespace(
                returncode=int(removal_failure and operation == "rm"), stdout="", stderr=""
            )

        with (
            patch.object(runner.shutil, "which", return_value="docker"),
            patch.object(runner, "source_snapshot", return_value="c" * 64),
            patch.object(runner.subprocess, "run", side_effect=run),
        ):
            self.assertEqual(runner.rehearse(self.root, "apt", IMAGE, self.output), 1)
        report = json.loads((self.output / "summary.json").read_text())
        self.assertEqual(report["outcome"], "failed")
        self.assertFalse(report["qualified"])
        self.assertEqual([c for c in calls if c[1] == "rm"], [["docker", "rm", "-f", CONTAINER]])
        if login_prerequisite_failure:
            starts = [command for command in calls if "systemctl" in command and "start" in command]
            self.assertEqual(len(starts), 1)
            self.assertFalse(any("systemd-run" in command for command in calls))
        if archive_failure:
            self.assertFalse(report["package_archive_checks"])
            self.assertEqual(
                (self.output / "package-archives.log").read_text(),
                "native package fixture rejected\n",
            )
            self.assertFalse(
                any(
                    "/core/tests/system/package_managers/rehearse_package_service.py" in command
                    for command in calls
                )
            )
        return report

    def test_failed_start_retains_diagnostic_and_removes_exact_container(self):
        self.assertTrue(self.failed_run()["container_removed"])
        self.assertEqual((self.output / "command-error.log").read_text(), "bounded failure")
        self.output = self.root / "login-prerequisite-output"
        self.assertTrue(self.failed_run(login_prerequisite_failure=True)["container_removed"])
        self.assertEqual((self.output / "command-error.log").read_text(), "bounded failure")

        self.output = self.root / "archive-failure-output"
        self.assertTrue(self.failed_run(archive_failure=True)["container_removed"])

    def test_create_timeout_uses_captured_container_id_for_cleanup(self):
        self.assertTrue(self.failed_run(create_timeout=True)["container_removed"])

    def test_failed_diagnostic_collection_still_removes_exact_container(self):
        report = self.failed_run(diagnostics_timeout=True)
        self.assertIn("diagnostic_error", report)
        self.assertTrue(report["container_removed"])

    def test_cleanup_failure_is_visible_in_retained_report(self):
        self.assertFalse(self.failed_run(removal_failure=True)["container_removed"])
