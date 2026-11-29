from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.memory.provider_databases.corpus_controller import (
    SelectedMemoryCorpusController,
)
from branespace.app.services.memory.provider_databases.pin_reads import (
    MEMORY_ACTIVE_GENERATION_PIN_DATABASE_READ_UNAVAILABLE_REASON,
    MemoryActiveGenerationPinDatabaseReadUnavailable,
    _read_prepared_memory_active_generation_pin_database,
)
from branespace.app.services.memory.provider_databases.queries import (
    _prepare_memory_active_generation_pin_database,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MemoryProviderDatabaseMode,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.support.memory.providers.provider_database import (
    FixtureProvider,
    MemoryDatabaseFacetFixture,
)

_PROFILE_DIGEST = "sha256:" + ("c" * 64)
_OPERATION_NONCE = "30d195ae-dd59-4a6a-a3ae-a35bd1699617"


class _StopRead(BaseException):
    pass


class MemoryActiveGenerationPinDatabaseCustodyTests(unittest.TestCase):
    def test_pin_failure_diagnostics_exclude_private_exception_content(self):
        from branespace.app.services.memory.provider_databases.pin_reads import (
            _report_pin_read_failure,
        )
        from branespace.kernel.ports.substrate.transactions import TransactionAdmissionBusy

        logger = "branespace.app.services.memory.provider_databases.pin_reads"
        private = "private credential and request content"
        with self.assertLogs(logger, level="WARNING") as logs:
            _report_pin_read_failure(TransactionAdmissionBusy(private))
        self.assertIn("database_errors=storage_admission_busy", logs.output[0])
        self.assertNotIn(private, repr([record.__dict__ for record in logs.records]))
        self.assertIsNone(logs.records[0].exc_info)
        with patch(logger + ".logging.getLogger", side_effect=RuntimeError(private)):
            _report_pin_read_failure(ValueError(private))

    def test_current_provider_evidence_seals_exact_read_only_preflight_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("pin_binding")
            mounted = fixture.mount()
            prepared = _prepare_pin(fixture, mounted, provider)
            ordinary = fixture.prepare(mounted, provider).binding
            binding = prepared.binding

            self.assertEqual(binding.provider_id, ordinary.provider_id)
            self.assertEqual(binding.provider_plugin_id, ordinary.provider_plugin_id)
            self.assertEqual(binding.capability_name, ordinary.capability_name)
            self.assertEqual(
                binding.contract_steward_plugin_id,
                ordinary.contract_steward_plugin_id,
            )
            self.assertEqual(binding.contract_id, ordinary.contract_id)
            self.assertEqual(binding.contract_digest, ordinary.contract_digest)
            self.assertEqual(binding.plugin_version, ordinary.plugin_version)
            self.assertEqual(
                binding.provider_activated_manifest_digest,
                ordinary.activated_manifest_digest,
            )
            self.assertEqual(
                binding.provider_runtime_artifact_revision,
                ordinary.runtime_artifact_revision,
            )
            self.assertEqual(binding.activation_event_id, ordinary.activation_event_id)
            self.assertEqual(binding.migrations, ordinary.migrations)
            self.assertIs(binding.mode, MemoryProviderDatabaseMode.READ)
            self.assertEqual(binding.operation_nonce, _OPERATION_NONCE)
            self.assertNotIn(tmpdir, repr(prepared))
            self.assertNotIn(_OPERATION_NONCE, repr(prepared))

    def test_one_host_owned_known_read_revokes_facade_and_controller_before_return(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("pin_once")
            prepared = _prepare_pin(fixture, fixture.mount(), provider)
            retained_database: Any = None
            retained_controller: SelectedMemoryCorpusController | None = None
            transaction_calls = 0
            original = SelectedMemoryCorpusController.with_transaction

            def tracked_transaction(
                controller: SelectedMemoryCorpusController,
                work: Any,
            ) -> Any:
                nonlocal retained_controller, transaction_calls
                retained_controller = controller
                transaction_calls += 1
                return original(controller, work)

            def read(database: Any) -> object:
                nonlocal retained_database
                retained_database = database
                self.assertEqual(
                    tuple(name for name in dir(database) if not name.startswith("_")),
                    (
                        "decline",
                        "native_search_profile",
                        "observation",
                        "read_page",
                        "reserve",
                        "retain",
                        "retain_new",
                        "search_native",
                        "snapshot",
                    ),
                )
                self.assertFalse(hasattr(database, "with_transaction"))
                self.assertFalse(hasattr(database, "execute"))
                self.assertFalse(hasattr(database, "database_path"))
                with self.assertRaises(MemoryCorpusUnavailable):
                    database.retain_new(generation=1, items=(), equivalent_wordings=())
                return {"rows": database.snapshot().generation}

            with patch.object(
                SelectedMemoryCorpusController,
                "with_transaction",
                new=tracked_transaction,
            ):
                result = _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=read,
                    revalidate=lambda: None,
                )

            self.assertEqual(result, {"rows": None})
            self.assertEqual(transaction_calls, 1)
            self.assertIsNotNone(retained_database)
            self.assertIsNotNone(retained_controller)
            with self.assertRaises(MemoryCorpusUnavailable):
                retained_database.snapshot()
            assert retained_controller is not None
            with self.assertRaises(MemoryCorpusUnavailable):
                retained_controller.with_transaction(lambda _database: None)

    def test_callback_failure_or_async_shape_is_never_retried_and_is_sanitized(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("pin_failure")
            prepared = _prepare_pin(fixture, fixture.mount(), provider)
            calls = 0

            def fail(_database: Any) -> None:
                nonlocal calls
                calls += 1
                raise RuntimeError("private resolver detail")

            with self.assertRaisesRegex(
                MemoryActiveGenerationPinDatabaseReadUnavailable,
                f"^{MEMORY_ACTIVE_GENERATION_PIN_DATABASE_READ_UNAVAILABLE_REASON}$",
            ) as captured:
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=fail,
                    revalidate=lambda: None,
                )
            self.assertEqual(calls, 1)
            self.assertNotIn("private resolver detail", str(captured.exception))

            async def asynchronous(_database: Any) -> None:
                raise AssertionError

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=asynchronous,
                    revalidate=lambda: None,
                )
            self.assertEqual(calls, 1)

    def test_required_host_revalidation_runs_before_read_and_must_return_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("pin_revalidate")
            prepared = _prepare_pin(fixture, fixture.mount(), provider)
            order: list[str] = []

            def revalidate() -> None:
                order.append("revalidate")

            def read(database: Any) -> object:
                order.append("read")
                return database.snapshot().generation

            self.assertEqual(
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=read,
                    revalidate=revalidate,
                ),
                None,
            )
            self.assertGreater(order.count("revalidate"), 0)
            self.assertEqual(order[0], "revalidate")
            self.assertEqual(order.count("read"), 1)

            callback_called = False

            def invalid_revalidation() -> object:
                return object()

            def forbidden_read(_database: Any) -> None:
                nonlocal callback_called
                callback_called = True

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=forbidden_read,
                    revalidate=invalid_revalidation,  # type: ignore[arg-type]
                )
            self.assertFalse(callback_called)

            revalidation_calls = 0

            def drift_before_transaction() -> None:
                nonlocal revalidation_calls
                revalidation_calls += 1
                if revalidation_calls > 1:
                    raise RuntimeError("caller activation drifted")

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=forbidden_read,
                    revalidate=drift_before_transaction,
                )
            self.assertGreaterEqual(revalidation_calls, 2)
            self.assertFalse(callback_called)

            async def eventual_revalidation() -> None:
                raise AssertionError

            def invalid_async_result() -> Any:
                return eventual_revalidation()

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=forbidden_read,
                    revalidate=invalid_async_result,
                )
            self.assertFalse(callback_called)

    def test_awaitable_result_fails_closed_after_one_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("pin_awaitable")
            prepared = _prepare_pin(fixture, fixture.mount(), provider)
            calls = 0

            async def eventual() -> None:
                raise AssertionError

            def return_awaitable(_database: Any) -> Any:
                nonlocal calls
                calls += 1
                return eventual()

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=return_awaitable,
                    revalidate=lambda: None,
                )
            self.assertEqual(calls, 1)

            def streaming_callback(_database: Any):
                nonlocal calls
                calls += 1
                yield "invalid"

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=streaming_callback,
                    revalidate=lambda: None,
                )
            self.assertEqual(calls, 1)

            def return_stream(_database: Any):
                nonlocal calls
                calls += 1
                return (value for value in ("invalid",))

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=return_stream,
                    revalidate=lambda: None,
                )
            self.assertEqual(calls, 2)

            async def return_async_stream(_database: Any):
                yield "invalid"

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=return_async_stream,
                    revalidate=lambda: None,
                )
            self.assertEqual(calls, 2)

            def return_async_stream_value(_database: Any):
                nonlocal calls
                calls += 1
                return return_async_stream(_database)

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=return_async_stream_value,
                    revalidate=lambda: None,
                )
            self.assertEqual(calls, 3)

    def test_base_exception_propagates_only_after_controller_is_revoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("pin_control_flow")
            prepared = _prepare_pin(fixture, fixture.mount(), provider)
            retained_controller: SelectedMemoryCorpusController | None = None
            original = SelectedMemoryCorpusController.with_transaction

            def tracked_transaction(
                controller: SelectedMemoryCorpusController,
                work: Any,
            ) -> Any:
                nonlocal retained_controller
                retained_controller = controller
                return original(controller, work)

            with (
                patch.object(
                    SelectedMemoryCorpusController,
                    "with_transaction",
                    new=tracked_transaction,
                ),
                self.assertRaises(_StopRead),
            ):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=lambda _database: (_ for _ in ()).throw(_StopRead()),
                    revalidate=lambda: None,
                )

            self.assertIsNotNone(retained_controller)
            assert retained_controller is not None
            with self.assertRaises(MemoryCorpusUnavailable):
                retained_controller.with_transaction(lambda _database: None)

    def test_malformed_frozen_snapshot_never_releases_raw_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("pin_snapshot")
            prepared = _prepare_pin(fixture, fixture.mount(), provider)
            original = SelectedMemoryCorpusController.freeze_and_revoke
            retained_controller: SelectedMemoryCorpusController | None = None

            def malformed_snapshot(controller: SelectedMemoryCorpusController) -> object:
                nonlocal retained_controller
                retained_controller = controller
                original(controller)
                return object()

            with (
                patch.object(
                    SelectedMemoryCorpusController,
                    "freeze_and_revoke",
                    new=malformed_snapshot,
                ),
                self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable),
            ):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=lambda _database: "must not escape",
                    revalidate=lambda: None,
                )
            self.assertIsNotNone(retained_controller)
            assert retained_controller is not None
            with self.assertRaises(MemoryCorpusUnavailable):
                retained_controller.with_transaction(lambda _database: None)

    def test_provider_lifecycle_drift_fails_before_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = self.enterContext(MemoryDatabaseFacetFixture(Path(tmpdir)))
            provider = fixture.add_provider("pin_lifecycle")
            prepared = _prepare_pin(fixture, fixture.mount(), provider)
            disable_plugin(
                home=fixture.app_home,
                plugin_id=provider.plugin_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            callback_called = False

            def forbidden_read(_database: Any) -> None:
                nonlocal callback_called
                callback_called = True

            with self.assertRaises(MemoryActiveGenerationPinDatabaseReadUnavailable):
                _read_prepared_memory_active_generation_pin_database(
                    prepared=prepared,
                    memory_scope_id="fixture.memory.scope.v1",
                    work=forbidden_read,
                    revalidate=lambda: None,
                )
            self.assertFalse(callback_called)


def _prepare_pin(
    fixture: MemoryDatabaseFacetFixture,
    mounted: Any,
    provider: FixtureProvider,
):
    caller_activation = next(
        activation
        for activation in mounted.loading_result.activated_manifest_digests
        if activation.plugin_id == provider.plugin_id
    )
    return _prepare_memory_active_generation_pin_database(
        home=fixture.app_home,
        plugin_source_roots=fixture.source_roots,
        mounted_runtime=mounted,
        caller_plugin_id=provider.plugin_id,
        caller_activated_manifest_digest=caller_activation.manifest_digest,
        provider_id=provider.provider_id,
        capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
        participant_ordinal=0,
        participant_required=True,
        memory_scope_digest=_PROFILE_DIGEST,
        recipient_digest=_PROFILE_DIGEST,
        downstream_flow_digest=_PROFILE_DIGEST,
        policy_digest=_PROFILE_DIGEST,
        limits_digest=_PROFILE_DIGEST,
        operation_nonce=_OPERATION_NONCE,
    )


if __name__ == "__main__":
    unittest.main()
