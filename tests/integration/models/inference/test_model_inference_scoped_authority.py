from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.governance.capabilities.invocation_traces import (
    invoke_capability_provider_with_trace,
)
from branespace.app.services.governance.capabilities.invocations import (
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.permissions.commands import grant_permission
from branespace.app.services.models.inference import invoke_model_inference_with_trace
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


class ModelInferenceScopedAuthorityTests(unittest.TestCase):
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
