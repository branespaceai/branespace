from __future__ import annotations

import json
import math
import os
import tempfile
import unittest
from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.governance.connections import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.models.embedding import (
    grant_model_embedding_authority,
    invoke_model_embedding_with_trace,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_embedding import (
    MODEL_EMBED_CAPABILITY_NAME,
    MODEL_EMBED_CONTRACT_DIGEST,
    ModelEmbeddingResponse,
)
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS
from tests.support.substrate.home import initialized_home

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_EMBEDDING_MODEL_ID = "qwen3-embedding:0.6b"
OLLAMA_EMBEDDING_DIMENSIONS = 1_024
OLLAMA_CALLER_PLUGIN_ID = "ai.branespace.fixture.ollama_embedding_caller"


@unittest.skipUnless(
    os.environ.get("BRANESPACE_LIVE_OLLAMA") == "1",
    "set BRANESPACE_LIVE_OLLAMA=1 to run the local Ollama embedding smoke test",
)
class OllamaEmbeddingLiveSmokeTests(unittest.TestCase):
    def test_qwen3_embedding_0_6b(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = initialized_home(root)
            caller_source_root = root / "plugins"
            _write_embedding_caller(caller_source_root)
            source_roots = (caller_source_root, *PLUGIN_SOURCE_ROOTS)
            for plugin_id in (OLLAMA_PLUGIN_ID, OLLAMA_CALLER_PLUGIN_ID):
                _install_enable_activate(
                    app_home=app_home,
                    plugin_id=plugin_id,
                    plugin_source_roots=source_roots,
                )
            with select_core_storage(app_home) as selected:
                storage = selected.conversation_storage()
                connection = create_connection(
                    storage_provider=storage,
                    home=app_home,
                    plugin_source_roots=source_roots,
                    connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
                    display_name="Local Ollama embedding smoke",
                    settings={},
                    secret_refs={},
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="live-smoke",
                )
                set_global_default_connection(
                    storage_provider=storage,
                    home=app_home,
                    connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
                    connection_id=connection.connection_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="live-smoke",
                )
                grant = grant_model_embedding_authority(
                    storage_provider=storage,
                    home=app_home,
                    caller_plugin_id=OLLAMA_CALLER_PLUGIN_ID,
                    provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
                    model_id=OLLAMA_EMBEDDING_MODEL_ID,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    plugin_source_roots=source_roots,
                    actor_id="live-smoke",
                )
            traced = invoke_model_embedding_with_trace(
                home=app_home,
                caller_plugin_id=OLLAMA_CALLER_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                payload=_embedding_request("live Ollama embedding smoke"),
                provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
                plugin_source_roots=source_roots,
            )

        self.assertEqual(grant.status, "active")
        invocation = traced.invocation_result
        self.assertEqual(invocation.invocation_state, "succeeded")
        self.assertIsNotNone(invocation.response_envelope)
        assert invocation.response_envelope is not None
        response = ModelEmbeddingResponse.from_payload(invocation.response_envelope.data)
        self.assertEqual(response.model_id, OLLAMA_EMBEDDING_MODEL_ID)
        self.assertEqual(response.dimensions, OLLAMA_EMBEDDING_DIMENSIONS)
        self.assertRegex(response.vector_space.payload["revision_id"], r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(response.vector_space.payload["normalization"], "unit_l2")
        self.assertEqual(len(response.float_vectors), 1)
        self.assertEqual(len(response.float_vectors[0]), OLLAMA_EMBEDDING_DIMENSIONS)
        norm = math.sqrt(math.fsum(value * value for value in response.float_vectors[0]))
        self.assertAlmostEqual(norm, 1.0, places=5)


def _install_enable_activate(
    *,
    app_home: Path,
    plugin_id: str,
    plugin_source_roots: tuple[Path, ...],
) -> None:
    install_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="live-smoke",
    )
    enable_plugin(
        home=app_home,
        plugin_id=plugin_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="live-smoke",
    )
    activated = activate_plugin(
        home=app_home,
        plugin_id=plugin_id,
        plugin_source_roots=plugin_source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        actor_id="live-smoke",
    )
    if not activated.activated:
        raise AssertionError(f"plugin activation failed: {activated.failure_detail}")


def _write_embedding_caller(source_root: Path) -> None:
    plugin_dir = source_root / "ollama_embedding_caller"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": OLLAMA_CALLER_PLUGIN_ID,
        "name": "Ollama Embedding Caller Fixture",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {
            "provides": [],
            "requires": [MODEL_EMBED_CAPABILITY_NAME],
            "contract_requirements": [
                {
                    "name": MODEL_EMBED_CAPABILITY_NAME,
                    "accepts": [
                        {
                            "steward_plugin_id": "ai.branespace.core.models",
                            "contract_id": "model.embed.v1",
                            "contract_digest": MODEL_EMBED_CONTRACT_DIGEST,
                        }
                    ],
                }
            ],
        },
        "brane_types": [],
        "relation_types": [],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _embedding_request(text: str) -> dict[str, object]:
    return {
        "schema_version": 1,
        "input": [{"type": "text", "text": text}],
        "purpose": "retrieval_document",
        "model": {"requested_model_id": OLLAMA_EMBEDDING_MODEL_ID},
        "metadata": {},
    }


if __name__ == "__main__":
    unittest.main()
