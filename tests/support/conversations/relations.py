from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.app.services.agents.conversations import record_model_capability_request_causality
from branespace.app.services.agents.conversations.contracts.identities import (
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.services.branes.service import BraneRegistryService
from tests.support.conversations.fixtures import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.support.substrate.home import sqlite_storage_provider


def record_causality(
    home: Path,
    model_event_id: str,
    trace_event_id: str,
    *,
    source_root: Path = CONVERSATION_PLUGIN_SOURCE_ROOT,
):
    return record_model_capability_request_causality(
        storage_provider=sqlite_storage_provider(home),
        home=home,
        plugin_source_roots=(source_root,),
        model_invocation_event_id=model_event_id,
        capability_invocation_trace_event_id=trace_event_id,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )


def create_model_input_relation(
    app_home: Path,
    *,
    message_id: str,
    terminal_event_id: str,
) -> str:
    with closing(connect_database(database_path(app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        registry = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=SQLiteEventStore(connection),
            transactions=transactions,
        )
        with transactions.transaction() as scope:
            relation = registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        role="message",
                        target_type=RelationTargetType.BRANE,
                        target_id=message_id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="model_invocation_event",
                        target_type=RelationTargetType.EVENT,
                        target_id=terminal_event_id,
                        position=2,
                    ),
                ),
                actor_id="test",
            )
    return relation.id


def attach_extra_text_content_object(app_home: Path, *, message_id: str, text: str) -> str:
    stored_object = LocalObjectStore(root=app_home / "objects").put(
        message_content_bytes_from_text_blocks((text,))
    )
    with closing(connect_database(database_path(app_home))) as connection:
        transactions = SQLiteUnitOfWork(connection)
        registry = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=SQLiteEventStore(connection),
            transactions=transactions,
        )
        with transactions.transaction() as scope:
            relation = registry.create_relation_in_current_transaction(
                scope=scope,
                relation_type=CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
                participants=(
                    RelationParticipant(
                        role="message",
                        target_type=RelationTargetType.BRANE,
                        target_id=message_id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="content",
                        target_type=RelationTargetType.OBJECT,
                        target_id=stored_object.object_id.value,
                        position=2,
                    ),
                ),
                actor_id="test",
            )
    return relation.id
