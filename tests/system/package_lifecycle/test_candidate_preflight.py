"""Native package candidate inspection with real same-user SQLite persistence.

The disposable Linux runner supplies UID 65534 and a private /nonexistent tmpfs.
Only the portable runtime/release and loaded systemd readback are substituted;
native leases, UID drop, registrations and selected database checks are real.
"""

import hashlib
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import patch

from .fixtures import NativePackageFixture


def candidate_fixture(resources, operation):
    import pwd

    from branespace.app.runtime.custody import direct_update, registrations
    from branespace.app.runtime.desktop import application, runner, systemd
    from branespace.app.runtime.desktop.files import DesktopServiceError, write_bytes
    from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths, save
    from branespace.app.runtime.storage.selection import initialize_selected_core
    from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec
    from branespace.bootstrap.home.installed_runtime import (
        InstalledRuntimeMetadata,
        persist_installed_runtime_metadata,
    )

    assert os.getuid() == os.geteuid() == 65534
    user = Path(pwd.getpwuid(os.getuid()).pw_dir)
    home = user / ("candidate-instance-" + resources.parent.name)

    def spec(root, selected_home, digest):
        return WebShellLaunchSpec(
            **{key: root / "release" / name for key, name in application.RELEASE_FILES.items()},
            expected_compatibility_record_sha256="sha256:" + digest * 64,
            plugin_source_roots=(root / "plugins",),
            app_home=selected_home,
        )

    if operation == "prepare":
        initialize_selected_core(home)
        metadata = persist_installed_runtime_metadata(
            home,
            InstalledRuntimeMetadata.create(shell_port=49152).mark_initial_pairing_issued(),
        )
        paths = ServicePaths(home, user, "linux")
        paths.prepare()
        selected = DesktopSelection(
            spec(resources, home, "a"),
            metadata.installation_id,
            resources / "runtime/bin/python3.14",
        )
        save(paths, selected)
        write_bytes(paths.unit, systemd.definition(paths, selected))
        runner.record(paths, "stopped", attempts=[])
        shared = registrations.SharedPackageRegistration.for_selection(paths, selected)
        shared.prepare()
        shared.activate()
        return 0
    if operation == "starting":
        runner.record(ServicePaths(home, user, "linux"), "starting", attempts=[])
        return 0
    assert operation == "--package-owner-preflight"
    assert not any(key in os.environ for key in ("PYTHONPATH", "BRANE_PRIVATE_SENTINEL"))
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    assert all(int(status[key], 16) == 0 for key in ("CapInh", "CapPrm", "CapEff", "CapAmb"))
    sys.argv = ["candidate-fixture", operation, str(resources)]
    mode = (resources / "fixture-mode").read_text()
    if mode == "pause":
        # Synthetic coordination between the test's root process and its child.
        # It is outside the production inspector and contains no application data.
        (home / "preflight-ready").write_bytes(b"")
        deadline = time.monotonic() + 5
        while not (home / "preflight-continue").exists():
            if time.monotonic() > deadline:
                raise RuntimeError("Fixture did not release candidate inspection")
            time.sleep(0.01)
    with (
        patch.object(application, "app_spec", side_effect=lambda root, home: spec(root, home, "b")),
        patch.object(
            direct_update,
            "verify_web_shell_release",
            side_effect=DesktopServiceError("invalid_app_bundle")
            if mode == "reject-release"
            else None,
        ),
        patch.object(
            systemd.SystemdUserService,
            "_state",
            autospec=True,
            side_effect=lambda service: {
                "LoadState": "loaded",
                "FragmentPath": str(service.paths.unit),
                "DropInPaths": "",
                "NeedDaemonReload": "no",
            },
        ),
        patch.object(
            systemd.SystemdUserService,
            "command",
            side_effect=AssertionError("Read-only inspection cannot change services"),
        ),
    ):
        return registrations._inspection_main()


class PackageCandidatePreflightTests(NativePackageFixture):
    def setUp(self):
        super().setUp()
        self.candidate = self.root / "candidate"
        shutil.copytree(self.application, self.candidate)
        self.home = Path("/nonexistent") / ("candidate-instance-" + self.root.name)
        self.addCleanup(shutil.rmtree, self.home, True)
        for resources in (self.application, self.candidate):
            runtime = resources / "runtime/bin"
            runtime.mkdir(parents=True, mode=0o755)
            wrapper = runtime / "python3.14"
            wrapper.write_text(
                "#!/bin/sh\nexec /usr/local/bin/python3.14 -I -B -c '"
                'import sys;from pathlib import Path;sys.path.insert(0,"/core");'
                "from tests.system.package_lifecycle.test_candidate_preflight import candidate_fixture;"
                "raise SystemExit(candidate_fixture(Path(sys.argv[2]),sys.argv[1]))"
                '\' "$5" "$6"\n'
            )
            wrapper.chmod(0o755)
            (resources / "fixture-mode").write_text("accept")
        self.probe("prepare")

    def probe(self, operation):
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-c",
                'import sys;from pathlib import Path;sys.path.insert(0,"/core");'
                "from tests.system.package_lifecycle.test_candidate_preflight import candidate_fixture;"
                "raise SystemExit(candidate_fixture(Path(sys.argv[1]),sys.argv[2]))",
                str(self.application),
                operation,
            ],
            env={"PATH": "/usr/bin:/bin"},
            preexec_fn=self.as_user(65534),
            capture_output=True,
            timeout=15,
        )
        self.assertEqual(result.returncode, 0, result.stderr.decode())
        self.assertEqual((result.stdout, result.stderr), (b"", b""))

    def preflight(self, candidate=None, *, uid=0):
        return self.native("preflight-owner", "65534", str(candidate or self.candidate), uid=uid)

    def observed(self):
        # Synthetic test fixtures only; production root code never reads these.
        roots = [self.home, self.registry, Path("/nonexistent/.local")]
        return {
            str(path): hashlib.sha256(path.read_bytes()).hexdigest()
            for root in roots
            for path in root.rglob("*")
            if path.is_file() and path.stat().st_size
        }

    def test_candidate_checks_real_selected_sqlite_without_mutating_the_instance(self):
        before = self.observed()
        self.assertEqual(self.preflight(), b"1\n")
        self.assertEqual(self.observed(), before)
        self.assertFalse(self.pending.exists())
        self.assertFalse(list(self.home.rglob("*update*")))

    def test_candidate_release_rejection_precedes_any_instance_change(self):
        (self.candidate / "fixture-mode").write_text("reject-release")
        before = self.observed()
        self.assertEqual(self.preflight(), b"-1\n")
        self.assertEqual(self.observed(), before)
        self.assertFalse(self.pending.exists())

    def test_unavailable_database_cannot_initialize_a_replacement(self):
        database = self.home / "data/branespace.sqlite3"
        database.rename(self.home / "data/retained.db")
        before = self.observed()
        self.assertEqual(self.preflight(), b"-1\n")
        self.assertEqual(self.observed(), before)
        self.assertFalse(database.exists())

    def test_uncertain_service_state_is_postponed_without_stop_or_repair(self):
        self.probe("starting")
        before = self.observed()
        self.assertEqual(self.preflight(), b"-1\n")
        self.assertEqual(self.observed(), before)
        self.assertFalse(self.pending.exists())

    def test_user_writable_candidate_files_are_rejected_before_code_execution(self):
        for path in (self.candidate / "fixture-mode", self.candidate / "runtime/bin/python3.14"):
            with self.subTest(path=path.name):
                mode = path.stat().st_mode & 0o777
                path.chmod(mode | 0o020)
                self.assertEqual(self.preflight(), b"-1\n")
                path.chmod(mode)
                os.chown(path, 65534, 65534)
                self.assertEqual(self.preflight(), b"-1\n")
                os.chown(path, 0, 0)
        self.assertEqual(self.preflight(), b"1\n")

    def test_alias_overlap_and_ordinary_user_cannot_select_a_candidate(self):
        alias = self.root / "alias"
        alias.symlink_to(self.candidate, target_is_directory=True)
        for candidate in (alias, self.application, self.root, self.candidate / ".." / "candidate"):
            self.assertEqual(self.preflight(candidate), b"-1\n")
        self.assertEqual(self.preflight(uid=65534), b"-1\n")
        self.assertFalse(self.pending.exists())

    def test_both_leases_span_inspection_and_changed_candidate_cannot_pass(self):
        import fcntl

        (self.candidate / "fixture-mode").write_text("pause")
        child = subprocess.Popen(
            [
                str(self.command),
                "--branespace-package-consumers",
                "preflight-owner",
                "65534",
                str(self.candidate),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": "/usr/bin:/bin"},
        )
        try:
            deadline = time.monotonic() + 8
            while not (self.home / "preflight-ready").exists():
                self.assertIsNone(child.poll())
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.01)
            for image in (self.command, self.candidate / "bin/branespace"):
                with image.open("rb") as stream, self.assertRaises(BlockingIOError):
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            (self.candidate / "fixture-mode").write_text("changed")
            (self.home / "preflight-continue").touch()
            output, errors = child.communicate(timeout=15)
            self.assertEqual((child.returncode, output, errors), (0, b"-3\n", b""))
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate(timeout=5)
        self.assertFalse(self.pending.exists())
