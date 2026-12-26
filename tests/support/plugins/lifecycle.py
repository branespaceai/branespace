from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
from typing import Any

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.runs.core import (
    grant_agent_run_authority,
    invoke_agent_run,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.management.lifecycle.dtos import (
    PluginActivationCommandResult,
)
from branespace.app.services.models.inference import grant_model_inference_authority
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.store import SQLitePluginLifecycleStore
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.models.model_inference_authority import (
    ModelInferenceAuthorityScope,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT
from tests.support.substrate.home import initialized_home as _pooled_initialized_home

PLUGIN_SOURCE_ROOT = CONFORMANCE_PLUGIN_SOURCE_ROOT

LOCAL_MODEL_CALLER_PLUGIN_ID = "ai.branespace.core.local_model_caller"
CALLER_PLUGIN_ID = "ai.example.agent_run_caller"
AGENT_PLUGIN_ID = "ai.example.agent_strategy"
AGENT_PROVIDER_ID = "ai.example.agent_strategy.default"
MODEL_PLUGIN_ID = "ai.example.leaf_model"
MODEL_PROVIDER_ID = "ai.example.leaf_model.default"
MODEL_ID = "example-model-1"

STRICT_AGENT_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.strict_agent_provider"
STRICT_MODEL_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.strict_leaf_model_provider"
STRICT_MODEL_PROVIDER_ID = "ai.branespace.fixture.strict_leaf_model_provider.default"
STRICT_MODEL_ID = "strict.leaf.v1"
STRICT_PROVIDER_CLASS = "cloud_api"
STRICT_DATA_EGRESS_CLASS = "external_provider"
STRICT_CONNECTION_TYPE_ID = "ai.branespace.fixture.strict_leaf_connection"
STRICT_MODEL_OUTPUT_SENTINEL = "strict-child-private-output"
STRICT_PROVIDER_FAILURE_SENTINEL = "strict-child-provider-secret"
STRICT_INVALID_RESPONSE_SENTINEL = "strict-child-invalid-response-secret"


def install_lifecycle_record(
    app_home: Path,
    *,
    plugin_id: str,
    name: str,
    state: PluginLifecycleState,
    source_root: str,
    manifest_path: str,
) -> None:
    source_root_path = Path(source_root).resolve(strict=True)
    manifest_path_value = Path(manifest_path).resolve(strict=True)
    if not manifest_path_value.is_file() or not manifest_path_value.is_relative_to(
        source_root_path
    ):
        raise ValueError("fixture manifest must be a file inside its source root")
    with closing(connect_database(database_path(app_home))) as connection:
        store = SQLitePluginLifecycleStore(connection)
        store.install(
            plugin_id=plugin_id,
            name=name,
            version="0.1.0",
            source_root=str(source_root_path),
            manifest_path=str(manifest_path_value),
        )
        store.update_state(plugin_id=plugin_id, state=state)


def install_enable_activate_once(
    app_home: Path,
    plugin_id: str,
    plugin_source_root: Path = PLUGIN_SOURCE_ROOT,
) -> PluginActivationCommandResult:
    """Make one activation attempt without preparing a record schema or retrying."""
    arguments = dict(home=app_home, plugin_id=plugin_id, command_origin=LOCAL_CLI_COMMAND_ORIGIN)
    install_plugin(**arguments, plugin_source_roots=(plugin_source_root,))
    enable_plugin(**arguments)
    return activate_plugin(**arguments, plugin_source_roots=(plugin_source_root,))


def install_enable_activate_plugin(
    app_home: Path,
    plugin_id: str,
    plugin_source_root: Path = PLUGIN_SOURCE_ROOT,
    *,
    require_activated: bool = False,
) -> None:
    from branespace.kernel.services.extensions.plugins.activation import (
        ACTIVATION_RECORD_SCHEMA_REQUIRED,
    )

    result = install_enable_activate_once(app_home, plugin_id, plugin_source_root)
    prepare_schema = result.failure_code == ACTIVATION_RECORD_SCHEMA_REQUIRED
    if prepare_schema:
        from branespace.app.services.extensions.management.lifecycle.record_preparation import (
            prepare_record_schema_under_maintenance,
        )
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance

        arguments = dict(
            home=app_home, plugin_id=plugin_id, plugin_source_roots=(plugin_source_root,)
        )
        with personal_storage_maintenance(app_home) as custody:
            prepare_record_schema_under_maintenance(**arguments, custody=custody)
        result = activate_plugin(**arguments, command_origin=LOCAL_CLI_COMMAND_ORIGIN)
    if not result.activated and (require_activated or prepare_schema):
        detail = (result.failure_detail or "")[:600]
        raise AssertionError(f"{plugin_id}: {result.failure_code}: {detail}")


def runtime_manifest_data(
    *,
    plugin_id: str,
    plugin_type: str,
    entrypoints: dict[str, str],
    capabilities: dict[str, Any],
    runtime_artifacts: list[str] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": plugin_id,
        "name": plugin_id,
        "version": "0.1.0",
        "type": plugin_type,
        "entrypoints": entrypoints,
        "capabilities": capabilities,
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    if runtime_artifacts is not None:
        payload["runtime_artifacts"] = runtime_artifacts
    return payload


def write_fixture_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def write_manifest(
    plugin_dir: Path,
    *,
    plugin_id: str,
    entrypoint: str,
    provides: list[dict[str, str]],
    requires: list[str],
) -> None:
    manifest = {
        "id": plugin_id,
        "name": plugin_id.rsplit(".", 1)[-1].replace("_", " ").title(),
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {"python": entrypoint},
        "capabilities": {
            "provides": provides,
            "requires": requires,
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    plugin_dir.mkdir(parents=True, exist_ok=True)
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )


def initialized_home(root: Path) -> Path:
    from tests.support.substrate import home as substrate_home

    if (
        ensure_home is substrate_home._ORIGINAL_ENSURE_HOME
        and initialize_selected_core is substrate_home._ORIGINAL_INITIALIZE_SELECTED_CORE
    ):
        return _pooled_initialized_home(root)
    app_home = ensure_home(root / ".branespace")
    initialize_selected_core(app_home)
    return app_home


def invoke_fixture(app_home: Path, source_root: Path):
    return invoke_agent_run(
        home=app_home,
        caller_plugin_id=CALLER_PLUGIN_ID,
        request_payload={
            "schema_version": 1,
            "goal": [{"type": "text", "text": "transient goal"}],
        },
        agent_provider_id=AGENT_PROVIDER_ID,
        model_provider_id=MODEL_PROVIDER_ID,
        model_id=MODEL_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        plugin_source_roots=(source_root,),
    )


def activate_fixture_plugins(app_home: Path, source_root: Path) -> None:
    for plugin_id in (MODEL_PLUGIN_ID, AGENT_PLUGIN_ID, CALLER_PLUGIN_ID):
        install_enable_activate_plugin(app_home, plugin_id, source_root)


def grant_fixture_authority(app_home: Path, source_root: Path) -> None:
    grant_model_authority(app_home, source_root)
    grant_composed_agent_authority(app_home, source_root)


def grant_model_authority(app_home: Path, source_root: Path) -> None:
    with select_core_storage(app_home) as selected:
        grant_model_inference_authority(
            storage_provider=selected.conversation_storage(),
            home=app_home,
            caller_plugin_id=AGENT_PLUGIN_ID,
            provider_id=MODEL_PROVIDER_ID,
            model_id=MODEL_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(source_root,),
        )


def grant_composed_agent_authority(app_home: Path, source_root: Path) -> None:
    with select_core_storage(app_home) as selected:
        grant_agent_run_authority(
            storage_provider=selected.conversation_storage(),
            home=app_home,
            caller_plugin_id=CALLER_PLUGIN_ID,
            agent_provider_id=AGENT_PROVIDER_ID,
            model_provider_id=MODEL_PROVIDER_ID,
            model_id=MODEL_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=(source_root,),
        )


def write_fixture_plugins(source_root: Path, *, behavior: str) -> None:
    source_root.mkdir(parents=True, exist_ok=True)
    write_model_plugin(source_root)
    write_agent_plugin(source_root, behavior=behavior)
    write_caller_plugin(source_root)


def write_model_plugin(source_root: Path) -> None:
    plugin_dir = source_root / "leaf_model"
    module_name = "leaf_model_runtime"
    write_manifest(
        plugin_dir,
        plugin_id=MODEL_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": "model.infer", "risk_class": "high"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "def handle(request, context):",
                "    return {'schema_version': 1, 'output': [",
                "        {'type': 'text', 'text': 'leaf model output'},",
                "    ]}",
                "",
                "def register(registration):",
                "    registration.provide_capability(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                "        capability_name='model.infer',",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "    registration.declare_model_inference_authority(",
                f"        provider_id={MODEL_PROVIDER_ID!r},",
                "        provider_class='deterministic_test',",
                "        data_egress_class='none',",
                "        connection_type_id=None,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )


def write_agent_plugin(source_root: Path, *, behavior: str) -> None:
    plugin_dir = source_root / f"agent_{behavior}"
    module_name = f"agent_runtime_{behavior}"
    write_manifest(
        plugin_dir,
        plugin_id=AGENT_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": "agent.run", "risk_class": "high"}],
        requires=["model.infer"],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                f"BEHAVIOR = {behavior!r}",
                "",
                "def handle(request, context):",
                "    if BEHAVIOR == 'zero':",
                "        return {'schema_version': 1, 'output': [",
                "            {'type': 'text', 'text': 'unused'},",
                "        ]}",
                "    if BEHAVIOR == 'raise':",
                "        raise RuntimeError('private provider detail')",
                "    narrowed = {",
                "        'schema_version': 1,",
                "        'input': request.payload['goal'],",
                "        'generation': {},",
                "        'metadata': {},",
                "    }",
                "    delegated = context.invoke_bound_model_inference(narrowed)",
                "    if BEHAVIOR == 'double':",
                "        context.invoke_bound_model_inference(narrowed)",
                "    if getattr(delegated, 'invocation_state', None) != 'succeeded':",
                "        raise RuntimeError('bound model unavailable')",
                "    if BEHAVIOR == 'invalid_result':",
                "        return {'schema_version': 1, 'output': [], 'job_id': 'forged'}",
                "    return {",
                "        'schema_version': 1,",
                "        'output': delegated.response_envelope.data['output'],",
                "    }",
                "",
                "def register(registration):",
                "    registration.provide_capability(",
                f"        provider_id={AGENT_PROVIDER_ID!r},",
                "        capability_name='agent.run',",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "    registration.declare_agent_run_model_requirement(",
                f"        provider_id={AGENT_PROVIDER_ID!r},",
                "        execution_profile='agent.run.single_move.model_only.v1',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )


def write_caller_plugin(source_root: Path) -> None:
    plugin_dir = source_root / "caller"
    module_name = "agent_run_caller_runtime"
    write_manifest(
        plugin_dir,
        plugin_id=CALLER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=["agent.run"],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "def register(registration):\n    return None\n",
        encoding="utf-8",
    )


def write_leaf_model_provider(
    source_root: Path,
    *,
    call_log_path: Path,
    mode: str,
) -> None:
    plugin_dir = source_root / "strict_leaf_model_provider"
    module_name = "strict_leaf_model_provider"
    write_manifest(
        plugin_dir,
        plugin_id=STRICT_MODEL_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": MODEL_INFER_CAPABILITY_NAME, "risk_class": "high"}],
        requires=[],
    )
    if mode == "success":
        provider_failure_imports: tuple[str, ...] = ()
        response_lines = (
            "    return {",
            "        'schema_version': 1,",
            f"        'output': [{{'type': 'text', 'text': {STRICT_MODEL_OUTPUT_SENTINEL!r}}}],",
            "        'stop_reason': 'complete',",
            "    }",
        )
    elif mode == "provider_failure":
        provider_failure_imports = (
            "from branespace.plugin_api.runtime.provider_failure_v1 import (",
            "    CapabilityProviderFailure,",
            "    CapabilityProviderFailureCode,",
            ")",
            "",
        )
        response_lines = (
            "    return CapabilityProviderFailure(",
            "        CapabilityProviderFailureCode.TIMEOUT",
            "    )",
        )
    elif mode == "provider_exception":
        provider_failure_imports = ()
        response_lines = (f"    raise RuntimeError({STRICT_PROVIDER_FAILURE_SENTINEL!r})",)
    elif mode == "response_invalid":
        provider_failure_imports = ()
        response_lines = (
            "    return {",
            "        'schema_version': 1,",
            f"        'output': [{{'type': 'text', 'text': {STRICT_MODEL_OUTPUT_SENTINEL!r}}}],",
            f"        'raw_secret': {STRICT_INVALID_RESPONSE_SENTINEL!r},",
            "    }",
        )
    else:
        raise ValueError(f"unsupported leaf fixture mode: {mode}")

    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                *provider_failure_imports,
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
                f"        provider_id={STRICT_MODEL_PROVIDER_ID!r},",
                f"        capability_name={MODEL_INFER_CAPABILITY_NAME!r},",
                "        risk_class='high',",
                "        handler=handle,",
                "    )",
                "    context.declare_model_inference_authority(",
                f"        provider_id={STRICT_MODEL_PROVIDER_ID!r},",
                f"        provider_class={STRICT_PROVIDER_CLASS!r},",
                f"        data_egress_class={STRICT_DATA_EGRESS_CLASS!r},",
                f"        connection_type_id={STRICT_CONNECTION_TYPE_ID!r},",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )


def write_agent_model_caller(source_root: Path) -> None:
    plugin_dir = source_root / "strict_agent_provider"
    module_name = "strict_agent_provider"
    write_manifest(
        plugin_dir,
        plugin_id=STRICT_AGENT_PROVIDER_PLUGIN_ID,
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


def model_authority_scope() -> ModelInferenceAuthorityScope:
    return ModelInferenceAuthorityScope.from_parts(
        provider_id=STRICT_MODEL_PROVIDER_ID,
        provider_plugin_id=STRICT_MODEL_PROVIDER_PLUGIN_ID,
        provider_class=STRICT_PROVIDER_CLASS,
        model_id=STRICT_MODEL_ID,
        data_egress_class=STRICT_DATA_EGRESS_CLASS,
        connection_type_id=STRICT_CONNECTION_TYPE_ID,
    )


def model_request(text: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text}],
        "model": {"requested_model_id": STRICT_MODEL_ID},
        "metadata": {},
    }
