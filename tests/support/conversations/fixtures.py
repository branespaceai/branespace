from __future__ import annotations

import json
from pathlib import Path

from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATIONS_PLUGIN_ID,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CONVERSATION_PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"


def write_stale_core_conversations_manifest(root: Path) -> Path:
    source_root = root / "stale-core-conversations"
    plugin_dir = source_root / "core.conversations"
    plugin_dir.mkdir(parents=True)
    manifest = {
        "id": CORE_CONVERSATIONS_PLUGIN_ID,
        "name": "Core Conversations",
        "version": "0.1.0",
        "type": "feature",
        "entrypoints": {},
        "capabilities": {
            "provides": [],
            "requires": [],
        },
        "brane_types": [
            CORE_CONVERSATION_BRANE_TYPE,
            CORE_MESSAGE_BRANE_TYPE,
        ],
        "relation_types": [
            CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
        ],
        "event_types": [],
        "projections": [],
        "streams": [],
        "migrations": [],
        "settings_schema": {},
    }
    (plugin_dir / "plugin.json").write_text(
        json.dumps(manifest, indent=2) + "\n",
        encoding="utf-8",
    )
    return source_root


def message_text_blocks(window: object) -> tuple[str, ...]:
    blocks: list[str] = []
    for message in window.messages:
        self_content = message.content_objects[0]
        blocks.extend(self_content.text_blocks)
    return tuple(blocks)
