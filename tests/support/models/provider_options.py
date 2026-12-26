from __future__ import annotations

import json
import shutil
import tempfile
import textwrap
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
)
from branespace.app.services.governance.connections.lifecycle.commands import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.models.provider_options import (
    ModelProviderOption,
    ModelProviderOptionsResult,
    list_model_provider_options,
    resolve_model_provider_option,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home, sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MODELS_SOURCE = PROJECT_ROOT / "plugins" / "core.models"

PROVIDER_PLUGIN_ID = "ai.branespace.fixture.model_options_provider"

PROVIDER_ID = "ai.branespace.fixture.model_options_provider.embedding"

CALLER_PLUGIN_ID = "ai.branespace.fixture.model_options_caller"

CONNECTION_TYPE_ID = "ai.branespace.fixture.model_options_provider.connection.runtime"

FOREIGN_PLUGIN_ID = "ai.branespace.fixture.foreign_connection_provider"

FOREIGN_CONNECTION_TYPE_ID = "ai.branespace.fixture.foreign_connection_provider.connection"

MODEL_ID = "fixture-embedding-1"

OTHER_MODEL_ID = "fixture-embedding-2"

MODEL_EMBED_CONTRACT_DIGEST = (
    "sha256:1d47e3947e2c1b0e077af3d49fd68eb038c8cfccf9ec02b948c89a9776a1cc33"
)

MODEL_INFER_CONTRACT_DIGEST = (
    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6715c4a36d4fbb58cf9118391"
)

ADDITIONAL_MODEL_EMBED_CONTRACT_ID = "model.embed.compat.v1"

_UNAVAILABLE_REASON = "model provider options unavailable."

_VALID_TARGET = {
    "revision_kind": "immutable",
    "revision_id": "fixture.embedding.weights.v1",
    "dimensions": 4,
    "query_preprocessing_id": "fixture.embedding.query.identity.v1",
    "document_preprocessing_id": "fixture.embedding.document.identity.v1",
    "normalization": "none",
}


@dataclass(frozen=True)
class _OptionsFixture:
    app_home: Path
    plugin_source_root: Path
    provider_manifest_path: Path
    provider_call_log_path: Path
    query_log_path: Path
    scope_log_path: Path

    @property
    def provider_call_count(self) -> int:
        if not self.provider_call_log_path.exists():
            return 0
        return len(self.provider_call_log_path.read_text(encoding="utf-8").splitlines())

    def query_log(self) -> list[dict[str, object]]:
        return _read_json_lines(self.query_log_path)

    def clear_query_log(self) -> None:
        self.query_log_path.unlink(missing_ok=True)

    def scope_log(self) -> list[dict[str, object]]:
        return _read_json_lines(self.scope_log_path)

    def load_runtime(self):
        return load_plugin_runtime_providers(
            home=self.app_home,
            plugin_source_roots=(self.plugin_source_root,),
        )

    def list_options(
        self, *, provider_id: str = PROVIDER_ID, **limits: int
    ) -> ModelProviderOptionsResult:
        return list_model_provider_options(
            home=self.app_home,
            plugin_source_roots=(self.plugin_source_root,),
            provider_id=provider_id,
            **limits,
        )

    def resolve_option(
        self, runtime: PluginRuntimeLoadingResult, model_id: str
    ) -> ModelProviderOption:
        return resolve_model_provider_option(
            home=self.app_home,
            plugin_source_roots=(self.plugin_source_root,),
            runtime_snapshot=runtime,
            provider_id=PROVIDER_ID,
            model_id=model_id,
        )


@contextmanager
def _options_fixture(*, return_source: str | None = None, **settings):
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        if return_source is None:
            yield _build_fixture(root, **settings)
        else:
            yield _build_fixture(
                root, **settings, resolver_body=_resolver_body(return_source=return_source)
            )


def _build_fixture(
    root: Path,
    *,
    capability_name: str = MODEL_EMBED_CAPABILITY_NAME,
    resolver_body: str | None = None,
    resolver_source: str | None = None,
    resolver_is_complete_source: bool = False,
    authority_connection_type_id: str = CONNECTION_TYPE_ID,
    create_default: bool = True,
    create_foreign_connection: bool = False,
    import_threading: bool = False,
) -> _OptionsFixture:
    app_home = initialized_home(root)
    plugin_source_root = root / "plugins"
    shutil.copytree(CORE_MODELS_SOURCE, plugin_source_root / "core.models")
    provider_call_log_path = root / "provider-calls.log"
    query_log_path = root / "options-queries.log"
    scope_log_path = root / "options-scope.log"

    provider_dir = plugin_source_root / "provider.options"
    provider_dir.mkdir(parents=True)
    provider_manifest_path = provider_dir / "plugin.json"
    _write_json(
        provider_manifest_path,
        _provider_manifest(
            capability_name=capability_name,
            include_owned_connection=authority_connection_type_id == CONNECTION_TYPE_ID,
        ),
    )
    if resolver_source is None:
        resolver_source = _runtime_resolver_source(
            resolver_body=resolver_body or _resolver_body(),
            query_log_path=query_log_path,
            scope_log_path=scope_log_path,
            import_threading=import_threading,
        )
    elif not resolver_is_complete_source:
        resolver_source = _runtime_resolver_source(
            resolver_body=resolver_source,
            query_log_path=query_log_path,
            scope_log_path=scope_log_path,
            import_threading=import_threading,
        )
    (provider_dir / "runtime.py").write_text(
        _provider_runtime_source(
            capability_name=capability_name,
            connection_type_id=authority_connection_type_id,
            provider_call_log_path=provider_call_log_path,
            resolver_source=resolver_source,
        ),
        encoding="utf-8",
    )

    caller_dir = plugin_source_root / "caller.options"
    caller_dir.mkdir(parents=True)
    _write_json(caller_dir / "plugin.json", _caller_manifest(capability_name))

    if create_foreign_connection:
        foreign_dir = plugin_source_root / "provider.foreign"
        foreign_dir.mkdir(parents=True)
        _write_json(foreign_dir / "plugin.json", _foreign_manifest())

    install_enable_activate_plugin(app_home, PROVIDER_PLUGIN_ID, plugin_source_root)
    install_enable_activate_plugin(app_home, CALLER_PLUGIN_ID, plugin_source_root)
    if create_foreign_connection:
        install_enable_activate_plugin(app_home, FOREIGN_PLUGIN_ID, plugin_source_root)

    if create_default:
        connection_type_id = authority_connection_type_id
        created = create_connection(
            storage_provider=sqlite_storage_provider(app_home),
            home=app_home,
            plugin_source_roots=(plugin_source_root,),
            connection_type_id=connection_type_id,
            display_name="Fixture model options default",
            settings=_expected_settings(),
            secret_refs={"api_key": "env:FIXTURE_API_KEY"},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        set_global_default_connection(
            storage_provider=sqlite_storage_provider(app_home),
            home=app_home,
            connection_type_id=connection_type_id,
            connection_id=created.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

    return _OptionsFixture(
        app_home=app_home,
        plugin_source_root=plugin_source_root,
        provider_manifest_path=provider_manifest_path,
        provider_call_log_path=provider_call_log_path,
        query_log_path=query_log_path,
        scope_log_path=scope_log_path,
    )


def _provider_runtime_source(
    *,
    capability_name: str,
    connection_type_id: str,
    provider_call_log_path: Path,
    resolver_source: str,
) -> str:
    contract_digest = (
        MODEL_EMBED_CONTRACT_DIGEST
        if capability_name == MODEL_EMBED_CAPABILITY_NAME
        else MODEL_INFER_CONTRACT_DIGEST
    )
    contract_id = (
        "model.embed.v1" if capability_name == MODEL_EMBED_CAPABILITY_NAME else "model.infer.v1"
    )
    authority_declaration = (
        "    context.declare_model_embedding_authority(\n"
        f"        provider_id={PROVIDER_ID!r},\n"
        "        provider_class='deterministic_test',\n"
        "        data_egress_class='none',\n"
        f"        connection_type_id={connection_type_id!r},\n"
        "    )"
        if capability_name == MODEL_EMBED_CAPABILITY_NAME
        else (
            "    context.declare_model_inference_authority(\n"
            f"        provider_id={PROVIDER_ID!r},\n"
            "        provider_class='deterministic_test',\n"
            "        data_egress_class='none',\n"
            f"        connection_type_id={connection_type_id!r},\n"
            "    )"
        )
    )
    return f"""from __future__ import annotations

import json

PROVIDER_ID = {PROVIDER_ID!r}
CAPABILITY_NAME = {capability_name!r}
MODEL_ID = {MODEL_ID!r}
TARGET = {_VALID_TARGET!r}
PROVIDER_CALL_LOG_PATH = {str(provider_call_log_path)!r}


def handle(request, context):
    with open(PROVIDER_CALL_LOG_PATH, "a", encoding="utf-8") as call_log:
        call_log.write("called\\n")
    raise AssertionError("provider handler must not run during options inspection")


def _available_option(model_id=MODEL_ID):
    return {{
        "model_id": model_id,
        "availability": "available",
        "resolved_target": dict(TARGET),
    }}


def _envelope(options):
    return {{
        "schema_id": "model.provider_options.v1",
        "provider_id": PROVIDER_ID,
        "capability_name": CAPABILITY_NAME,
        "options": options,
    }}


{resolver_source}


def register(context):
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name={capability_name!r},
        risk_class="high",
        handler=handle,
    )
    context.declare_provider_contract(
        provider_id=PROVIDER_ID,
        steward_plugin_id="ai.branespace.core.models",
        contract_id={contract_id!r},
        contract_digest={contract_digest!r},
    )
{authority_declaration}
    context.declare_model_provider_options(
        provider_id=PROVIDER_ID,
        resolver=resolve_options,
    )
"""


def _runtime_resolver_source(
    *,
    resolver_body: str,
    query_log_path: Path,
    scope_log_path: Path,
    import_threading: bool,
) -> str:
    prefix = ""
    if import_threading:
        prefix += "import threading\n"
    prefix += f"QUERY_LOG_PATH = {str(query_log_path)!r}\n"
    prefix += f"SCOPE_LOG_PATH = {str(scope_log_path)!r}\n"
    prefix += f"EXPECTED_SETTINGS = {_expected_settings()!r}\n"
    prefix += """

def _append_query_log(payload):
    with open(QUERY_LOG_PATH, "a", encoding="utf-8") as log:
        log.write(json.dumps(payload, sort_keys=True) + "\\n")


def _append_scope_log(payload):
    with open(SCOPE_LOG_PATH, "a", encoding="utf-8") as log:
        log.write(json.dumps(payload, sort_keys=True) + "\\n")


def resolve_options(query, context):
"""
    return prefix + textwrap.indent(resolver_body.rstrip() + "\n", "    ")


def _resolver_body(
    *,
    pre_return_source: str = "",
    return_source: str = "return _envelope([_available_option()])",
) -> str:
    pieces = [
        "settings = context.require_bound_connection_settings()",
        (
            "_append_query_log({'requested_model_id': query.requested_model_id, "
            "'max_options': query.max_options})"
        ),
    ]
    if pre_return_source:
        pieces.append(textwrap.dedent("    " + pre_return_source))
    pieces.append(textwrap.dedent("    " + return_source))
    return "\n".join(pieces)


def _provider_manifest(
    *,
    capability_name: str,
    include_owned_connection: bool,
) -> dict[str, Any]:
    contract_id = (
        "model.embed.v1" if capability_name == MODEL_EMBED_CAPABILITY_NAME else "model.infer.v1"
    )
    contract_digest = (
        MODEL_EMBED_CONTRACT_DIGEST
        if capability_name == MODEL_EMBED_CAPABILITY_NAME
        else MODEL_INFER_CONTRACT_DIGEST
    )
    manifest = _base_manifest(
        plugin_id=PROVIDER_PLUGIN_ID,
        plugin_type="model_provider",
        entrypoints={"python": "runtime:register"},
        capabilities={
            "provides": [
                {
                    "name": capability_name,
                    "risk_class": "high",
                    "contract_references": [
                        {
                            "steward_plugin_id": "ai.branespace.core.models",
                            "contract_id": contract_id,
                            "contract_digest": contract_digest,
                        }
                    ],
                }
            ],
            "requires": [],
        },
        runtime_artifacts=["runtime.py"],
    )
    if include_owned_connection:
        manifest["connection_types"] = [
            _connection_type(CONNECTION_TYPE_ID, advertised_role=capability_name)
        ]
    return manifest


def _caller_manifest(capability_name: str) -> dict[str, Any]:
    contract_id = (
        "model.embed.v1" if capability_name == MODEL_EMBED_CAPABILITY_NAME else "model.infer.v1"
    )
    contract_digest = (
        MODEL_EMBED_CONTRACT_DIGEST
        if capability_name == MODEL_EMBED_CAPABILITY_NAME
        else MODEL_INFER_CONTRACT_DIGEST
    )
    return _base_manifest(
        plugin_id=CALLER_PLUGIN_ID,
        plugin_type="feature",
        entrypoints={},
        capabilities={
            "provides": [],
            "requires": [capability_name],
            "contract_requirements": [
                {
                    "name": capability_name,
                    "accepts": [
                        {
                            "steward_plugin_id": "ai.branespace.core.models",
                            "contract_id": contract_id,
                            "contract_digest": contract_digest,
                        }
                    ],
                }
            ],
        },
    )


def _foreign_manifest() -> dict[str, Any]:
    manifest = _base_manifest(
        plugin_id=FOREIGN_PLUGIN_ID,
        plugin_type="provider",
        entrypoints={},
        capabilities={"provides": [], "requires": []},
    )
    manifest["connection_types"] = [
        _connection_type(
            FOREIGN_CONNECTION_TYPE_ID,
            advertised_role=MODEL_EMBED_CAPABILITY_NAME,
        )
    ]
    return manifest


def _connection_type(connection_type_id: str, *, advertised_role: str) -> dict[str, Any]:
    return {
        "id": connection_type_id,
        "display_name": "Fixture model options connection",
        "aliases": [],
        "settings_schema": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "endpoint": {"type": "string"},
                "transport": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"timeout_seconds": {"type": "number"}},
                    "required": ["timeout_seconds"],
                },
            },
            "required": ["endpoint", "transport"],
        },
        "secret_requirements": {
            "api_key": {
                "kind": "api_key",
                "required": True,
                "display_name": "API key",
            }
        },
        "advertised_roles": [advertised_role],
        "default_recommended": True,
    }


def _expected_settings() -> dict[str, Any]:
    return {
        "endpoint": "https://options.invalid/v1",
        "transport": {"timeout_seconds": 3.5},
    }


def _base_manifest(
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


def _available_embedding_option(*, model_id: str = MODEL_ID) -> dict[str, object]:
    return {
        "model_id": model_id,
        "availability": "available",
        "resolved_target": dict(_VALID_TARGET),
    }


def _event_types(app_home: Path) -> tuple[str, ...]:
    with closing(connect_readonly_database(database_path(app_home))) as connection:
        return tuple(event.event_type for event in SQLiteEventStore(connection).list_events())


def _read_json_lines(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
