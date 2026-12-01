from __future__ import annotations

import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.app.services.memory.management import (
    MemoryManagerOutcomeUnknown,
    MemoryManagerService,
    MemoryManagerUnavailable,
)
from branespace.app.services.memory.provider_databases.commands import (
    MemoryProviderDatabaseContext,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
    MemoryProviderDatabaseSessionSnapshot,
)
from branespace.kernel.domain.memory.memory_management import (
    MemoryItemForgetRequest,
    MemoryItemsQueryRequest,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner, MemoryForgetAction
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)


class MemoryManagerServiceTests(unittest.TestCase):
    def test_query_invokes_exact_provider_with_read_database_and_validates_response(self) -> None:
        calls: list[object] = []

        def handler(request, context):
            calls.append((request, context))
            context.provider_database.with_transaction(lambda _session: None)
            return {
                "schema_version": 1,
                "items": [
                    {
                        "memory_id": "memory-1",
                        "memory_scope_id": "scope-1",
                        "revision": 2,
                        "retained_sequence": 7,
                        "text": "private retained text",
                    }
                ],
            }

        operation = _Operation(_snapshot(mode=MemoryProviderDatabaseSessionMode.READ))
        with (
            self._service() as service,
            _PatchedInvocation(
                handler=handler,
                operation=operation,
            ),
        ):
            response = service.query(
                MemoryItemsQueryRequest.from_payload(
                    {"schema_version": 1, "limit": 50, "search": "retained"}
                )
            )

        self.assertEqual(response.items[0]["text"], "private retained text")
        self.assertEqual(len(calls), 1)
        self.assertTrue(operation.revoked)
        self.assertIsNone(operation.corpus_binding.owner)
        self.assertIsNone(operation.corpus_binding.action)
        self.assertEqual(
            operation.prepared_provider_id,
            "ai.branespace.memory.local_vector.items_query",
        )

    def test_forget_passes_action_key_and_preserves_unknown_commit(self) -> None:
        action_id = str(uuid.uuid4())

        def handler(request, context):
            self.assertEqual(request.action_id, action_id)
            context.provider_database.with_transaction(lambda _session: None)
            return {"schema_version": 1, "outcome": "forgotten"}

        operation = _Operation(
            _snapshot(
                mode=MemoryProviderDatabaseSessionMode.WRITE,
                outcome=MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
            )
        )
        with (
            self._service() as service,
            _PatchedInvocation(handler=handler, operation=operation),
            self.assertRaises(MemoryManagerOutcomeUnknown),
        ):
            service.forget(
                MemoryItemForgetRequest.from_payload(
                    {
                        "schema_version": 1,
                        "action_id": action_id,
                        "memory_id": "memory-1",
                        "memory_scope_id": "scope-1",
                        "expected_revision": 1,
                    }
                )
            )

        self.assertTrue(operation.revoked)
        self.assertEqual(
            operation.corpus_binding.owner,
            MemoryCorpusOwner("ai.branespace.memory.local_vector", "scope-1"),
        )
        self.assertEqual(
            operation.corpus_binding.action, MemoryForgetAction(action_id, "memory-1", 1)
        )
        self.assertEqual(
            operation.prepared_provider_id,
            "ai.branespace.memory.local_vector.item_forget",
        )

    def test_forget_handler_failure_after_known_commit_is_outcome_unknown(self) -> None:
        action_id = str(uuid.uuid4())
        operation = _Operation(_snapshot(mode=MemoryProviderDatabaseSessionMode.WRITE))
        called = []

        def handler(request, context):
            called.append(request.action_id)
            context.provider_database.with_transaction(lambda _session: None)
            raise RuntimeError("sentinel-private-handler-detail")

        with (
            self._service() as service,
            _PatchedInvocation(handler=handler, operation=operation),
            self.assertRaises(MemoryManagerOutcomeUnknown) as raised,
        ):
            service.forget(_forget_request(action_id))

        self.assertTrue(operation.revoked)
        self.assertEqual(called, [action_id])
        self.assertNotIn("sentinel-private-handler-detail", str(raised.exception))

    def test_forget_invalid_response_after_known_commit_is_outcome_unknown(self) -> None:
        action_id = str(uuid.uuid4())
        operation = _Operation(_snapshot(mode=MemoryProviderDatabaseSessionMode.WRITE))

        def handler(_request, context):
            context.provider_database.with_transaction(lambda _session: None)
            return {
                "schema_version": 1,
                "outcome": "forgotten",
                "private": "sentinel-private-response-detail",
            }

        with (
            self._service() as service,
            _PatchedInvocation(handler=handler, operation=operation),
            self.assertRaises(MemoryManagerOutcomeUnknown) as raised,
        ):
            service.forget(_forget_request(action_id))

        self.assertTrue(operation.revoked)
        self.assertNotIn("sentinel-private-response-detail", str(raised.exception))

    def test_forget_route_drift_after_known_commit_is_outcome_unknown(self) -> None:
        action_id = str(uuid.uuid4())
        operation = _Operation(_snapshot(mode=MemoryProviderDatabaseSessionMode.WRITE))

        def handler(_request, context):
            context.provider_database.with_transaction(lambda _session: None)
            return {"schema_version": 1, "outcome": "forgotten"}

        with (
            self._service() as service,
            _PatchedInvocation(
                handler=handler,
                operation=operation,
                revalidate_side_effect=(None, RuntimeError("sentinel-private-route-detail")),
            ),
            self.assertRaises(MemoryManagerOutcomeUnknown) as raised,
        ):
            service.forget(_forget_request(action_id))

        self.assertTrue(operation.revoked)
        self.assertNotIn("sentinel-private-route-detail", str(raised.exception))

    def test_forget_mixed_commit_and_rollback_is_outcome_unknown(self) -> None:
        action_id = str(uuid.uuid4())
        operation = _Operation(
            _write_snapshot(
                MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
            )
        )

        def handler(_request, context):
            context.provider_database.with_transaction(lambda _session: None)
            return {"schema_version": 1, "outcome": "forgotten"}

        with (
            self._service() as service,
            _PatchedInvocation(handler=handler, operation=operation),
            self.assertRaises(MemoryManagerOutcomeUnknown),
        ):
            service.forget(_forget_request(action_id))

        self.assertTrue(operation.revoked)

    def test_forget_all_rolled_back_is_unavailable(self) -> None:
        action_id = str(uuid.uuid4())
        operation = _Operation(
            _write_snapshot(
                MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
            )
        )

        def handler(_request, context):
            context.provider_database.with_transaction(lambda _session: None)
            return {"schema_version": 1, "outcome": "forgotten"}

        with (
            self._service() as service,
            _PatchedInvocation(handler=handler, operation=operation),
            self.assertRaises(MemoryManagerUnavailable),
        ):
            service.forget(_forget_request(action_id))

        self.assertTrue(operation.revoked)

    def test_forget_missing_snapshot_after_handler_entry_is_outcome_unknown(self) -> None:
        action_id = str(uuid.uuid4())
        operation = _FreezeFailureOperation()

        def handler(_request, context):
            context.provider_database.with_transaction(lambda _session: None)
            return {"schema_version": 1, "outcome": "forgotten"}

        with (
            self._service() as service,
            _PatchedInvocation(handler=handler, operation=operation),
            self.assertRaises(MemoryManagerOutcomeUnknown) as raised,
        ):
            service.forget(_forget_request(action_id))

        self.assertTrue(operation.revoked)
        self.assertNotIn("sentinel-private-freeze-detail", str(raised.exception))

    def test_forget_missing_snapshot_before_handler_entry_is_unavailable(self) -> None:
        action_id = str(uuid.uuid4())
        operation = _FreezeFailureOperation()
        handler_called = False

        def handler(_request, _context):
            nonlocal handler_called
            handler_called = True
            return {"schema_version": 1, "outcome": "forgotten"}

        with (
            self._service() as service,
            _PatchedInvocation(
                handler=handler,
                operation=operation,
                revalidate_side_effect=RuntimeError("sentinel-private-route-detail"),
            ),
            self.assertRaises(MemoryManagerUnavailable) as raised,
        ):
            service.forget(_forget_request(action_id))

        self.assertFalse(handler_called)
        self.assertTrue(operation.revoked)
        self.assertNotIn("sentinel-private-route-detail", str(raised.exception))

    def test_invalid_provider_response_fails_closed_after_context_revocation(self) -> None:
        operation = _Operation(_snapshot(mode=MemoryProviderDatabaseSessionMode.READ))

        def handler(_request, context):
            context.provider_database.with_transaction(lambda _session: None)
            return {"schema_version": 1, "items": [], "private": "sentinel-secret"}

        with (
            self._service() as service,
            _PatchedInvocation(handler=handler, operation=operation),
            self.assertRaises(MemoryManagerUnavailable) as raised,
        ):
            service.query(MemoryItemsQueryRequest.from_payload({"schema_version": 1, "limit": 1}))

        self.assertTrue(operation.revoked)
        self.assertNotIn("sentinel-secret", str(raised.exception))

    def test_contract_compatible_replacement_is_selected_without_core_provider_constant(self):
        for plugin_ids, selected in (
            (("example.memory",), None),
            (("example.memory", "other.memory"), "example.memory"),
        ):
            with self.subTest(plugin_ids=plugin_ids):
                operation = _Operation(_snapshot(mode=MemoryProviderDatabaseSessionMode.READ))
                with (
                    _ServiceFixture(plugin_ids, selected) as service,
                    _PatchedInvocation(
                        handler=lambda request, context: {"schema_version": 1, "items": []},
                        operation=operation,
                    ),
                ):
                    self.assertEqual(
                        service.query(
                            MemoryItemsQueryRequest.from_payload({"schema_version": 1, "limit": 1})
                        ).items,
                        (),
                    )
                self.assertEqual(operation.prepared_provider_id, "example.memory.items_query")
                self.assertEqual(operation.corpus_binding.plugin_id, "example.memory")

    def test_legacy_query_refuses_ambiguous_provider_ownership(self):
        with (
            _ServiceFixture(("example.memory", "other.memory")) as service,
            self.assertRaises(MemoryManagerUnavailable),
        ):
            service.query(MemoryItemsQueryRequest.from_payload({"schema_version": 1, "limit": 1}))

    def _service(self):
        return _ServiceFixture()


class _ServiceFixture:
    def __init__(self, plugin_ids=("ai.branespace.memory.local_vector",), selected_plugin_id=None):
        self.plugin_ids = plugin_ids
        self.selected_plugin_id = selected_plugin_id

    def __enter__(self) -> MemoryManagerService:
        self._temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self._temporary_directory.name)
        self._home = root / "home"
        self._source_root = root / "plugins"
        self._home.mkdir()
        self._source_root.mkdir()
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=tuple(
                ActivePluginDescriptor(plugin_id) for plugin_id in self.plugin_ids
            ),
            providers=tuple(
                ActiveCapabilityProviderDescriptor(
                    provider_id=f"{plugin_id}.{suffix}",
                    provider_plugin_id=plugin_id,
                    capability_name=capability,
                    risk_class="high",
                )
                for plugin_id in self.plugin_ids
                for capability, suffix in (
                    ("memory.items.query", "items_query"),
                    ("memory.item.forget", "item_forget"),
                )
            ),
        )
        registry.seal()
        mounted = mount_plugin_runtime(
            home=self._home,
            loading_result=replace(
                PluginRuntimeLoadingResult.empty(), active_capabilities=registry
            ),
            source_roots=(self._source_root,),
        )
        return MemoryManagerService(
            app_home=self._home,
            plugin_source_roots=(self._source_root,),
            mounted_runtime=mounted,
            provider_plugin_id=self.selected_plugin_id,
        )

    def __exit__(self, *_exc_info: object) -> None:
        self._temporary_directory.cleanup()


class _Operation:
    def __init__(self, snapshot: MemoryProviderDatabaseOperationSnapshot) -> None:
        self._snapshot = snapshot
        self.provider_context = MemoryProviderDatabaseContext(lambda work: work(object()))
        self.revoked = False
        self.prepared_provider_id: str | None = None
        self.corpus_binding = None

    @property
    def snapshot(self) -> MemoryProviderDatabaseOperationSnapshot | None:
        return self._snapshot if self.revoked else None

    def __enter__(self):
        return self

    def freeze_and_revoke(self) -> MemoryProviderDatabaseOperationSnapshot:
        self.revoked = True
        self.provider_context._revoke()
        return self._snapshot

    def interrupt_and_revoke(self) -> MemoryProviderDatabaseOperationSnapshot:
        return self.freeze_and_revoke()


class _FreezeFailureOperation(_Operation):
    def __init__(self) -> None:
        super().__init__(_write_snapshot())

    @property
    def snapshot(self) -> None:
        return None

    def freeze_and_revoke(self) -> MemoryProviderDatabaseOperationSnapshot:
        self.revoked = True
        self.provider_context._revoke()
        raise RuntimeError("sentinel-private-freeze-detail")


class _PatchedInvocation:
    def __init__(
        self,
        *,
        handler,
        operation: _Operation,
        revalidate_side_effect: object = None,
    ) -> None:
        self._handler = handler
        self._operation = operation
        self._revalidate_side_effect = revalidate_side_effect

    def __enter__(self):
        module = "branespace.app.services.memory.management.service"

        def prepare(
            *, mounted_runtime, provider_id, capability_name, operation_binding_digest, **_
        ):
            registry = mounted_runtime.loading_result.active_capabilities
            (provider,) = (
                item
                for item in registry.descriptors_for(capability_name)
                if item.provider_id == provider_id
            )
            self._operation.prepared_provider_id = provider_id
            return SimpleNamespace(
                binding=SimpleNamespace(
                    provider_plugin_id=provider.provider_plugin_id,
                    capability_name=provider.capability_name,
                    operation_binding_digest=operation_binding_digest,
                )
            )

        def open_database(_prepared, *, corpus_binding):
            self._operation.corpus_binding = corpus_binding
            return self._operation

        self._patches = (
            patch(
                f"{module}._seal_exact_provider_runtime_route",
                return_value=SimpleNamespace(_handler_callable=self._handler),
            ),
            patch(
                f"{module}._revalidate_exact_provider_runtime_route",
                side_effect=self._revalidate_side_effect,
            ),
            patch(f"{module}._prepare_memory_provider_database", side_effect=prepare),
            patch(f"{module}._open_memory_provider_database", side_effect=open_database),
        )
        for active_patch in self._patches:
            active_patch.start()
        return self

    def __exit__(self, *_exc_info: object) -> None:
        for active_patch in reversed(self._patches):
            active_patch.stop()


def _snapshot(
    *,
    mode: MemoryProviderDatabaseSessionMode,
    outcome: MemoryProviderDatabaseSessionOutcome | None = None,
) -> MemoryProviderDatabaseOperationSnapshot:
    if outcome is None:
        outcome = (
            MemoryProviderDatabaseSessionOutcome.KNOWN_READ
            if mode is MemoryProviderDatabaseSessionMode.READ
            else MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED
        )
    return MemoryProviderDatabaseOperationSnapshot(
        sessions=(MemoryProviderDatabaseSessionSnapshot(ordinal=1, mode=mode, outcome=outcome),),
        revoked=True,
        outcome_unknown=outcome is MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
    )


def _forget_request(action_id: str) -> MemoryItemForgetRequest:
    return MemoryItemForgetRequest.from_payload(
        {
            "schema_version": 1,
            "action_id": action_id,
            "memory_id": "memory-1",
            "memory_scope_id": "scope-1",
            "expected_revision": 1,
        }
    )


def _write_snapshot(
    *outcomes: MemoryProviderDatabaseSessionOutcome,
) -> MemoryProviderDatabaseOperationSnapshot:
    return MemoryProviderDatabaseOperationSnapshot(
        sessions=tuple(
            MemoryProviderDatabaseSessionSnapshot(
                ordinal=ordinal,
                mode=MemoryProviderDatabaseSessionMode.WRITE,
                outcome=outcome,
            )
            for ordinal, outcome in enumerate(outcomes, start=1)
        ),
        revoked=True,
        outcome_unknown=any(
            outcome is MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN for outcome in outcomes
        ),
    )


if __name__ == "__main__":
    unittest.main()
