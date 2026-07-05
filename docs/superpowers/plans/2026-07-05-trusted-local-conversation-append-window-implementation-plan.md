# Trusted Local Conversation Append Window Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-091 by adding trusted local append-to-existing-conversation and bounded cursor-window reads over a generic relation-adjacency projection.

**Architecture:** Durable truth remains events, branes, relations, relation participants, and object-store objects. A new SQLite-only generic relation-adjacency projection is maintained from relation creation and used by app-service conversation window queries. Conversation append/window behavior stays trusted local CLI/app-service only, with no HTTP, Web Shell, model invocation, memory, search, or transcript table semantics.

**Tech Stack:** Python, SQLite migrations and stores under `branespace/data_layer/sqlite`, transport-neutral app services under `branespace/app/services/conversations`, CLI wiring in `branespace/app/cli/main.py`, `unittest`, Ruff.

---

## Scope Check

This plan intentionally implements only ADR-091:

- append a text message to an existing `core.conversation`;
- maintain a generic relation-adjacency projection;
- fetch bounded message windows for one conversation by event-sequence cursor;
- default to metadata-only reads and reveal text only with explicit trusted local authority.

It does not implement model turns, assistant messages, HTTP/Web Shell reads,
authorship branes, message deletion, compaction, timeline ordering, main or
infinite conversations, memory, search, or embeddings.

## File Structure

Create:

- `branespace/data_layer/sqlite/migrations/0008_relation_adjacency.sql`
  Owns the derived generic relation-adjacency projection table and indexes.
- `tests/test_relation_adjacency.py`
  Focused tests for projection maintenance, cursor reads, and query plan shape.

Modify:

- `branespace/data_layer/sqlite/relations/store.py`
  Maintains relation-adjacency rows when relations are created and exposes a
  bounded read helper.
- `tests/test_database.py`
  Verifies the new migration/table is part of initialized schema.
- `branespace/app/services/conversations/dtos.py`
  Adds append and window result DTOs.
- `branespace/app/services/conversations/commands.py`
  Adds append-to-existing-conversation command and shared message-graph helper.
- `branespace/app/services/conversations/queries.py`
  Adds bounded conversation message window query over relation adjacency.
- `branespace/app/services/conversations/__init__.py`
  Exports the new app-service functions and DTOs.
- `branespace/app/cli/main.py`
  Adds trusted local CLI commands and JSON output for append/window.
- `tests/test_conversation_commands.py`
  Covers append command behavior and failure ordering.
- `tests/test_conversation_queries.py`
  Covers cursor windows, metadata-only reads, explicit content reveal, and
  read-only behavior.
- `tests/test_cli.py`
  Covers append/window CLI behavior and sanitized parse errors.
- `tests/test_architecture.py`
  Updates architecture guards for new trusted local conversation CLI functions
  and prevents conversation-specific transcript shortcuts.

## Task 1: Generic Relation-Adjacency Projection

**Files:**

- Create: `branespace/data_layer/sqlite/migrations/0008_relation_adjacency.sql`
- Create: `tests/test_relation_adjacency.py`
- Modify: `branespace/data_layer/sqlite/relations/store.py`
- Modify: `tests/test_database.py`

- [ ] **Step 1: Write the failing schema test**

In `tests/test_database.py`, update
`DatabaseInitializationTests.test_initialize_database_creates_kernel_schema`
so the expected table set includes `relation_adjacency`.

Add this focused test near `test_relation_schema_supports_weighted_versioned_generic_targets`:

```python
    def test_relation_adjacency_schema_supports_cursor_windows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            initialize_database(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                columns = {
                    row["name"]: row
                    for row in connection.execute(
                        "PRAGMA table_info(relation_adjacency)"
                    ).fetchall()
                }
                indexes = {
                    row["name"]
                    for row in connection.execute(
                        "PRAGMA index_list(relation_adjacency)"
                    ).fetchall()
                }

        self.assertIn("anchor_target_type", columns)
        self.assertIn("anchor_target_id", columns)
        self.assertIn("relation_type", columns)
        self.assertIn("source_event_sequence", columns)
        self.assertIn("relation_id", columns)
        self.assertIn("peer_role", columns)
        self.assertIn("peer_target_type", columns)
        self.assertIn("peer_target_id", columns)
        self.assertIn("relation_adjacency_anchor_cursor_idx", indexes)
```

- [ ] **Step 2: Write the failing projection tests**

Create `tests/test_relation_adjacency.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import (
    SQLiteRelationStore,
    read_relation_adjacency_window,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.branes import RelationParticipant, RelationTargetType
from branespace.kernel.services.branes.service import BraneRegistryService


class RelationAdjacencyTests(unittest.TestCase):
    def test_relation_creation_projects_bidirectional_adjacency_rows(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_conversation_message_relation(app_home)

            conversation_entries = read_relation_adjacency_window(
                database_path(app_home),
                anchor_target_type="brane",
                anchor_target_id=created["conversation_id"],
                relation_type="core.conversation.has_message",
                after_sequence=0,
                limit=10,
            )
            message_entries = read_relation_adjacency_window(
                database_path(app_home),
                anchor_target_type="brane",
                anchor_target_id=created["message_id"],
                relation_type="core.conversation.has_message",
                after_sequence=0,
                limit=10,
            )

        self.assertEqual(len(conversation_entries), 1)
        self.assertEqual(conversation_entries[0].peer_role, "message")
        self.assertEqual(conversation_entries[0].peer_target_id, created["message_id"])
        self.assertEqual(conversation_entries[0].relation_id, created["relation_id"])
        self.assertGreater(conversation_entries[0].source_event_sequence, 0)
        self.assertEqual(len(message_entries), 1)
        self.assertEqual(message_entries[0].peer_role, "conversation")
        self.assertEqual(message_entries[0].peer_target_id, created["conversation_id"])

    def test_relation_adjacency_window_uses_strict_after_cursor_and_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            first = create_conversation_message_relation(app_home)
            second = create_conversation_message_relation(
                app_home,
                conversation_id=first["conversation_id"],
            )
            first_page = read_relation_adjacency_window(
                database_path(app_home),
                anchor_target_type="brane",
                anchor_target_id=first["conversation_id"],
                relation_type="core.conversation.has_message",
                after_sequence=0,
                limit=1,
            )
            second_page = read_relation_adjacency_window(
                database_path(app_home),
                anchor_target_type="brane",
                anchor_target_id=first["conversation_id"],
                relation_type="core.conversation.has_message",
                after_sequence=first_page[0].source_event_sequence,
                limit=10,
            )

        self.assertEqual([entry.peer_target_id for entry in first_page], [first["message_id"]])
        self.assertEqual([entry.peer_target_id for entry in second_page], [second["message_id"]])

    def test_relation_adjacency_window_query_uses_anchor_cursor_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_conversation_message_relation(app_home)

            with closing(connect_database(database_path(app_home))) as connection:
                plan = "\n".join(
                    row["detail"]
                    for row in connection.execute(
                        """
                        EXPLAIN QUERY PLAN
                        SELECT anchor_target_type, anchor_target_id, relation_type,
                               source_event_sequence, relation_id, peer_role,
                               peer_target_type, peer_target_id, relation_created_at,
                               source_event_id
                        FROM relation_adjacency
                        WHERE anchor_target_type = ?
                          AND anchor_target_id = ?
                          AND relation_type = ?
                          AND source_event_sequence > ?
                        ORDER BY source_event_sequence, relation_id
                        LIMIT ?
                        """,
                        (
                            "brane",
                            created["conversation_id"],
                            "core.conversation.has_message",
                            0,
                            50,
                        ),
                    ).fetchall()
                )

        self.assertIn("relation_adjacency_anchor_cursor_idx", plan)


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_database(app_home)
    return app_home


def create_conversation_message_relation(
    app_home: Path,
    *,
    conversation_id: str | None = None,
) -> dict[str, str]:
    with closing(connect_database(database_path(app_home))) as connection:
        registry = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        with SQLiteUnitOfWork(connection).transaction():
            if conversation_id is None:
                conversation = registry.create_brane_in_current_transaction(
                    brane_type="core.conversation",
                    actor_id=None,
                )
                conversation_id = conversation.id
            message = registry.create_brane_in_current_transaction(
                brane_type="core.message",
                actor_id=None,
            )
            relation = registry.create_relation_in_current_transaction(
                relation_type="core.conversation.has_message",
                participants=(
                    RelationParticipant(
                        role="conversation",
                        target_type=RelationTargetType.BRANE,
                        target_id=conversation_id,
                        position=1,
                    ),
                    RelationParticipant(
                        role="message",
                        target_type=RelationTargetType.BRANE,
                        target_id=message.id,
                        position=2,
                    ),
                ),
                actor_id=None,
            )
    return {
        "conversation_id": conversation_id,
        "message_id": message.id,
        "relation_id": relation.id,
    }
```

- [ ] **Step 3: Run the failing tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_database.DatabaseInitializationTests.test_relation_adjacency_schema_supports_cursor_windows \
  tests.test_relation_adjacency -v
```

Expected: failure because `relation_adjacency` and
`read_relation_adjacency_window` do not exist.

- [ ] **Step 4: Add the migration**

Create `branespace/data_layer/sqlite/migrations/0008_relation_adjacency.sql`:

```sql
CREATE TABLE relation_adjacency (
    anchor_target_type TEXT NOT NULL CHECK (
        anchor_target_type IN (
            'brane',
            'event',
            'job',
            'run',
            'move',
            'object',
            'plugin',
            'capability',
            'policy',
            'device'
        )
    ),
    anchor_target_id TEXT NOT NULL CHECK (
        length(trim(anchor_target_id)) > 0
        AND anchor_target_id = trim(anchor_target_id)
    ),
    relation_type TEXT NOT NULL CHECK (
        length(trim(relation_type)) > 0
        AND relation_type = trim(relation_type)
    ),
    source_event_sequence INTEGER NOT NULL CHECK (source_event_sequence > 0),
    relation_id TEXT NOT NULL CHECK (
        length(trim(relation_id)) > 0
        AND relation_id = trim(relation_id)
    ),
    peer_role TEXT NOT NULL CHECK (
        length(trim(peer_role)) > 0
        AND peer_role = trim(peer_role)
    ),
    peer_target_type TEXT NOT NULL CHECK (
        peer_target_type IN (
            'brane',
            'event',
            'job',
            'run',
            'move',
            'object',
            'plugin',
            'capability',
            'policy',
            'device'
        )
    ),
    peer_target_id TEXT NOT NULL CHECK (
        length(trim(peer_target_id)) > 0
        AND peer_target_id = trim(peer_target_id)
    ),
    relation_created_at TEXT NOT NULL CHECK (
        length(trim(relation_created_at)) > 0
        AND relation_created_at = trim(relation_created_at)
    ),
    source_event_id TEXT NOT NULL CHECK (
        length(trim(source_event_id)) > 0
        AND source_event_id = trim(source_event_id)
    ),
    PRIMARY KEY (
        anchor_target_type,
        anchor_target_id,
        relation_type,
        source_event_sequence,
        relation_id,
        peer_role,
        peer_target_type,
        peer_target_id
    ),
    FOREIGN KEY (relation_id) REFERENCES relations(id) ON DELETE CASCADE,
    FOREIGN KEY (source_event_id) REFERENCES events(id)
);

CREATE INDEX relation_adjacency_anchor_cursor_idx
ON relation_adjacency (
    anchor_target_type,
    anchor_target_id,
    relation_type,
    source_event_sequence,
    relation_id
);
```

- [ ] **Step 5: Implement projection maintenance and reads**

In `branespace/data_layer/sqlite/relations/store.py`, add:

```python
from dataclasses import dataclass


@dataclass(frozen=True)
class RelationAdjacencyEntry:
    anchor_target_type: str
    anchor_target_id: str
    relation_type: str
    source_event_sequence: int
    relation_id: str
    peer_role: str
    peer_target_type: str
    peer_target_id: str
    relation_created_at: str
    source_event_id: str
```

After the relation and participant rows are inserted in
`SQLiteRelationStore.create_relation`, call:

```python
            project_relation_adjacency(
                self._connection,
                relation_id=normalized_relation_id,
                relation_type=normalized_relation_type,
                participants=normalized_participants,
                source_event_id=normalized_source_event_id,
            )
```

Add helpers in the same file:

```python
def project_relation_adjacency(
    connection: sqlite3.Connection,
    *,
    relation_id: str,
    relation_type: str,
    participants: Sequence[RelationParticipant],
    source_event_id: str,
) -> None:
    relation_row = connection.execute(
        """
        SELECT created_at
        FROM relations
        WHERE id = ?
        """,
        (relation_id,),
    ).fetchone()
    event_row = connection.execute(
        """
        SELECT sequence
        FROM events
        WHERE id = ?
        """,
        (source_event_id,),
    ).fetchone()
    if relation_row is None or event_row is None:
        raise BraneValidationError("relation adjacency could not be projected.")

    rows = []
    for anchor in participants:
        for peer in participants:
            if anchor is peer:
                continue
            rows.append(
                (
                    anchor.target_type.value,
                    anchor.target_id,
                    relation_type,
                    event_row["sequence"],
                    relation_id,
                    peer.role,
                    peer.target_type.value,
                    peer.target_id,
                    relation_row["created_at"],
                    source_event_id,
                )
            )

    connection.executemany(
        """
        INSERT INTO relation_adjacency (
            anchor_target_type,
            anchor_target_id,
            relation_type,
            source_event_sequence,
            relation_id,
            peer_role,
            peer_target_type,
            peer_target_id,
            relation_created_at,
            source_event_id
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
```

Add the read helper:

```python
def read_relation_adjacency_window(
    path: Path,
    *,
    anchor_target_type: str,
    anchor_target_id: str,
    relation_type: str,
    after_sequence: int,
    limit: int,
) -> tuple[RelationAdjacencyEntry, ...]:
    if isinstance(after_sequence, bool) or not isinstance(after_sequence, int):
        raise RelationReadError("after_sequence must be an integer.")
    if after_sequence < 0:
        raise RelationReadError("after_sequence must not be negative.")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise RelationReadError("limit must be positive.")
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT anchor_target_type, anchor_target_id, relation_type,
                       source_event_sequence, relation_id, peer_role,
                       peer_target_type, peer_target_id, relation_created_at,
                       source_event_id
                FROM relation_adjacency
                WHERE anchor_target_type = ?
                  AND anchor_target_id = ?
                  AND relation_type = ?
                  AND source_event_sequence > ?
                ORDER BY source_event_sequence, relation_id
                LIMIT ?
                """,
                (
                    anchor_target_type,
                    anchor_target_id,
                    relation_type,
                    after_sequence,
                    limit,
                ),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RelationReadError(str(exc)) from exc
    return tuple(relation_adjacency_entry_from_row(row) for row in rows)


def relation_adjacency_entry_from_row(row: sqlite3.Row) -> RelationAdjacencyEntry:
    return RelationAdjacencyEntry(
        anchor_target_type=row["anchor_target_type"],
        anchor_target_id=row["anchor_target_id"],
        relation_type=row["relation_type"],
        source_event_sequence=row["source_event_sequence"],
        relation_id=row["relation_id"],
        peer_role=row["peer_role"],
        peer_target_type=row["peer_target_type"],
        peer_target_id=row["peer_target_id"],
        relation_created_at=row["relation_created_at"],
        source_event_id=row["source_event_id"],
    )
```

- [ ] **Step 6: Run task verification**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_database.DatabaseInitializationTests.test_initialize_database_creates_kernel_schema \
  tests.test_database.DatabaseInitializationTests.test_relation_adjacency_schema_supports_cursor_windows \
  tests.test_relation_adjacency -v
.venv/bin/python -m ruff check branespace/data_layer/sqlite/relations/store.py tests/test_relation_adjacency.py tests/test_database.py
.venv/bin/python -m ruff format --check branespace/data_layer/sqlite/relations/store.py tests/test_relation_adjacency.py tests/test_database.py
git diff --check
```

Expected: all commands pass.

- [ ] **Step 7: Commit Task 1**

Run:

```bash
git add branespace/data_layer/sqlite/migrations/0008_relation_adjacency.sql \
  branespace/data_layer/sqlite/relations/store.py \
  tests/test_database.py \
  tests/test_relation_adjacency.py
git commit -m "Add relation adjacency projection"
```

## Task 2: Trusted Local Append-To-Conversation Service

**Files:**

- Modify: `branespace/app/services/conversations/commands.py`
- Modify: `branespace/app/services/conversations/dtos.py`
- Modify: `branespace/app/services/conversations/__init__.py`
- Modify: `tests/test_conversation_commands.py`

- [ ] **Step 1: Write failing append command tests**

In `tests/test_conversation_commands.py`, import `append_text_message`:

```python
from branespace.app.services.conversations import (
    ConversationCommandError,
    append_text_message,
    create_text_message,
)
```

Add tests:

```python
    def test_append_text_message_adds_message_to_existing_conversation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="first message",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            appended = append_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                conversation_id=created.conversation_id,
                text="second message",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            branes = read_branes(database_path(app_home), limit=10)
            conversation_relations = read_relations_for_target(
                database_path(app_home),
                target_type="brane",
                target_id=created.conversation_id,
                limit=10,
            )

        self.assertEqual(appended.command_name, "kernel.conversations.append_text_message")
        self.assertEqual(appended.conversation_id, created.conversation_id)
        self.assertNotEqual(appended.message_id, created.message_id)
        self.assertEqual(
            [brane.brane_type for brane in branes].count("core.conversation"),
            1,
        )
        self.assertEqual(
            [relation.relation_type for relation in conversation_relations],
            [
                "core.conversation.has_message",
                "core.conversation.has_message",
            ],
        )
        self.assertNotIn("second message", str(appended))

    def test_append_text_message_rejects_missing_conversation_before_object_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "conversation was not found.",
            ):
                append_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    conversation_id="missing-conversation",
                    text="must not be stored",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            object_files = tuple((app_home / "objects").rglob("*"))

        self.assertEqual([path for path in object_files if path.is_file()], [])

    def test_append_text_message_rejects_wrong_brane_type_before_object_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="first message",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            with self.assertRaisesRegex(
                ConversationCommandError,
                "expected core.conversation.",
            ):
                append_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    conversation_id=created.message_id,
                    text="must not be stored",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            object_files = tuple((app_home / "objects").rglob("*"))

        stored_files = [path for path in object_files if path.is_file()]
        self.assertEqual(len(stored_files), 1)
```

- [ ] **Step 2: Run failing append tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_conversation_commands.ConversationCommandTests.test_append_text_message_adds_message_to_existing_conversation \
  tests.test_conversation_commands.ConversationCommandTests.test_append_text_message_rejects_missing_conversation_before_object_write \
  tests.test_conversation_commands.ConversationCommandTests.test_append_text_message_rejects_wrong_brane_type_before_object_write -v
```

Expected: import or attribute failure because `append_text_message` does not
exist.

- [ ] **Step 3: Add append DTO**

In `branespace/app/services/conversations/dtos.py`, add:

```python
@dataclass(frozen=True)
class TextMessageAppendResult:
    app_home: Path
    command_name: str
    command_origin: str
    content_schema_id: str
    conversation_id: str
    message_id: str
    content_object_id: str
    content_size_bytes: int
    conversation_message_relation_id: str
    message_content_relation_id: str
```

- [ ] **Step 4: Implement append service with shared graph helper**

In `branespace/app/services/conversations/commands.py`, add imports:

```python
from branespace.data_layer.sqlite.branes.store import read_brane
```

Add command constant and policy descriptor:

```python
CONVERSATION_APPEND_TEXT_MESSAGE_COMMAND = "kernel.conversations.append_text_message"
```

Add a second `CommandDescriptor` for
`CONVERSATION_APPEND_TEXT_MESSAGE_COMMAND` to `CONVERSATION_COMMAND_POLICY`.

Add:

```python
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
    recorded = _record_text_message_for_conversation(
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
        message_id=recorded["message_id"],
        content_object_id=recorded["content_object_id"],
        content_size_bytes=recorded["content_size_bytes"],
        conversation_message_relation_id=recorded["conversation_message_relation_id"],
        message_content_relation_id=recorded["message_content_relation_id"],
    )
```

Add:

```python
def _require_existing_conversation(app_home: Path, conversation_id: str) -> None:
    try:
        brane = read_brane(database_path(app_home), conversation_id)
    except Exception:
        raise ConversationCommandError("conversation could not be read.") from None
    if brane is None:
        raise ConversationCommandError("conversation was not found.")
    if brane.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        raise ConversationCommandError(f"expected {CORE_CONVERSATION_BRANE_TYPE}.")
```

Refactor the graph-write part of `create_text_message` into:

```python
def _record_text_message_for_conversation(
    *,
    app_home: Path,
    conversation_id: str,
    text: str,
    actor_id: str | None,
) -> dict[str, str | int]:
    try:
        content_bytes = message_content_bytes_from_text(text)
    except MessageContentValidationError:
        raise ConversationCommandError("message content is invalid.") from None

    object_store = LocalObjectStore(root=app_home / "objects")
    try:
        stored_object = object_store.put(content_bytes)
    except (OSError, ObjectStoreIntegrityError):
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
                    raise BraneValidationError("conversation not found.")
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

    return {
        "message_id": message.id,
        "content_object_id": stored_object.object_id.value,
        "content_size_bytes": stored_object.size_bytes,
        "conversation_message_relation_id": conversation_message_relation.id,
        "message_content_relation_id": message_content_relation.id,
    }
```

Do not refactor `create_text_message` in this task. It may continue using its
current inline graph creation path. Duplication between the existing create
path and the new append helper is acceptable in this slice because it keeps
the append behavior isolated and prevents accidental regression of the
already-accepted create command.

- [ ] **Step 5: Export append service**

In `branespace/app/services/conversations/__init__.py`, export:

```python
    TextMessageAppendResult,
    append_text_message,
```

- [ ] **Step 6: Run task verification**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_commands -v
.venv/bin/python -m ruff check branespace/app/services/conversations tests/test_conversation_commands.py
.venv/bin/python -m ruff format --check branespace/app/services/conversations tests/test_conversation_commands.py
git diff --check
```

Expected: all commands pass.

- [ ] **Step 7: Commit Task 2**

Run:

```bash
git add branespace/app/services/conversations tests/test_conversation_commands.py
git commit -m "Add trusted conversation append service"
```

## Task 3: Bounded Conversation Window Query

**Files:**

- Modify: `branespace/app/services/conversations/dtos.py`
- Modify: `branespace/app/services/conversations/queries.py`
- Modify: `branespace/app/services/conversations/__init__.py`
- Modify: `tests/test_conversation_queries.py`

- [ ] **Step 1: Write failing window query tests**

In `tests/test_conversation_queries.py`, import:

```python
from branespace.app.services.conversations import (
    append_text_message,
    inspect_conversation,
    inspect_message,
    list_conversations,
    window_conversation_messages,
)
```

Add:

```python
    def test_window_conversation_messages_pages_by_strict_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="message 1",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            second = append_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                conversation_id=created.conversation_id,
                text="message 2",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            third = append_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                conversation_id=created.conversation_id,
                text="message 3",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            first_page = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=2,
                after_cursor=None,
                include_content=False,
            )
            second_page = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=2,
                after_cursor=first_page.next_cursor,
                include_content=False,
            )

        self.assertEqual(
            [entry.message_id for entry in first_page.messages],
            [created.message_id, second.message_id],
        )
        self.assertTrue(first_page.has_more)
        self.assertEqual([entry.message_id for entry in second_page.messages], [third.message_id])
        self.assertFalse(second_page.has_more)
        self.assertNotIn("message 1", str(first_page))
        self.assertNotIn("message 2", str(first_page))
        self.assertNotIn("message 3", str(second_page))

    def test_window_conversation_messages_reveals_content_only_when_requested(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="visible by explicit reveal",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            metadata_only = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                include_content=False,
            )
            revealed = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                include_content=True,
            )

        self.assertEqual(metadata_only.messages[0].content_objects[0].text_blocks, ())
        self.assertEqual(
            revealed.messages[0].content_objects[0].text_blocks,
            ("visible by explicit reveal",),
        )
```

Add validation tests:

```python
    def test_window_conversation_messages_rejects_invalid_limit_and_cursor(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="window text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            with self.assertRaisesRegex(ValueError, "limit must be positive."):
                window_conversation_messages(
                    home=app_home,
                    conversation_id=created.conversation_id,
                    limit=0,
                )
            with self.assertRaisesRegex(ValueError, "after_cursor must not be negative."):
                window_conversation_messages(
                    home=app_home,
                    conversation_id=created.conversation_id,
                    after_cursor=-1,
                )
```

- [ ] **Step 2: Run failing window tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_conversation_queries.ConversationQueryTests.test_window_conversation_messages_pages_by_strict_cursor \
  tests.test_conversation_queries.ConversationQueryTests.test_window_conversation_messages_reveals_content_only_when_requested \
  tests.test_conversation_queries.ConversationQueryTests.test_window_conversation_messages_rejects_invalid_limit_and_cursor -v
```

Expected: import or attribute failure because `window_conversation_messages`
does not exist.

- [ ] **Step 3: Add window DTOs**

In `branespace/app/services/conversations/dtos.py`, add:

```python
@dataclass(frozen=True)
class ConversationWindowMessageResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    source_event_sequence: int
    message_id: str | None
    relation_error: str | None
    content_object_count: int
    content_objects: tuple[MessageContentObjectResult, ...]


@dataclass(frozen=True)
class ConversationMessageWindowResult:
    app_home: Path
    database_error: str | None
    conversation_id: str
    found: bool
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    type_error: str | None
    limit: int
    after_cursor: int | None
    returned_count: int
    next_cursor: int | None
    has_more: bool
    include_content: bool
    messages: tuple[ConversationWindowMessageResult, ...]
```

- [ ] **Step 4: Implement window query**

In `branespace/app/services/conversations/queries.py`, import:

```python
from branespace.data_layer.sqlite.relations.store import (
    RelationAdjacencyEntry,
    RelationReadError,
    read_relation_adjacency_window,
    read_relations_for_target,
)
```

Add:

```python
DEFAULT_CONVERSATION_WINDOW_LIMIT = 50
MAX_CONVERSATION_WINDOW_LIMIT = 100
```

Add validators:

```python
def validate_cursor(value: int | None) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("after_cursor must be an integer.")
    if value < 0:
        raise ValueError("after_cursor must not be negative.")
    return value
```

Add the query:

```python
def window_conversation_messages(
    *,
    home: Path | None,
    conversation_id: str,
    limit: int = DEFAULT_CONVERSATION_WINDOW_LIMIT,
    after_cursor: int | None = None,
    include_content: bool = False,
) -> ConversationMessageWindowResult:
    app_home = resolve_home(home)
    normalized_conversation_id = require_non_empty("conversation_id", conversation_id)
    normalized_limit = validate_limit(limit)
    normalized_cursor = validate_cursor(after_cursor)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return empty_conversation_window(
            app_home=app_home,
            conversation_id=normalized_conversation_id,
            limit=normalized_limit,
            after_cursor=normalized_cursor,
            include_content=include_content,
            database_error="database missing",
        )
    brane = read_brane(db_path, normalized_conversation_id)
    if brane is None:
        return empty_conversation_window(
            app_home=app_home,
            conversation_id=normalized_conversation_id,
            limit=normalized_limit,
            after_cursor=normalized_cursor,
            include_content=include_content,
            database_error=None,
        )
    if brane.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        return conversation_window_type_mismatch(
            app_home,
            brane,
            limit=normalized_limit,
            after_cursor=normalized_cursor,
            include_content=include_content,
        )

    entries = read_relation_adjacency_window(
        db_path,
        anchor_target_type=RelationTargetType.BRANE.value,
        anchor_target_id=normalized_conversation_id,
        relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
        after_sequence=normalized_cursor or 0,
        limit=normalized_limit + 1,
    )
    visible_entries = entries[:normalized_limit]
    messages = tuple(
        conversation_window_message(
            db_path=db_path,
            entry=entry,
            app_home=app_home,
            include_content=include_content,
        )
        for entry in visible_entries
    )
    next_cursor = messages[-1].source_event_sequence if messages else normalized_cursor
    return ConversationMessageWindowResult(
        app_home=app_home,
        database_error=None,
        conversation_id=normalized_conversation_id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=None,
        limit=normalized_limit,
        after_cursor=normalized_cursor,
        returned_count=len(messages),
        next_cursor=next_cursor,
        has_more=len(entries) > normalized_limit,
        include_content=include_content,
        messages=messages,
    )
```

Use the existing `message_content_object` helper for content objects. For each
window entry, read content relations for that message id with the existing
bounded relation helper. Metadata-only calls must still call only
`object_store.inspect`, not `object_store.get`.

- [ ] **Step 5: Export window query**

In `branespace/app/services/conversations/__init__.py`, export:

```python
    ConversationMessageWindowResult,
    ConversationWindowMessageResult,
    window_conversation_messages,
```

- [ ] **Step 6: Run task verification**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_queries -v
.venv/bin/python -m ruff check branespace/app/services/conversations tests/test_conversation_queries.py
.venv/bin/python -m ruff format --check branespace/app/services/conversations tests/test_conversation_queries.py
git diff --check
```

Expected: all commands pass.

- [ ] **Step 7: Commit Task 3**

Run:

```bash
git add branespace/app/services/conversations tests/test_conversation_queries.py
git commit -m "Add conversation message window query"
```

## Task 4: Trusted Local CLI For Append And Window

**Files:**

- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI tests**

In `tests/test_cli.py`, add tests matching the local style for existing
conversation commands:

```python
    def test_conversations_append_text_message_appends_to_existing_conversation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            first_code, first_stdout, first_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "first cli message",
                ]
            )
            self.assertEqual(first_code, 0, first_stdout + first_stderr)
            first_payload = loads(first_stdout)

            append_code, append_stdout, append_stderr = self.run_cli(
                [
                    "conversations",
                    "append-text-message",
                    first_payload["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "second cli message",
                ]
            )
            payload = loads(append_stdout)

        self.assertEqual(append_code, 0, append_stdout + append_stderr)
        self.assertEqual(append_stderr, "")
        self.assertEqual(payload["command_name"], "kernel.conversations.append_text_message")
        self.assertEqual(payload["conversation_id"], first_payload["conversation_id"])
        self.assertNotEqual(payload["message_id"], first_payload["message_id"])
        self.assertNotIn("second cli message", append_stdout)

    def test_conversations_window_pages_without_content_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            first_code, first_stdout, first_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "window cli one",
                ]
            )
            self.assertEqual(first_code, 0, first_stdout + first_stderr)
            first_payload = loads(first_stdout)
            append_code, append_stdout, append_stderr = self.run_cli(
                [
                    "conversations",
                    "append-text-message",
                    first_payload["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "window cli two",
                ]
            )
            self.assertEqual(append_code, 0, append_stdout + append_stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "window",
                    first_payload["conversation_id"],
                    "--home",
                    str(app_home),
                    "--limit",
                    "1",
                ]
            )
            payload = loads(stdout)

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertEqual(payload["returned_count"], 1)
        self.assertTrue(payload["has_more"])
        self.assertNotIn("window cli one", stdout)
        self.assertNotIn("window cli two", stdout)
```

- [ ] **Step 2: Run failing CLI tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_cli.BranespaceCliTests.test_conversations_append_text_message_appends_to_existing_conversation \
  tests.test_cli.BranespaceCliTests.test_conversations_window_pages_without_content_by_default -v
```

Expected: CLI parser failure because commands do not exist.

- [ ] **Step 3: Add CLI parser branches**

In `branespace/app/cli/main.py`, import:

```python
    TextMessageAppendResult,
    ConversationMessageWindowResult,
    append_text_message,
    window_conversation_messages,
```

Add parser after `create-text-message`:

```python
    conversations_append_text_parser = conversation_subcommands.add_parser(
        "append-text-message",
        help="Append one text message to an existing trusted local conversation.",
    )
    conversations_append_text_parser.add_argument(
        "conversation_id",
        help="Conversation brane id to append to.",
    )
    add_home_argument(conversations_append_text_parser)
    add_plugin_source_roots_argument(conversations_append_text_parser)
    conversations_append_text_parser.add_argument(
        "--text",
        default=None,
        help="Text content to store. If omitted, stdin is read.",
    )
    conversations_append_text_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who appended the message.",
    )
    conversations_append_text_parser.set_defaults(func=run_conversations_append_text_message)
```

Add parser:

```python
    conversations_window_parser = conversation_subcommands.add_parser(
        "window",
        help="Fetch a bounded trusted local conversation message window.",
    )
    conversations_window_parser.add_argument(
        "conversation_id",
        help="Conversation brane id to window.",
    )
    add_home_argument(conversations_window_parser)
    conversations_window_parser.add_argument("--limit", default="50")
    conversations_window_parser.add_argument("--after-cursor", default=None)
    conversations_window_parser.add_argument("--include-content", action="store_true")
    conversations_window_parser.set_defaults(func=run_conversations_window)
```

- [ ] **Step 4: Add CLI runners and printers**

In `branespace/app/cli/main.py`, add:

```python
def run_conversations_append_text_message(args: argparse.Namespace) -> int:
    try:
        result = append_text_message(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            conversation_id=args.conversation_id,
            text=conversation_text_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_text_message_append_result(result)
    return 0
```

Add:

```python
def run_conversations_window(args: argparse.Namespace) -> int:
    try:
        limit = int(args.limit)
    except ValueError:
        print("limit must be an integer.", file=sys.stderr)
        return 1
    try:
        after_cursor = None if args.after_cursor is None else int(args.after_cursor)
    except ValueError:
        print("after_cursor must be an integer.", file=sys.stderr)
        return 1
    try:
        result = window_conversation_messages(
            home=args.home,
            conversation_id=args.conversation_id,
            limit=limit,
            after_cursor=after_cursor,
            include_content=args.include_content,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_conversation_message_window_result(result)
    return 0
```

Add JSON printers with compact sorted JSON. For append, use the same fields as
`print_text_message_creation_result`. For window, include all scalar window
metadata and each message's relation, cursor, message id, relation error, and
content object metadata/text blocks.

Update `has_malformed_conversation_leaf` to allow `append-text-message` and
`window`.

- [ ] **Step 5: Run task verification**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests -v
.venv/bin/python -m ruff check branespace/app/cli/main.py tests/test_cli.py
.venv/bin/python -m ruff format --check branespace/app/cli/main.py tests/test_cli.py
git diff --check
```

Expected: all commands pass.

- [ ] **Step 6: Commit Task 4**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add trusted conversation append window CLI"
```

## Task 5: Architecture Guards And Full Verification

**Files:**

- Modify: `tests/test_architecture.py`
- Optionally modify: `tests/test_conversation_queries.py`

- [ ] **Step 1: Add architecture guard updates**

In `tests/test_architecture.py`, update
`source_without_trusted_local_conversation_cli_blocks` to strip the new CLI
functions before broad source scans:

```python
            "run_conversations_append_text_message",
            "run_conversations_window",
            "print_text_message_append_result",
            "print_conversation_message_window_result",
```

Add an architecture test:

```python
    def test_conversation_append_window_adds_no_http_shell_model_or_transcript_surface(self) -> None:
        source_files = {
            str(path.relative_to(PROJECT_ROOT)): path.read_text(encoding="utf-8")
            for path in python_source_and_plugin_manifest_files_under(PACKAGE_ROOT)
        }
        forbidden_paths = [
            path
            for path, source in source_files.items()
            if "core.conversation.has_message" in source
            if path.startswith("branespace/surfaces/")
            or path.startswith("branespace/app/server/")
        ]
        self.assertEqual(forbidden_paths, [])

        migration_sources = {
            path.name: path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").glob("*.sql")
        }
        all_migration_sql = "\n".join(migration_sources.values())
        self.assertIn("relation_adjacency", all_migration_sql)
        self.assertNotIn("conversation_messages", all_migration_sql)
        self.assertNotIn("message_text", all_migration_sql)
```

- [ ] **Step 2: Add or confirm long-conversation coverage**

If Task 3 did not already include a synthetic window test, add this to
`tests/test_conversation_queries.py`:

```python
    def test_window_conversation_messages_handles_long_conversation_bounded_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="message 0",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            for index in range(1, 150):
                append_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    conversation_id=created.conversation_id,
                    text=f"message {index}",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            result = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=25,
                include_content=False,
            )

        self.assertEqual(result.returned_count, 25)
        self.assertTrue(result.has_more)
        self.assertNotIn("message 149", str(result))
```

- [ ] **Step 3: Run focused architecture verification**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_architecture.ArchitectureBoundaryTests.test_conversation_append_window_adds_no_http_shell_model_or_transcript_surface \
  tests.test_conversation_queries.ConversationQueryTests.test_window_conversation_messages_handles_long_conversation_bounded_page -v
```

Expected: pass.

- [ ] **Step 4: Run full verification**

Run:

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected: all commands pass. Existing `ResourceWarning` output from HTTP tests
may appear; it is acceptable only if the test run exits `OK`.

- [ ] **Step 5: Commit Task 5**

If Task 5 changed files, run:

```bash
git add tests/test_architecture.py tests/test_conversation_queries.py
git commit -m "Guard conversation append window boundary"
```

If Task 5 made no changes, do not create an empty commit.

## Final Review Checklist

- [ ] `relation_adjacency` is generic and does not contain conversation-specific column names.
- [ ] Durable truth remains events, branes, relations, relation participants, and object-store objects.
- [ ] Window reads use cursor pagination and reject offset semantics.
- [ ] Metadata-only windows do not decode content bytes.
- [ ] Append rejects invalid conversation targets before object writes.
- [ ] No HTTP, Web Shell, model provider, memory, search, or artifact behavior was added.
- [ ] No transcript table or message text column was added.
- [ ] Full unittest and Ruff verification passed.

## Execution Handoff

Plan complete and saved to
`docs/superpowers/plans/2026-07-05-trusted-local-conversation-append-window-implementation-plan.md`.

Two execution options:

1. **Subagent-Driven (recommended)** - dispatch a fresh subagent per task,
   review between tasks, fast iteration.
2. **Inline Execution** - execute tasks in this session using executing-plans,
   batch execution with checkpoints.
