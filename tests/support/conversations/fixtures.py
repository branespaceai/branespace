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

    def __init__(self, session_ids=(), *, home: Path | None = None, records=()):
        self.session_ids = frozenset(session_ids)
        self.home = home
        self.records = tuple(records)
        self.history = object()

    def session(self, *, readonly=False):
        from contextlib import nullcontext
        from types import SimpleNamespace

        from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
        from branespace.kernel.domain.substrate.objects import ObjectNotFoundError
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        principal = PrincipalScope(
            "00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"
        )
        events_by_seq: dict[int, SimpleNamespace] = {}
        allowed_refs: set[tuple[str, str, str]] = set()
        for record in self.records:
            events_by_seq[record.accepted_event_sequence] = SimpleNamespace(
                source="kernel.conversation.runtime",
                event_type="kernel.conversation.turn.accepted",
                payload={
                    "conversation_id": record.session_id,
                    "turn_id": record.turn_id,
                    "submitted_message_id": record.submitted_message_id,
                    "submitted_content_object_id": record.submitted_content_object_id,
                },
            )
            events_by_seq[record.completed_event_sequence] = SimpleNamespace(
                source="kernel.conversation.runtime",
                event_type="kernel.conversation.turn.completed",
                payload={
                    "conversation_id": record.session_id,
                    "turn_id": record.turn_id,
                    "output_message_id": record.output_message_id,
                    "output_content_object_id": record.output_content_object_id,
                },
            )
            allowed_refs.add(
                (
                    record.submitted_message_id,
                    MESSAGE_CONTENT_SCHEMA_ID,
                    record.submitted_content_object_id,
                )
            )
            allowed_refs.add(
                (
                    record.output_message_id,
                    MESSAGE_CONTENT_SCHEMA_ID,
                    record.output_content_object_id,
                )
            )

        def require_history(expected):
            if expected is not None and expected is not self.history:
                raise CoreStorageUnavailable("Fixture history changed.")
            return self.history

        def private(session_id, scope):
            if scope != principal or session_id not in self.session_ids:
                return None
            return SimpleNamespace(archived=False)

        def read_content(*, brane_id, schema_id, object_id, max_bytes):
            if self.home is None or (brane_id, schema_id, object_id.value) not in allowed_refs:
                raise ObjectNotFoundError(object_id)
            return LocalObjectStore(root=self.home / "objects").get_bounded(
                object_id, max_bytes=max_bytes
            )

        def inspect_reference(*, brane_id, schema_id, object_id):
            if self.home is None or (brane_id, schema_id, object_id.value) not in allowed_refs:
                raise ObjectNotFoundError(object_id)
            return LocalObjectStore(root=self.home / "objects").inspect(object_id)

        return nullcontext(
            SimpleNamespace(
                read_snapshot=nullcontext,
                require_coherent_read=lambda: None,
                history=SimpleNamespace(require_current=require_history),
                local_identity=SimpleNamespace(read=lambda: principal),
                ownership=SimpleNamespace(require_private_scope=lambda scope: None),
                conversations=SimpleNamespace(get_private_session=private),
                events=SimpleNamespace(get_event_at_sequence=events_by_seq.get),
                structured_content=SimpleNamespace(
                    read=read_content,
                    inspect_reference=inspect_reference,
                ),
            )
        )
