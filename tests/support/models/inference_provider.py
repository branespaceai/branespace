from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.app.services.governance.permissions.commands import grant_permission
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.plugins.lifecycle import install_enable_activate_plugin, write_manifest
from tests.support.substrate.home import initialized_home

MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.model_provider"
MODEL_PROVIDER_ID = "ai.branespace.fixture.model_provider.default"
DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.downstream_model_provider"
DOWNSTREAM_MODEL_PROVIDER_ID = "ai.branespace.fixture.downstream_model_provider.default"
MODEL_CALLER_PLUGIN_ID = "ai.branespace.fixture.model_caller"
FIXTURE_MODEL_PROVIDER_CLASS = "cloud_api"
FIXTURE_MODEL_DATA_EGRESS_CLASS = "external_provider"
FIXTURE_MODEL_CONNECTION_TYPE_ID = "ai.branespace.fixture.model_connection"


def model_request(text: str = "hello") -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [
            {
                "type": "text",
                "text": text,
            },
        ],
        "generation": {
            "max_output_tokens": 64,
        },
        "model": {
            "requested_model_id": "deterministic.echo",
        },
        "metadata": {},
    }


def model_inputs(home: Path, source: Path, payload, **downstream):
    return dict(
        home=home,
        caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=payload,
        provider_id=MODEL_PROVIDER_ID,
        **downstream,
        plugin_source_roots=(source,),
    )


def delegated_model_inputs(home: Path, source: Path, text: str):
    return model_inputs(
        home, source, model_request(text), downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID
    )


def grant_model_infer(
    app_home: Path,
    *,
    caller_plugin_id: str = MODEL_CALLER_PLUGIN_ID,
) -> None:
    grant_permission(
        home=app_home,
        caller_plugin_id=caller_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class="high",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    scoped_subjects = (
        (MODEL_PROVIDER_ID, MODEL_PROVIDER_PLUGIN_ID),
        (DOWNSTREAM_MODEL_PROVIDER_ID, DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID),
    )
    for provider_id, provider_plugin_id in scoped_subjects:
        grant_scoped_model_infer(
            app_home,
            caller_plugin_id=caller_plugin_id,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
        )
        grant_scoped_model_infer(
            app_home,
            caller_plugin_id=caller_plugin_id,
            provider_id=provider_id,
            provider_plugin_id=provider_plugin_id,
            provider_class="composite_model",
            data_egress_class="delegated",
            connection_type_id=None,
        )


def grant_scoped_model_infer(
    app_home: Path,
    *,
    caller_plugin_id: str,
    provider_id: str,
    provider_plugin_id: str,
    model_id: str = "deterministic.echo",
    provider_class: str = FIXTURE_MODEL_PROVIDER_CLASS,
    data_egress_class: str = FIXTURE_MODEL_DATA_EGRESS_CLASS,
    connection_type_id: str | None = FIXTURE_MODEL_CONNECTION_TYPE_ID,
) -> None:
    scope = ModelInferenceAuthorityScope.from_parts(
        provider_id=provider_id,
        provider_plugin_id=provider_plugin_id,
        provider_class=provider_class,
        model_id=model_id,
        data_egress_class=data_egress_class,
        connection_type_id=connection_type_id,
    )
    with closing(connect_database(database_path(app_home))) as connection:
        ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=MODEL_INFER_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id=scope.schema_id,
            authority_scope=scope.payload,
            authority_scope_digest=scope.digest,
            actor_id="test-user",
        )


def write_model_provider_fixture(
    source_root: Path,
    *,
    plugin_dir_name: str = "model_provider",
    plugin_id: str = MODEL_PROVIDER_PLUGIN_ID,
    provider_id: str = MODEL_PROVIDER_ID,
    call_log_path: Path,
    invalid_response: bool = False,
    raises_provider_error: bool = False,
    context_aware_binding_context: bool = False,
    delegate_to_bound_model: bool = False,
    skip_bound_model: bool = False,
    delegate_twice: bool = False,
    delegate_inspect_result_surface: bool = False,
    delegate_with_provider_override: bool = False,
    delegate_with_model_override: bool = False,
    handlerless: bool = False,
    requires_model_infer: bool = False,
    declares_model_authority: bool = True,
) -> Path:
    plugin_dir = source_root / plugin_dir_name
    module_name = plugin_dir_name
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
        requires=([MODEL_INFER_CAPABILITY_NAME] if requires_model_infer else []),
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
            "        'output': [{'type': 'text', 'text': f'deterministic: {input_text}'}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if raises_provider_error:
        response_lines = ("    raise RuntimeError('fixture provider failure')",)
    if context_aware_binding_context:
        response_lines = (
            "    binding_context = context.operation_binding_context",
            "    downstream = binding_context.downstream",
            "    context.invoke_bound_model_inference(request.payload)",
            "    output_text = (",
            "        f'binding-context: {binding_context.state}; '",
            "        f'downstream_required={binding_context.downstream_required}; '",
            "        f'binding_count={binding_context.binding_count}; '",
            "        f'primary={binding_context.primary.provider_id}; '",
            "        f'downstream={None if downstream is None else downstream.provider_id}'",
            "    )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': output_text}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if delegate_to_bound_model:
        response_lines = (
            "    child = context.invoke_bound_model_inference(request.payload)",
            "    if child.response_envelope is None:",
            "        output_text = (",
            "            f'delegated: state={child.invocation_state}; '",
            "            f'trace={child.trace_state}'",
            "        )",
            "    else:",
            "        downstream_text = child.response_envelope.data['output'][0]['text']",
            "        output_text = (",
            "            f'delegated: {downstream_text}; '",
            "            f'state={child.invocation_state}; '",
            "            f'trace={child.trace_state}'",
            "        )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': output_text}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if skip_bound_model:
        response_lines = (
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': 'skipped bound model'}],",
            "        'stop_reason': 'complete',",
            "    }",
        )
    if delegate_twice:
        response_lines = (
            "    context.invoke_bound_model_inference(request.payload)",
            "    context.invoke_bound_model_inference(request.payload)",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': 'called bound model twice'}],",
            "        'stop_reason': 'complete',",
            "    }",
        )
    if delegate_inspect_result_surface:
        response_lines = (
            "    child = context.invoke_bound_model_inference(request.payload)",
            "    hidden_attrs = tuple(",
            "        name",
            "        for name in (",
            "            'invocation_result',",
            "            'preparation',",
            "            'request_envelope',",
            "            'app_home',",
            "            'plugin_source_roots',",
            "        )",
            "        if hasattr(child, name)",
            "    )",
            "    surface = 'clean' if not hidden_attrs else 'leaked:' + ','.join(hidden_attrs)",
            "    output_text = (",
            "        f'delegated surface: {surface}; '",
            "        f'state={child.invocation_state}; '",
            "        f'trace={child.trace_state}'",
            "    )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': output_text}],",
            "        'stop_reason': 'complete',",
            "        'provider_trace': {",
            "            'provider_id': request.selected_provider_id,",
            "            'provider_plugin_id': request.selected_provider_plugin_id,",
            f"            'request_schema': {MODEL_INFER_REQUEST_SCHEMA_ID!r},",
            f"            'response_schema': {MODEL_INFER_RESPONSE_SCHEMA_ID!r},",
            "        },",
            "    }",
        )
    if delegate_with_provider_override:
        response_lines = (
            "    context.invoke_bound_model_inference(",
            "        request.payload,",
            "        provider_id='ai.branespace.fixture.unbound_provider',",
            "    )",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': 'unexpected'}],",
            "        'stop_reason': 'complete',",
            "    }",
        )
    if delegate_with_model_override:
        response_lines = (
            "    child_payload = dict(request.payload)",
            "    child_payload['model'] = {'requested_model_id': 'other-model'}",
            "    context.invoke_bound_model_inference(child_payload)",
            "    return {",
            "        'schema_version': 1,",
            "        'output': [{'type': 'text', 'text': 'unexpected'}],",
            "        'stop_reason': 'complete',",
            "    }",
        )
    if handlerless:
        authority_lines = model_authority_registration_lines(
            provider_id=provider_id,
            declares_model_authority=declares_model_authority,
            composite=requires_model_infer,
        )
        requirement_lines = model_downstream_requirement_registration_lines(
            provider_id=provider_id,
            required=requires_model_infer,
        )
        module_lines = (
            "from __future__ import annotations",
            "",
            "",
            "def register(context):",
            "    context.provide_capability(",
            f"        provider_id={provider_id!r},",
            f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
            "        risk_class='high',",
            "    )",
            *authority_lines,
            *requirement_lines,
            "",
        )
    else:
        authority_lines = model_authority_registration_lines(
            provider_id=provider_id,
            declares_model_authority=(
                declares_model_authority
                or requires_model_infer
                or plugin_id == DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID
            ),
            composite=requires_model_infer,
        )
        requirement_lines = model_downstream_requirement_registration_lines(
            provider_id=provider_id,
            required=requires_model_infer,
        )
        uses_context = (
            context_aware_binding_context
            or delegate_to_bound_model
            or skip_bound_model
            or delegate_twice
            or delegate_inspect_result_surface
            or delegate_with_provider_override
            or delegate_with_model_override
        )
        handler_signature = "request, context" if uses_context else "request"
        module_lines = (
            "from __future__ import annotations",
            "",
            f"CALL_LOG_PATH = {str(call_log_path)!r}",
            "",
            "",
            f"def handle({handler_signature}):",
            "    with open(CALL_LOG_PATH, 'a', encoding='utf-8') as call_log:",
            "        call_log.write('called\\n')",
            *response_lines,
            "",
            "",
            "def register(context):",
            "    context.provide_capability(",
            f"        provider_id={provider_id!r},",
            f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
            "        risk_class='high',",
            "        handler=handle,",
            "    )",
            *authority_lines,
            *requirement_lines,
            "",
        )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(module_lines),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def model_authority_registration_lines(
    *,
    provider_id: str,
    declares_model_authority: bool,
    composite: bool,
) -> tuple[str, ...]:
    if not declares_model_authority:
        return ()
    if composite:
        return (
            "    context.declare_model_inference_authority(",
            f"        provider_id={provider_id!r},",
            "        provider_class='composite_model',",
            "        data_egress_class='delegated',",
            "    )",
        )
    return (
        "    context.declare_model_inference_authority(",
        f"        provider_id={provider_id!r},",
        f"        provider_class={FIXTURE_MODEL_PROVIDER_CLASS!r},",
        f"        data_egress_class={FIXTURE_MODEL_DATA_EGRESS_CLASS!r},",
        f"        connection_type_id={FIXTURE_MODEL_CONNECTION_TYPE_ID!r},",
        "    )",
    )


def model_downstream_requirement_registration_lines(
    *,
    provider_id: str,
    required: bool,
) -> tuple[str, ...]:
    if not required:
        return ()
    return (
        "    context.declare_model_inference_downstream_requirement(",
        f"        provider_id={provider_id!r},",
        "        execution_profile='model.infer.composite.single_hop.v1',",
        "    )",
    )


def write_model_caller_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "model_caller"
    module_name = "model_caller"
    write_manifest(
        plugin_dir,
        plugin_id=MODEL_CALLER_PLUGIN_ID,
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


def install_single_model(home: Path, source: Path, calls: Path, **provider_options) -> None:
    write_model_provider_fixture(source, call_log_path=calls, **provider_options)
    write_model_caller_fixture(source)
    install_enable_activate_plugin(home, MODEL_PROVIDER_PLUGIN_ID, source)
    install_enable_activate_plugin(home, MODEL_CALLER_PLUGIN_ID, source)


def delegating_model_home(root: Path, **primary_options) -> tuple[Path, Path, Path, Path]:
    home = initialized_home(root)
    source = root / "plugins"
    primary_calls = root / "primary-model-provider-calls.log"
    downstream_calls = root / "downstream-model-provider-calls.log"
    write_model_provider_fixture(
        source, call_log_path=primary_calls, requires_model_infer=True, **primary_options
    )
    install_delegation_fixtures(home, source, downstream_calls)
    return home, source, primary_calls, downstream_calls


def install_delegation_fixtures(
    app_home: Path, plugin_source_root: Path, downstream_call_log_path: Path
) -> None:
    write_model_provider_fixture(
        plugin_source_root,
        plugin_dir_name="downstream_model_provider",
        plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
        provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
        call_log_path=downstream_call_log_path,
    )
    write_model_caller_fixture(plugin_source_root)
    install_enable_activate_plugin(app_home, MODEL_PROVIDER_PLUGIN_ID, plugin_source_root)
    install_enable_activate_plugin(
        app_home,
        DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    install_enable_activate_plugin(app_home, MODEL_CALLER_PLUGIN_ID, plugin_source_root)
