from __future__ import annotations

import json
from pathlib import Path

from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_CONTRACT_DIGEST

SETTINGS_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.settings_model_provider"
SETTINGS_EMBEDDING_PROVIDER_ID = f"{SETTINGS_PROVIDER_PLUGIN_ID}.embedding"
SETTINGS_CONNECTION_TYPE_ID = f"{SETTINGS_PROVIDER_PLUGIN_ID}.connection"
SETTINGS_EMBEDDING_MODEL_ID = "fixture.settings.embedding.v1"


def write_settings_model_provider_fixture(
    source_root: Path,
    *,
    query_log_path: Path,
    handler_log_path: Path,
) -> None:
    plugin_dir = source_root / "settings_model_provider"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": SETTINGS_PROVIDER_PLUGIN_ID,
        "name": "Settings Model Provider Fixture",
        "version": "0.1.0",
        "type": "provider",
        "entrypoints": {"python": "runtime:register"},
        "runtime_artifacts": ["runtime.py"],
        "capabilities": {
            "provides": [
                {
                    "name": "model.embed",
                    "risk_class": "high",
                    "contract_references": [
                        {
                            "steward_plugin_id": "ai.branespace.core.models",
                            "contract_id": "model.embed.v1",
                            "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
                        }
                    ],
                }
            ],
            "requires": [],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
        "connection_types": [
            {
                "id": SETTINGS_CONNECTION_TYPE_ID,
                "display_name": "Settings metadata fixture",
                "aliases": [],
                "settings_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {"unavailable": {"type": "boolean"}},
                    "required": ["unavailable"],
                },
                "secret_requirements": {},
                "advertised_roles": ["model.embed"],
                "default_recommended": True,
            }
        ],
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    (plugin_dir / "runtime.py").write_text(
        _runtime_source(
            query_log_path=query_log_path,
            handler_log_path=handler_log_path,
        ),
        encoding="utf-8",
    )


def _runtime_source(*, query_log_path: Path, handler_log_path: Path) -> str:
    return f"""from __future__ import annotations

import json

PROVIDER_ID = {SETTINGS_EMBEDDING_PROVIDER_ID!r}
MODEL_ID = {SETTINGS_EMBEDDING_MODEL_ID!r}
QUERY_LOG_PATH = {str(query_log_path)!r}
HANDLER_LOG_PATH = {str(handler_log_path)!r}


def resolve_options(query, context):
    settings = context.require_bound_connection_settings()
    with open(QUERY_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write(json.dumps({{
            "requested_model_id": query.requested_model_id,
            "max_options": query.max_options,
            "unavailable": settings["unavailable"],
        }}, sort_keys=True) + "\\n")
    if settings["unavailable"]:
        raise RuntimeError("fixture metadata unavailable")
    options = []
    if query.requested_model_id is None or query.requested_model_id == MODEL_ID:
        options.append({{
            "model_id": MODEL_ID,
            "availability": "available",
            "resolved_target": {{
                "revision_kind": "immutable",
                "revision_id": "fixture.settings.embedding.weights.v1",
                "dimensions": 4,
                "query_preprocessing_id": "fixture.settings.query.identity.v1",
                "document_preprocessing_id": "fixture.settings.document.identity.v1",
                "normalization": "none",
            }},
        }})
    return {{
        "schema_id": "model.provider_options.v1",
        "provider_id": PROVIDER_ID,
        "capability_name": "model.embed",
        "options": options,
    }}


def handle(request, context):
    del request, context
    with open(HANDLER_LOG_PATH, "a", encoding="utf-8") as stream:
        stream.write("called\\n")
    raise AssertionError("settings metadata must not invoke a provider handler")


def register(context):
    context.provide_capability(
        provider_id=PROVIDER_ID,
        capability_name="model.embed",
        risk_class="high",
        handler=handle,
    )
    context.declare_provider_contract(
        provider_id=PROVIDER_ID,
        steward_plugin_id="ai.branespace.core.models",
        contract_id="model.embed.v1",
        contract_digest={MODEL_EMBED_CONTRACT_DIGEST!r},
    )
    context.declare_model_embedding_authority(
        provider_id=PROVIDER_ID,
        provider_class="deterministic_test",
        data_egress_class="none",
        connection_type_id={SETTINGS_CONNECTION_TYPE_ID!r},
    )
    context.declare_model_provider_options(
        provider_id=PROVIDER_ID,
        resolver=resolve_options,
    )
"""
