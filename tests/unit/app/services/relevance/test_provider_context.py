from __future__ import annotations

import tempfile
import threading
import unittest
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.connection_context import RuntimeConnectionResolutionError
from branespace.app.services.relevance.query.invocations import RelevanceQueryInvocationState
from branespace.app.services.relevance.runtime.context import (
    RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID,
    RelevanceHostProjectionWorkerOperationBindingContext,
    RelevanceQueryProviderContext,
    _seal_relevance_host_projection_worker_context,
    _valid_query_inputs,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import (
    PluginMigration,
    connect_plugin_database,
    plugin_database_path,
    run_plugin_migrations,
)
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    RelevanceProviderDatabaseMigration,
    RelevanceProviderDatabaseMode,
    RelevanceProviderDatabaseOperationBinding,
    SQLiteRelevanceProviderDatabaseController,
    seal_existing_relevance_provider_database,
)
from branespace.kernel.domain.relevance.query_v1 import (
    MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
    MAX_RELEVANCE_QUERY_TEXT_ITEMS,
)
from tests.unit.app.services.relevance._invocation_execution_fixture import local_execution_binding
from tests.unit.app.services.relevance.invocation_fixtures import (
    _SOURCE_MANIFEST_DIGEST,
    _SOURCE_PLUGIN_ID,
    _SOURCE_RUNTIME_REVISION,
    _invoke_ready,
    _request,
    _response_for,
    _sealed_route,
)


class RelevanceProviderContextTests(unittest.TestCase):
    def test_private_query_input_membrane_enforces_every_contract_bound(self) -> None:
        accepted = ("a",) * MAX_RELEVANCE_QUERY_TEXT_ITEMS
        self.assertTrue(_valid_query_inputs(accepted))
        self.assertTrue(_valid_query_inputs(("a" * MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,)))
        rejected = (
            (),
            ("a",) * (MAX_RELEVANCE_QUERY_TEXT_ITEMS + 1),
            ("a" * (MAX_RELEVANCE_QUERY_TEXT_CHARACTERS + 1),),
            (
                "a" * MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
                "b" * MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
                "c",
            ),
            ("\ud800",),
            (object(),),
        )
        for value in rejected:
            with self.subTest(value_type=type(value[0]).__name__ if value else "empty"):
                self.assertFalse(_valid_query_inputs(value))

    def test_recovery_worker_context_exposes_no_embedding_authority(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        home = Path(temporary.name).resolve()
        migration = PluginMigration(
            migration_path="migrations/001_relevance.sql",
            sql="CREATE TABLE recovery_proofs (digest TEXT PRIMARY KEY);",
        )
        connection = connect_plugin_database(
            plugin_database_path(home, plugin_id="ai.branespace.relevance.fixture")
        )
        try:
            run_plugin_migrations(
                connection,
                plugin_id="ai.branespace.relevance.fixture",
                plugin_version="1.0.0",
                manifest_digest=_digest("1"),
                migrations=(migration,),
            )
        finally:
            connection.close()
        database = SQLiteRelevanceProviderDatabaseController(
            binding=seal_existing_relevance_provider_database(
                app_home=home,
                binding=RelevanceProviderDatabaseOperationBinding(
                    provider_id="ai.branespace.relevance.fixture.query",
                    provider_plugin_id="ai.branespace.relevance.fixture",
                    plugin_version="1.0.0",
                    activated_manifest_digest=_digest("1"),
                    runtime_artifact_revision=_digest("2"),
                    provider_runtime_artifact_digest=_digest("3"),
                    operation_binding_digest=_digest("4"),
                    mode=RelevanceProviderDatabaseMode.MAINTENANCE,
                    migrations=(
                        RelevanceProviderDatabaseMigration(
                            migration_path=migration.migration_path,
                            checksum=migration.checksum,
                        ),
                    ),
                ),
            )
        )
        context = _seal_relevance_host_projection_worker_context(
            operation_binding_context=_worker_binding(),
            provider_database=database,
            vector_space=None,
            embed_documents=None,
        )
        try:
            with self.assertRaises(RuntimeConnectionResolutionError):
                context.embed_documents(text_inputs=("must not reach a model",))
            with self.assertRaises(RuntimeConnectionResolutionError):
                _ = context.vector_space
            context.provider_database.with_transaction(
                lambda private: private.execute(
                    "INSERT INTO recovery_proofs (digest) VALUES (?)",
                    (_digest("5"),),
                )
            )
        finally:
            context._revoke()


class RelevanceQueryCompletionCustodyTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.embed_calls: list[tuple[str, ...]] = []
        self.binding = local_execution_binding(
            Path(temporary.name).resolve(),
            provider_plugin_id=_SOURCE_PLUGIN_ID,
            plugin_version="1.2.3",
            manifest_digest=_SOURCE_MANIFEST_DIGEST,
            runtime_artifact_revision=_SOURCE_RUNTIME_REVISION,
            embed_calls=self.embed_calls,
        )
        self.request = _request("core_query")
        self.response = _response_for(self.request)

    def invoke(self, handler, **kwargs):
        mounted, sealed = _sealed_route(handler=handler, authority_kind="core_query")
        return _invoke_ready(
            mounted=mounted,
            sealed=sealed,
            request=self.request,
            local_execution_binding=self.binding,
            **kwargs,
        )

    def test_completed_local_query_is_proven_only_after_its_context_is_revoked(self) -> None:
        retained: list[RelevanceQueryProviderContext] = []
        revoked_at_validation: list[bool] = []

        def handler(_envelope, context):
            retained.append(context)
            self.assertFalse(hasattr(context, "completion_proven"))
            self.assertFalse(hasattr(context, "prove_completion"))
            context.embed_query()
            return self.response

        def revalidate_response(*_args):
            with self.assertRaises(RuntimeConnectionResolutionError):
                retained[0].embed_query()
            revoked_at_validation.append(True)
            return True

        result = self.invoke(handler, revalidate_response=revalidate_response)
        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertIs(result.completion_proven, True)
        self.assertEqual(revoked_at_validation, [True])
        self.assertEqual(len(self.embed_calls), 1)
        with self.assertRaises(RuntimeConnectionResolutionError):
            retained[0].embed_query()
        with self.assertRaises(FrozenInstanceError):
            result.completion_proven = False
        self.assertIs(result.completion_proven, True)
        self.assertEqual(len(self.embed_calls), 1)

    def test_typed_local_unavailability_without_model_calls_still_proves_completion(self) -> None:
        self.response = _response_for(
            self.request, state="unavailable", coverage="partial", freshness="indeterminate"
        )
        result = self.invoke(lambda _envelope, _context: self.response)
        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertEqual(result.response.payload["state"], "unavailable")
        self.assertIs(result.completion_proven, True)
        self.assertEqual(self.embed_calls, [])

    def test_caught_embedding_failure_cannot_be_hidden_by_a_typed_response_or_later_success(self):
        original_embed = self.binding.embed_query
        for later_success in (False, True):
            for response_state in ("ready", "unavailable"):
                with self.subTest(later_success=later_success, response_state=response_state):
                    attempts: list[bool] = []
                    self.embed_calls.clear()
                    self.response = _response_for(
                        self.request,
                        state=response_state,
                        coverage="complete" if response_state == "ready" else "partial",
                        freshness="current" if response_state == "ready" else "indeterminate",
                    )

                    def embed(*args, attempts=attempts):
                        attempts.append(True)
                        if len(attempts) == 1:
                            raise RuntimeError("deterministic embedding callback failure")
                        return original_embed(*args)

                    def handler(_envelope, context, later_success=later_success):
                        with self.assertRaises(RuntimeConnectionResolutionError):
                            context.embed_query()
                        if later_success:
                            context.embed_query()
                        return self.response

                    self.binding = replace(self.binding, embed_query=embed)
                    result = self.invoke(handler)
                    self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
                    self.assertIs(result.completion_proven, False)
                    self.assertEqual(len(attempts), 2 if later_success else 1)
                    self.assertEqual(len(self.embed_calls), int(later_success))

    def test_caught_embedding_base_exception_cannot_create_completion_proof(self):
        attempts: list[bool] = []

        def embed(*_args):
            attempts.append(True)
            raise SystemExit("deterministic callback interruption")

        def handler(_envelope, context):
            with self.assertRaises(SystemExit):
                context.embed_query()
            return self.response

        self.binding = replace(self.binding, embed_query=embed)
        result = self.invoke(handler)
        self.assertIs(result.state, RelevanceQueryInvocationState.RESPONSE_ACCEPTED)
        self.assertIs(result.completion_proven, False)
        self.assertEqual(attempts, [True])

    def test_revocation_failure_cannot_create_completion_proof(self):
        databases: list[SQLiteRelevanceProviderDatabaseController] = []

        def handler(_envelope, context):
            databases.append(context.provider_database)
            return self.response

        try:
            with patch.object(
                SQLiteRelevanceProviderDatabaseController,
                "interrupt_and_revoke",
                side_effect=RuntimeError("deterministic revocation failure"),
            ):
                result = self.invoke(handler)
            self.assertIs(result.state, RelevanceQueryInvocationState.PROVIDER_FAILED)
            self.assertIs(result.completion_proven, False)
        finally:
            for database in databases:
                database.interrupt_and_revoke()

    def test_child_thread_cannot_dispatch_a_model_or_create_its_own_completion_proof(self):
        failures: list[BaseException] = []
        retained: list[RelevanceQueryProviderContext] = []

        def handler(_envelope, context):
            retained.append(context)

            def child():
                try:
                    context.embed_query()
                except BaseException as error:
                    failures.append(error)

            worker = threading.Thread(target=child)
            worker.start()
            worker.join(timeout=1)
            self.assertFalse(worker.is_alive())
            self.assertEqual(self.embed_calls, [])
            context.embed_query()
            return self.response

        result = self.invoke(handler)
        self.assertEqual(len(failures), 1)
        self.assertIs(type(failures[0]), RuntimeConnectionResolutionError)
        self.assertIs(result.completion_proven, True)
        self.assertEqual(len(self.embed_calls), 1)
        with self.assertRaises(RuntimeConnectionResolutionError):
            retained[0].embed_query()
        self.assertIs(result.completion_proven, True)
        self.assertEqual(len(self.embed_calls), 1)


def _digest(character: str) -> str:
    return "sha256:" + character * 64


def _worker_binding() -> RelevanceHostProjectionWorkerOperationBindingContext:
    return RelevanceHostProjectionWorkerOperationBindingContext(
        schema_id=RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID,
        schema_version=1,
        operation_id="00000000-0000-4000-8000-000000000161",
        operation_digest=_digest("1"),
        job_id="00000000-0000-4000-8000-000000000162",
        operation_kind="finalize",
        operation_route_digest=_digest("2"),
        maintenance_route_digest=_digest("3"),
        maintenance_authority_scope_digest=_digest("4"),
        source_authority_id="kernel.domain_records/core_local",
        authority_binding_digest=_digest("8"),
        privacy_scope_digest=_digest("9"),
        tenant_scope_digest=_digest("a"),
        target_authority_id="crm.records/local",
        source_corpus_id="kernel.domain_records",
        source_plugin_id="crm.records",
        provider_id="ai.branespace.relevance.fixture.query",
        provider_plugin_id="ai.branespace.relevance.fixture",
        provider_runtime_artifact_digest=_digest("5"),
        worker_facet_id="relevance.projection.host_local.worker.v1",
        target_generation_digest=_digest("6"),
        base_generation=None,
        base_generation_digest=None,
        target_corpus_revision=1,
        from_revision=1,
        through_revision=1,
        batch_digest=None,
    )


if __name__ == "__main__":
    unittest.main()
