from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.capabilities.invocations import (
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.permissions.commands import grant_permission
from branespace.app.services.models.inference import invoke_model_inference_with_trace
from branespace.app.services.models.inference.commands import (
    decide_model_inference_authority,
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


class ModelInferenceScopedAuthorityTests(unittest.TestCase):
    def test_scoped_decision_rejects_foreign_store_and_stale_runtime(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as owners:
            root = Path(directory)
            home, source, calls = scoped_fixture(root / "selected")
            other_home, _, _ = scoped_fixture(root / "other")
            grant_scoped_model_infer(home, model_id="deterministic.echo")
            grant_scoped_model_infer(other_home, model_id="deterministic.echo")
            prepared = prepare_capability_provider_invocation(
                storage_provider=owners.enter_context(
                    select_core_storage(home)
                ).conversation_storage(),
                **_model_arguments(home, source, "currentness"),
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

    def test_wrong_model_scoped_grant_does_not_authorize_declared_model_provider(
        self,
    ) -> None:
        with _model_home() as (home, source, calls):
            grant_scoped_model_infer(home, model_id="deterministic.other")

            traced = invoke_with_trace(home, source, model_request("blocked"))

            self.assert_scoped_grant_required(traced.invocation_result, calls)

    def test_missing_or_blank_model_id_is_denied_before_declared_model_provider(
        self,
    ) -> None:
        cases = (
            ("missing", {}),
            ("blank", {"requested_model_id": " "}),
        )
        for name, model_payload in cases:
            with self.subTest(name=name), _model_home() as (home, source, calls):
                payload = model_request("blocked")
                payload["model"] = model_payload

                traced = invoke_with_trace(home, source, payload)

                self.assertEqual(traced.invocation_result.invocation_state, "admission_denied")
                self.assertEqual(
                    traced.invocation_result.invocation_reason,
                    "selected model id is required",
                )
                self.assertFalse(calls.exists())

    def test_revoked_scoped_grant_does_not_authorize_declared_model_provider(
        self,
    ) -> None:
        with _model_home() as (home, source, calls):
            grant_scoped_model_infer(home, model_id="deterministic.echo")
            revoke_scoped_model_infer(home, model_id="deterministic.echo")

            traced = invoke_with_trace(home, source, model_request("revoked"))

            self.assert_scoped_grant_required(traced.invocation_result, calls)

    def assert_scoped_grant_required(self, result, calls):
        self.assertEqual(result.invocation_state, "admission_denied")
        self.assertEqual(result.invocation_reason, "scoped model authority grant required")
        self.assertFalse(calls.exists())


@contextmanager
def _model_home():
    with tempfile.TemporaryDirectory() as directory:
        yield scoped_fixture(Path(directory))


def _model_arguments(home, source, text):
    return dict(
        home=home,
        caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=model_request(text),
        provider_id=SCOPED_MODEL_PROVIDER_ID,
        plugin_source_roots=(source,),
    )


def grant_generic_inference(app_home: Path):
    grant_permission(
        home=app_home,
        caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def invoke_with_trace(app_home: Path, source: Path, payload):
    return invoke_model_inference_with_trace(
        home=app_home,
        caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=payload,
        provider_id=SCOPED_MODEL_PROVIDER_ID,
        plugin_source_roots=(source,),
    )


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
