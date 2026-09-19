from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
    inspect_database,
)
from branespace.data_layer.sqlite.substrate.branes.store import (
    BraneReadError,
    SQLiteBraneStore,
    read_brane,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import (
    RelationAdjacencyEntry,
    RelationReadError,
    SQLiteRelationStore,
    read_relation_adjacency_before_window,
    read_relation_adjacency_latest_window,
    read_relation_results_by_types,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
    TransactionError,
)
from branespace.kernel.domain.substrate.branes import (
    Brane,
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.services.branes.service import BraneRegistryService

from ..contracts.dtos import LocalMainConversationResult, LocalMainConversationWindowResult
from ..contracts.identities import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
    CORE_CONVERSATIONS_PLUGIN_ID,
)
from .commands import (
    CONVERSATION_MAIN_ENSURE_COMMAND,
    ConversationCommandError,
    _require_core_conversations_source_contract,
    require_conversation_command_allowed,
)
from .queries import conversation_window_message, validate_cursor, validate_limit

LOCAL_MAIN_WINDOW_LATEST_MODE = "latest"
LOCAL_MAIN_WINDOW_OLDER_BEFORE_MODE = "older_before"
LOCAL_MAIN_DESIGNATION_READ_LIMIT = 101

MAIN_CONVERSATION_OPERATION_ERRORS = (
    BraneValidationError,
    EventValidationError,
    RelationReadError,
    TransactionError,
    *DATABASE_OPERATION_ERRORS,
)


def ensure_local_main_conversation(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    command_origin: str | None,
    actor_id: str | None = None,
) -> LocalMainConversationResult:
    require_conversation_command_allowed(
        CONVERSATION_MAIN_ENSURE_COMMAND,
        command_origin,
        actor_id,
    )
    app_home = resolve_home(home)
    _require_initialized_database(app_home)
    _require_core_conversations_source_contract(
        plugin_source_roots,
        extra_required_relation_types=(CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,),
    )

    try:
        with closing(connect_database(database_path(app_home))) as connection:
            transactions = SQLiteUnitOfWork(connection)
            registry = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=SQLiteRelationStore(connection),
                events=SQLiteEventStore(connection),
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                current = _inspect_local_main_conversation(app_home)
                if current.state != "missing":
                    return _main_result(
                        app_home=app_home,
                        command_name=CONVERSATION_MAIN_ENSURE_COMMAND,
                        command_origin=command_origin,
                        state=current.state,
                        database_error=current.database_error,
                        conversation_id=current.conversation_id,
                        brane_type=current.brane_type,
                        source_event_id=current.source_event_id,
                        created_at=current.created_at,
                        designation_relation_id=current.designation_relation_id,
                        relation_type=current.relation_type,
                        designation_count=current.designation_count,
                        diagnostic=current.diagnostic,
                    )

                conversation = registry.create_brane_in_current_transaction(
                    scope=scope,
                    brane_type=CORE_CONVERSATION_BRANE_TYPE,
                    actor_id=actor_id,
                )
                designation = registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
                    participants=(
                        RelationParticipant(
                            role="scope",
                            target_type=RelationTargetType.PLUGIN,
                            target_id=CORE_CONVERSATIONS_PLUGIN_ID,
                            position=1,
                        ),
                        RelationParticipant(
                            role="conversation",
                            target_type=RelationTargetType.BRANE,
                            target_id=conversation.id,
                            position=2,
                        ),
                    ),
                    actor_id=actor_id,
                )
    except MAIN_CONVERSATION_OPERATION_ERRORS:
        raise ConversationCommandError("local main conversation could not be recorded.") from None

    return _main_result(
        app_home=app_home,
        command_name=CONVERSATION_MAIN_ENSURE_COMMAND,
        command_origin=command_origin,
        state="created",
        database_error=None,
        conversation_id=conversation.id,
        brane_type=conversation.brane_type,
        source_event_id=conversation.source_event_id,
        created_at=conversation.created_at,
        designation_relation_id=designation.id,
        relation_type=designation.relation_type,
        designation_count=1,
        diagnostic=None,
    )


def inspect_local_main_conversation(*, home: Path | None) -> LocalMainConversationResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return _main_result(
            app_home=app_home,
            command_name=None,
            command_origin=None,
            state="database_missing",
            database_error="database missing",
            diagnostic="database missing",
        )
    return _inspect_local_main_conversation(app_home)


def read_local_main_conversation_latest_window(
    *,
    home: Path | None,
    limit: int = 50,
    include_content: bool = False,
) -> LocalMainConversationWindowResult:
    app_home = resolve_home(home)
    normalized_limit = validate_limit(limit)
    main = inspect_local_main_conversation(home=app_home)
    if main.state != "found" or main.conversation_id is None:
        return _empty_window(
            app_home=app_home,
            database_error=main.database_error,
            state=main.state,
            conversation_id=main.conversation_id,
            mode=LOCAL_MAIN_WINDOW_LATEST_MODE,
            limit=normalized_limit,
            before_cursor=None,
            include_content=include_content,
        )

    db_path = database_path(app_home)
    try:
        entries = read_relation_adjacency_latest_window(
            db_path,
            anchor_target_type=RelationTargetType.BRANE.value,
            anchor_target_id=main.conversation_id,
            relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            limit=normalized_limit + 1,
        )
    except RelationReadError as exc:
        return _empty_window(
            app_home=app_home,
            database_error=str(exc),
            state="relation_read_error",
            conversation_id=main.conversation_id,
            mode=LOCAL_MAIN_WINDOW_LATEST_MODE,
            limit=normalized_limit,
            before_cursor=None,
            include_content=include_content,
        )

    return _window_from_descending_entries(
        app_home=app_home,
        db_path=db_path,
        database_error=None,
        state=main.state,
        conversation_id=main.conversation_id,
        mode=LOCAL_MAIN_WINDOW_LATEST_MODE,
        limit=normalized_limit,
        before_cursor=None,
        include_content=include_content,
        entries=entries,
    )


def read_local_main_conversation_older_window(
    *,
    home: Path | None,
    before_cursor: int,
    limit: int = 50,
    include_content: bool = False,
) -> LocalMainConversationWindowResult:
    app_home = resolve_home(home)
    normalized_limit = validate_limit(limit)
    normalized_before_cursor = validate_cursor(before_cursor)
    if normalized_before_cursor is None or normalized_before_cursor == 0:
        raise ValueError("before_cursor must be positive.")

    main = inspect_local_main_conversation(home=app_home)
    if main.state != "found" or main.conversation_id is None:
        return _empty_window(
            app_home=app_home,
            database_error=main.database_error,
            state=main.state,
            conversation_id=main.conversation_id,
            mode=LOCAL_MAIN_WINDOW_OLDER_BEFORE_MODE,
            limit=normalized_limit,
            before_cursor=normalized_before_cursor,
            include_content=include_content,
        )

    db_path = database_path(app_home)
    try:
        entries = read_relation_adjacency_before_window(
            db_path,
            anchor_target_type=RelationTargetType.BRANE.value,
            anchor_target_id=main.conversation_id,
            relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            before_sequence=normalized_before_cursor,
            limit=normalized_limit + 1,
        )
    except RelationReadError as exc:
        return _empty_window(
            app_home=app_home,
            database_error=str(exc),
            state="relation_read_error",
            conversation_id=main.conversation_id,
            mode=LOCAL_MAIN_WINDOW_OLDER_BEFORE_MODE,
            limit=normalized_limit,
            before_cursor=normalized_before_cursor,
            include_content=include_content,
        )

    return _window_from_descending_entries(
        app_home=app_home,
        db_path=db_path,
        database_error=None,
        state=main.state,
        conversation_id=main.conversation_id,
        mode=LOCAL_MAIN_WINDOW_OLDER_BEFORE_MODE,
        limit=normalized_limit,
        before_cursor=normalized_before_cursor,
        include_content=include_content,
        entries=entries,
    )


def _require_initialized_database(app_home: Path) -> None:
    inspection = inspect_database(database_path(app_home))
    if not inspection.exists or not inspection.reachable or inspection.migration_problem:
        raise ConversationCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )


def _inspect_local_main_conversation(app_home: Path) -> LocalMainConversationResult:
    db_path = database_path(app_home)
    try:
        results = read_relation_results_by_types(
            db_path,
            relation_types=(CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,),
            limit=LOCAL_MAIN_DESIGNATION_READ_LIMIT,
        )
    except RelationReadError as exc:
        return _main_result(
            app_home=app_home,
            command_name=None,
            command_origin=None,
            state="relation_read_error",
            database_error=str(exc),
            diagnostic=str(exc),
        )

    if not results:
        return _main_result(
            app_home=app_home,
            command_name=None,
            command_origin=None,
            state="missing",
            database_error=None,
            designation_count=0,
        )

    valid_designations: list[tuple[Relation, Brane]] = []
    for result in results:
        if result.error is not None or result.relation is None:
            return _main_result(
                app_home=app_home,
                command_name=None,
                command_origin=None,
                state="designation_invalid",
                database_error=None,
                designation_relation_id=result.relation_id,
                relation_type=result.relation_type,
                designation_count=len(results),
                diagnostic=result.error or "relation invalid",
            )

        state, brane = _conversation_for_designation(db_path, result.relation)
        if state != "found" or brane is None:
            return _main_result(
                app_home=app_home,
                command_name=None,
                command_origin=None,
                state=state,
                database_error=None if state != "relation_read_error" else "relation read error",
                designation_relation_id=result.relation_id,
                relation_type=result.relation_type,
                designation_count=len(results),
                diagnostic=state,
            )
        valid_designations.append((result.relation, brane))

    if len(valid_designations) > 1:
        return _main_result(
            app_home=app_home,
            command_name=None,
            command_origin=None,
            state="ambiguous_main_conversation",
            database_error=None,
            designation_count=len(valid_designations),
            diagnostic="multiple valid local main conversation designations",
        )

    relation, brane = valid_designations[0]
    return _main_result(
        app_home=app_home,
        command_name=None,
        command_origin=None,
        state="found",
        database_error=None,
        conversation_id=brane.id,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        designation_relation_id=relation.id,
        relation_type=relation.relation_type,
        designation_count=1,
        diagnostic=None,
    )


def _conversation_for_designation(db_path: Path, relation: Relation) -> tuple[str, Brane | None]:
    if len(relation.participants) != 2:
        return ("designation_invalid", None)

    scopes = _participants(
        relation,
        role="scope",
        target_type=RelationTargetType.PLUGIN,
        target_id=CORE_CONVERSATIONS_PLUGIN_ID,
    )
    conversations = _participants(
        relation,
        role="conversation",
        target_type=RelationTargetType.BRANE,
    )
    if len(scopes) != 1 or len(conversations) != 1:
        return ("designation_invalid", None)

    conversation = conversations[0]
    try:
        brane = read_brane(db_path, conversation.target_id)
    except BraneReadError, BraneValidationError:
        return ("designation_invalid", None)

    if brane is None:
        return ("designation_target_missing", None)
    if brane.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        return ("designation_target_wrong_type", None)
    return ("found", brane)


def _participants(
    relation: Relation,
    *,
    role: str,
    target_type: RelationTargetType,
    target_id: str | None = None,
) -> tuple[RelationParticipant, ...]:
    return tuple(
        participant
        for participant in relation.participants
        if (
            participant.role == role
            and participant.target_type is target_type
            and (target_id is None or participant.target_id == target_id)
        )
    )


def _window_from_descending_entries(
    *,
    app_home: Path,
    db_path: Path,
    database_error: str | None,
    state: str,
    conversation_id: str,
    mode: str,
    limit: int,
    before_cursor: int | None,
    include_content: bool,
    entries: Sequence[RelationAdjacencyEntry],
) -> LocalMainConversationWindowResult:
    visible_entries = tuple(entries[:limit])
    chronological_entries = tuple(reversed(visible_entries))
    object_store = LocalObjectStore(root=app_home / "objects")
    messages = tuple(
        conversation_window_message(
            entry,
            db_path=db_path,
            conversation_id=conversation_id,
            object_store=object_store,
            include_content=include_content,
        )
        for entry in chronological_entries
    )
    oldest_cursor = (
        chronological_entries[0].source_event_sequence if chronological_entries else before_cursor
    )
    newest_cursor = (
        chronological_entries[-1].source_event_sequence if chronological_entries else before_cursor
    )
    return LocalMainConversationWindowResult(
        app_home=app_home,
        database_error=database_error,
        state=state,
        conversation_id=conversation_id,
        mode=mode,
        limit=limit,
        before_cursor=before_cursor,
        returned_count=len(messages),
        oldest_cursor=oldest_cursor,
        newest_cursor=newest_cursor,
        has_older=len(entries) > limit,
        include_content=include_content,
        messages=messages,
    )


def _empty_window(
    *,
    app_home: Path,
    database_error: str | None,
    state: str,
    conversation_id: str | None,
    mode: str,
    limit: int,
    before_cursor: int | None,
    include_content: bool,
) -> LocalMainConversationWindowResult:
    return LocalMainConversationWindowResult(
        app_home=app_home,
        database_error=database_error,
        state=state,
        conversation_id=conversation_id,
        mode=mode,
        limit=limit,
        before_cursor=before_cursor,
        returned_count=0,
        oldest_cursor=before_cursor,
        newest_cursor=before_cursor,
        has_older=False,
        include_content=include_content,
        messages=(),
    )


def _main_result(
    *,
    app_home: Path,
    command_name: str | None,
    command_origin: str | None,
    state: str,
    database_error: str | None = None,
    conversation_id: str | None = None,
    brane_type: str | None = None,
    source_event_id: str | None = None,
    created_at: str | None = None,
    designation_relation_id: str | None = None,
    relation_type: str | None = None,
    designation_count: int = 0,
    diagnostic: str | None = None,
) -> LocalMainConversationResult:
    return LocalMainConversationResult(
        app_home=app_home,
        command_name=command_name,
        command_origin=command_origin,
        state=state,
        database_error=database_error,
        conversation_id=conversation_id,
        brane_type=brane_type,
        source_event_id=source_event_id,
        created_at=created_at,
        designation_relation_id=designation_relation_id,
        relation_type=relation_type,
        designation_count=designation_count,
        diagnostic=diagnostic,
    )
