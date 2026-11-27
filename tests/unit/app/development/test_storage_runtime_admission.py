"""Actual filesystem exclusion across the public runtime composition entrypoints."""

import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.cli import main as cli
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.runtime.web_shell import core_child, development_supervisor
from branespace.app.server.application import main as server
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.runtime import (
    RUNTIME_LOCK_FILENAME,
    borrow_native_storage_maintenance,
    personal_storage_maintenance,
    personal_storage_runtime,
    resume_native_storage_runtime,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class RuntimeStorageAdmissionTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.home = ensure_home(Path(root).resolve() / "home")

    def assert_runtime_held(self):
        with self.assertRaises(CoreStorageUnavailable), personal_storage_maintenance(self.home):
            self.fail("maintenance overlapped a running Core")
        with personal_storage_runtime(self.home):
            pass

    def assert_runtime_released(self):
        with personal_storage_maintenance(self.home):
            pass

    def test_recovery_cannot_create_missing_runtime_guard(self):
        guard = self.home / "config" / RUNTIME_LOCK_FILENAME
        for enter in (personal_storage_runtime, personal_storage_maintenance):
            with self.subTest(enter=enter.__name__):
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    enter(self.home, require_existing=True),
                ):
                    self.fail("recovery admitted without a preexisting runtime guard")
                self.assertFalse(guard.exists())

    def test_existing_guard_preserves_runtime_and_maintenance_exclusion(self):
        with personal_storage_runtime(self.home):
            with personal_storage_runtime(self.home, require_existing=True):
                pass
            with (
                self.assertRaises(CoreStorageUnavailable),
                personal_storage_maintenance(self.home, require_existing=True),
            ):
                self.fail("recovery overlapped a running Core")
        with (
            personal_storage_maintenance(self.home, require_existing=True),
            self.assertRaises(CoreStorageUnavailable),
            personal_storage_runtime(self.home, require_existing=True),
        ):
            self.fail("a new Core started during recovery")

    def test_server_excludes_maintenance_through_composition_and_serve(self):
        phases = []

        def compose(**_kwargs):
            self.assert_runtime_held()
            phases.append("compose")
            return SimpleNamespace(state=SimpleNamespace())

        def serve(**_kwargs):
            self.assert_runtime_held()
            phases.append("serve")

        with (
            patch.object(server, "create_server_app", side_effect=compose),
            patch.object(server, "_run_uvicorn", side_effect=serve),
        ):
            self.assertEqual(server.run_server(app_home=self.home), 0)
        self.assertEqual(phases, ["compose", "serve"])
        self.assert_runtime_released()

    def test_maintenance_rejects_server_before_database_composition(self):
        with (
            personal_storage_maintenance(self.home),
            patch.object(server, "create_server_app") as compose,
            self.assertRaises(CoreStorageUnavailable),
        ):
            server.run_server(app_home=self.home)
        compose.assert_not_called()

    def test_child_holds_independent_gate_and_releases_after_failure(self):
        error = OSError("synthetic serving failure")

        def run(_args):
            self.assert_runtime_held()
            raise error

        with (
            patch.object(
                core_child, "_parse_core_child_args", return_value=SimpleNamespace(home=self.home)
            ),
            patch.object(core_child, "_run_admitted_core_child", side_effect=run),
            self.assertRaises(OSError) as caught,
        ):
            core_child._core_child_main([])
        self.assertIs(caught.exception, error)
        self.assert_runtime_released()

    def test_development_supervisor_holds_gate_for_entire_child_lifetime(self):
        # A nonblank home follows normal admission. Blank native launch now
        # enters the distinct pre-Core setup profile before ordinary custody.
        (self.home / "config" / "existing-home").write_text("synthetic")

        def run(**_kwargs):
            self.assert_runtime_held()
            return 0

        with patch.object(development_supervisor, "_run_development_server", side_effect=run):
            self.assertEqual(
                development_supervisor.run_development_server(
                    app_home=self.home,
                    host="127.0.0.1",
                    port=8765,
                    plugin_source_roots=(),
                    shell_launch_url="http://127.0.0.1:5173/",
                ),
                0,
            )
        self.assert_runtime_released()

    def test_blank_native_cli_routes_setup_without_database_or_shared_runtime_gate(self):
        def launch(**kwargs):
            self.assert_runtime_released()
            self.assertTrue(kwargs["storage_setup"])
            self.assertFalse((self.home / "data" / "branespace.sqlite3").exists())
            return 0

        with (
            patch.object(cli, "run_server", side_effect=launch) as run,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(
                cli.main(
                    [
                        "serve",
                        "--home",
                        str(self.home),
                        "--shell-url",
                        "http://127.0.0.1:5173/",
                    ]
                ),
                0,
            )
        run.assert_called_once()

    def test_native_setup_restart_accepts_its_own_launcher_bookkeeping(self):
        from uuid import uuid4

        from branespace.app.runtime.storage_setup.operations import StorageSetupOwner
        from branespace.app.runtime.web_shell.development_binding import (
            prepare_development_shell_binding,
        )
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )

        def launch(**kwargs):
            self.assertTrue(kwargs["storage_setup"])
            lock = _acquire_installed_runtime_lock(self.home)
            try:
                prepare_development_shell_binding(
                    app_home=self.home, shell_url="http://127.0.0.1:5173/"
                )
                owner = StorageSetupOwner(self.home, generation_id=str(uuid4()))
                try:
                    self.assertEqual(owner.inspect()["state"], "blank")
                finally:
                    owner.close()
            finally:
                lock.close()
            return 0

        args = ["serve", "--home", str(self.home), "--shell-url", "http://127.0.0.1:5173/"]
        with (
            patch.object(cli, "run_server", side_effect=launch) as run,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(cli.main(args), 0)
            self.assertEqual(cli.main(args), 0)
            self.assertEqual(run.call_count, 2)
        self.assertFalse(any((self.home / "data").iterdir()))
        self.assertFalse((self.home / "config" / "core-storage.json").exists())

    def test_interrupted_home_requires_explicit_native_setup_selection(self):
        (self.home / "config" / "interrupted-intent").write_text("synthetic")
        arguments = ["serve", "--home", str(self.home), "--shell-url", "http://127.0.0.1:5173/"]
        with (
            patch.object(cli, "run_server", return_value=0) as run,
            redirect_stderr(StringIO()),
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(cli.main(arguments), 1)
            run.assert_not_called()
            self.assertEqual(cli.main([*arguments, "--storage-setup"]), 0)
            self.assertTrue(run.call_args.kwargs["storage_setup"])
        self.assertFalse((self.home / "data" / "branespace.sqlite3").exists())

    def test_ordinary_native_cli_keeps_storage_custody_through_server(self):
        initialize_selected_core(self.home)

        def launch(**kwargs):
            self.assert_runtime_held()
            self.assertFalse(kwargs["storage_setup"])
            self.assertIsNotNone(kwargs["storage_custody"])
            return 0

        with (
            patch.object(
                development_supervisor, "_run_development_server", side_effect=launch
            ) as run,
            redirect_stdout(StringIO()),
        ):
            self.assertEqual(
                cli.main(
                    [
                        "serve",
                        "--home",
                        str(self.home),
                        "--shell-url",
                        "http://127.0.0.1:5173/",
                    ]
                ),
                0,
            )
        run.assert_called_once()
        self.assert_runtime_released()

    def test_setup_flag_without_native_shell_cannot_launch(self):
        with patch.object(cli, "run_server") as run, redirect_stderr(StringIO()):
            self.assertEqual(cli.main(["serve", "--home", str(self.home), "--storage-setup"]), 1)
            run.assert_not_called()

    def test_personal_cli_and_server_start_without_optional_identity_dependencies(self):
        scenario = """
import importlib.abc
import importlib.util
import sys
from pathlib import Path

blocked = {'authlib', 'joserfc', 'httpx2'}
real_find = importlib.util.find_spec
def find_spec(name, package=None):
    return None if name.split('.')[0] in blocked else real_find(name, package)
importlib.util.find_spec = find_spec
class WithoutIdentity(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname.split('.')[0] in blocked:
            raise ModuleNotFoundError('optional identity dependency is absent', name=fullname)
sys.meta_path.insert(0, WithoutIdentity())
from branespace.app.cli.main import main
from branespace.app.server.application.main import create_server_app
from fastapi.testclient import TestClient
assert main(['init', '--home', sys.argv[1]]) == 0
app = create_server_app(app_home=Path(sys.argv[1]))
assert app.state.services.managed_context_endpoint is None
assert app.state.services.managed_conversation_endpoint is None
with TestClient(app) as client:
    assert client.get('/api/v1/status').status_code == 200
assert not any(name.split('.')[0] in blocked for name in sys.modules)
"""
        result = subprocess.run(
            [sys.executable, "-B", "-c", scenario, str(self.home)],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(os.name == "posix", "Native POSIX descriptor custody")
    def test_installed_gate_export_survives_context_exit_and_closed_owner_cannot_reexport(self):
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )
        from branespace.app.runtime.web_shell.processes import (
            WebShellLaunchError,
            WebShellRuntimeAlreadyActiveError,
        )

        with _acquire_installed_runtime_lock(self.home) as custody:
            descriptor = custody.duplicate_native_handle()
        try:
            with self.assertRaises(WebShellRuntimeAlreadyActiveError):
                _acquire_installed_runtime_lock(self.home)
            with self.assertRaises(WebShellLaunchError):
                custody.duplicate_native_handle()
        finally:
            os.close(descriptor)
        with _acquire_installed_runtime_lock(self.home):
            pass

    @unittest.skipUnless(os.name == "posix", "Native POSIX descriptor custody")
    def test_native_update_export_retains_exclusive_storage_after_runtime_context_exit(self):
        from branespace.bootstrap.storage.runtime import require_storage_maintenance

        with personal_storage_runtime(self.home) as custody:
            directory, descriptor = custody.duplicate_native_update_handles()
            with self.assertRaises(CoreStorageUnavailable):
                require_storage_maintenance(custody, self.home)
            with self.assertRaises(CoreStorageUnavailable):
                custody.duplicate_native_update_handles()
        try:
            for enter in (personal_storage_runtime, personal_storage_maintenance):
                with (
                    self.subTest(enter=enter.__name__),
                    self.assertRaises(CoreStorageUnavailable),
                    enter(self.home),
                ):
                    self.fail("ordinary admission overlapped native update custody")
            with self.assertRaises(CoreStorageUnavailable):
                custody.duplicate_native_update_handles()
        finally:
            os.close(descriptor)
            os.close(directory)
        self.assert_runtime_released()

    @unittest.skipUnless(os.name == "posix", "Native POSIX descriptor custody")
    def test_update_cannot_upgrade_while_an_existing_reader_is_live(self):
        with personal_storage_runtime(self.home) as custody:
            with personal_storage_runtime(self.home), self.assertRaises(CoreStorageUnavailable):
                custody.duplicate_native_update_handles()
            # Failed conversion must restore shared custody before admitting
            # any new process, including when the OS released the old lock.
            self.assert_runtime_held()
        self.assert_runtime_released()

    @unittest.skipUnless(os.name == "posix", "Native POSIX descriptor custody")
    def test_new_processes_cannot_enter_the_native_conversion_gap(self):
        import fcntl

        original = fcntl.flock
        observed = []
        probe = """
from pathlib import Path
import sys
from branespace.bootstrap.storage.runtime import personal_storage_runtime, personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
for enter in (personal_storage_runtime, personal_storage_maintenance):
    try:
        with enter(Path(sys.argv[1]), require_existing=True):
            raise AssertionError('process entered conversion gap')
    except CoreStorageUnavailable:
        pass
print('BLOCKED')
"""
        with personal_storage_runtime(self.home) as custody:

            def conversion(descriptor, mode):
                if descriptor == custody._descriptor and mode == fcntl.LOCK_EX | fcntl.LOCK_NB:
                    original(descriptor, fcntl.LOCK_UN)
                    result = subprocess.run(
                        [sys.executable, "-B", "-c", probe, str(self.home)],
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    observed.append(result.stdout.strip())
                return original(descriptor, mode)

            with patch.object(fcntl, "flock", side_effect=conversion):
                directory, descriptor = custody.duplicate_native_update_handles()
            os.close(descriptor)
            os.close(directory)
            self.assertEqual(observed, ["BLOCKED"])
            with self.assertRaises(CoreStorageUnavailable), personal_storage_runtime(self.home):
                self.fail("update lost exclusive custody after conversion")
        self.assert_runtime_released()

    @unittest.skipUnless(os.name == "posix", "Native POSIX descriptor custody")
    def test_changed_admission_inode_refuses_conversion_and_preserves_runtime_lock(self):
        from branespace.bootstrap.storage.runtime import RUNTIME_ADMISSION_FILENAME

        with personal_storage_runtime(self.home) as custody:
            admission = self.home / "config" / RUNTIME_ADMISSION_FILENAME
            admission.rename(admission.with_suffix(".retained"))
            admission.touch(mode=0o600)
            with self.assertRaises(CoreStorageUnavailable):
                custody.duplicate_native_update_handles()
            self.assert_runtime_held()

    @unittest.skipUnless(os.name == "posix", "Native POSIX descriptor custody")
    def test_failed_native_export_after_upgrade_keeps_exclusion(self):
        with personal_storage_runtime(self.home) as custody:
            with (
                patch("os.dup", side_effect=OSError("synthetic descriptor exhaustion")),
                self.assertRaises(CoreStorageUnavailable),
            ):
                custody.duplicate_native_update_handles()
            for enter in (personal_storage_runtime, personal_storage_maintenance):
                with (
                    self.subTest(enter=enter.__name__),
                    self.assertRaises(CoreStorageUnavailable),
                    enter(self.home),
                ):
                    self.fail("export failure released storage exclusion")
            with self.assertRaises(CoreStorageUnavailable):
                custody.duplicate_native_update_handles()
        self.assert_runtime_released()

    @unittest.skipUnless(os.name == "posix", "Native POSIX descriptor custody")
    def test_failed_conversion_and_lock_recovery_keep_admission_closed(self):
        import fcntl

        original = fcntl.flock
        with personal_storage_runtime(self.home) as custody:

            def fail_conversion(descriptor, mode):
                if descriptor == custody._descriptor:
                    original(descriptor, fcntl.LOCK_UN)
                    raise OSError("synthetic lock failure")
                return original(descriptor, mode)

            with (
                patch.object(fcntl, "flock", side_effect=fail_conversion),
                self.assertRaises(CoreStorageUnavailable),
            ):
                custody.duplicate_native_update_handles()
            for enter in (personal_storage_runtime, personal_storage_maintenance):
                with (
                    self.subTest(enter=enter.__name__),
                    self.assertRaises(CoreStorageUnavailable),
                    enter(self.home),
                ):
                    self.fail("uncertain conversion released the admission interlock")
            with self.assertRaises(CoreStorageUnavailable):
                custody.duplicate_native_update_handles()
        self.assert_runtime_released()

    @unittest.skipUnless(
        os.name == "posix" and os.getuid() != 0, "Native OS-user descriptor custody"
    )
    def test_replacement_process_borrows_exclusive_custody_without_releasing_original(self):
        script = """
import sys
from pathlib import Path
from branespace.bootstrap.storage.runtime import borrow_native_storage_maintenance, personal_storage_runtime
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
home = Path(sys.argv[1])
with borrow_native_storage_maintenance(home, directory=int(sys.argv[2]), descriptor=int(sys.argv[3])) as custody:
    custody.require(home)
    try:
        with personal_storage_runtime(home, require_existing=True):
            raise AssertionError('runtime overlapped inherited maintenance')
    except CoreStorageUnavailable:
        pass
    if sys.argv[4] == 'fail':
        raise RuntimeError('synthetic receiver failure')
try:
    custody.require(home)
except CoreStorageUnavailable:
    print('EXPIRED')
else:
    raise AssertionError('expired native token survived its scope')
"""
        with personal_storage_runtime(self.home) as owner:
            directory, descriptor = owner.duplicate_native_update_handles()
        try:
            for behavior, code in (("complete", 0), ("fail", 1)):
                with self.subTest(behavior=behavior):
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-B",
                            "-c",
                            script,
                            str(self.home),
                            str(directory),
                            str(descriptor),
                            behavior,
                        ],
                        pass_fds=(directory, descriptor),
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    self.assertEqual(result.returncode, code, result.stderr)
                    if code == 0:
                        self.assertEqual(result.stdout.strip(), "EXPIRED")
                    for enter in (personal_storage_runtime, personal_storage_maintenance):
                        with self.assertRaises(CoreStorageUnavailable), enter(self.home):
                            self.fail("receiver exit released original custody")
        finally:
            os.close(descriptor)
            os.close(directory)
        self.assert_runtime_released()

    @unittest.skipUnless(
        os.name == "posix" and os.getuid() != 0, "Native OS-user descriptor custody"
    )
    def test_shared_storage_handle_cannot_be_promoted_by_receiver(self):
        with personal_storage_runtime(self.home) as owner:
            with (
                self.assertRaises(CoreStorageUnavailable),
                borrow_native_storage_maintenance(
                    self.home, directory=owner._directory, descriptor=owner._descriptor
                ),
            ):
                self.fail("receiver promoted an ordinary runtime lock")
            self.assert_runtime_held()

    @unittest.skipUnless(
        os.name == "posix" and os.getuid() != 0, "Native OS-user descriptor custody"
    )
    def test_unheld_handle_cannot_claim_another_descriptions_exclusive_lock(self):
        with personal_storage_runtime(self.home) as owner:
            directory, descriptor = owner.duplicate_native_update_handles()
        other = os.open(self.home / "config" / RUNTIME_LOCK_FILENAME, os.O_RDWR | os.O_CLOEXEC)
        try:
            with (
                self.assertRaises(CoreStorageUnavailable),
                borrow_native_storage_maintenance(self.home, directory=directory, descriptor=other),
            ):
                self.fail("receiver claimed another open description's lock")
            with borrow_native_storage_maintenance(
                self.home, directory=directory, descriptor=descriptor
            ) as custody:
                custody.require(self.home)
        finally:
            os.close(other)
            os.close(descriptor)
            os.close(directory)

    @unittest.skipUnless(
        os.name == "posix" and os.getuid() != 0, "Native OS-user descriptor custody"
    )
    def test_borrowed_token_revalidates_lock_identity_and_thread_on_use(self):
        from concurrent.futures import ThreadPoolExecutor

        with personal_storage_runtime(self.home) as owner:
            directory, descriptor = owner.duplicate_native_update_handles()
        try:
            with borrow_native_storage_maintenance(
                self.home, directory=directory, descriptor=descriptor
            ) as custody:
                custody.require(self.home)
                with self.assertRaises(CoreStorageUnavailable):
                    custody.require(self.home.parent)
                with (
                    ThreadPoolExecutor(max_workers=1) as pool,
                    self.assertRaises(CoreStorageUnavailable),
                ):
                    pool.submit(custody.require, self.home).result(timeout=5)
                guard = self.home / "config" / RUNTIME_LOCK_FILENAME
                guard.rename(guard.with_suffix(".retained"))
                guard.touch(mode=0o600)
                with self.assertRaises(CoreStorageUnavailable):
                    custody.require(self.home)
            with self.assertRaises(CoreStorageUnavailable):
                custody.require(self.home)
        finally:
            os.close(descriptor)
            os.close(directory)

    @unittest.skipUnless(
        os.name == "posix" and os.getuid() != 0, "Native OS-user descriptor custody"
    )
    def test_receiver_detects_lost_exclusivity_without_implicitly_reacquiring_it(self):
        import fcntl

        with personal_storage_runtime(self.home) as owner:
            directory, descriptor = owner.duplicate_native_update_handles()
        try:
            with borrow_native_storage_maintenance(
                self.home, directory=directory, descriptor=descriptor
            ) as custody:
                fcntl.flock(descriptor, fcntl.LOCK_UN)
                with self.assertRaises(CoreStorageUnavailable):
                    custody.require(self.home)
                self.assert_runtime_released()
        finally:
            os.close(descriptor)
            os.close(directory)

    @unittest.skipUnless(
        os.name == "posix" and os.getuid() != 0, "Native OS-user descriptor custody"
    )
    def test_native_receiver_rejects_other_home_or_invalid_roles_without_closing_inputs(self):
        other = ensure_home(self.home.parent / "other")
        with personal_storage_runtime(self.home) as owner:
            directory, descriptor = owner.duplicate_native_update_handles()
        try:
            for home, left, right in (
                (other, directory, descriptor),
                (self.home.parent / "missing", directory, descriptor),
                (self.home, descriptor, directory),
                (self.home, directory, directory),
                (self.home, True, descriptor),
            ):
                with (
                    self.subTest(home=home, left=left, right=right),
                    self.assertRaises(CoreStorageUnavailable),
                    borrow_native_storage_maintenance(home, directory=left, descriptor=right),
                ):
                    self.fail("receiver admitted mismatched custody")
            os.fstat(directory)
            os.fstat(descriptor)
            with (
                patch("os.geteuid", return_value=0),
                self.assertRaises(CoreStorageUnavailable),
                borrow_native_storage_maintenance(
                    self.home, directory=directory, descriptor=descriptor
                ),
            ):
                self.fail("privileged receiver admitted private custody")
            with self.assertRaises(CoreStorageUnavailable), personal_storage_runtime(self.home):
                self.fail("failed receiver admission released original custody")
        finally:
            os.close(descriptor)
            os.close(directory)

    @unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "Native OS-user custody")
    def test_native_resume_admits_child_runtime_and_preserves_maintenance_exclusion(self):
        with personal_storage_runtime(self.home) as original:
            directory, descriptor = original.duplicate_native_update_handles()
        try:
            with resume_native_storage_runtime(
                self.home, directory=directory, descriptor=descriptor
            ) as resumed:
                self.assert_runtime_held()
                result = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        "-c",
                        """
import sys
from pathlib import Path
from branespace.bootstrap.storage.runtime import personal_storage_runtime, personal_storage_maintenance
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
with personal_storage_runtime(Path(sys.argv[1]), require_existing=True):
    try:
        with personal_storage_maintenance(Path(sys.argv[1]), require_existing=True):
            raise AssertionError('maintenance overlapped the replacement runtime')
    except CoreStorageUnavailable:
        print('RUNTIME_ADMITTED')
""",
                        str(self.home),
                    ],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), "RUNTIME_ADMITTED")
                # The replacement can itself settle and hand off another update.
                future_directory, future_gate = resumed.duplicate_native_update_handles()
                os.close(future_directory)
                os.close(future_gate)
            with self.assertRaises(CoreStorageUnavailable), personal_storage_runtime(self.home):
                self.fail("closing the receiver unlocked the retained native handle")
        finally:
            os.close(descriptor)
            os.close(directory)
        self.assert_runtime_released()

    @unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "Native OS-user custody")
    def test_native_resume_conversion_gap_excludes_runtime_and_maintenance(self):
        import fcntl

        from branespace.bootstrap.storage.runtime import StorageRuntimeCustody

        resume = StorageRuntimeCustody._resume_after_native_update
        flock = fcntl.flock
        phases = []

        def guarded_resume(custody):
            def conversion(descriptor, mode):
                if descriptor == custody._descriptor and mode == fcntl.LOCK_SH | fcntl.LOCK_NB:
                    flock(descriptor, fcntl.LOCK_UN)
                    for enter in (personal_storage_runtime, personal_storage_maintenance):
                        with self.assertRaises(CoreStorageUnavailable), enter(self.home):
                            self.fail("new admission passed the downward conversion gap")
                    phases.append("excluded")
                return flock(descriptor, mode)

            with patch.object(fcntl, "flock", side_effect=conversion):
                resume(custody)

        with personal_storage_runtime(self.home) as original:
            directory, descriptor = original.duplicate_native_update_handles()
        try:
            with (
                patch.object(StorageRuntimeCustody, "_resume_after_native_update", guarded_resume),
                resume_native_storage_runtime(
                    self.home, directory=directory, descriptor=descriptor
                ),
            ):
                self.assert_runtime_held()
            self.assertEqual(phases, ["excluded"])
        finally:
            os.close(descriptor)
            os.close(directory)

    @unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "Native OS-user custody")
    def test_failed_native_resume_reasserts_exclusive_custody_without_retry(self):
        import fcntl

        from branespace.bootstrap.storage.runtime import StorageRuntimeCustody

        resume = StorageRuntimeCustody._resume_after_native_update
        flock = fcntl.flock
        attempts = []

        def guarded_resume(custody):
            def conversion(descriptor, mode):
                if descriptor == custody._descriptor and mode == fcntl.LOCK_SH | fcntl.LOCK_NB:
                    flock(descriptor, fcntl.LOCK_UN)
                    attempts.append("failed")
                    raise OSError("synthetic downward conversion failure")
                return flock(descriptor, mode)

            with patch.object(fcntl, "flock", side_effect=conversion):
                resume(custody)

        with personal_storage_runtime(self.home) as original:
            directory, descriptor = original.duplicate_native_update_handles()
        try:
            with (
                patch.object(StorageRuntimeCustody, "_resume_after_native_update", guarded_resume),
                self.assertRaises(CoreStorageUnavailable),
                resume_native_storage_runtime(
                    self.home, directory=directory, descriptor=descriptor
                ),
            ):
                self.fail("failed conversion admitted a runtime")
            self.assertEqual(attempts, ["failed"])
            with borrow_native_storage_maintenance(
                self.home, directory=directory, descriptor=descriptor
            ) as retained:
                retained.require(self.home)
        finally:
            os.close(descriptor)
            os.close(directory)

    @unittest.skipUnless(os.name == "posix" and os.getuid() != 0, "Native OS-user custody")
    def test_installed_native_receiver_cannot_promote_a_shared_lock(self):
        import fcntl

        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
            _borrow_native_installed_runtime_lock,
        )
        from branespace.app.runtime.web_shell.processes import WebShellLaunchError

        with _acquire_installed_runtime_lock(self.home) as owner:
            descriptor = owner.duplicate_native_handle()
            try:
                fcntl.flock(descriptor, fcntl.LOCK_SH | fcntl.LOCK_NB)
                with self.assertRaises(WebShellLaunchError):
                    _borrow_native_installed_runtime_lock(self.home, descriptor)
                probe = os.open(self.home / "config" / "installed-runtime.lock", os.O_RDWR)
                try:
                    fcntl.flock(probe, fcntl.LOCK_SH | fcntl.LOCK_NB)
                finally:
                    os.close(probe)
            finally:
                os.close(descriptor)
