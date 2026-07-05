from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.branes.store import BraneReadError, SQLiteBraneStore, read_brane
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
    inspect_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
    TransactionError,
)
from branespace.kernel.domain.branes import (
    BraneValidationError,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.events import EventValidationError
from branespace.kernel.domain.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    MessageContentValidationError,
    message_content_bytes_from_text,
)
from branespace.kernel.domain.objects import ObjectStoreIntegrityError
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.plugins.contract_catalog import (
    DeclaredPluginContractCatalog,
    PluginContractKind,
)

from .contracts import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATIONS_PLUGIN_ID,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from .dtos import TextMessageAppendResult, TextMessageCreationResult

CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND = "kernel.conversations.create_text_message"
CONVERSATION_APPEND_TEXT_MESSAGE_COMMAND = "kernel.conversations.append_text_message"

CONVERSATION_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=CONVERSATION_APPEND_TEXT_MESSAGE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)

CONVERSATION_COMMAND_OPERATION_ERRORS = (
    BraneValidationError,
    EventValidationError,
    TransactionError,
    *DATABASE_OPERATION_ERRORS,
)


class ConversationCommandError(RuntimeError):
    """Raised when a trusted local conversation command cannot be applied."""


def create_text_message(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    text: str,
    command_origin: str | None,
    actor_id: str | None = None,
) -> TextMessageCreationResult:
    require_conversation_command_allowed(
        CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND,
        command_origin,
        actor_id,
    )
    try:
        content_bytes = message_content_bytes_from_text(text)
    except MessageContentValidationError:
        raise ConversationCommandError("message content is invalid.") from None

    app_home = resolve_home(home)
    _require_initialized_database(app_home)
    _require_core_conversations_source_contract(plugin_source_roots)

    object_store = LocalObjectStore(root=app_home / "objects")
    try:
        stored_object = object_store.put(content_bytes)
    except (
        OSError,
        ObjectStoreIntegrityError,
    ):
        raise ConversationCommandError("message content object could not be stored.") from None

    try:
        with closing(connect_database(database_path(app_home))) as connection:
            registry = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=SQLiteRelationStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            with SQLiteUnitOfWork(connection).transaction():
                conversation = registry.create_brane_in_current_transaction(
                    brane_type=CORE_CONVERSATION_BRANE_TYPE,
                    actor_id=actor_id,
                )
                message = registry.create_brane_in_current_transaction(
                    brane_type=CORE_MESSAGE_BRANE_TYPE,
                    actor_id=actor_id,
                )
                conversation_message_relation = registry.create_relation_in_current_transaction(
                    relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
                    participants=(
                        RelationParticipant(
                            role="conversation",
                            target_type=RelationTargetType.BRANE,
                            target_id=conversation.id,
                            position=1,
                        ),
                        RelationParticipant(
                            role="message",
                            target_type=RelationTargetType.BRANE,
                            target_id=message.id,
                            position=2,
                        ),
                    ),
                    actor_id=actor_id,
                )
                message_content_relation = registry.create_relation_in_current_transaction(
                    relation_type=CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
                    participants=(
                        RelationParticipant(
                            role="message",
                            target_type=RelationTargetType.BRANE,
                            target_id=message.id,
                            position=1,
                        ),
                        RelationParticipant(
                            role="content",
                            target_type=RelationTargetType.OBJECT,
                            target_id=stored_object.object_id.value,
                            position=2,
                        ),
                    ),
                    actor_id=actor_id,
                )
    except CONVERSATION_COMMAND_OPERATION_ERRORS:
        raise ConversationCommandError("conversation graph could not be recorded.") from None

    return TextMessageCreationResult(
        app_home=app_home,
        command_name=CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND,
        command_origin=command_origin if command_origin is not None else "<missing>",
        content_schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        conversation_id=conversation.id,
        message_id=message.id,
        content_object_id=stored_object.object_id.value,
        content_size_bytes=stored_object.size_bytes,
        conversation_message_relation_id=conversation_message_relation.id,
        message_content_relation_id=message_content_relation.id,
    )


def append_text_message(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    conversation_id: str,
    text: str,
    command_origin: str | None,
    actor_id: str | None = None,
) -> TextMessageAppendResult:
    require_conversation_command_allowed(
        CONVERSATION_APPEND_TEXT_MESSAGE_COMMAND,
        command_origin,
        actor_id,
    )

    app_home = resolve_home(home)
    _require_initialized_database(app_home)
    _require_core_conversations_source_contract(plugin_source_roots)
    _require_existing_conversation(app_home, conversation_id)

    (
        message_id,
        content_object_id,
        content_size_bytes,
        conversation_message_relation_id,
        message_content_relation_id,
    ) = _record_text_message_for_conversation(
        app_home=app_home,
        conversation_id=conversation_id,
        text=text,
        actor_id=actor_id,
    )

    return TextMessageAppendResult(
        app_home=app_home,
        command_name=CONVERSATION_APPEND_TEXT_MESSAGE_COMMAND,
        command_origin=command_origin if command_origin is not None else "<missing>",
        content_schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        conversation_id=conversation_id,
        message_id=message_id,
        content_object_id=content_object_id,
        content_size_bytes=content_size_bytes,
        conversation_message_relation_id=conversation_message_relation_id,
        message_content_relation_id=message_content_relation_id,
    )


def require_conversation_command_allowed(
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        CONVERSATION_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except CommandValidationError, CommandPolicyDenied:
        raise ConversationCommandError(
            "conversation command is not allowed from this origin."
        ) from None


def _require_initialized_database(app_home: Path) -> None:
    inspection = inspect_database(database_path(app_home))
    if not inspection.exists or not inspection.reachable or inspection.migration_problem:
        raise ConversationCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )


def _require_existing_conversation(app_home: Path, conversation_id: str) -> None:
    try:
        conversation = read_brane(database_path(app_home), conversation_id)
    except (BraneReadError, BraneValidationError, *DATABASE_OPERATION_ERRORS):
        raise ConversationCommandError("conversation could not be read.") from None

    if conversation is None:
        raise ConversationCommandError("conversation was not found.")
    if conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        raise ConversationCommandError("expected core.conversation.")


def _require_core_conversations_source_contract(plugin_source_roots: Iterable[Path]) -> None:
    discovery = discover_source_plugins(plugin_source_roots)
    if discovery.errors or discovery.conflicts:
        raise ConversationCommandError("core conversations source contract is unavailable.")

    manifests = [record.manifest for record in discovery.records]
    catalog = DeclaredPluginContractCatalog.from_manifests(manifests)
    declaring_plugins = {manifest.id for manifest in manifests}
    brane_types = {
        declaration.contract_name
        for declaration in catalog.declarations_for_kind(PluginContractKind.BRANE_TYPE)
        if declaration.plugin_id == CORE_CONVERSATIONS_PLUGIN_ID
    }
    relation_types = {
        declaration.contract_name
        for declaration in catalog.declarations_for_kind(PluginContractKind.RELATION_TYPE)
        if declaration.plugin_id == CORE_CONVERSATIONS_PLUGIN_ID
    }

    if CORE_CONVERSATIONS_PLUGIN_ID not in declaring_plugins:
        raise ConversationCommandError("core conversations source contract is unavailable.")
    if not {
        CORE_CONVERSATION_BRANE_TYPE,
        CORE_MESSAGE_BRANE_TYPE,
    }.issubset(brane_types):
        raise ConversationCommandError("core conversations source contract is unavailable.")
    if not {
        CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
        CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
    }.issubset(relation_types):
        raise ConversationCommandError("core conversations source contract is unavailable.")


def _record_text_message_for_conversation(
    *,
    app_home: Path,
    conversation_id: str,
    text: str,
    actor_id: str | None,
) -> tuple[str, str, int, str, str]:
    try:
        content_bytes = message_content_bytes_from_text(text)
    except MessageContentValidationError:
        raise ConversationCommandError("message content is invalid.") from None

    object_store = LocalObjectStore(root=app_home / "objects")
    try:
        stored_object = object_store.put(content_bytes)
    except (
        OSError,
        ObjectStoreIntegrityError,
    ):
        raise ConversationCommandError("message content object could not be stored.") from None

    try:
        with closing(connect_database(database_path(app_home))) as connection:
            registry = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=SQLiteRelationStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            with SQLiteUnitOfWork(connection).transaction():
                conversation = registry.get_brane(conversation_id)
                if conversation is None:
                    raise BraneValidationError("conversation was not found.")
                if conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
                    raise BraneValidationError("expected core.conversation.")

                message = registry.create_brane_in_current_transaction(
                    brane_type=CORE_MESSAGE_BRANE_TYPE,
                    actor_id=actor_id,
                )
                conversation_message_relation = registry.create_relation_in_current_transaction(
                    relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
                    participants=(
                        RelationParticipant(
                            role="conversation",
                            target_type=RelationTargetType.BRANE,
                            target_id=conversation.id,
                            position=1,
                        ),
                        RelationParticipant(
                            role="message",
                            target_type=RelationTargetType.BRANE,
                            target_id=message.id,
                            position=2,
                        ),
                    ),
                    actor_id=actor_id,
                )
                message_content_relation = registry.create_relation_in_current_transaction(
                    relation_type=CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
                    participants=(
                        RelationParticipant(
                            role="message",
                            target_type=RelationTargetType.BRANE,
                            target_id=message.id,
                            position=1,
                        ),
                        RelationParticipant(
                            role="content",
                            target_type=RelationTargetType.OBJECT,
                            target_id=stored_object.object_id.value,
                            position=2,
                        ),
                    ),
                    actor_id=actor_id,
                )
    except CONVERSATION_COMMAND_OPERATION_ERRORS:
        raise ConversationCommandError("conversation graph could not be recorded.") from None

    return (
        message.id,
        stored_object.object_id.value,
        stored_object.size_bytes,
        conversation_message_relation.id,
        message_content_relation.id,
    )
