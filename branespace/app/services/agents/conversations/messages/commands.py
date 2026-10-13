from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.identity import (
    LocalIdentityUnavailable,
    ResourceAuthorityError,
)
from branespace.kernel.domain.substrate.branes import (
    BraneValidationError,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    MessageContentValidationError,
    message_content_bytes_from_text,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionError,
    TransactionRollbackOutcomeUnknownError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.extensions.plugins.contract_catalog import (
    DeclaredPluginContractCatalog,
    PluginContractKind,
)

from ..contracts.dtos import TextMessageAppendResult, TextMessageCreationResult
from ..contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATIONS_PLUGIN_ID,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from .message_graph import (
    MessageGraphWriteError,
    _record_message_graph_in_current_transaction,
    store_text_blocks_content,
)
from .storage import create_owned_conversation, registry_for, require_owned_conversation

CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND = "kernel.conversations.create_text_message"
CONVERSATION_APPEND_TEXT_MESSAGE_COMMAND = "kernel.conversations.append_text_message"
CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND = (
    "kernel.conversations.append_capability_result_message"
)
CONVERSATION_RECORD_MODEL_CAPABILITY_REQUEST_COMMAND = (
    "kernel.conversations.record_model_capability_request"
)
CONVERSATION_MODEL_TURN_COMMAND = "kernel.conversations.model_turn"
CONVERSATION_CONTEXT_MODEL_TURN_COMMAND = "kernel.conversations.context_model_turn"
CONVERSATION_MAIN_ENSURE_COMMAND = "kernel.conversations.main.ensure"
CONVERSATION_CONTEXT_PREVIEW_COMMAND = "kernel.conversations.context.preview"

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
        CommandDescriptor(
            name=CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=CONVERSATION_RECORD_MODEL_CAPABILITY_REQUEST_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=CONVERSATION_MODEL_TURN_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=CONVERSATION_CONTEXT_MODEL_TURN_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=CONVERSATION_MAIN_ENSURE_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
        CommandDescriptor(
            name=CONVERSATION_CONTEXT_PREVIEW_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)

CONVERSATION_COMMAND_OPERATION_ERRORS = (
    BraneValidationError,
    EventValidationError,
    TransactionError,
    OSError,
    CoreStorageUnavailable,
)


class ConversationCommandError(RuntimeError):
    """Raised when a trusted local conversation command cannot be applied."""


def create_text_message(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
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
        message_content_bytes_from_text(text)
    except MessageContentValidationError:
        raise ConversationCommandError("message content is invalid.") from None

    app_home = resolve_home(home)
    _require_core_conversations_source_contract(plugin_source_roots)

    try:
        with storage_provider.session() as session, session.transaction() as scope:
            conversation = create_owned_conversation(session, scope, actor_id=actor_id)
            stored_object = store_text_blocks_content(app_home, (text,))
            record = _record_message_graph_in_current_transaction(
                registry=registry_for(session),
                scope=scope,
                conversation_id=conversation.id,
                content_object_id=stored_object.object_id.value,
                content_size_bytes=stored_object.size_bytes,
                actor_id=actor_id,
            )
    except TransactionCommitOutcomeUnknownError, TransactionRollbackOutcomeUnknownError:
        raise ConversationCommandError(
            "Conversation change is unconfirmed; inspect before retrying."
        ) from None
    except (
        ConversationStorageError,
        LocalIdentityUnavailable,
        ResourceAuthorityError,
        MessageGraphWriteError,
        BraneValidationError,
        EventValidationError,
        TransactionError,
    ):
        raise ConversationCommandError("Conversation graph could not be recorded.") from None

    return TextMessageCreationResult(
        app_home=app_home,
        command_name=CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND,
        command_origin=command_origin if command_origin is not None else "<missing>",
        content_schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        conversation_id=conversation.id,
        message_id=record.message_id,
        content_object_id=stored_object.object_id.value,
        content_size_bytes=stored_object.size_bytes,
        conversation_message_relation_id=record.conversation_message_relation_id,
        message_content_relation_id=record.message_content_relation_id,
    )


def append_text_message(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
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
    _require_core_conversations_source_contract(plugin_source_roots)

    (
        message_id,
        content_object_id,
        content_size_bytes,
        conversation_message_relation_id,
        message_content_relation_id,
    ) = _record_text_message_for_conversation(
        app_home=app_home,
        storage_provider=storage_provider,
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
) -> str:
    if (
        not isinstance(command_origin, str)
        or not command_origin
        or command_origin != command_origin.strip()
    ):
        raise ConversationCommandError("conversation command is not allowed from this origin.")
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
    return command_origin


def _require_core_conversations_source_contract(
    plugin_source_roots: Iterable[Path],
    *,
    extra_required_relation_types: Iterable[str] = (),
) -> None:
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
    required_relation_types = {
        CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
        CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
        *tuple(extra_required_relation_types),
    }
    if not required_relation_types.issubset(relation_types):
        raise ConversationCommandError("core conversations source contract is unavailable.")


def _record_text_message_for_conversation(
    *,
    app_home: Path,
    storage_provider: ConversationStorageProvider,
    conversation_id: str,
    text: str,
    actor_id: str | None,
) -> tuple[str, str, int, str, str]:
    try:
        with storage_provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            require_owned_conversation(session, conversation_id)
            stored_object = store_text_blocks_content(app_home, (text,))
            record = _record_message_graph_in_current_transaction(
                registry=registry_for(session),
                scope=scope,
                conversation_id=conversation_id,
                content_object_id=stored_object.object_id.value,
                content_size_bytes=stored_object.size_bytes,
                actor_id=actor_id,
            )
    except TransactionCommitOutcomeUnknownError, TransactionRollbackOutcomeUnknownError:
        raise ConversationCommandError(
            "Conversation change is unconfirmed; inspect before retrying."
        ) from None
    except (
        ConversationStorageError,
        LocalIdentityUnavailable,
        ResourceAuthorityError,
        MessageGraphWriteError,
        BraneValidationError,
        EventValidationError,
        TransactionError,
    ):
        raise ConversationCommandError("Conversation graph could not be recorded.") from None
    return (
        record.message_id,
        record.content_object_id,
        record.content_size_bytes,
        record.conversation_message_relation_id,
        record.message_content_relation_id,
    )
