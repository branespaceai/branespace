from __future__ import annotations

import multiprocessing
import os
import queue
import sqlite3
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.data_layer.sqlite.extensions.plugins import active_generation_fences as fences
from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
    MemoryActiveGenerationFenceUnavailable,
    acquire_memory_active_generation_exclusive_provider_fence,
    acquire_memory_active_generation_exclusive_scope_fence,
    acquire_memory_active_generation_shared_scope_fence,
)

_UNAVAILABLE_REASON = "Memory active-generation cross-process fence unavailable."
_PLUGIN_ID = "ai.branespace.memory.private-provider"
_OTHER_PLUGIN_ID = "ai.branespace.memory.other-provider"
_SCOPE_ID = "private-memory-scope/customer-alpha"
_OTHER_SCOPE_ID = "private-memory-scope/customer-beta"
_CHILD_WAIT_SECONDS = 10.0
_ASSERT_BLOCKED_SECONDS = 0.20
_ASSERT_EVENT_SECONDS = 8.0


def _acquire_fence(
    *,
    mode: str,
    app_home: str,
    provider_plugin_id: str,
    memory_scope_id: str,
) -> Any:
    home = Path(app_home)
    if mode == "shared_scope":
        return acquire_memory_active_generation_shared_scope_fence(
            app_home=home,
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=memory_scope_id,
        )
    if mode == "exclusive_scope":
        return acquire_memory_active_generation_exclusive_scope_fence(
            app_home=home,
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=memory_scope_id,
        )
    if mode == "exclusive_provider":
        return acquire_memory_active_generation_exclusive_provider_fence(
            app_home=home,
            provider_plugin_id=provider_plugin_id,
        )
    raise AssertionError(f"unknown child fence mode: {mode}")


def _spawned_fence_holder(
    mode: str,
    app_home: str,
    provider_plugin_id: str,
    memory_scope_id: str,
    attempted: Any,
    acquired: Any,
    release: Any,
    finished: Any,
    results: Any,
) -> None:
    attempted.set()
    try:
        custody = _acquire_fence(
            mode=mode,
            app_home=app_home,
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=memory_scope_id,
        )
    except BaseException as exc:
        results.put(("acquire_error", type(exc).__name__, str(exc)))
        finished.set()
        return
    acquired.set()
    if not release.wait(_CHILD_WAIT_SECONDS):
        results.put(("release_timeout",))
        custody.release()
        finished.set()
        return
    try:
        custody.release()
    except BaseException as exc:
        results.put(("release_error", type(exc).__name__, str(exc)))
    else:
        results.put(("released",))
    finished.set()


def _spawned_fence_crasher(
    app_home: str,
    provider_plugin_id: str,
    memory_scope_id: str,
    attempted: Any,
    acquired: Any,
    crash: Any,
    failed: Any,
    results: Any,
) -> None:
    attempted.set()
    try:
        custody = _acquire_fence(
            mode="shared_scope",
            app_home=app_home,
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=memory_scope_id,
        )
    except BaseException as exc:
        results.put(("acquire_error", type(exc).__name__, str(exc)))
        failed.set()
        return
    acquired.set()
    if not crash.wait(_CHILD_WAIT_SECONDS):
        results.put(("crash_timeout",))
        custody.release()
        failed.set()
        return
    os._exit(23)


def _forked_custody_probe(custody: Any, sender: Any) -> None:
    try:
        try:
            custody._require_active()
        except MemoryActiveGenerationFenceUnavailable as exc:
            active_result = ("rejected", type(exc).__name__, str(exc))
        except BaseException as exc:
            active_result = ("wrong_error", type(exc).__name__, str(exc))
        else:
            active_result = ("accepted",)
        try:
            custody.release()
        except BaseException as exc:
            release_result = ("release_error", type(exc).__name__, str(exc))
        else:
            release_result = ("release_returned",)
        sender.send((active_result, release_result))
    finally:
        sender.close()


class MemoryActiveGenerationCrossProcessFenceTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.home = Path(temporary_directory.name).resolve()
        if os.name == "nt":
            from branespace.bootstrap.windows.custody import create_private_directory

            self.home = self.home / "home"
            create_private_directory(self.home)
        self.spawn = multiprocessing.get_context("spawn")

    def _start_spawned_holder(
        self,
        *,
        mode: str,
        plugin_id: str = _PLUGIN_ID,
        scope_id: str = _SCOPE_ID,
    ) -> tuple[Any, Any, Any, Any, Any, Any]:
        attempted = self.spawn.Event()
        acquired = self.spawn.Event()
        release = self.spawn.Event()
        finished = self.spawn.Event()
        results = self.spawn.Queue()
        process = self.spawn.Process(
            target=_spawned_fence_holder,
            args=(
                mode,
                str(self.home),
                plugin_id,
                scope_id,
                attempted,
                acquired,
                release,
                finished,
                results,
            ),
        )
        process.start()
        self.addCleanup(self._cleanup_process, process, release)
        self.assertTrue(attempted.wait(_ASSERT_EVENT_SECONDS))
        return process, attempted, acquired, release, finished, results

    @staticmethod
    def _cleanup_process(process: Any, release: Any) -> None:
        release.set()
        process.join(timeout=1.0)
        if process.is_alive():
            process.terminate()
            process.join(timeout=2.0)
        process.close()

    def _assert_child_released(
        self,
        control: tuple[Any, Any, Any, Any, Any, Any],
    ) -> None:
        process, _attempted, acquired, release, finished, results = control
        self.assertTrue(acquired.wait(_ASSERT_EVENT_SECONDS))
        release.set()
        self.assertTrue(finished.wait(_ASSERT_EVENT_SECONDS))
        self.assertEqual(results.get(timeout=1.0), ("released",))
        process.join(timeout=2.0)
        self.assertEqual(process.exitcode, 0)

    def _assert_child_is_blocked(
        self,
        control: tuple[Any, Any, Any, Any, Any, Any],
    ) -> None:
        process, _attempted, acquired, _release, finished, results = control
        self.assertFalse(acquired.wait(_ASSERT_BLOCKED_SECONDS))
        if finished.is_set():
            self.fail(f"fence child terminated instead of blocking: {results.get(timeout=1.0)!r}")
        self.assertTrue(process.is_alive())

    def _assert_unavailable(self, raised: BaseException) -> None:
        self.assertIs(type(raised), MemoryActiveGenerationFenceUnavailable)
        self.assertEqual(str(raised), _UNAVAILABLE_REASON)
        self.assertIsNone(raised.__cause__)
        self.assertIsNone(raised.__context__)

    def _coordination_files(self) -> tuple[Path, ...]:
        return tuple(sorted(self.home.rglob("*.sqlite3")))

    def test_established_fences_validate_once_inside_the_held_transaction(self):
        values = dict(app_home=self.home, provider_plugin_id=_PLUGIN_ID, memory_scope_id=_SCOPE_ID)
        custody = acquire_memory_active_generation_shared_scope_fence(**values)
        custody.release()
        validations = []
        original = fences._validate_identity

        def validate(connection, **selectors):
            validations.append((selectors["fence_kind"], connection.in_transaction))
            return original(connection, **selectors)

        with patch.object(fences, "_validate_identity", side_effect=validate):
            custody = acquire_memory_active_generation_shared_scope_fence(**values)
            self.addCleanup(custody.release)
            custody._require_active()
            custody.release()
        self.assertEqual(validations, [("provider", True), ("scope", True)])

    def test_established_fences_read_only_in_their_held_transaction(self):
        values = dict(app_home=self.home, provider_plugin_id=_PLUGIN_ID, memory_scope_id=_SCOPE_ID)
        acquire_memory_active_generation_shared_scope_fence(**values).release()
        original = sqlite3.connect
        statements = []

        class RecordingConnection(sqlite3.Connection):
            def execute(self, sql, *args, **kwargs):
                statements.append((" ".join(sql.split()), self.in_transaction))
                return super().execute(sql, *args, **kwargs)

        def connect(*args, **kwargs):
            return original(*args, factory=RecordingConnection, **kwargs)

        for mode, count in (("shared_scope", 2), ("exclusive_scope", 2), ("exclusive_provider", 1)):
            with self.subTest(mode=mode), patch.object(fences.sqlite3, "connect", side_effect=connect):
                statements.clear()
                custody = _acquire_fence(mode=mode, **values)
                self.addCleanup(custody.release)
                custody.release()
                reads = [(sql, active) for sql, active in statements
                         if sql.startswith(("SELECT", "PRAGMA")) and "busy_timeout" not in sql]
                self.assertTrue(reads)
                self.assertTrue(all(active for _, active in reads), reads)
                self.assertEqual(sum(sql.startswith("BEGIN") for sql, _ in statements), count)
                self.assertEqual(sum("FROM sqlite_schema" in sql for sql, _ in reads), count)

    def test_concurrent_first_users_release_empty_readers_before_initializing(self):
        rendezvous = threading.Barrier(2, timeout=2)
        original = fences._initialize_empty_identity
        results = queue.Queue()

        def initialize(connection, **selectors):
            self.assertFalse(connection.in_transaction)
            rendezvous.wait()
            return original(connection, **selectors)

        def acquire():
            try:
                custody = acquire_memory_active_generation_shared_scope_fence(
                    app_home=self.home, provider_plugin_id=_PLUGIN_ID, memory_scope_id=_SCOPE_ID
                )
                try:
                    custody._require_active()
                finally:
                    custody.release()
            except BaseException as error:
                results.put(error)
            else:
                results.put(None)

        with (
            patch.object(fences, "_initialize_empty_identity", side_effect=initialize),
            patch.object(fences, "_BUSY_TIMEOUT_MS", 1000),
        ):
            threads = [threading.Thread(target=acquire) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=6)
                self.assertFalse(thread.is_alive())
        self.assertEqual([results.get(timeout=1) for _ in threads], [None, None])

    def test_identity_changed_before_acquisition_is_rejected_under_the_fence(self):
        values = dict(app_home=self.home, provider_plugin_id=_PLUGIN_ID, memory_scope_id=_SCOPE_ID)
        custody = acquire_memory_active_generation_shared_scope_fence(**values)
        custody.release()
        scope = next(path for path in self._coordination_files() if path.name.startswith("scope-"))
        original = sqlite3.connect
        changed = []

        def connect(database, *args, **kwargs):
            connection = original(database, *args, **kwargs)
            if str(database).startswith(scope.as_uri()):
                writer = original(scope, isolation_level=None)
                try:
                    writer.execute("UPDATE fence_identity SET key_digest=?", ("0" * 64,))
                finally:
                    writer.close()
                changed.append(True)
            return connection

        with (
            patch.object(fences.sqlite3, "connect", side_effect=connect),
            self.assertRaises(MemoryActiveGenerationFenceUnavailable) as raised,
        ):
            acquire_memory_active_generation_shared_scope_fence(**values)
        self._assert_unavailable(raised.exception)
        self.assertEqual(changed, [True])
        for path in self._coordination_files():
            connection = sqlite3.connect(path, isolation_level=None, timeout=0)
            try:
                connection.execute("BEGIN EXCLUSIVE")
                connection.execute("ROLLBACK")
            finally:
                connection.close()

    def test_nonempty_hostile_schema_is_refused_without_repair_or_payload_read(self):
        values = dict(app_home=self.home, provider_plugin_id=_PLUGIN_ID, memory_scope_id=_SCOPE_ID)
        custody = acquire_memory_active_generation_shared_scope_fence(**values)
        custody.release()
        scope = next(path for path in self._coordination_files() if path.name.startswith("scope-"))
        connection = sqlite3.connect(scope, isolation_level=None)
        try:
            connection.execute("DROP TABLE fence_identity")
            connection.execute("CREATE VIEW fence_identity AS SELECT fixture_hostile_payload()")
        finally:
            connection.close()
        before = scope.read_bytes()
        executed = []
        connect = sqlite3.connect

        def opened(*args, **kwargs):
            connection = connect(*args, **kwargs)
            connection.create_function("fixture_hostile_payload", 0, lambda: executed.append(True))
            return connection

        with (
            patch.object(fences.sqlite3, "connect", side_effect=opened),
            self.assertRaises(MemoryActiveGenerationFenceUnavailable) as raised,
        ):
            acquire_memory_active_generation_shared_scope_fence(**values)
        self._assert_unavailable(raised.exception)
        self.assertEqual(executed, [])
        self.assertEqual(scope.read_bytes(), before)

    def test_provider_exclusive_waits_for_scope_shared_in_another_process(self) -> None:
        shared = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=_PLUGIN_ID,
            memory_scope_id=_SCOPE_ID,
        )
        self.addCleanup(shared.release)
        exclusive = self._start_spawned_holder(mode="exclusive_provider")

        self._assert_child_is_blocked(exclusive)
        shared.release()
        self._assert_child_released(exclusive)

    def test_same_scope_exclusive_waits_for_shared_in_another_process(self) -> None:
        shared = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=_PLUGIN_ID,
            memory_scope_id=_SCOPE_ID,
        )
        self.addCleanup(shared.release)
        exclusive = self._start_spawned_holder(mode="exclusive_scope")

        self._assert_child_is_blocked(exclusive)
        shared.release()
        self._assert_child_released(exclusive)

    def test_distinct_scope_exclusive_is_concurrent_with_shared_scope(self) -> None:
        shared = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=_PLUGIN_ID,
            memory_scope_id=_SCOPE_ID,
        )
        self.addCleanup(shared.release)

        other_scope = self._start_spawned_holder(
            mode="exclusive_scope",
            scope_id=_OTHER_SCOPE_ID,
        )

        self._assert_child_released(other_scope)

    def test_provider_exclusive_is_independent_across_provider_plugins(self) -> None:
        shared = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=_PLUGIN_ID,
            memory_scope_id=_SCOPE_ID,
        )
        self.addCleanup(shared.release)

        other_provider = self._start_spawned_holder(
            mode="exclusive_provider",
            plugin_id=_OTHER_PLUGIN_ID,
        )

        self._assert_child_released(other_provider)

    def test_process_crash_releases_scope_shared_fence(self) -> None:
        attempted = self.spawn.Event()
        acquired = self.spawn.Event()
        crash = self.spawn.Event()
        failed = self.spawn.Event()
        results = self.spawn.Queue()
        holder = self.spawn.Process(
            target=_spawned_fence_crasher,
            args=(
                str(self.home),
                _PLUGIN_ID,
                _SCOPE_ID,
                attempted,
                acquired,
                crash,
                failed,
                results,
            ),
        )
        holder.start()
        self.addCleanup(self._cleanup_process, holder, crash)
        self.assertTrue(attempted.wait(_ASSERT_EVENT_SECONDS))
        self.assertTrue(acquired.wait(_ASSERT_EVENT_SECONDS))
        self.assertFalse(failed.is_set(), self._queue_result_or_none(results))

        exclusive = self._start_spawned_holder(mode="exclusive_scope")
        self._assert_child_is_blocked(exclusive)
        crash.set()
        holder.join(timeout=_ASSERT_EVENT_SECONDS)
        self.assertEqual(holder.exitcode, 23)
        self._assert_child_released(exclusive)

    @staticmethod
    def _queue_result_or_none(results: Any) -> Any:
        try:
            return results.get_nowait()
        except queue.Empty:
            return None

    def test_coordination_files_are_persistent_exact_and_identifier_opaque(self) -> None:
        plugin_id = "ai.branespace.memory.raw-private-provider-marker"
        scope_id = "raw-private-scope-marker/customer-421"
        custody = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=plugin_id,
            memory_scope_id=scope_id,
        )
        self.addCleanup(custody.release)
        files = self._coordination_files()
        self.assertEqual(len(files), 2)
        self.assertEqual(
            {path.name.split("-", maxsplit=1)[0] for path in files},
            {"provider", "scope"},
        )
        for path in files:
            self.assertRegex(path.name, r"^(provider|scope)-[0-9a-f]{64}\.sqlite3$")
            self.assertNotIn(plugin_id, str(path.relative_to(self.home)))
            self.assertNotIn(scope_id, str(path.relative_to(self.home)))
            self.assertNotIn(plugin_id.encode(), path.read_bytes())
            self.assertNotIn(scope_id.encode(), path.read_bytes())
            metadata = path.stat()
            self.assertTrue(stat.S_ISREG(metadata.st_mode))
            if os.name == "nt":
                from branespace.data_layer.native_files.windows import private_database_file

                with private_database_file(path, writable=True) as (_, require_held):
                    require_held()
            else:
                self.assertEqual(stat.S_IMODE(metadata.st_mode), 0o600)
            self.assertEqual(metadata.st_nlink, 1)
        identities = {
            path.relative_to(self.home): (path.stat().st_dev, path.stat().st_ino) for path in files
        }

        custody.release()
        self.assertEqual(self._coordination_files(), files)
        reacquired = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=plugin_id,
            memory_scope_id=scope_id,
        )
        self.addCleanup(reacquired.release)
        self.assertEqual(
            {
                path.relative_to(self.home): (path.stat().st_dev, path.stat().st_ino)
                for path in self._coordination_files()
            },
            identities,
        )

    def test_replaced_coordination_database_fails_closed(self) -> None:
        custody = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=_PLUGIN_ID,
            memory_scope_id=_SCOPE_ID,
        )
        self.addCleanup(custody.release)
        custody.release()
        scope_path = next(
            path for path in self._coordination_files() if path.name.startswith("scope-")
        )
        replacement = self.home / "replacement.sqlite3"
        connection = sqlite3.connect(replacement)
        try:
            connection.execute("CREATE TABLE impostor (value TEXT NOT NULL)")
            connection.commit()
        finally:
            connection.close()
        replacement.chmod(0o600)
        os.replace(replacement, scope_path)

        with self.assertRaises(MemoryActiveGenerationFenceUnavailable) as raised:
            acquire_memory_active_generation_shared_scope_fence(
                app_home=self.home,
                provider_plugin_id=_PLUGIN_ID,
                memory_scope_id=_SCOPE_ID,
            )
        self._assert_unavailable(raised.exception)

    def test_swapped_managed_scope_database_fails_digest_closed(self) -> None:
        first = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=_PLUGIN_ID,
            memory_scope_id=_SCOPE_ID,
        )
        self.addCleanup(first.release)
        first.release()
        original_files = set(self._coordination_files())
        original_scope_path = next(
            path for path in original_files if path.name.startswith("scope-")
        )
        second = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=_PLUGIN_ID,
            memory_scope_id=_OTHER_SCOPE_ID,
        )
        self.addCleanup(second.release)
        second.release()
        other_scope_paths = set(self._coordination_files()) - original_files
        self.assertEqual(len(other_scope_paths), 1)
        other_scope_path = other_scope_paths.pop()
        self.assertTrue(other_scope_path.name.startswith("scope-"))
        os.replace(other_scope_path, original_scope_path)

        with self.assertRaises(MemoryActiveGenerationFenceUnavailable) as raised:
            acquire_memory_active_generation_shared_scope_fence(
                app_home=self.home,
                provider_plugin_id=_PLUGIN_ID,
                memory_scope_id=_SCOPE_ID,
            )
        self._assert_unavailable(raised.exception)

    @unittest.skipUnless(os.name == "posix", "POSIX symbolic link fixture")
    def test_symlinked_coordination_database_fails_closed(self) -> None:
        custody = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=_PLUGIN_ID,
            memory_scope_id=_SCOPE_ID,
        )
        self.addCleanup(custody.release)
        custody.release()
        scope_path = next(
            path for path in self._coordination_files() if path.name.startswith("scope-")
        )
        target = self.home / "symlink-target.sqlite3"
        connection = sqlite3.connect(target)
        connection.close()
        target.chmod(0o600)
        scope_path.unlink()
        scope_path.symlink_to(target)

        with self.assertRaises(MemoryActiveGenerationFenceUnavailable) as raised:
            acquire_memory_active_generation_shared_scope_fence(
                app_home=self.home,
                provider_plugin_id=_PLUGIN_ID,
                memory_scope_id=_SCOPE_ID,
            )
        self._assert_unavailable(raised.exception)

    @unittest.skipUnless(os.name == "nt", "Native Windows file custody")
    def test_windows_custody_denies_replacement_and_rejects_unsafe_existing_files(self):
        custody = _acquire_fence(
            mode="shared_scope", app_home=str(self.home),
            provider_plugin_id=_PLUGIN_ID, memory_scope_id=_SCOPE_ID,
        )
        self.addCleanup(custody.release)
        path = next(path for path in self._coordination_files() if path.name.startswith("scope-"))
        with self.assertRaises(OSError):
            path.unlink()
        with self.assertRaises(OSError):
            path.parent.rename(path.parent.with_name("moved"))
        custody._require_active()
        custody.release()
        contents = path.read_bytes()
        path.unlink()
        path.write_bytes(contents)  # The token-default ACL is not the private profile.
        with self.assertRaises(MemoryActiveGenerationFenceUnavailable):
            _acquire_fence(
                mode="shared_scope", app_home=str(self.home),
                provider_plugin_id=_PLUGIN_ID, memory_scope_id=_SCOPE_ID,
            )
        self.assertEqual(path.read_bytes(), contents)

    @unittest.skipUnless(os.name == "nt", "Native Windows directory custody")
    def test_windows_custody_rejects_unsafe_existing_coordination_directory(self):
        (self.home / "runs").mkdir()  # Intentionally no protected private DACL.
        with self.assertRaises(MemoryActiveGenerationFenceUnavailable):
            _acquire_fence(
                mode="shared_scope", app_home=str(self.home),
                provider_plugin_id=_PLUGIN_ID, memory_scope_id=_SCOPE_ID,
            )
        self.assertEqual(self._coordination_files(), ())

    @unittest.skipUnless(os.name == "nt", "Native Windows file custody")
    def test_windows_custody_rejects_hardlinks_and_named_streams(self):
        custody = _acquire_fence(
            mode="shared_scope", app_home=str(self.home),
            provider_plugin_id=_PLUGIN_ID, memory_scope_id=_SCOPE_ID,
        )
        custody.release()
        path = next(path for path in self._coordination_files() if path.name.startswith("scope-"))
        alias = self.home / "alias.sqlite3"
        os.link(path, alias)
        with self.assertRaises(MemoryActiveGenerationFenceUnavailable):
            _acquire_fence(
                mode="shared_scope", app_home=str(self.home),
                provider_plugin_id=_PLUGIN_ID, memory_scope_id=_SCOPE_ID,
            )
        alias.unlink()
        with open(str(path) + ":unexpected", "wb") as stream:
            stream.write(b"untracked")
        with self.assertRaises(MemoryActiveGenerationFenceUnavailable):
            _acquire_fence(
                mode="shared_scope", app_home=str(self.home),
                provider_plugin_id=_PLUGIN_ID, memory_scope_id=_SCOPE_ID,
            )

    @unittest.skipUnless(
        "fork" in multiprocessing.get_all_start_methods(),
        "fork start method is not available",
    )
    def test_forked_child_rejects_inherited_custody_without_releasing_parent(self) -> None:
        custody = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=_PLUGIN_ID,
            memory_scope_id=_SCOPE_ID,
        )
        self.addCleanup(custody.release)
        fork = multiprocessing.get_context("fork")
        receiver, sender = fork.Pipe(duplex=False)
        process = fork.Process(target=_forked_custody_probe, args=(custody, sender))
        process.start()
        sender.close()
        self.addCleanup(self._cleanup_fork_process, process, receiver)
        self.assertTrue(receiver.poll(_ASSERT_EVENT_SECONDS))
        active_result, release_result = receiver.recv()
        process.join(timeout=2.0)
        self.assertEqual(process.exitcode, 0)
        self.assertEqual(
            active_result,
            (
                "rejected",
                "MemoryActiveGenerationFenceUnavailable",
                _UNAVAILABLE_REASON,
            ),
        )
        self.assertEqual(
            release_result,
            (
                "release_error",
                "MemoryActiveGenerationFenceUnavailable",
                _UNAVAILABLE_REASON,
            ),
        )
        custody._require_active()

        exclusive = self._start_spawned_holder(mode="exclusive_scope")
        self._assert_child_is_blocked(exclusive)
        custody.release()
        self._assert_child_released(exclusive)

    @staticmethod
    def _cleanup_fork_process(process: Any, receiver: Any) -> None:
        if process.is_alive():
            process.terminate()
            process.join(timeout=2.0)
        receiver.close()
        process.close()

    def test_cross_thread_release_unblocks_writer_but_inspection_is_affine(self) -> None:
        custody = acquire_memory_active_generation_shared_scope_fence(
            app_home=self.home,
            provider_plugin_id=_PLUGIN_ID,
            memory_scope_id=_SCOPE_ID,
        )
        self.addCleanup(custody.release)
        inspection_outcome: list[tuple[type[BaseException] | None, str | None]] = []
        inspected = threading.Event()

        def inspect_from_thread() -> None:
            try:
                custody._require_active()
            except BaseException as exc:
                inspection_outcome.append((type(exc), str(exc)))
            else:
                inspection_outcome.append((None, None))
            finally:
                inspected.set()

        inspector = threading.Thread(target=inspect_from_thread)
        inspector.start()
        self.assertTrue(inspected.wait(2.0))
        inspector.join(timeout=2.0)
        self.assertFalse(inspector.is_alive())
        self.assertEqual(
            inspection_outcome,
            [
                (
                    MemoryActiveGenerationFenceUnavailable,
                    _UNAVAILABLE_REASON,
                ),
            ],
        )
        custody._require_active()

        exclusive = self._start_spawned_holder(mode="exclusive_provider")
        self._assert_child_is_blocked(exclusive)
        release_errors: list[BaseException] = []

        def release_from_thread() -> None:
            try:
                custody.release()
            except BaseException as exc:
                release_errors.append(exc)

        releaser = threading.Thread(target=release_from_thread)
        releaser.start()
        releaser.join(timeout=2.0)
        self.assertFalse(releaser.is_alive())
        self.assertEqual(release_errors, [])
        self._assert_child_released(exclusive)

        with self.assertRaises(MemoryActiveGenerationFenceUnavailable) as raised:
            custody._require_active()
        self._assert_unavailable(raised.exception)


if __name__ == "__main__":
    unittest.main()
