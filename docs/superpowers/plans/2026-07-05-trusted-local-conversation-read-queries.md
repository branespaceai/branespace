# Trusted Local Conversation Read Queries Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add trusted local read-only conversation graph inspection through app-service queries and CLI JSON commands, with metadata-only output by default and explicit text reveal.

**Architecture:** Keep the kernel generic and the conversation source plugin inert. Add small SQLite read helpers for generic brane lookup, add a kernel-domain decoder for existing message content bytes, then compose conversation-specific reads in `branespace.app.services.conversations`. Expose only trusted local CLI query commands; do not add HTTP, Web Shell, providers, projections, migrations, runtime plugin imports, or mutation behavior.

**Tech Stack:** Python, unittest, SQLite, existing local object store, existing generic brane/relation stores, argparse, ruff.

---

## File Structure

- Create: `docs/adr/ADR-090-trusted-local-conversation-read-query-boundary.md`
  - Records the accepted read-query boundary before code behavior lands.
- Create: `branespace/app/services/conversations/contracts.py`
  - Centralizes first-party conversation contract names used by commands and queries.
- Modify: `branespace/app/services/conversations/commands.py`
  - Imports conversation brane/relation constants from `contracts.py`.
- Modify: `branespace/data_layer/sqlite/branes/store.py`
  - Adds read-only generic helpers: `read_brane` and `read_branes_by_type`.
- Modify: `branespace/kernel/domain/message_content.py`
  - Adds safe byte decoding for `core.message.content.v1` object bytes.
- Modify: `tests/test_message_content.py`
  - Covers byte decode and invalid byte diagnostics without echoing content.
- Modify: `branespace/app/services/conversations/dtos.py`
  - Adds read-query DTOs for conversation lists, conversation inspection, message inspection, and content-object diagnostics.
- Create: `branespace/app/services/conversations/queries.py`
  - Implements read-only trusted local query composition over branes, relations, and object-store metadata/content.
- Modify: `branespace/app/services/conversations/__init__.py`
  - Exports the query DTOs and query functions.
- Modify: `branespace/app/cli/main.py`
  - Adds `branespace conversations list`, `branespace conversations inspect <conversation-id>`, and `branespace conversations messages inspect <message-id> [--include-content]`.
- Create: `tests/test_conversation_queries.py`
  - Integration tests for read-only app-service behavior.
- Modify: `tests/test_cli.py`
  - CLI JSON output, explicit content reveal, and sanitized parse-error tests.
- Modify: `tests/test_architecture.py`
  - Extends conversation guards to ensure the read slice adds no HTTP, Web Shell, provider, migration, artifact, memory, or plugin runtime behavior.

Do not modify:

- `branespace/data_layer/sqlite/migrations/**`
- `branespace/surfaces/http/**`
- `branespace/app/server/**`
- `plugins/**`
- `shell/**`
- provider runtime plugins

## Task 1: Record ADR-090

**Files:**
- Create: `docs/adr/ADR-090-trusted-local-conversation-read-query-boundary.md`

- [ ] **Step 1: Add ADR-090 from the accepted design**

Create `docs/adr/ADR-090-trusted-local-conversation-read-query-boundary.md`:

````markdown
# ADR-090: Trusted Local Conversation Read Query Boundary

Date: 2026-07-05

## Status

Accepted

## Context

ADR-088 accepted the source-only conversation and message vocabulary:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
```

ADR-089 accepted the first closed message content object envelope:

```text
core.message.content.v1
```

The repository now has a trusted local command that creates one conversation
brane, one message brane, one canonical text content object, and the accepted
conversation/message/content relations. The command deliberately returns graph
metadata only and does not echo message text.

The next behavior needed is read-only inspection of that graph. The boundary
must let trusted local users verify what exists without introducing chat
transcript semantics, ordering, authorship, HTTP/Web Shell behavior, model
provider coupling, memory, search, projections, or mutation.

## Decision

branespace accepts a trusted local conversation read/query boundary.

The first read path may inspect existing facts shaped by:

```text
core.conversation
core.message
core.conversation.has_message
core.message.has_content_object
core.message.content.v1
```

Reads are metadata-first. Message text is returned only when explicit trusted
local authority requests content reveal, such as through a CLI flag named
`--include-content`.

Reads do not append events, create branes, create relations, write objects,
initialize homes, run providers, load plugin runtime code, import from the
top-level plugin source catalog, or add HTTP/Web Shell behavior.

## Boundary Rules

1. Default conversation and message reads return graph metadata only.
2. Explicit content reveal may return text blocks from a valid
   `core.message.content.v1` object.
3. Invalid object bytes, invalid envelopes, unsupported schemas, and validation
   errors must not echo raw bytes or message text.
4. Metadata-only message inspection may inspect object existence, size, and
   content-address integrity, but it must not parse or decode content envelopes.
5. Reads are diagnostics, not authority grants.
6. Reads do not define message ordering, authorship, threading, deletion,
   edits, compaction, current conversation, or main/infinite conversation
   behavior.
7. Reads do not require source plugin manifest discovery to inspect already
   persisted graph facts.
8. Residual unreferenced content-addressed objects are ignored because no
   graph relation points at them.

## Non-Goals

ADR-090 does not add:

- HTTP routes;
- Web Shell behavior;
- provider invocation;
- model-response persistence;
- memory extraction;
- embeddings or semantic search;
- artifact attachment behavior;
- conversation-specific migrations;
- timeline projections;
- message ordering;
- authorship;
- deletion or edit behavior;
- current, active, main, or infinite conversation semantics.

## Consequences

The project gains a narrow readback path for the first durable conversation
graph. This makes the trusted local graph creation slice inspectable while
preserving the broader conversation plane decisions for later ADRs.

The next implementation slice can add app-service queries and CLI JSON output
without crossing into shell behavior or model turn execution.
````

- [ ] **Step 2: Run a stale wording scan**

Run:

```bash
rg -n "Draft for review|proposed ADR-090|If ADR-090 is accepted|after approval|Next Step After Approval" docs/adr/ADR-090-trusted-local-conversation-read-query-boundary.md
```

Expected: exit code `1` and no output.

- [ ] **Step 3: Commit ADR-090**

Run:

```bash
git add docs/adr/ADR-090-trusted-local-conversation-read-query-boundary.md
git commit -m "Accept trusted local conversation read boundary"
```

Expected: commit succeeds.

## Task 2: Add Generic Brane Read Helpers

**Files:**
- Modify: `branespace/data_layer/sqlite/branes/store.py`
- Create: `tests/test_brane_sqlite_reads.py`

- [ ] **Step 1: Write failing tests for read helpers**

Create `tests/test_brane_sqlite_reads.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.branes.store import read_brane, read_branes_by_type
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.services.branes.service import BraneRegistryService


class BraneSQLiteReadTests(unittest.TestCase):
    def test_read_brane_returns_one_brane_by_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            first, second = create_branes(app_home)

            found = read_brane(database_path(app_home), first.id)
            missing = read_brane(database_path(app_home), "missing-brane")

        self.assertEqual(found, first)
        self.assertIsNone(missing)
        self.assertNotEqual(first.id, second.id)

    def test_read_branes_by_type_filters_and_orders_by_created_at_then_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            first, _second = create_branes(app_home)

            conversations = read_branes_by_type(
                database_path(app_home),
                brane_type="core.conversation",
                limit=10,
            )

        self.assertEqual(conversations, (first,))

    def test_read_branes_by_type_respects_limit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            first, _second = create_branes(app_home)

            conversations = read_branes_by_type(
                database_path(app_home),
                brane_type="core.conversation",
                limit=1,
            )

        self.assertEqual(conversations, (first,))


def initialized_home(tmpdir: str) -> Path:
    app_home = Path(tmpdir) / ".branespace"
    app_home.mkdir()
    initialize_database(app_home)
    return app_home


def create_branes(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        registry = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        first = registry.create_brane(brane_type="core.conversation", actor_id=None)
        second = registry.create_brane(brane_type="core.message", actor_id=None)
        return first, second


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new tests and verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_brane_sqlite_reads -v
```

Expected: FAIL with an import error for `read_brane` or `read_branes_by_type`.

- [ ] **Step 3: Implement the read helpers**

Modify `branespace/data_layer/sqlite/branes/store.py` by adding these functions after `read_branes`:

```python
def read_brane(
    path: Path,
    brane_id: str,
) -> Brane | None:
    try:
        connection = connect_readonly_database(path)
        try:
            row = connection.execute(
                """
                SELECT id, brane_type, source_event_id, created_at
                FROM branes
                WHERE id = ?
                """,
                (brane_id,),
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise BraneReadError(str(exc)) from exc
    return None if row is None else brane_from_row(row)


def read_branes_by_type(
    path: Path,
    *,
    brane_type: str,
    limit: int,
) -> tuple[Brane, ...]:
    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT id, brane_type, source_event_id, created_at
                FROM branes
                WHERE brane_type = ?
                ORDER BY created_at, id
                LIMIT ?
                """,
                (brane_type, limit),
            ).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise BraneReadError(str(exc)) from exc
    return tuple(brane_from_row(row) for row in rows)
```

- [ ] **Step 4: Run the focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_brane_sqlite_reads -v
```

Expected: PASS.

- [ ] **Step 5: Commit the helper slice**

Run:

```bash
git add branespace/data_layer/sqlite/branes/store.py tests/test_brane_sqlite_reads.py
git commit -m "Add generic brane read helpers"
```

Expected: commit succeeds.

## Task 3: Decode Message Content Bytes Safely

**Files:**
- Modify: `branespace/kernel/domain/message_content.py`
- Modify: `tests/test_message_content.py`

- [ ] **Step 1: Add failing tests for byte decoding**

Modify the import block in `tests/test_message_content.py`:

```python
from branespace.kernel.domain.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    MessageContentValidationError,
    encode_message_content_payload,
    message_content_bytes_from_text,
    message_content_payload_from_bytes,
    message_content_payload_from_text,
    validate_message_content_payload,
)
```

Add these tests before the existing validation error test:

```python
    def test_message_content_payload_from_bytes_decodes_valid_canonical_bytes(self) -> None:
        payload = message_content_payload_from_bytes(
            b'{"blocks":[{"text":"Hello","type":"text"}],"schema_id":"core.message.content.v1"}'
        )

        self.assertEqual(payload["schema_id"], "core.message.content.v1")
        self.assertEqual(payload["blocks"][0]["text"], "Hello")
        self.assertIsInstance(payload, MappingProxyType)

    def test_message_content_payload_from_bytes_rejects_invalid_json_without_echoing_bytes(
        self,
    ) -> None:
        invalid_bytes = b'{"schema_id":"core.message.content.v1","blocks":['

        with self.assertRaisesRegex(
            MessageContentValidationError,
            "message content bytes are invalid.",
        ) as raised:
            message_content_payload_from_bytes(invalid_bytes)

        self.assertNotIn("schema_id", str(raised.exception))
        self.assertNotIn("blocks", str(raised.exception))

    def test_message_content_payload_from_bytes_rejects_non_utf8_without_echoing_bytes(
        self,
    ) -> None:
        with self.assertRaisesRegex(
            MessageContentValidationError,
            "message content bytes are invalid.",
        ):
            message_content_payload_from_bytes(b"\xff\xfe")
```

- [ ] **Step 2: Run the message-content tests and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_message_content -v
```

Expected: FAIL with an import error for `message_content_payload_from_bytes`.

- [ ] **Step 3: Implement byte decoding in the domain module**

Modify `branespace/kernel/domain/message_content.py`:

```python
def message_content_payload_from_bytes(content: bytes) -> Mapping[str, Any]:
    if not isinstance(content, bytes):
        raise TypeError("message content bytes must be bytes.")
    try:
        payload = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise MessageContentValidationError("message content bytes are invalid.") from None
    return validate_message_content_payload(payload)
```

Place it after `message_content_bytes_from_text`.

- [ ] **Step 4: Run the focused tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_message_content -v
```

Expected: PASS.

- [ ] **Step 5: Commit the decoder slice**

Run:

```bash
git add branespace/kernel/domain/message_content.py tests/test_message_content.py
git commit -m "Decode message content object bytes"
```

Expected: commit succeeds.

## Task 4: Add Conversation Query Service

**Files:**
- Create: `branespace/app/services/conversations/contracts.py`
- Modify: `branespace/app/services/conversations/commands.py`
- Modify: `branespace/app/services/conversations/dtos.py`
- Create: `branespace/app/services/conversations/queries.py`
- Modify: `branespace/app/services/conversations/__init__.py`
- Create: `tests/test_conversation_queries.py`

- [ ] **Step 1: Add failing app-service query tests**

Create `tests/test_conversation_queries.py`:

```python
from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.conversations import (
    inspect_conversation,
    inspect_message,
    list_conversations,
)
from branespace.app.services.conversations.commands import create_text_message
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path, initialize_database
from branespace.data_layer.sqlite.events.store import read_events_after
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.objects import ObjectId

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOTS = (PROJECT_ROOT / "plugins",)


class ConversationQueryTests(unittest.TestCase):
    def test_list_conversations_returns_metadata_without_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="list query secret text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            result = list_conversations(home=app_home)

        self.assertIsNone(result.database_error)
        self.assertEqual(result.returned_count, 1)
        self.assertEqual(result.conversations[0].conversation_id, created.conversation_id)
        self.assertEqual(result.conversations[0].brane_type, "core.conversation")
        self.assertNotIn("list query secret text", str(result))

    def test_inspect_conversation_returns_membership_relation_and_message_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="conversation inspect text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_conversation(home=app_home, conversation_id=created.conversation_id)

        self.assertIsNone(result.database_error)
        self.assertTrue(result.found)
        self.assertIsNone(result.type_error)
        self.assertEqual(result.conversation_id, created.conversation_id)
        self.assertEqual(result.message_count, 1)
        self.assertEqual(result.messages[0].message_id, created.message_id)
        self.assertEqual(
            result.messages[0].relation_id,
            created.conversation_message_relation_id,
        )
        self.assertNotIn("conversation inspect text", str(result))

    def test_inspect_message_metadata_does_not_decode_or_echo_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="metadata should not echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_message(
                home=app_home,
                message_id=created.message_id,
                include_content=False,
            )

        self.assertIsNone(result.database_error)
        self.assertTrue(result.found)
        self.assertFalse(result.include_content)
        self.assertEqual(result.content_object_count, 1)
        content = result.content_objects[0]
        self.assertEqual(content.object_id, created.content_object_id)
        self.assertEqual(content.content_state, "available")
        self.assertIsNone(content.content_schema_id)
        self.assertEqual(content.text_blocks, ())
        self.assertNotIn("metadata should not echo", str(result))

    def test_inspect_message_with_content_reveals_valid_text_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="explicit reveal text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_message(
                home=app_home,
                message_id=created.message_id,
                include_content=True,
            )

        self.assertTrue(result.include_content)
        content = result.content_objects[0]
        self.assertEqual(content.content_state, "valid")
        self.assertEqual(content.content_schema_id, "core.message.content.v1")
        self.assertEqual(content.text_blocks, ("explicit reveal text",))

    def test_reads_append_no_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="read only text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            before = read_events_after(database_path(app_home), after_sequence=0, limit=20)

            list_conversations(home=app_home)
            inspect_conversation(home=app_home, conversation_id=created.conversation_id)
            inspect_message(home=app_home, message_id=created.message_id, include_content=True)
            after = read_events_after(database_path(app_home), after_sequence=0, limit=20)

        self.assertEqual(after, before)

    def test_missing_database_returns_diagnostic_without_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            result = list_conversations(home=app_home)

        self.assertEqual(result.database_error, "database missing")
        self.assertFalse(app_home.exists())

    def test_missing_content_object_reports_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="missing object text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            replace_content_target(app_home, created.message_content_relation_id, "0" * 64)

            result = inspect_message(
                home=app_home,
                message_id=created.message_id,
                include_content=True,
            )

        content = result.content_objects[0]
        self.assertEqual(content.content_state, "unavailable")
        self.assertEqual(content.object_id, "0" * 64)
        self.assertEqual(content.text_blocks, ())
        self.assertNotIn("missing object text", str(result))

    def test_invalid_content_bytes_do_not_echo_raw_bytes(self) -> None:
        invalid_bytes = b"not-json-content"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="old valid text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            invalid_object = LocalObjectStore(root=app_home / "objects").put(invalid_bytes)
            replace_content_target(
                app_home,
                created.message_content_relation_id,
                invalid_object.object_id.value,
            )

            result = inspect_message(
                home=app_home,
                message_id=created.message_id,
                include_content=True,
            )

        content = result.content_objects[0]
        self.assertEqual(content.content_state, "invalid")
        self.assertEqual(content.text_blocks, ())
        self.assertNotIn("not-json-content", str(result))
        self.assertNotIn("old valid text", str(result))


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_database(app_home)
    return app_home


def replace_content_target(app_home: Path, relation_id: str, object_id: str) -> None:
    with sqlite3.connect(database_path(app_home)) as connection:
        connection.execute(
            """
            UPDATE relation_participants
            SET target_id = ?
            WHERE relation_id = ?
                AND role = 'content'
            """,
            (object_id, relation_id),
        )
        connection.commit()


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new query tests and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_queries -v
```

Expected: FAIL because `inspect_conversation`, `inspect_message`, and `list_conversations` are not exported.

- [ ] **Step 3: Create shared conversation contract constants**

Create `branespace/app/services/conversations/contracts.py`:

```python
from __future__ import annotations

CORE_CONVERSATIONS_PLUGIN_ID = "ai.branespace.core.conversations"
CORE_CONVERSATION_BRANE_TYPE = "core.conversation"
CORE_MESSAGE_BRANE_TYPE = "core.message"
CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE = "core.conversation.has_message"
CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE = "core.message.has_content_object"
```

Modify `branespace/app/services/conversations/commands.py`:

```python
from .contracts import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATIONS_PLUGIN_ID,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from .dtos import TextMessageCreationResult
```

Remove the duplicated `CORE_*` constant assignments from `commands.py`. Keep
`CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND` in `commands.py`.

- [ ] **Step 4: Add read DTOs**

Append these dataclasses to `branespace/app/services/conversations/dtos.py`:

```python
@dataclass(frozen=True)
class ConversationListEntryResult:
    conversation_id: str
    brane_type: str
    source_event_id: str
    created_at: str


@dataclass(frozen=True)
class ConversationListResult:
    app_home: Path
    database_error: str | None
    limit: int
    returned_count: int
    conversations: tuple[ConversationListEntryResult, ...]


@dataclass(frozen=True)
class ConversationMessageLinkResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    message_id: str | None
    relation_error: str | None


@dataclass(frozen=True)
class ConversationInspectResult:
    app_home: Path
    database_error: str | None
    conversation_id: str
    found: bool
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    type_error: str | None
    message_count: int
    messages: tuple[ConversationMessageLinkResult, ...]


@dataclass(frozen=True)
class MessageContentObjectResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    object_id: str | None
    content_state: str
    size_bytes: int | None
    content_error: str | None
    content_schema_id: str | None
    text_blocks: tuple[str, ...]


@dataclass(frozen=True)
class MessageInspectResult:
    app_home: Path
    database_error: str | None
    message_id: str
    include_content: bool
    found: bool
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    type_error: str | None
    content_object_count: int
    content_objects: tuple[MessageContentObjectResult, ...]
```

- [ ] **Step 5: Implement conversation queries**

Create `branespace/app/services/conversations/queries.py`:

```python
from __future__ import annotations

from pathlib import Path
from typing import Any

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.branes.store import (
    BraneReadError,
    read_brane,
    read_branes_by_type,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.relations.store import (
    RelationReadError,
    read_relations_for_target,
)
from branespace.kernel.domain.branes import (
    Brane,
    Relation,
    RelationParticipant,
    RelationTargetType,
    require_non_empty,
)
from branespace.kernel.domain.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    MessageContentValidationError,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    ObjectValidationError,
)

from .contracts import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)
from .dtos import (
    ConversationInspectResult,
    ConversationListEntryResult,
    ConversationListResult,
    ConversationMessageLinkResult,
    MessageContentObjectResult,
    MessageInspectResult,
)

DEFAULT_CONVERSATION_LIMIT = 50
MAX_CONVERSATION_LIMIT = 100


def list_conversations(
    *,
    home: Path | None,
    limit: int = DEFAULT_CONVERSATION_LIMIT,
) -> ConversationListResult:
    app_home = resolve_home(home)
    normalized_limit = validate_limit(limit)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return ConversationListResult(
            app_home=app_home,
            database_error="database missing",
            limit=normalized_limit,
            returned_count=0,
            conversations=(),
        )

    try:
        branes = read_branes_by_type(
            db_path,
            brane_type=CORE_CONVERSATION_BRANE_TYPE,
            limit=normalized_limit,
        )
    except BraneReadError as exc:
        return ConversationListResult(
            app_home=app_home,
            database_error=str(exc),
            limit=normalized_limit,
            returned_count=0,
            conversations=(),
        )

    entries = tuple(conversation_list_entry(brane) for brane in branes)
    return ConversationListResult(
        app_home=app_home,
        database_error=None,
        limit=normalized_limit,
        returned_count=len(entries),
        conversations=entries,
    )


def inspect_conversation(
    *,
    home: Path | None,
    conversation_id: str,
) -> ConversationInspectResult:
    app_home = resolve_home(home)
    normalized_conversation_id = require_non_empty("conversation_id", conversation_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return empty_conversation_inspect(
            app_home=app_home,
            conversation_id=normalized_conversation_id,
            database_error="database missing",
        )

    try:
        brane = read_brane(db_path, normalized_conversation_id)
    except BraneReadError as exc:
        return empty_conversation_inspect(
            app_home=app_home,
            conversation_id=normalized_conversation_id,
            database_error=str(exc),
        )
    if brane is None:
        return empty_conversation_inspect(
            app_home=app_home,
            conversation_id=normalized_conversation_id,
            database_error=None,
        )
    if brane.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        return conversation_type_mismatch(app_home, brane, CORE_CONVERSATION_BRANE_TYPE)

    try:
        relations = read_relations_for_target(
            db_path,
            target_type=RelationTargetType.BRANE.value,
            target_id=normalized_conversation_id,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return ConversationInspectResult(
            app_home=app_home,
            database_error=str(exc),
            conversation_id=normalized_conversation_id,
            found=True,
            brane_type=brane.brane_type,
            source_event_id=brane.source_event_id,
            created_at=brane.created_at,
            type_error=None,
            message_count=0,
            messages=(),
        )

    messages = tuple(
        conversation_message_link(relation)
        for relation in relations
        if relation.relation_type == CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE
    )
    return ConversationInspectResult(
        app_home=app_home,
        database_error=None,
        conversation_id=normalized_conversation_id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=None,
        message_count=len(messages),
        messages=messages,
    )


def inspect_message(
    *,
    home: Path | None,
    message_id: str,
    include_content: bool = False,
) -> MessageInspectResult:
    app_home = resolve_home(home)
    normalized_message_id = require_non_empty("message_id", message_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return empty_message_inspect(
            app_home=app_home,
            message_id=normalized_message_id,
            include_content=include_content,
            database_error="database missing",
        )

    try:
        brane = read_brane(db_path, normalized_message_id)
    except BraneReadError as exc:
        return empty_message_inspect(
            app_home=app_home,
            message_id=normalized_message_id,
            include_content=include_content,
            database_error=str(exc),
        )
    if brane is None:
        return empty_message_inspect(
            app_home=app_home,
            message_id=normalized_message_id,
            include_content=include_content,
            database_error=None,
        )
    if brane.brane_type != CORE_MESSAGE_BRANE_TYPE:
        return message_type_mismatch(app_home, brane, include_content, CORE_MESSAGE_BRANE_TYPE)

    try:
        relations = read_relations_for_target(
            db_path,
            target_type=RelationTargetType.BRANE.value,
            target_id=normalized_message_id,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return MessageInspectResult(
            app_home=app_home,
            database_error=str(exc),
            message_id=normalized_message_id,
            include_content=include_content,
            found=True,
            brane_type=brane.brane_type,
            source_event_id=brane.source_event_id,
            created_at=brane.created_at,
            type_error=None,
            content_object_count=0,
            content_objects=(),
        )

    object_store = LocalObjectStore(root=app_home / "objects")
    content_objects = tuple(
        message_content_object(relation, object_store, include_content=include_content)
        for relation in relations
        if relation.relation_type == CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE
    )
    return MessageInspectResult(
        app_home=app_home,
        database_error=None,
        message_id=normalized_message_id,
        include_content=include_content,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=None,
        content_object_count=len(content_objects),
        content_objects=content_objects,
    )


def validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be an integer.")
    if value < 1:
        raise ValueError("limit must be positive.")
    if value > MAX_CONVERSATION_LIMIT:
        raise ValueError(f"limit must not exceed {MAX_CONVERSATION_LIMIT}.")
    return value


def conversation_list_entry(brane: Brane) -> ConversationListEntryResult:
    return ConversationListEntryResult(
        conversation_id=brane.id,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
    )


def conversation_message_link(relation: Relation) -> ConversationMessageLinkResult:
    participant = participant_for(
        relation,
        role="message",
        target_type=RelationTargetType.BRANE.value,
    )
    return ConversationMessageLinkResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        message_id=None if participant is None else participant.target_id,
        relation_error=None if participant is not None else "message participant missing",
    )


def message_content_object(
    relation: Relation,
    object_store: LocalObjectStore,
    *,
    include_content: bool,
) -> MessageContentObjectResult:
    participant = participant_for(
        relation,
        role="content",
        target_type=RelationTargetType.OBJECT.value,
    )
    if participant is None:
        return content_result(
            relation,
            object_id=None,
            content_state="relation_invalid",
            size_bytes=None,
            content_error="content participant missing",
        )

    try:
        object_id = ObjectId(participant.target_id)
    except ObjectValidationError:
        return content_result(
            relation,
            object_id=participant.target_id,
            content_state="invalid_object_id",
            size_bytes=None,
            content_error="content object id is invalid",
        )

    try:
        stored_object = object_store.inspect(object_id)
    except ObjectNotFoundError:
        return content_result(
            relation,
            object_id=object_id.value,
            content_state="unavailable",
            size_bytes=None,
            content_error="content object is unavailable",
        )
    except (OSError, ObjectStoreIntegrityError):
        return content_result(
            relation,
            object_id=object_id.value,
            content_state="integrity_error",
            size_bytes=None,
            content_error="content object integrity check failed",
        )

    if not include_content:
        return content_result(
            relation,
            object_id=stored_object.object_id.value,
            content_state="available",
            size_bytes=stored_object.size_bytes,
            content_error=None,
        )

    try:
        payload = message_content_payload_from_bytes(object_store.get(object_id))
    except MessageContentValidationError as exc:
        state = "unsupported_schema" if str(exc) == "schema_id is unsupported." else "invalid"
        return content_result(
            relation,
            object_id=stored_object.object_id.value,
            content_state=state,
            size_bytes=stored_object.size_bytes,
            content_error="message content envelope is invalid",
        )
    except (OSError, ObjectStoreIntegrityError):
        return content_result(
            relation,
            object_id=stored_object.object_id.value,
            content_state="integrity_error",
            size_bytes=stored_object.size_bytes,
            content_error="content object integrity check failed",
        )

    return content_result(
        relation,
        object_id=stored_object.object_id.value,
        content_state="valid",
        size_bytes=stored_object.size_bytes,
        content_error=None,
        content_schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        text_blocks=text_blocks(payload),
    )


def content_result(
    relation: Relation,
    *,
    object_id: str | None,
    content_state: str,
    size_bytes: int | None,
    content_error: str | None,
    content_schema_id: str | None = None,
    text_blocks: tuple[str, ...] = (),
) -> MessageContentObjectResult:
    return MessageContentObjectResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        object_id=object_id,
        content_state=content_state,
        size_bytes=size_bytes,
        content_error=content_error,
        content_schema_id=content_schema_id,
        text_blocks=text_blocks,
    )


def participant_for(
    relation: Relation,
    *,
    role: str,
    target_type: str,
) -> RelationParticipant | None:
    for participant in relation.participants:
        if participant.role == role and participant.target_type.value == target_type:
            return participant
    return None


def text_blocks(payload: Any) -> tuple[str, ...]:
    return tuple(block["text"] for block in payload["blocks"])


def empty_conversation_inspect(
    *,
    app_home: Path,
    conversation_id: str,
    database_error: str | None,
) -> ConversationInspectResult:
    return ConversationInspectResult(
        app_home=app_home,
        database_error=database_error,
        conversation_id=conversation_id,
        found=False,
        brane_type=None,
        source_event_id=None,
        created_at=None,
        type_error=None,
        message_count=0,
        messages=(),
    )


def conversation_type_mismatch(
    app_home: Path,
    brane: Brane,
    expected_type: str,
) -> ConversationInspectResult:
    return ConversationInspectResult(
        app_home=app_home,
        database_error=None,
        conversation_id=brane.id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=f"expected {expected_type}",
        message_count=0,
        messages=(),
    )


def empty_message_inspect(
    *,
    app_home: Path,
    message_id: str,
    include_content: bool,
    database_error: str | None,
) -> MessageInspectResult:
    return MessageInspectResult(
        app_home=app_home,
        database_error=database_error,
        message_id=message_id,
        include_content=include_content,
        found=False,
        brane_type=None,
        source_event_id=None,
        created_at=None,
        type_error=None,
        content_object_count=0,
        content_objects=(),
    )


def message_type_mismatch(
    app_home: Path,
    brane: Brane,
    include_content: bool,
    expected_type: str,
) -> MessageInspectResult:
    return MessageInspectResult(
        app_home=app_home,
        database_error=None,
        message_id=brane.id,
        include_content=include_content,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=f"expected {expected_type}",
        content_object_count=0,
        content_objects=(),
    )
```

- [ ] **Step 6: Export the query API**

Modify `branespace/app/services/conversations/__init__.py`:

```python
from .commands import (
    CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND,
    ConversationCommandError,
    create_text_message,
)
from .dtos import (
    ConversationInspectResult,
    ConversationListEntryResult,
    ConversationListResult,
    ConversationMessageLinkResult,
    MessageContentObjectResult,
    MessageInspectResult,
    TextMessageCreationResult,
)
from .queries import inspect_conversation, inspect_message, list_conversations

__all__ = [
    "CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND",
    "ConversationCommandError",
    "ConversationInspectResult",
    "ConversationListEntryResult",
    "ConversationListResult",
    "ConversationMessageLinkResult",
    "MessageContentObjectResult",
    "MessageInspectResult",
    "TextMessageCreationResult",
    "create_text_message",
    "inspect_conversation",
    "inspect_message",
    "list_conversations",
]
```

- [ ] **Step 7: Run focused query tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_queries tests.test_conversation_commands -v
```

Expected: PASS.

- [ ] **Step 8: Commit the query service slice**

Run:

```bash
git add branespace/app/services/conversations tests/test_conversation_queries.py
git commit -m "Add trusted local conversation query service"
```

Expected: commit succeeds.

## Task 5: Add Trusted Local Conversation Read CLI

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Add failing CLI tests**

Append these tests near the existing conversation CLI tests in `tests/test_cli.py`:

```python
    def test_conversations_list_reports_metadata_without_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli list hidden text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)

            code, stdout, stderr = self.run_cli(
                ["conversations", "list", "--home", str(app_home)]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["returned_count"], 1)
        self.assertEqual(payload["conversations"][0]["brane_type"], "core.conversation")
        self.assertNotIn("cli list hidden text", stdout)

    def test_conversations_inspect_reports_message_link_without_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli inspect hidden text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "inspect",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertTrue(payload["found"])
        self.assertEqual(payload["conversation_id"], created["conversation_id"])
        self.assertEqual(payload["messages"][0]["message_id"], created["message_id"])
        self.assertNotIn("cli inspect hidden text", stdout)

    def test_conversations_message_inspect_requires_explicit_content_reveal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli reveal text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            metadata_code, metadata_stdout, metadata_stderr = self.run_cli(
                [
                    "conversations",
                    "messages",
                    "inspect",
                    created["message_id"],
                    "--home",
                    str(app_home),
                ]
            )
            reveal_code, reveal_stdout, reveal_stderr = self.run_cli(
                [
                    "conversations",
                    "messages",
                    "inspect",
                    created["message_id"],
                    "--home",
                    str(app_home),
                    "--include-content",
                ]
            )

        self.assertEqual(metadata_code, 0, metadata_stdout + metadata_stderr)
        self.assertEqual(metadata_stderr, "")
        self.assertNotIn("cli reveal text", metadata_stdout)
        metadata = loads(metadata_stdout)
        self.assertEqual(metadata["content_objects"][0]["content_state"], "available")
        self.assertEqual(metadata["content_objects"][0]["text_blocks"], [])

        self.assertEqual(reveal_code, 0, reveal_stdout + reveal_stderr)
        self.assertEqual(reveal_stderr, "")
        reveal = loads(reveal_stdout)
        self.assertEqual(reveal["content_objects"][0]["content_state"], "valid")
        self.assertEqual(reveal["content_objects"][0]["text_blocks"], ["cli reveal text"])

    def test_conversations_message_inspect_parse_errors_do_not_echo_values(self) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "messages",
                "inspect",
                "do-not-echo-message-id",
                "--include-content",
                "--unexpected",
                "do-not-echo-argument",
            ]
        )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("unrecognized arguments for sensitive command", stderr)
        self.assertNotIn("do-not-echo-message-id", stderr)
        self.assertNotIn("do-not-echo-argument", stderr)
```

- [ ] **Step 2: Run the CLI tests and verify failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli -v
```

Expected: FAIL because the new `conversations` read commands are not registered.

- [ ] **Step 3: Import query DTOs and functions in CLI**

Modify the `branespace.app.services.conversations` import in `branespace/app/cli/main.py`:

```python
from branespace.app.services.conversations import (
    ConversationInspectResult,
    ConversationListResult,
    ConversationCommandError,
    MessageInspectResult,
    TextMessageCreationResult,
    create_text_message,
    inspect_conversation,
    inspect_message,
    list_conversations,
)
```

- [ ] **Step 4: Register read command parsers**

In `build_parser()`, update the `conversations` parser block to include list,
inspect, and message inspect before `create-text-message`:

```python
    conversations_parser = subcommands.add_parser(
        "conversations",
        description="Inspect and create trusted local conversation graph entries.",
        help="Inspect and create trusted local conversation graph entries.",
    )
    conversation_subcommands = conversations_parser.add_subparsers(
        dest="conversations_command",
        required=True,
    )
    conversations_list_parser = conversation_subcommands.add_parser(
        "list",
        help="List trusted local conversation branes.",
    )
    add_home_argument(conversations_list_parser)
    conversations_list_parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum number of conversations to return.",
    )
    conversations_list_parser.set_defaults(func=run_conversations_list)

    conversations_inspect_parser = conversation_subcommands.add_parser(
        "inspect",
        help="Inspect one trusted local conversation graph.",
    )
    conversations_inspect_parser.add_argument("conversation_id", help="Conversation brane id.")
    add_home_argument(conversations_inspect_parser)
    conversations_inspect_parser.set_defaults(func=run_conversations_inspect)

    conversations_messages_parser = conversation_subcommands.add_parser(
        "messages",
        help="Inspect trusted local conversation messages.",
    )
    conversation_message_subcommands = conversations_messages_parser.add_subparsers(
        dest="conversation_messages_command",
        required=True,
    )
    conversations_messages_inspect_parser = conversation_message_subcommands.add_parser(
        "inspect",
        help="Inspect one trusted local message graph.",
    )
    conversations_messages_inspect_parser.add_argument("message_id", help="Message brane id.")
    add_home_argument(conversations_messages_inspect_parser)
    conversations_messages_inspect_parser.add_argument(
        "--include-content",
        action="store_true",
        help="Explicitly reveal valid core.message.content.v1 text blocks.",
    )
    conversations_messages_inspect_parser.set_defaults(
        func=run_conversations_message_inspect,
    )
```

Keep the existing `create-text-message` parser after these commands.

- [ ] **Step 5: Allow the new conversation command leaves in sanitized parsing**

Modify `has_malformed_conversation_leaf()`:

```python
def has_malformed_conversation_leaf(argv: Sequence[str]) -> bool:
    if not is_conversation_command_argv(argv) or len(argv) < 2:
        return False
    return argv[1] not in {
        "create-text-message",
        "inspect",
        "list",
        "messages",
        "-h",
        "--help",
    }
```

- [ ] **Step 6: Add CLI runner functions**

Add these functions near `run_conversations_create_text_message`:

```python
def run_conversations_list(args: argparse.Namespace) -> int:
    try:
        result = list_conversations(home=args.home, limit=args.limit)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_conversation_list_result(result)
    return 0


def run_conversations_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_conversation(
            home=args.home,
            conversation_id=args.conversation_id,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_conversation_inspect_result(result)
    return 0


def run_conversations_message_inspect(args: argparse.Namespace) -> int:
    try:
        result = inspect_message(
            home=args.home,
            message_id=args.message_id,
            include_content=args.include_content,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_message_inspect_result(result)
    return 0
```

- [ ] **Step 7: Add deterministic JSON print helpers**

Add these helpers near `print_text_message_creation_result`:

```python
def print_conversation_list_result(result: ConversationListResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "limit": result.limit,
                "returned_count": result.returned_count,
                "conversations": [
                    {
                        "conversation_id": entry.conversation_id,
                        "brane_type": entry.brane_type,
                        "source_event_id": entry.source_event_id,
                        "created_at": entry.created_at,
                    }
                    for entry in result.conversations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_conversation_inspect_result(result: ConversationInspectResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "conversation_id": result.conversation_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "message_count": result.message_count,
                "messages": [
                    {
                        "relation_id": message.relation_id,
                        "relation_type": message.relation_type,
                        "source_event_id": message.source_event_id,
                        "created_at": message.created_at,
                        "message_id": message.message_id,
                        "relation_error": message.relation_error,
                    }
                    for message in result.messages
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_message_inspect_result(result: MessageInspectResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "message_id": result.message_id,
                "include_content": result.include_content,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "content_object_count": result.content_object_count,
                "content_objects": [
                    {
                        "relation_id": content.relation_id,
                        "relation_type": content.relation_type,
                        "source_event_id": content.source_event_id,
                        "created_at": content.created_at,
                        "object_id": content.object_id,
                        "content_state": content.content_state,
                        "size_bytes": content.size_bytes,
                        "content_error": content.content_error,
                        "content_schema_id": content.content_schema_id,
                        "text_blocks": list(content.text_blocks),
                    }
                    for content in result.content_objects
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )
```

- [ ] **Step 8: Run focused CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli -v
```

Expected: PASS.

- [ ] **Step 9: Commit the CLI slice**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add trusted local conversation read CLI"
```

Expected: commit succeeds.

## Task 6: Add Architecture Guards And Verification

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Extend the trusted conversation boundary guard**

Modify `test_trusted_local_conversation_message_creation_has_no_http_shell_or_plugin_runtime_surface`
in `tests/test_architecture.py` by renaming it to:

```python
def test_trusted_local_conversation_commands_have_no_http_shell_or_plugin_runtime_surface(
    self,
) -> None:
```

Replace `forbidden_symbols` with:

```python
        forbidden_symbols = (
            "create_text_message",
            "inspect_conversation",
            "inspect_message",
            "list_conversations",
            "CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND",
            "kernel.conversations.create_text_message",
            "core.message.content.v1",
        )
```

Keep the existing forbidden roots:

```python
        forbidden_python_roots = (
            PROJECT_ROOT / "branespace" / "app" / "server",
            PROJECT_ROOT / "branespace" / "surfaces" / "http",
            PROJECT_ROOT / "plugins",
        )
```

- [ ] **Step 2: Add a guard against conversation migrations**

Add this test near the source-only conversation manifest guard:

```python
    def test_conversation_read_queries_add_no_conversation_specific_migrations(
        self,
    ) -> None:
        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").glob("*.sql")
        )

        forbidden_terms = (
            "conversation_messages",
            "conversation_timeline",
            "message_content",
            "current_conversation",
        )
        for term in forbidden_terms:
            with self.subTest(term=term):
                self.assertNotIn(term, migration_text)
```

- [ ] **Step 3: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: PASS.

- [ ] **Step 4: Run the full verification suite**

Run:

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected:

- unittest: PASS
- ruff check: `All checks passed!`
- ruff format: all files already formatted
- git diff check: no output

- [ ] **Step 5: Commit guards after verification**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard trusted conversation read boundary"
```

Expected: commit succeeds.

## Final Review Checklist

Before reporting completion, verify:

- `git status --short --branch` shows the expected branch and no unstaged work.
- `git log --oneline -8` shows the plan commits in order.
- The CLI read commands return metadata-only output by default.
- `--include-content` is the only path that returns message text.
- No HTTP route, Web Shell source, provider runtime, plugin runtime import,
  migration, memory, artifact, projection, or model turn behavior was added.
