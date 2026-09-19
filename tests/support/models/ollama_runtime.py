from __future__ import annotations

from pathlib import Path

from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS

OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
OLLAMA_CONNECTION_TYPE_ID = "ai.branespace.provider.ollama.connection.runtime"
OLLAMA_EMBEDDING_MODEL_ID = "qwen3-embedding:0.6b"


def activate_ollama_plugin(app_home: Path) -> None:
    install_plugin(
        home=app_home,
        plugin_id=OLLAMA_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=OLLAMA_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activated = activate_plugin(
        home=app_home,
        plugin_id=OLLAMA_PLUGIN_ID,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    if not activated.activated:
        raise AssertionError(f"Ollama activation failed: {activated.failure_detail}")
