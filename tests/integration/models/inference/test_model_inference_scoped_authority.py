from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.capabilities.invocation_traces import (
    invoke_capability_provider_with_trace,
)
from branespace.app.services.governance.capabilities.invocations import (
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_untyped_prepared_capability_provider,
)
from branespace.app.services.governance.permissions.commands import grant_permission
from branespace.app.services.models.inference import invoke_model_inference_with_trace
from branespace.app.services.models.inference.commands import (
    decide_model_inference_authority,
    revalidate_prepared_model_inference_provider,
)
from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.models.inference_provider import model_request
from tests.support.models.scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_CONNECTION_TYPE_ID,
    SCOPED_MODEL_DATA_EGRESS_CLASS,
    SCOPED_MODEL_PROVIDER_CLASS,
    SCOPED_MODEL_PROVIDER_ID,
    SCOPED_MODEL_PROVIDER_PLUGIN_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)
from tests.support.plugins.lifecycle import initialized_home


class ModelInferenceScopedAuthorityTests(unittest.TestCase):
    def test_selected_falsey_provider_reprepares_and_invokes_real_handler_without_local_home(self):
        class FalseyProvider(SQLiteConversationStorageProvider):
            def __bool__(self):
                return False

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            selected_home, source, calls = scoped_fixture(root / "selected")
            grant_scoped_model_infer(selected_home, model_id="deterministic.echo")
            local_home = root / "absent-local-home"
            provider = FalseyProvider(
                database_path(selected_home),
                expected_identity=select_core_storage(selected_home)
                .conversation_storage()
                .expected_identity,
            )
            prepared = prepare_capability_provider_invocation(
                home=local_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("selected native store"),
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                plugin_source_roots=(source,),
                storage_provider=provider,
            )
            self.assertEqual(prepared.preparation.preparation_state, "ready")
            self.assertIs(prepared._storage_provider, provider)
            self.assertNotIn("_storage_provider", repr(prepared))
            self.assertIsNone(revalidate_prepared_model_inference_provider(prepared))
            result = _invoke_untyped_prepared_capability_provider(prepared, revalidate=False)
            self.assertEqual(result.invocation_state, "succeeded")
            self.assertEqual(calls.read_text(), "called\n")
            self.assertFalse(local_home.exists())

    def test_native_statistics_use_supplied_repository_or_remain_disabled(self):
        from branespace.app.runtime.storage.selection import select_core_storage

        for explicit in (False, True):
            with self.subTest(explicit=explicit), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                home, source, calls = scoped_fixture(root / "selected")
                other_home = initialized_home(root / "other")
                grant_scoped_model_infer(home, model_id="deterministic.echo")
                module = source / "scoped_model_provider" / "scoped_model_provider.py"
                module.write_text(
                    module.read_text().replace(
                        "def handle(request):",
                        "def handle(request, context):\n"
                        "    context.record_native_stats({'ai.tokens.input': 3, 'ai.tokens.output': 2})",
                    )
                )
                prepared = prepare_capability_provider_invocation(
                    home=other_home if explicit else home,
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=model_request("native metrics"),
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    plugin_source_roots=(source,),
                    storage_provider=select_core_storage(home).conversation_storage(),
                    native_stats_repository=None
                    if explicit
                    else select_core_storage(home).native_statistics_repository(),
                )
                self.assertEqual(prepared.preparation.preparation_state, "ready")
                result = _invoke_untyped_prepared_capability_provider(prepared, revalidate=False)
                self.assertEqual(result.invocation_state, "succeeded")
                self.assertEqual(calls.read_text(), "called\n")
                for destination, expected_count in ((home, 0 if explicit else 1), (other_home, 0)):
                    with closing(connect_database(database_path(destination))) as connection:
                        count = connection.execute(
                            "SELECT COUNT(*) FROM native_stat_observations"
                        ).fetchone()[0]
                    self.assertEqual(count, expected_count)

    def test_canonical_revoke_cannot_be_overridden_by_active_projection(self):
        with tempfile.TemporaryDirectory() as directory:
            home, source, calls = scoped_fixture(Path(directory))
            grant_scoped_model_infer(home, model_id="deterministic.echo")
            revoke_scoped_model_infer(home, model_id="deterministic.echo")
            with closing(connect_database(database_path(home))) as connection:
                connection.execute(
                    "UPDATE scoped_permission_grants SET status = 'active', "
                    "revoked_by = NULL, revoked_at = NULL"
                )
            prepared = prepare_capability_provider_invocation(
                storage_provider=select_core_storage(home).conversation_storage(),
                home=home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("must remain revoked"),
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                plugin_source_roots=(source,),
            )
            self.assertEqual(prepared.preparation.preparation_state, "admission_denied")
            self.assertEqual(
                prepared.preparation.preparation_reason, "model authority scope unavailable"
            )
            self.assertFalse(calls.exists())

    def test_scoped_decision_rejects_foreign_store_and_stale_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, source, calls = scoped_fixture(root / "selected")
            other_home, _, _ = scoped_fixture(root / "other")
            grant_scoped_model_infer(home, model_id="deterministic.echo")
            grant_scoped_model_infer(other_home, model_id="deterministic.echo")
            prepared = prepare_capability_provider_invocation(
                storage_provider=select_core_storage(home).conversation_storage(),
                home=home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("currentness"),
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                plugin_source_roots=(source,),
            )
            runtime = prepared.runtime_loading_result
            arguments = dict(
                app_home=home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                selected_provider_id=SCOPED_MODEL_PROVIDER_ID,
                selected_provider_plugin_id=SCOPED_MODEL_PROVIDER_PLUGIN_ID,
                selected_risk_class="high",
                request_payload=model_request("currentness"),
                authority=runtime.model_inference_authorities[0],
                runtime_loading_result=runtime,
            )
            foreign = decide_model_inference_authority(
                **arguments,
                storage_provider=SQLiteConversationStorageProvider(database_path(other_home)),
            )
            self.assertFalse(foreign.allowed)
            self.assertEqual(foreign.reason, "model authority scope unavailable")
            disable_plugin(
                home=home,
                plugin_id=SCOPED_MODEL_PROVIDER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                plugin_source_roots=(source,),
            )
            stale = decide_model_inference_authority(
                **arguments, storage_provider=prepared._storage_provider
            )
            self.assertFalse(stale.allowed)
            self.assertEqual(stale.reason, "model authority scope unavailable")
            self.assertFalse(calls.exists())

    def test_generic_prepared_invocation_requires_scoped_grant_for_declared_model_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_permission(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            prepared = prepare_capability_provider_invocation(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("blocked prepared"),
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )
            result = invoke_prepared_capability_provider(prepared)

            self.assertEqual(prepared.preparation.preparation_state, "admission_denied")
            self.assertIsNone(prepared.request_envelope)
            self.assertEqual(result.invocation_state, "admission_denied")
            self.assertEqual(
                result.invocation_reason,
                "scoped model authority grant required",
            )
            self.assertFalse(call_log_path.exists())

    def test_generic_invocation_path_requires_scoped_grant_for_declared_model_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_permission(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            traced = invoke_capability_provider_with_trace(
                storage_provider=select_core_storage(app_home).conversation_storage(),
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("blocked generic"),
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
            self.assertEqual(
                traced.invocation_result.invocation_reason,
                "scoped model authority grant required",
            )
            self.assertFalse(call_log_path.exists())

    def test_generic_high_risk_grant_does_not_authorize_declared_model_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_permission(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                risk_class="high",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("blocked"),
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
            self.assertEqual(
                traced.invocation_result.invocation_reason,
                "scoped model authority grant required",
            )
            self.assertFalse(call_log_path.exists())

    def test_wrong_model_scoped_grant_does_not_authorize_declared_model_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.other")

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("blocked"),
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
            self.assertEqual(
                traced.invocation_result.invocation_reason,
                "scoped model authority grant required",
            )
            self.assertFalse(call_log_path.exists())

    def test_missing_or_blank_model_id_is_denied_before_declared_model_provider(
        self,
    ) -> None:
        cases = (
            ("missing", {}),
            ("blank", {"requested_model_id": " "}),
        )
        for name, model_payload in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmpdir:
                root = Path(tmpdir)
                app_home, plugin_source_root, call_log_path = scoped_fixture(root)
                payload = model_request("blocked")
                payload["model"] = model_payload

                traced = invoke_model_inference_with_trace(
                    home=app_home,
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    payload=payload,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    plugin_source_roots=(plugin_source_root,),
                )

                self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
                self.assertEqual(
                    traced.invocation_result.invocation_reason,
                    "selected model id is required",
                )
                self.assertFalse(call_log_path.exists())

    def test_exact_scoped_grant_authorizes_declared_model_provider_without_generic_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("allowed"),
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(traced.invocation_result.invocation_state, "succeeded")
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

    def test_revoked_scoped_grant_does_not_authorize_declared_model_provider(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            revoke_scoped_model_infer(app_home, model_id="deterministic.echo")

            traced = invoke_model_inference_with_trace(
                home=app_home,
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=model_request("revoked"),
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                plugin_source_roots=(plugin_source_root,),
            )

            self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
            self.assertEqual(
                traced.invocation_result.invocation_reason,
                "scoped model authority grant required",
            )
            self.assertFalse(call_log_path.exists())


def revoke_scoped_model_infer(app_home: Path, *, model_id: str) -> None:
    scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=SCOPED_MODEL_PROVIDER_ID,
        provider_plugin_id=SCOPED_MODEL_PROVIDER_PLUGIN_ID,
        provider_class=SCOPED_MODEL_PROVIDER_CLASS,
        model_id=model_id,
        data_egress_class=SCOPED_MODEL_DATA_EGRESS_CLASS,
        connection_type_id=SCOPED_MODEL_CONNECTION_TYPE_ID,
    )
    with closing(connect_database(database_path(app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).revoke(
            caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
            actor_id="test-user",
        )


if __name__ == "__main__":
    unittest.main()
