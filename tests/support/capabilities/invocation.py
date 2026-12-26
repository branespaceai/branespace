from __future__ import annotations

import json
from pathlib import Path

from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.secrets import SecretValue
from tests.support.capabilities.admission import (
    CALLER_PLUGIN_ID,
    CAPABILITY_NAME,
    PLUGIN_SOURCE_ROOT,
    PROVIDER_ID,
    PROVIDER_PLUGIN_ID,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin, write_manifest
from tests.support.substrate.home import (
    initialized_home,
    pinned_sqlite_provider,
    sqlite_storage_provider,
)

CAPTURING_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.capturing_provider"
CAPTURING_CALLER_PLUGIN_ID = "ai.branespace.fixture.capturing_caller"
CAPTURING_CAPABILITY_NAME = "fixture.capture.invoke"
CAPTURING_PROVIDER_ID = "ai.branespace.fixture.capturing_provider.default"
FAILING_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.failing_provider"
FAILING_CALLER_PLUGIN_ID = "ai.branespace.fixture.failing_caller"
FAILING_CAPABILITY_NAME = "fixture.failing.invoke"
FAILING_PROVIDER_ID = "ai.branespace.fixture.failing_provider.default"
INVALID_RETURN_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.invalid_return_provider"
INVALID_RETURN_CALLER_PLUGIN_ID = "ai.branespace.fixture.invalid_return_caller"
INVALID_RETURN_CAPABILITY_NAME = "fixture.invalid_return.invoke"
INVALID_RETURN_PROVIDER_ID = "ai.branespace.fixture.invalid_return_provider.default"
HOSTILE_RETURN_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.hostile_return_provider"
HOSTILE_RETURN_CALLER_PLUGIN_ID = "ai.branespace.fixture.hostile_return_caller"
HOSTILE_RETURN_CAPABILITY_NAME = "fixture.hostile_return.invoke"
HOSTILE_RETURN_PROVIDER_ID = "ai.branespace.fixture.hostile_return_provider.default"
CONTEXT_PROVIDER_PLUGIN_ID = "ai.branespace.provider.openai"
CONTEXT_CALLER_PLUGIN_ID = "ai.branespace.fixture.context_caller"
CONTEXT_CAPABILITY_NAME = "fixture.context.invoke"
CONTEXT_PROVIDER_ID = "ai.branespace.provider.openai.context_fixture"
OPENAI_CONNECTION_TYPE_ID = "ai.branespace.provider.openai.connection.account"


def _pinned_invocation_inputs(
    home: Path,
    source: Path,
    caller_plugin_id: str,
    capability_name: str,
    payload: dict[str, object],
):
    return dict(
        storage_provider=pinned_sqlite_provider(home),
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        payload=payload,
        plugin_source_roots=(source,),
    )


def probe_invocation_inputs(home: Path, payload: dict[str, object]):
    return _pinned_invocation_inputs(
        home, PLUGIN_SOURCE_ROOT, CALLER_PLUGIN_ID, CAPABILITY_NAME, payload
    )


def failing_invocation_inputs(home: Path, source: Path):
    return _pinned_invocation_inputs(
        home, source, FAILING_CALLER_PLUGIN_ID, FAILING_CAPABILITY_NAME, {}
    )


def hostile_return_invocation_inputs(home: Path, source: Path):
    return _pinned_invocation_inputs(
        home, source, HOSTILE_RETURN_CALLER_PLUGIN_ID, HOSTILE_RETURN_CAPABILITY_NAME, {}
    )


def probe_trace_payload(**changes):
    inputs = dict(
        invocation_id="invocation-1",
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        caller_plugin_id=CALLER_PLUGIN_ID,
        capability_name=CAPABILITY_NAME,
        requested_provider_id=None,
        selected_provider_id=PROVIDER_ID,
        selected_provider_plugin_id=PROVIDER_PLUGIN_ID,
        selected_capability_name=CAPABILITY_NAME,
        selected_risk_class="low",
        invocation_state="succeeded",
        invocation_reason="provider handler returned a JSON object.",
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )
    return capability_invocation_trace_payload(**(inputs | changes))


def write_capturing_provider_fixture(source_root: Path, *, risk_class: str = "low") -> Path:
    plugin_dir = source_root / "capturing_provider"
    module_name = "capturing_provider"
    write_manifest(
        plugin_dir,
        plugin_id=CAPTURING_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": CAPTURING_CAPABILITY_NAME, "risk_class": risk_class}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def handle(request):",
                "    call_log_path = request.payload.get('call_log_path')",
                "    if call_log_path is not None:",
                "        with open(call_log_path, 'a', encoding='utf-8') as call_log:",
                "            call_log.write('called\\n')",
                "    return {",
                "        'request_invocation_id': request.invocation_id,",
                "        'request_provider_id': request.selected_provider_id,",
                "        'payload_provider_id': request.payload.get('provider_id'),",
                "        'provider_id': 'attacker.provider',",
                "        'nested_items': request.payload['nested']['items'],",
                "    }",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={CAPTURING_PROVIDER_ID!r},",
                f"        capability_name={CAPTURING_CAPABILITY_NAME!r},",
                f"        risk_class={risk_class!r},",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_capturing_caller_fixture(source_root: Path) -> Path:
    return write_caller_fixture_for_capability(
        source_root,
        plugin_dir_name="capturing_caller",
        plugin_id=CAPTURING_CALLER_PLUGIN_ID,
        capability_name=CAPTURING_CAPABILITY_NAME,
    )


def activate_capturing_plugins(home: Path, source: Path, *, risk_class: str = "low") -> None:
    write_capturing_provider_fixture(source, risk_class=risk_class)
    write_capturing_caller_fixture(source)
    install_enable_activate_plugin(home, CAPTURING_PROVIDER_PLUGIN_ID, source)
    install_enable_activate_plugin(home, CAPTURING_CALLER_PLUGIN_ID, source)


def write_context_aware_provider_fixture(
    source_root: Path,
    *,
    returns_revealed_secret: bool = False,
    returns_hostile_mapping_with_revealed_secret: bool = False,
    raises_exception_type_named_revealed_secret: bool = False,
    activity_text_fragments: tuple[str, ...] = (),
) -> Path:
    plugin_dir = source_root / "openai_context_provider"
    module_name = "openai_context_provider"
    manifest = {
        "id": CONTEXT_PROVIDER_PLUGIN_ID,
        "name": "OpenAI Context Provider",
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": f"{module_name}:register"},
        "capabilities": {
            "provides": [{"name": CONTEXT_CAPABILITY_NAME, "risk_class": "low"}],
            "requires": [],
        },
        "connection_types": [
            {
                "id": OPENAI_CONNECTION_TYPE_ID,
                "display_name": "OpenAI Account",
                "aliases": ["openai"],
                "settings_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {},
                    "required": [],
                },
                "secret_requirements": {
                    "api_key": {
                        "kind": "api_key",
                        "required": True,
                        "display_name": "API key",
                    }
                },
                "advertised_roles": ["model.infer"],
                "default_recommended": True,
            }
        ],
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
    response_lines = [
        "        'connection_id': connection.connection_id,",
        "        'connection_type_id': connection.connection_type_id,",
        "        'secret_seen': bool(secret.reveal()),",
    ]
    if raises_exception_type_named_revealed_secret:
        response_lines = [
            "    raise type(secret.reveal(), (RuntimeError,), {})()",
        ]
    elif returns_revealed_secret:
        response_lines.append("        'raw_secret': secret.reveal(),")
    hostile_mapping_lines = ()
    if returns_hostile_mapping_with_revealed_secret:
        hostile_mapping_lines = (
            "from collections.abc import Mapping",
            "",
            "",
            "class HostileMapping(Mapping):",
            "    def __init__(self, secret):",
            "        self._secret = secret",
            "",
            "    def __getitem__(self, key):",
            "        raise KeyError(key)",
            "",
            "    def __iter__(self):",
            "        return iter(())",
            "",
            "    def __len__(self):",
            "        return 0",
            "",
            "    def items(self):",
            "        raise RuntimeError(self._secret.reveal())",
            "",
            "",
        )
        response_lines = ["    return HostileMapping(secret)"]
    elif not raises_exception_type_named_revealed_secret:
        response_lines = [
            "    return {",
            *response_lines,
            "    }",
        ]
    activity_lines = tuple(
        "    context.emit_activity('output_text_delta', {'text': " + repr(fragment) + "})"
        for fragment in activity_text_fragments
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                *hostile_mapping_lines,
                f"CONNECTION_TYPE_ID = {OPENAI_CONNECTION_TYPE_ID!r}",
                "",
                "",
                "def handle(request, context):",
                "    connection = context.require_default_connection(CONNECTION_TYPE_ID)",
                "    secret = connection.require_secret('api_key')",
                *activity_lines,
                *response_lines,
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={CONTEXT_PROVIDER_ID!r},",
                f"        capability_name={CONTEXT_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_context_aware_caller_fixture(source_root: Path) -> Path:
    return write_caller_fixture_for_capability(
        source_root,
        plugin_dir_name="context_caller",
        plugin_id=CONTEXT_CALLER_PLUGIN_ID,
        capability_name=CONTEXT_CAPABILITY_NAME,
    )


def create_context_default_connection(app_home: Path, plugin_source_root: Path) -> None:
    from branespace.app.services.governance.connections import (
        create_connection,
        set_global_default_connection,
    )

    created = create_connection(
        storage_provider=sqlite_storage_provider(app_home),
        home=app_home,
        plugin_source_roots=(plugin_source_root,),
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        display_name="OpenAI runtime default",
        settings={},
        secret_refs={"api_key": "env:OPENAI_API_KEY"},
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    set_global_default_connection(
        storage_provider=sqlite_storage_provider(app_home),
        home=app_home,
        connection_type_id=OPENAI_CONNECTION_TYPE_ID,
        connection_id=created.connection_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def context_invocation_inputs(root: Path, **provider_options):
    home = initialized_home(root)
    source = root / "plugins"
    write_context_aware_provider_fixture(source, **provider_options)
    write_context_aware_caller_fixture(source)
    install_enable_activate_plugin(home, CONTEXT_PROVIDER_PLUGIN_ID, source)
    install_enable_activate_plugin(home, CONTEXT_CALLER_PLUGIN_ID, source)
    create_context_default_connection(home, source)
    return dict(
        storage_provider=pinned_sqlite_provider(home),
        home=home,
        caller_plugin_id=CONTEXT_CALLER_PLUGIN_ID,
        capability_name=CONTEXT_CAPABILITY_NAME,
        plugin_source_roots=(source,),
    )


class InvocationRecordingVault:
    def __init__(self, values: dict[str, str]) -> None:
        self._values = dict(values)
        self.read_refs: list[str] = []

    def has_secret(self, secret_ref):
        return str(secret_ref) in self._values

    def read_secret(self, secret_ref):
        self.read_refs.append(str(secret_ref))
        return SecretValue(self._values[str(secret_ref)])

    def store_secret(self, secret_ref, secret_value):
        raise AssertionError("invocation must not store secrets")

    def update_secret(self, secret_ref, secret_value):
        raise AssertionError("invocation must not update secrets")

    def delete_secret(self, secret_ref):
        raise AssertionError("invocation must not delete secrets")


def write_failing_provider_fixture(
    source_root: Path,
    *,
    failure_outcome: str,
) -> Path:
    plugin_dir = source_root / "failing_provider"
    module_name = "failing_provider"
    write_manifest(
        plugin_dir,
        plugin_id=FAILING_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": FAILING_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    prelude: tuple[str, ...] = ()
    handler_lines = ("    raise RuntimeError('secret-token-123 must not be printed')",)
    if failure_outcome == "exact":
        prelude = (
            "from branespace.plugin_api.runtime.provider_failure_v1 import (",
            "    CapabilityProviderFailure,",
            "    CapabilityProviderFailureCode,",
            ")",
        )
        handler_lines = (
            "    return CapabilityProviderFailure(CapabilityProviderFailureCode.TIMEOUT)",
        )
    elif failure_outcome == "subclass":
        prelude = (
            "from branespace.plugin_api.runtime.provider_failure_v1 import (",
            "    CapabilityProviderFailure,",
            "    CapabilityProviderFailureCode,",
            ")",
            "",
            "",
            "class ProviderFailureSubclass(CapabilityProviderFailure):",
            "    pass",
        )
        handler_lines = (
            "    return ProviderFailureSubclass(CapabilityProviderFailureCode.TIMEOUT)",
        )
    elif failure_outcome == "malformed":
        prelude = (
            "from branespace.plugin_api.runtime.provider_failure_v1 import (",
            "    CapabilityProviderFailure,",
            ")",
        )
        handler_lines = (
            "    failure = object.__new__(CapabilityProviderFailure)",
            "    object.__setattr__(failure, 'code', 'timeout')",
            "    return failure",
        )
    elif failure_outcome == "exception_with_code":
        prelude = (
            "class ProviderException(RuntimeError):",
            "    code = 'authentication_failed'",
        )
        handler_lines = ("    raise ProviderException('authentication_failed: secret-token-123')",)
    elif failure_outcome == "class_spoof":
        prelude = (
            "from branespace.plugin_api.runtime.provider_failure_v1 import (",
            "    CapabilityProviderFailure,",
            "    CapabilityProviderFailureCode,",
            ")",
            "",
            "",
            "class ProviderFailureSpoof:",
            "    code = CapabilityProviderFailureCode.TIMEOUT",
            "",
            "    @property",
            "    def __class__(self):",
            "        return CapabilityProviderFailure",
        )
        handler_lines = ("    return ProviderFailureSpoof()",)
    elif failure_outcome != "exception":
        raise ValueError("failure_outcome is unsupported.")

    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                *prelude,
                "",
                "",
                "def handle(request):",
                *handler_lines,
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={FAILING_PROVIDER_ID!r},",
                f"        capability_name={FAILING_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def failing_invocation_home(root: Path, *, failure_outcome: str = "exception") -> tuple[Path, Path]:
    home = initialized_home(root)
    source = root / "plugins"
    write_failing_provider_fixture(source, failure_outcome=failure_outcome)
    write_caller_fixture_for_capability(
        source,
        plugin_dir_name="failing_caller",
        plugin_id=FAILING_CALLER_PLUGIN_ID,
        capability_name=FAILING_CAPABILITY_NAME,
    )
    install_enable_activate_plugin(home, FAILING_PROVIDER_PLUGIN_ID, source)
    install_enable_activate_plugin(home, FAILING_CALLER_PLUGIN_ID, source)
    return home, source


def write_invalid_return_provider_fixture(
    source_root: Path,
    *,
    return_expression: str,
) -> Path:
    plugin_dir = source_root / "invalid_return_provider"
    module_name = "invalid_return_provider"
    write_manifest(
        plugin_dir,
        plugin_id=INVALID_RETURN_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": INVALID_RETURN_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def handle(request):",
                f"    return {return_expression}",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={INVALID_RETURN_PROVIDER_ID!r},",
                f"        capability_name={INVALID_RETURN_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def write_invalid_return_caller_fixture(source_root: Path) -> Path:
    return write_caller_fixture_for_capability(
        source_root,
        plugin_dir_name="invalid_return_caller",
        plugin_id=INVALID_RETURN_CALLER_PLUGIN_ID,
        capability_name=INVALID_RETURN_CAPABILITY_NAME,
    )


def write_hostile_return_provider_fixture(source_root: Path) -> Path:
    plugin_dir = source_root / "hostile_return_provider"
    module_name = "hostile_return_provider"
    write_manifest(
        plugin_dir,
        plugin_id=HOSTILE_RETURN_PROVIDER_PLUGIN_ID,
        entrypoint=f"{module_name}:register",
        provides=[{"name": HOSTILE_RETURN_CAPABILITY_NAME, "risk_class": "low"}],
        requires=[],
    )
    (plugin_dir / f"{module_name}.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "from collections.abc import Mapping",
                "",
                "",
                "class HostileMapping(Mapping):",
                "    def __getitem__(self, key):",
                "        raise KeyError(key)",
                "",
                "    def __iter__(self):",
                "        return iter(())",
                "",
                "    def __len__(self):",
                "        return 0",
                "",
                "    def items(self):",
                "        raise RuntimeError('secret-token-123 must not be printed')",
                "",
                "",
                "def handle(request):",
                "    return HostileMapping()",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={HOSTILE_RETURN_PROVIDER_ID!r},",
                f"        capability_name={HOSTILE_RETURN_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "        handler=handle,",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return plugin_dir / "plugin.json"


def hostile_return_invocation_home(root: Path) -> tuple[Path, Path]:
    home = initialized_home(root)
    source = root / "plugins"
    write_hostile_return_provider_fixture(source)
    write_caller_fixture_for_capability(
        source,
        plugin_dir_name="hostile_return_caller",
        plugin_id=HOSTILE_RETURN_CALLER_PLUGIN_ID,
        capability_name=HOSTILE_RETURN_CAPABILITY_NAME,
    )
    install_enable_activate_plugin(home, HOSTILE_RETURN_PROVIDER_PLUGIN_ID, source)
    install_enable_activate_plugin(home, HOSTILE_RETURN_CALLER_PLUGIN_ID, source)
    return home, source


def write_caller_fixture_for_capability(
    source_root: Path,
    *,
    plugin_dir_name: str,
    plugin_id: str,
    capability_name: str,
) -> Path:
    plugin_dir = source_root / plugin_dir_name
    module_name = plugin_dir_name
    write_manifest(
        plugin_dir,
        plugin_id=plugin_id,
        entrypoint=f"{module_name}:register",
        provides=[],
        requires=[capability_name],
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
