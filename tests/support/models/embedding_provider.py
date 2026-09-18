from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_MODELS_MANIFEST_PATH = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"

MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.models"
MODEL_EMBED_CONTRACT_ID = "model.embed.v1"
MODEL_EMBED_CONTRACT_DIGEST = (
    "sha256:1d47e3947e2c1b0e077af3d49fd68eb038c8cfccf9ec02b948c89a9776a1cc33"
)

FIXTURE_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.model_embedding_provider"
FIXTURE_PROVIDER_ID = "ai.branespace.fixture.model_embedding_provider.deterministic"
FIXTURE_CALLER_PLUGIN_ID = "ai.branespace.fixture.model_embedding_caller"
FIXTURE_MODEL_ID = "deterministic.embed.v1"
FIXTURE_REVISION_KIND = "immutable"
FIXTURE_REVISION_ID = "fixture.embedding.weights.v1"
FIXTURE_DIMENSIONS = 4
FIXTURE_QUERY_PREPROCESSING_ID = "fixture.embedding.query.identity.v1"
FIXTURE_DOCUMENT_PREPROCESSING_ID = "fixture.embedding.document.identity.v1"
FIXTURE_NORMALIZATION = "none"

_SUPPORTED_BEHAVIORS = frozenset(("valid", "wrong_fingerprint", "malformed_response", "raises"))


@dataclass(frozen=True)
class ModelEmbeddingProviderFixture:
    app_home: Path
    plugin_source_root: Path
    provider_manifest_path: Path
    caller_manifest_path: Path
    provider_call_log_path: Path

    @property
    def provider_call_count(self) -> int:
        if not self.provider_call_log_path.exists():
            return 0
        return len(self.provider_call_log_path.read_text(encoding="utf-8").splitlines())


def build_model_embedding_fixture(
    root: Path,
    *,
    behavior: str = "valid",
) -> ModelEmbeddingProviderFixture:
    if behavior not in _SUPPORTED_BEHAVIORS:
        raise ValueError("unsupported model embedding fixture behavior")

    app_home = initialized_home(root)
    plugin_source_root = root / "plugins"
    _copy_contract_steward(plugin_source_root)
    provider_call_log_path = root / "model-embedding-provider-calls.log"
    provider_manifest_path = _write_provider_plugin(
        plugin_source_root,
        provider_call_log_path=provider_call_log_path,
        behavior=behavior,
    )
    caller_manifest_path = _write_caller_plugin(plugin_source_root)

    install_enable_activate_plugin(
        app_home,
        FIXTURE_PROVIDER_PLUGIN_ID,
        plugin_source_root,
    )
    install_enable_activate_plugin(
        app_home,
        FIXTURE_CALLER_PLUGIN_ID,
        plugin_source_root,
    )
    return ModelEmbeddingProviderFixture(
        app_home=app_home,
        plugin_source_root=plugin_source_root,
        provider_manifest_path=provider_manifest_path,
        caller_manifest_path=caller_manifest_path,
        provider_call_log_path=provider_call_log_path,
    )


def model_embedding_request(
    *texts: str,
    purpose: str = "retrieval_document",
    model_id: str = FIXTURE_MODEL_ID,
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text} for text in texts],
        "purpose": purpose,
        "model": {"requested_model_id": model_id},
        "metadata": {},
    }


def _copy_contract_steward(plugin_source_root: Path) -> None:
    steward_dir = plugin_source_root / "core.models"
    steward_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(CORE_MODELS_MANIFEST_PATH, steward_dir / "plugin.json")


def _write_provider_plugin(
    plugin_source_root: Path,
    *,
    provider_call_log_path: Path,
    behavior: str,
) -> Path:
    plugin_dir = plugin_source_root / "model_embedding_provider"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = plugin_dir / "plugin.json"
    _write_json(
        manifest_path,
        _base_manifest(
            plugin_id=FIXTURE_PROVIDER_PLUGIN_ID,
            plugin_type="provider",
            entrypoints={"python": "runtime:register"},
            capabilities={
                "provides": [
                    {
                        "name": "model.embed",
                        "risk_class": "high",
                        "contract_references": [_contract_reference()],
                    }
                ],
                "requires": [],
            },
            runtime_artifacts=["runtime.py"],
        ),
    )
    (plugin_dir / "runtime.py").write_text(
        _provider_runtime_source(
            provider_call_log_path=provider_call_log_path,
            behavior=behavior,
        ),
        encoding="utf-8",
    )
    return manifest_path


def _write_caller_plugin(plugin_source_root: Path) -> Path:
    plugin_dir = plugin_source_root / "model_embedding_caller"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = plugin_dir / "plugin.json"
    _write_json(
        manifest_path,
        _base_manifest(
            plugin_id=FIXTURE_CALLER_PLUGIN_ID,
            plugin_type="feature",
            entrypoints={},
            capabilities={
                "provides": [],
                "requires": ["model.embed"],
                "contract_requirements": [
                    {
                        "name": "model.embed",
                        "accepts": [_contract_reference()],
                    }
                ],
            },
        ),
    )
    return manifest_path


def _contract_reference() -> dict[str, str]:
    return {
        "steward_plugin_id": MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID,
        "contract_id": MODEL_EMBED_CONTRACT_ID,
        "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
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


def _provider_runtime_source(*, provider_call_log_path: Path, behavior: str) -> str:
    fingerprint_mutation = ""
    vector_mutation = ""
    provider_failure = ""
    if behavior == "wrong_fingerprint":
        fingerprint_mutation = (
            "    vector_space['revision_id'] = 'fixture.embedding.weights.wrong.v1'\n"
        )
    elif behavior == "malformed_response":
        vector_mutation = "        encoded = 'not-canonical-base64'\n"
    elif behavior == "raises":
        provider_failure = "    raise RuntimeError('provider outcome sentinel')\n"

    return f"""from __future__ import annotations

import base64
import struct

PROVIDER_ID = {FIXTURE_PROVIDER_ID!r}
MODEL_ID = {FIXTURE_MODEL_ID!r}
CALL_LOG_PATH = {str(provider_call_log_path)!r}


def resolve_model_provider_options(query, context):
    requested_model_id = query.requested_model_id
    options = []
    if requested_model_id is None or requested_model_id == MODEL_ID:
        options.append({{
            "model_id": MODEL_ID,
            "availability": "available",
            "resolved_target": {{
                "revision_kind": {FIXTURE_REVISION_KIND!r},
                "revision_id": {FIXTURE_REVISION_ID!r},
                "dimensions": {FIXTURE_DIMENSIONS},
                "query_preprocessing_id": {FIXTURE_QUERY_PREPROCESSING_ID!r},
                "document_preprocessing_id": {FIXTURE_DOCUMENT_PREPROCESSING_ID!r},
                "normalization": {FIXTURE_NORMALIZATION!r},
            }},
        }})
    return {{
        "schema_id": "model.provider_options.v1",
        "provider_id": PROVIDER_ID,
        "capability_name": "model.embed",
        "options": options,
    }}


def handle_model_embed(request, context):
    with open(CALL_LOG_PATH, "a", encoding="utf-8") as call_log:
        call_log.write("called\\n")
{provider_failure}    purpose_value = 1.0 if request.payload["purpose"] == "retrieval_query" else 2.0
    vectors = []
    for index, block in enumerate(request.payload["input"]):
        values = (float(index + 1), float(len(block["text"])), purpose_value, 1.0)
        encoded = base64.b64encode(struct.pack("<ffff", *values)).decode("ascii")
{vector_mutation}        vectors.append({{"data": encoded}})
    vector_space = dict(context.operation_binding_context.vector_space.payload)
{fingerprint_mutation}    return {{
        "schema_version": 1,
        "vectors": vectors,
        "vector_space": vector_space,
    }}


def register(context):
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name="model.embed",
        risk_class="high",
        handler=handle_model_embed,
    )
    context.declare_provider_contract(
        provider_id=PROVIDER_ID,
        steward_plugin_id={MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MODEL_EMBED_CONTRACT_ID!r},
        contract_digest={MODEL_EMBED_CONTRACT_DIGEST!r},
    )
    context.declare_model_embedding_authority(
        provider_id=PROVIDER_ID,
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
    )
    context.declare_model_provider_options(
        provider_id=PROVIDER_ID,
        resolver=resolve_model_provider_options,
    )
"""


def _embedding_runtime_source(call_log_path: Path) -> str:
    return f"""from __future__ import annotations

import base64
import json
import struct

CALL_LOG_PATH = {str(call_log_path)!r}
PROVIDER_ID = {FIXTURE_PROVIDER_ID!r}
MODEL_ID = {FIXTURE_MODEL_ID!r}


def resolve_model_provider_options(query, context):
    requested_model_id = query.requested_model_id
    options = []
    if requested_model_id is None or requested_model_id == MODEL_ID:
        options.append({{
            "model_id": MODEL_ID,
            "availability": "available",
            "resolved_target": {{
                "revision_kind": {FIXTURE_REVISION_KIND!r},
                "revision_id": {FIXTURE_REVISION_ID!r},
                "dimensions": {FIXTURE_DIMENSIONS},
                "query_preprocessing_id": {FIXTURE_QUERY_PREPROCESSING_ID!r},
                "document_preprocessing_id": {FIXTURE_DOCUMENT_PREPROCESSING_ID!r},
                "normalization": {FIXTURE_NORMALIZATION!r},
            }},
        }})
    return {{
        "schema_id": "model.provider_options.v1",
        "provider_id": PROVIDER_ID,
        "capability_name": "model.embed",
        "options": options,
    }}


def handle_model_embed(request, context):
    payload = request.payload
    call = {{
        "input": [dict(block) for block in payload["input"]],
        "purpose": payload["purpose"],
        "requested_model_id": payload["model"]["requested_model_id"],
    }}
    with open(CALL_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write(json.dumps(call, sort_keys=True) + "\\n")
    purpose_value = 1.0 if payload["purpose"] == "retrieval_query" else 2.0
    vectors = []
    for index, block in enumerate(payload["input"]):
        values = (float(index + 1), float(len(block["text"])), purpose_value, 1.0)
        encoded = base64.b64encode(struct.pack("<ffff", *values)).decode("ascii")
        vectors.append({{"data": encoded}})
    return {{
        "schema_version": 1,
        "vectors": vectors,
        "vector_space": dict(context.operation_binding_context.vector_space.payload),
    }}


def register(context):
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name="model.embed",
        risk_class="high",
        handler=handle_model_embed,
    )
    context.declare_provider_contract(
        provider_id=PROVIDER_ID,
        steward_plugin_id={MODEL_EMBED_CONTRACT_STEWARD_PLUGIN_ID!r},
        contract_id={MODEL_EMBED_CONTRACT_ID!r},
        contract_digest={MODEL_EMBED_CONTRACT_DIGEST!r},
    )
    context.declare_model_embedding_authority(
        provider_id=PROVIDER_ID,
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id=None,
    )
    context.declare_model_provider_options(
        provider_id=PROVIDER_ID,
        resolver=resolve_model_provider_options,
    )
"""


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
