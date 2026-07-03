from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.capability_invocation_traces import (
    invoke_capability_provider_with_trace,
)
from branespace.app.services.capability_invocations import (
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.model_inference import invoke_model_inference_with_trace
from branespace.app.services.permissions.commands import grant_permission
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import SQLiteScopedPermissionGrantStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.test_capability_admission_inspection import (
    initialized_home,
    install_enable_activate_plugin,
    write_manifest,
)
from tests.test_model_inference_invocation import model_request

SCOPED_MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.scoped_model_provider"
SCOPED_MODEL_PROVIDER_ID = "ai.branespace.fixture.scoped_model_provider.default"
SCOPED_MODEL_CALLER_PLUGIN_ID = "ai.branespace.fixture.scoped_model_caller"
SCOPED_MODEL_CONNECTION_TYPE_ID = "ai.branespace.fixture.scoped_cloud_connection"
SCOPED_MODEL_PROVIDER_CLASS = "cloud_api"
SCOPED_MODEL_DATA_EGRESS_CLASS = "external_provider"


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


def scoped_fixture(
    root: Path,
    *,
    invalid_response: bool = False,
    provider_raises: bool = False,
    generic_invalid_response: bool = False,
) -> tuple[Path, Path, Path]:
    app_home = initialized_home(root)
    plugin_source_root = root / "plugins"
    call_log_path = root / "scoped-model-provider-calls.log"
    write_scoped_model_provider_fixture(
        plugin_source_root,
        call_log_path=call_log_path,
        invalid_response=invalid_response,
        provider_raises=provider_raises,
        generic_invalid_response=generic_invalid_response,
    )
    write_scoped_model_caller_fixture(plugin_source_root)
    install_enable_activate_plugin(app_home, SCOPED_MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
    install_enable_activate_plugin(app_home, SCOPED_MODEL_CALLER_PLUGIN_ID, plugin_source_root)
    return app_home, plugin_source_root, call_log_path


def grant_scoped_model_infer(app_home: Path, *, model_id: str) -> None:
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
        ).grant(
            caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id="test-user",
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


def write_scoped_model_provider_fixture(
    source_root: Path,
    *,
    call_log_path: Path,
    invalid_response: bool = False,
    provider_raises: bool = False,
    generic_invalid_response: bool = False,
) -> Path:
    plugin_dir = source_root / "scoped_model_provider"
    module_name = "scoped_model_provider"
    write_manifest(
        plugin_dir,
        plugin_id=SCOPED_MODEL_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
        requires=[],
    )
    if invalid_response:
        response_lines = (
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': 'secret-token-123'}],",
            "        'raw_secret': 'secret-token-123',",
            "    }",
        )
    else:
        response_lines = (
            "    input_text = ' '.join(block['text'] for block in request.payload['input'])",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': f'scoped: {input_text}'}],",
            "        'stop_reason': 'complete',",
            "    }",
        )
    if provider_raises:
        response_lines = ("    raise RuntimeError('deterministic provider failure')",)
    if generic_invalid_response:
        response_lines = ("    return ['not', 'a', 'json-object']",)

    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                f"CALL_LOG_PATH = {str(call_log_path)!r}",
                "",
                "",
                "def handle(request):",
                "    with open(CALL_LOG_PATH, 'a', encoding='utf-8') as call_log:",
                "        call_log.write('called\\n')",
                *response_lines,
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={SCOPED_MODEL_PROVIDER_ID!r},",
                f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "    context.declare_model_inference_authority(",
                f"        provider_id={SCOPED_MODEL_PROVIDER_ID!r},",
                f"        provider_class={SCOPED_MODEL_PROVIDER_CLASS!r},",
                f"        data_egress_class={SCOPED_MODEL_DATA_EGRESS_CLASS!r},",
                f"        connection_type_id={SCOPED_MODEL_CONNECTION_TYPE_ID!r},",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_scoped_model_caller_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "scoped_model_caller"
    module_name = "scoped_model_caller"
    write_manifest(
        plugin_dir,
        plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[MODEL_INFER_CAPABILITY_NAME],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


if __name__ == "__main__":
    unittest.main()
