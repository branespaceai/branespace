from __future__ import annotations

import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.models.embedding import commands as model_embedding_commands
from branespace.app.services.models.embedding import (
    invoke_model_embedding,
)
from branespace.app.services.models.embedding.bindings import (
    ModelEmbeddingBindingError,
    _resolve_compatible_model_embedding_operation_binding,
    resolve_model_embedding_operation_binding,
)
from branespace.app.services.models.embedding.invocation_events import (
    record_model_embedding_started_event,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_embedding_authority import (
    ModelEmbeddingAuthorityScope,
)
from branespace.kernel.domain.models.model_embedding_invocations import (
    MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
    MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.models.embedding.test_model_embedding_invocation_events import event_context
from tests.support.conversations.selected import (
    PostgreSQLProvenanceFixture,
    SQLiteProvenanceFixture,
)
from tests.support.models import embedding_provider as embedding_fixture
from tests.support.models.embedding_invocations import (
    EmbeddingFactFaultProvider,
    _child,
    _invoke,
    all_events,
    embedding_event_types,
    grant_embedding_authority,
    granted_embedding,
    invoke_embedding,
    revoke_embedding_authority,
)
from tests.support.models.embedding_provider import (
    FIXTURE_CALLER_PLUGIN_ID,
    FIXTURE_MODEL_ID,
    FIXTURE_PROVIDER_ID,
    FIXTURE_PROVIDER_PLUGIN_ID,
    MODEL_EMBED_CONTRACT_DIGEST,
    MODEL_EMBED_CONTRACT_ID,
    MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
    ModelEmbeddingProviderFixture,
    model_embedding_request,
)

MODEL_EMBEDDING_EVENT_TYPES = frozenset(
    (
        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
        MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
        MODEL_EMBEDDING_FAILED_EVENT_TYPE,
        MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
    )
)


class ModelEmbeddingInvocationTests(unittest.TestCase):
    def test_typed_non_cli_origin_denies_before_runtime_or_payload_work(self) -> None:
        with patch.object(
            model_embedding_commands,
            "inspect_capability_admission",
        ) as inspect_admission:
            result = invoke_model_embedding(
                home=Path("/must/not/be-resolved"),
                caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                payload=object(),
                provider_id=FIXTURE_PROVIDER_ID,
                plugin_source_roots=(Path("/must/not/be-read"),),
                vault=FailOnAccessVault(),
            )

        self.assertEqual(result.invocation_state, "command_denied")
        self.assertIsNone(result.app_home)
        inspect_admission.assert_not_called()

    def test_owned_admission_runtime_stays_live_through_trace_and_late_close_failure(self):
        from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
        from branespace.app.services.extensions.runtime.loading import lifetime
        from branespace.app.services.governance.capabilities.admissions import queries

        with granted_embedding() as fixture:
            loaded, closed = [], []
            original_load = queries.load_plugin_runtime_providers
            original_close = PluginRuntimeLoadingResult.close

            def load(**inputs):
                runtime = original_load(**inputs)
                loaded.append(runtime)
                return runtime

            def close(runtime):
                if any(runtime is current for current in loaded):
                    self.assertIn(
                        "kernel.capability.invocation.traced",
                        [event.event_type for event in all_events(fixture)],
                    )
                    closed.append(runtime)
                original_close(runtime)
                if any(runtime is current for current in loaded):
                    raise RuntimeError("synthetic late runtime close failure")

            with (
                patch.object(queries, "load_plugin_runtime_providers", side_effect=load),
                patch.object(PluginRuntimeLoadingResult, "close", new=close),
                patch.object(lifetime, "report_storage_cleanup_failure") as warning,
            ):
                result = invoke_embedding(fixture, model_embedding_request("fixture"))
            self.assertEqual(result.invocation_result.invocation_state, "succeeded", result)
            self.assertEqual(result.trace_state, "recorded", result)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(closed, loaded)
            warning.assert_called_once_with()

    def test_revocation_after_started_fact_prevents_provider_execution(self) -> None:
        with granted_embedding() as fixture:
            original_record = model_embedding_commands.record_model_embedding_started_event
            revoked = False

            def record_then_revoke(*args, **kwargs):
                nonlocal revoked
                result = original_record(*args, **kwargs)
                if not revoked:
                    revoked = True
                    revoke_embedding_authority(fixture)
                return result

            with patch.object(
                model_embedding_commands,
                "record_model_embedding_started_event",
                side_effect=record_then_revoke,
            ):
                traced = invoke_embedding(
                    fixture,
                    model_embedding_request("late-revocation sentinel"),
                )

            self.assertNotEqual(traced.invocation_result.invocation_state, "succeeded")
            self.assertIsNone(traced.invocation_result.response_envelope)
            self.assertEqual(fixture.provider_call_count, 0)
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )

    def test_wrong_fingerprint_and_malformed_vector_are_response_invalid(self) -> None:
        for behavior in ("wrong_fingerprint", "malformed_response"):
            with self.subTest(behavior=behavior), granted_embedding(behavior=behavior) as fixture:
                traced = invoke_embedding(
                    fixture,
                    model_embedding_request("invalid-provider-result"),
                )

                invocation = traced.invocation_result
                self.assertEqual(traced.trace_state, "recorded")
                self.assertEqual(invocation.invocation_state, "response_invalid")
                self.assertIsNone(invocation.response_envelope)
                self.assertEqual(fixture.provider_call_count, 1)
                self.assertEqual(
                    embedding_event_types(fixture),
                    (
                        MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                        MODEL_EMBEDDING_RESPONSE_INVALID_EVENT_TYPE,
                    ),
                )

    def test_raising_provider_is_an_unknown_attempt_with_no_vectors(self) -> None:
        with granted_embedding(behavior="raises") as fixture:
            traced = invoke_embedding(
                fixture,
                model_embedding_request("provider-exception-input"),
            )

            invocation = traced.invocation_result
            self.assertEqual(invocation.invocation_state, "provider_failed")
            self.assertEqual(
                invocation.invocation_reason,
                MODEL_EMBEDDING_PROVIDER_OUTCOME_UNKNOWN_REASON,
            )
            self.assertIsNone(invocation.response_envelope)
            self.assertEqual(fixture.provider_call_count, 1)
            self.assertEqual(
                embedding_event_types(fixture),
                (
                    MODEL_EMBEDDING_STARTED_EVENT_TYPE,
                    MODEL_EMBEDDING_FAILED_EVENT_TYPE,
                ),
            )


def grant_raw_scope(
    fixture: ModelEmbeddingProviderFixture,
    scope: ModelEmbeddingAuthorityScope | ModelInferenceAuthorityScope,
    *,
    capability_name: str = MODEL_EMBED_CAPABILITY_NAME,
    caller_plugin_id: str = FIXTURE_CALLER_PLUGIN_ID,
    schema_id: str | None = None,
    risk_class: RiskClass = RiskClass.HIGH,
) -> None:
    with closing(connect_database(database_path(fixture.app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            authority_scope_schema_id=scope.schema_id if schema_id is None else schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id="test-user",
        )


class FailOnAccessVault:
    def has_secret(self, secret_ref):
        raise AssertionError(f"secret access must not occur: {secret_ref}")

    def read_secret(self, secret_ref):
        raise AssertionError(f"secret access must not occur: {secret_ref}")


def runtime_artifact_revision(fixture: ModelEmbeddingProviderFixture) -> str:
    with load_plugin_runtime_providers(
        home=fixture.app_home, plugin_source_roots=(fixture.plugin_source_root,)
    ) as runtime:
        identity = next(
            item
            for item in runtime.activated_manifest_digests
            if item.plugin_id == FIXTURE_PROVIDER_PLUGIN_ID
        )
        assert identity.runtime_artifact_revision is not None
        sidecar = next(
            item
            for item in runtime.provider_contract_sidecars
            if item.provider_id == FIXTURE_PROVIDER_ID
        )
        assert sidecar.steward_plugin_id == MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID
        assert sidecar.contract_id == MODEL_EMBED_CONTRACT_ID
        assert sidecar.contract_digest == MODEL_EMBED_CONTRACT_DIGEST
        assert sidecar.runtime_artifact_revision == identity.runtime_artifact_revision
        return identity.runtime_artifact_revision


class SelectedEmbeddingExecutionContract:
    def configure(self):
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        plugins = self.root / "embedding-plugins"
        calls = self.root / "embedding-calls"
        embedding_fixture._copy_contract_steward(plugins)
        provider_manifest = embedding_fixture._write_provider_plugin(
            plugins, provider_call_log_path=calls, behavior="valid"
        )
        caller_manifest = embedding_fixture._write_caller_plugin(plugins)
        self.fixture = ModelEmbeddingProviderFixture(
            self.home, plugins, provider_manifest, caller_manifest, calls
        )
        for plugin_id in (FIXTURE_PROVIDER_PLUGIN_ID, FIXTURE_CALLER_PLUGIN_ID):
            for command in (install_plugin, enable_plugin, activate_plugin):
                arguments = dict(
                    home=self.home,
                    plugin_id=plugin_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=self.provider,
                )
                if command is not enable_plugin:
                    arguments["plugin_source_roots"] = (plugins,)
                command(**arguments)
        grant_embedding_authority(self.fixture)

    def runtime(self, provider=None):
        return load_plugin_runtime_providers(
            home=self.home,
            storage_provider=self.provider if provider is None else provider,
            plugin_source_roots=(self.fixture.plugin_source_root,),
        )

    def facts(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(
                event_types=tuple(MODEL_EMBEDDING_EVENT_TYPES)
            )

    def assert_completed(self):
        facts = self.facts()
        self.assertEqual(
            tuple(fact.event_type for fact in facts),
            (MODEL_EMBEDDING_STARTED_EVENT_TYPE, MODEL_EMBEDDING_COMPLETED_EVENT_TYPE),
        )
        self.assertEqual(self.fixture.provider_call_count, 1)
        for fact in facts:
            self.assertFalse(fact.payload["payload_persisted"])
            self.assertFalse(fact.payload["response_data_persisted"])
        self.assertNotIn("private native embedding input", repr(facts))

    def test_revoked_authority_prevents_direct_and_bound_dispatch(self):
        self.configure()
        child = _child(self.fixture, purpose="retrieval_query")
        revoke_embedding_authority(self.fixture)
        direct = invoke_embedding(self.fixture, model_embedding_request("private"))
        bound = _invoke(self.fixture, child=child, text_inputs=("private",))
        self.assertEqual(direct.invocation_result.invocation_state, "admission_denied")
        self.assertEqual(bound.invocation_state, "authority_denied")
        self.assertEqual(self.fixture.provider_call_count, 0)
        self.assertEqual(self.facts(), ())

    def historical_binding(self):
        from tests.integration.models.embedding.test_model_embedding_provider_artifact_compatibility import (
            _replace_provider_release,
        )

        self.configure()
        self.historical_child = _child(self.fixture, purpose="retrieval_query")
        _replace_provider_release(self.fixture, change_included_artifact=True)
        runtime = self.runtime()
        binding = resolve_model_embedding_operation_binding(
            home=self.home,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            runtime_snapshot=runtime,
            caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
            provider_id=FIXTURE_PROVIDER_ID,
            model_id=FIXTURE_MODEL_ID,
            storage_provider=self.provider,
        )
        self.assertNotEqual(binding.vector_space, self.historical_child.binding.vector_space)
        return runtime, binding

    def compatible_binding(self, runtime, binding):
        return _resolve_compatible_model_embedding_operation_binding(
            home=self.home,
            runtime_snapshot=runtime,
            binding=binding,
            expected_vector_space_digest=self.historical_child.binding.vector_space_digest,
        )

    def test_provider_upgrade_preserves_historical_vectors_through_bound_execution(self):
        runtime, binding = self.historical_binding()
        compatible = self.compatible_binding(runtime, binding)
        self.assertEqual(compatible.vector_space, self.historical_child.binding.vector_space)
        self.assertEqual(
            compatible.provider_runtime_artifact_revision,
            binding.provider_runtime_artifact_revision,
        )
        result = _invoke(
            self.fixture,
            child=replace(self.historical_child, binding=compatible),
            text_inputs=("private native embedding input",),
        )
        self.assertEqual(result.invocation_state, "succeeded", result)
        self.assert_completed()

    def assert_incompatible(self, runtime, binding):
        with self.assertRaises(ModelEmbeddingBindingError):
            self.compatible_binding(runtime, binding)
        self.assertEqual(self.fixture.provider_call_count, 0)
        self.assertEqual(self.facts(), ())

    def test_historical_compatibility_requires_runtime_publication(self):
        runtime, binding = self.historical_binding()
        self.assert_incompatible(replace(runtime, _publication_metadata=None), binding)

    def test_historical_read_failure_closes_owned_reader(self):
        self.check_history_reader_failure("read")

    def test_publication_loss_during_history_read_withholds_compatibility(self):
        self.check_history_reader_failure("publication")

    def check_history_reader_failure(self, fault):
        runtime, binding = self.historical_binding()
        publication = runtime._publication_metadata
        reader = publication.storage_provider.preparation_reader()
        read, close = reader.read_runtime_history, reader.close

        def observe(**selectors):
            if fault == "read":
                raise OSError("private history fault")
            result = read(**selectors)
            if fault == "publication":
                object.__setattr__(runtime, "_publication_metadata", None)
            return result

        def finish():
            close()
            if fault == "close":
                raise OSError("private history cleanup fault")

        try:
            with (
                patch.object(
                    type(publication.storage_provider), "preparation_reader", return_value=reader
                ),
                patch.object(reader, "read_runtime_history", side_effect=observe) as reads,
                patch.object(reader, "close", side_effect=finish) as closes,
                self.assertRaises(ModelEmbeddingBindingError) as error,
            ):
                self.compatible_binding(runtime, binding)
            self.assertNotIn("private history", str(error.exception))
            self.assertEqual(reads.call_count, 1)
            closes.assert_called_once_with()
        finally:
            close()
            object.__setattr__(runtime, "_publication_metadata", publication)
        self.assertEqual(self.fixture.provider_call_count, 0)
        self.assertEqual(self.facts(), ())

    def test_embedding_fact_readback_failure_preserves_unknown_commit(self):
        self.check_fact_uncertainty("readback")

    def test_missing_embedding_fact_readback_preserves_unknown_commit(self):
        self.check_fact_uncertainty("missing")

    def test_unconfirmed_started_fact_prevents_direct_dispatch(self):
        self.check_direct_uncertainty("readback", MODEL_EMBEDDING_STARTED_EVENT_TYPE, 0)

    def test_unconfirmed_terminal_fact_withholds_direct_response(self):
        self.check_direct_uncertainty("cleanup", MODEL_EMBEDDING_COMPLETED_EVENT_TYPE, 1)

    def check_direct_uncertainty(self, phase, event_type, calls):
        self.configure()
        provider = EmbeddingFactFaultProvider(self.provider, phase, event_type=event_type)
        provider.enabled = True
        result = invoke_model_embedding(
            home=self.home,
            caller_plugin_id=FIXTURE_CALLER_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=model_embedding_request("private native embedding input"),
            provider_id=FIXTURE_PROVIDER_ID,
            plugin_source_roots=(self.fixture.plugin_source_root,),
            storage_provider=provider,
        )
        self.assertEqual(result.invocation_state, "outcome_unknown", result)
        self.assertIsNone(result.response_envelope)
        self.assertEqual(self.fixture.provider_call_count, calls)
        self.assertEqual(len(self.facts()), calls + 1)

    def check_fact_uncertainty(self, phase, expected=TransactionOutcomeUnknownError):
        self.configure()
        provider = EmbeddingFactFaultProvider(self.provider, phase)
        runtime = self.runtime(provider)
        provider.enabled = True
        with self.assertRaises(expected):
            record_model_embedding_started_event(
                app_home=self.home, runtime_snapshot=runtime, context=event_context()
            )
        self.assertEqual(
            tuple(fact.event_type for fact in self.facts()), (MODEL_EMBEDDING_STARTED_EVENT_TYPE,)
        )
        self.assertEqual(self.fixture.provider_call_count, 0)


class SQLiteSelectedEmbeddingExecutionTests(
    SelectedEmbeddingExecutionContract, SQLiteProvenanceFixture
):
    pass


class PostgreSQLSelectedEmbeddingExecutionTests(
    SelectedEmbeddingExecutionContract, PostgreSQLProvenanceFixture
):
    pass


if __name__ == "__main__":
    unittest.main()
