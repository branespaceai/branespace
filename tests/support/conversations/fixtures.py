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


class ProjectionOnlyStorage:
    """In-memory ownership facts for ranking/projection unit fixtures only.

    Native provider and canonical provenance behavior is exercised by the
    selected spatial CLI contract, not by these synthetic ranking inputs.
    """

    def __init__(self, session_ids=()):
        self.session_ids = frozenset(session_ids)
        self.history = object()

    def session(self, *, readonly=False):
        from contextlib import nullcontext
        from types import SimpleNamespace

        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        principal = PrincipalScope(
            "00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"
        )

        def require_history(expected):
            if expected is not None and expected is not self.history:
                raise CoreStorageUnavailable("Fixture history changed.")
            return self.history

        def private(session_id, scope):
            if scope != principal or session_id not in self.session_ids:
                return None
            return SimpleNamespace(archived=False)

        return nullcontext(
            SimpleNamespace(
                read_snapshot=nullcontext,
                require_coherent_read=lambda: None,
                history=SimpleNamespace(require_current=require_history),
                local_identity=SimpleNamespace(read=lambda: principal),
                ownership=SimpleNamespace(require_private_scope=lambda scope: None),
                conversations=SimpleNamespace(get_private_session=private),
            )
        )
