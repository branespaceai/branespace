# Local Main Conversation Latest Window Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-094 by adding a trusted local-main conversation designation plus efficient latest and older-before windows over generic relation adjacency.

**Architecture:** Keep the kernel abstract and unchanged. Add one source-only relation type, generic SQLite relation-adjacency read helpers for descending/latest traversal, and a transport-neutral conversation app-service module that lazily ensures and reads the local main conversation. Expose only trusted local CLI JSON commands; do not add HTTP/Web Shell, context composition, deletion behavior, transcript tables, or provider/model defaults.

**Tech Stack:** Python, SQLite under `branespace/data_layer/sqlite`, app services under `branespace/app/services/conversations`, source-only plugin manifest data, CLI JSON wiring, `unittest`, Ruff.

---

## Scope Check

This plan implements only ADR-094:

- declare `core.conversations.local_main_conversation` in the source-only
  core conversations manifest;
- lazily ensure one local main `core.conversation` through trusted local
  app-service/CLI behavior;
- report strict bounded diagnostics for invalid, missing-target, wrong-type,
  and duplicate main designations;
- fetch latest and older-before windows for the local main conversation using
  physically bounded `relation_adjacency` queries;
- keep default output metadata-only, with explicit content reveal following
  the existing conversation window pattern.

This plan does not implement:

- HTTP routes;
- Web Shell behavior;
- current active conversation UI state;
- ordinary conversation deletion;
- message deletion, edits, tombstones, or redactions;
- prompt context composition;
- memory extraction, semantic search, summaries, or compaction;
- agent inbox or autonomous posting;
- provider/model defaults;
- sync, device mesh, global identity, or organization identity;
- relation repair/recovery commands;
- conversation transcript tables.

## File Structure

Create:

- `branespace/app/services/conversations/main_conversation.py`
  Transport-neutral app-service composition for local main conversation ensure,
  inspect, latest window, and older-before window.
- `tests/test_local_main_conversation.py`
  Focused app-service tests for ensure, drift diagnostics, and main windows.

Modify:

- `plugins/core.conversations/plugin.json`
  Add `core.conversations.local_main_conversation` as inert relation
  contract data.
- `branespace/app/services/conversations/contracts.py`
  Add the new relation type constant.
- `branespace/app/services/conversations/dtos.py`
  Add DTOs for local main conversation ensure/inspect/window results.
- `branespace/app/services/conversations/__init__.py`
  Export new DTOs and app-service functions.
- `branespace/data_layer/sqlite/relations/store.py`
  Add generic latest and before relation-adjacency read helpers.
- `tests/test_relation_adjacency.py`
  Cover descending/latest/before helper behavior and query plan shape.
- `branespace/app/cli/main.py`
  Add trusted local `conversations main` commands and JSON output.
- `tests/test_cli.py`
  Cover CLI help, ensure, latest window, older-before window, and parse errors.
- `tests/test_architecture.py`
  Guard against HTTP/Web Shell/context/deletion/transcript drift.

## Task 1: Accept ADR-094 Docs And Plan

**Files:**

- Modify: `docs/adr/ADR-094-local-main-conversation-and-latest-window-boundary.md`
- Modify: `docs/superpowers/specs/2026-07-06-local-main-conversation-latest-window-boundary-design.md`
- Create: `docs/superpowers/plans/2026-07-06-local-main-conversation-latest-window.md`

- [ ] **Step 1: Verify accepted status wording**

Run:

```bash
rg -n "Proposed|Draft for review|proposed ADR-094|If ADR-094 is accepted|after approval|Next Step After Approval" docs/adr/ADR-094-local-main-conversation-and-latest-window-boundary.md docs/superpowers/specs/2026-07-06-local-main-conversation-latest-window-boundary-design.md
```

Expected: no matches. Do not scan this plan with the same pattern, because the
plan intentionally contains command examples.

- [ ] **Step 2: Verify docs whitespace**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 3: Run focused doc/architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_project_metadata tests.test_architecture -v
```

Expected: pass.

- [ ] **Step 4: Commit accepted docs and plan**

Run:

```bash
git add -A
git commit -m "Accept local main conversation boundary"
```

Expected: commit succeeds.

## Task 2: Source Contract And Constants

**Files:**

- Modify: `plugins/core.conversations/plugin.json`
- Modify: `branespace/app/services/conversations/contracts.py`
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Write the failing manifest guard update**

In `tests/test_architecture.py`, update
`ArchitectureBoundaryTests.test_core_conversations_manifest_remains_source_only_conversation_contract_data`
so the expected `relation_types` list includes the new source-only relation:

```python
self.assertEqual(
    manifest["relation_types"],
    [
        "core.conversation.has_message",
        "core.message.has_content_object",
        "core.message.used_as_model_invocation_input",
        "core.message.generated_by_model_invocation",
        "core.conversations.local_main_conversation",
    ],
)
```

Keep the existing assertions that the plugin directory contains only
`plugin.json`, has no entrypoints, provides no capabilities, has no events,
has no projections, has no streams, has no migrations, and has an empty
settings schema.

- [ ] **Step 2: Run the failing architecture test**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_core_conversations_manifest_remains_source_only_conversation_contract_data -v
```

Expected: fail because the manifest does not yet declare
`core.conversations.local_main_conversation`.

- [ ] **Step 3: Add the manifest relation type**

In `plugins/core.conversations/plugin.json`, append the new relation type to
the existing `relation_types` array:

```json
"core.conversations.local_main_conversation"
```

The full relation type array should be:

```json
[
  "core.conversation.has_message",
  "core.message.has_content_object",
  "core.message.used_as_model_invocation_input",
  "core.message.generated_by_model_invocation",
  "core.conversations.local_main_conversation"
]
```

- [ ] **Step 4: Add the source constant**

In `branespace/app/services/conversations/contracts.py`, add:

```python
CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE = (
    "core.conversations.local_main_conversation"
)
```

Do not add a brane type, event type, projection name, migration name, runtime
entrypoint, or capability.

- [ ] **Step 5: Run architecture guard**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_core_conversations_manifest_remains_source_only_conversation_contract_data -v
```

Expected: pass.

- [ ] **Step 6: Commit source contract**

Run:

```bash
git add plugins/core.conversations/plugin.json branespace/app/services/conversations/contracts.py tests/test_architecture.py
git commit -m "Declare local main conversation relation contract"
```

Expected: commit succeeds.

## Task 3: Generic Latest And Before Relation-Adjacency Reads

**Files:**

- Modify: `branespace/data_layer/sqlite/relations/store.py`
- Modify: `tests/test_relation_adjacency.py`

- [ ] **Step 1: Write failing tests for latest and older-before helpers**

Add these tests to `tests/test_relation_adjacency.py`:

```python
def test_read_relation_adjacency_latest_window_returns_descending_bounded_rows(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        with closing(connect_database(database_path(app_home))) as connection:
            service = brane_service(connection)
            conversation = service.create_brane(
                brane_type="core.conversation",
                actor_id="user",
            )
            first_message, _first_relation = append_message(service, conversation.id)
            second_message, _second_relation = append_message(service, conversation.id)
            third_message, _third_relation = append_message(service, conversation.id)

        latest = read_relation_adjacency_latest_window(
            database_path(app_home),
            anchor_target_type=RelationTargetType.BRANE.value,
            anchor_target_id=conversation.id,
            relation_type=CONVERSATION_MESSAGE_RELATION,
            limit=2,
        )

    self.assertEqual(len(latest), 2)
    self.assertEqual(
        [entry.peer_target_id for entry in latest],
        [third_message.id, second_message.id],
    )
    self.assertGreater(latest[0].source_event_sequence, latest[1].source_event_sequence)
    self.assertNotIn(first_message.id, [entry.peer_target_id for entry in latest])


def test_read_relation_adjacency_before_window_returns_rows_older_than_cursor(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        with closing(connect_database(database_path(app_home))) as connection:
            service = brane_service(connection)
            conversation = service.create_brane(
                brane_type="core.conversation",
                actor_id="user",
            )
            first_message, _first_relation = append_message(service, conversation.id)
            second_message, _second_relation = append_message(service, conversation.id)
            third_message, _third_relation = append_message(service, conversation.id)

        latest = read_relation_adjacency_latest_window(
            database_path(app_home),
            anchor_target_type=RelationTargetType.BRANE.value,
            anchor_target_id=conversation.id,
            relation_type=CONVERSATION_MESSAGE_RELATION,
            limit=1,
        )
        older = read_relation_adjacency_before_window(
            database_path(app_home),
            anchor_target_type=RelationTargetType.BRANE.value,
            anchor_target_id=conversation.id,
            relation_type=CONVERSATION_MESSAGE_RELATION,
            before_sequence=latest[0].source_event_sequence,
            limit=10,
        )

    self.assertEqual(
        [entry.peer_target_id for entry in older],
        [second_message.id, first_message.id],
    )
    self.assertNotIn(third_message.id, [entry.peer_target_id for entry in older])
    self.assertGreater(older[0].source_event_sequence, older[1].source_event_sequence)
    self.assertLess(older[0].source_event_sequence, latest[0].source_event_sequence)


def test_relation_adjacency_latest_and_before_queries_use_anchor_cursor_index(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        conversation, _message, _relation = create_conversation_message_relation(app_home)

        with closing(connect_database(database_path(app_home))) as connection:
            latest_plan = " ".join(
                row["detail"]
                for row in connection.execute(
                    """
                    EXPLAIN QUERY PLAN
                    SELECT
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
                    FROM relation_adjacency
                    WHERE anchor_target_type = ?
                      AND anchor_target_id = ?
                      AND relation_type = ?
                    ORDER BY source_event_sequence DESC, relation_id DESC
                    LIMIT ?
                    """,
                    (
                        RelationTargetType.BRANE.value,
                        conversation.id,
                        CONVERSATION_MESSAGE_RELATION,
                        10,
                    ),
                ).fetchall()
            )
            before_plan = " ".join(
                row["detail"]
                for row in connection.execute(
                    """
                    EXPLAIN QUERY PLAN
                    SELECT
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
                    FROM relation_adjacency
                    WHERE anchor_target_type = ?
                      AND anchor_target_id = ?
                      AND relation_type = ?
                      AND source_event_sequence < ?
                    ORDER BY source_event_sequence DESC, relation_id DESC
                    LIMIT ?
                    """,
                    (
                        RelationTargetType.BRANE.value,
                        conversation.id,
                        CONVERSATION_MESSAGE_RELATION,
                        999999,
                        10,
                    ),
                ).fetchall()
            )

    self.assertIn("relation_adjacency_anchor_cursor_idx", latest_plan)
    self.assertIn("relation_adjacency_anchor_cursor_idx", before_plan)
```

Add these imports near the existing relation store imports:

```python
from branespace.data_layer.sqlite.relations.store import (
    SQLiteRelationStore,
    read_relation_adjacency_before_window,
    read_relation_adjacency_latest_window,
    read_relation_adjacency_window,
)
```

- [ ] **Step 2: Run the failing relation-adjacency tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_relation_adjacency -v
```

Expected: fail because `read_relation_adjacency_latest_window` and
`read_relation_adjacency_before_window` do not exist.

- [ ] **Step 3: Implement generic descending helpers**

In `branespace/data_layer/sqlite/relations/store.py`, add these functions
after `read_relation_adjacency_window`:

```python
def read_relation_adjacency_latest_window(
    path: Path,
    *,
    anchor_target_type: str,
    anchor_target_id: str,
    relation_type: str,
    limit: int,
) -> tuple[RelationAdjacencyEntry, ...]:
    normalized_anchor_target_type = require_non_empty("anchor_target_type", anchor_target_type)
    normalized_anchor_target_id = require_non_empty("anchor_target_id", anchor_target_id)
    normalized_relation_type = require_non_empty("relation_type", relation_type)
    normalized_limit = validate_positive_integer("limit", limit)

    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT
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
                FROM relation_adjacency
                WHERE anchor_target_type = ?
                    AND anchor_target_id = ?
                    AND relation_type = ?
                ORDER BY source_event_sequence DESC, relation_id DESC
                LIMIT ?
                """,
                (
                    normalized_anchor_target_type,
                    normalized_anchor_target_id,
                    normalized_relation_type,
                    normalized_limit,
                ),
            ).fetchall()
            return tuple(relation_adjacency_entry_from_row(row) for row in rows)
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RelationReadError(str(exc)) from exc


def read_relation_adjacency_before_window(
    path: Path,
    *,
    anchor_target_type: str,
    anchor_target_id: str,
    relation_type: str,
    before_sequence: int,
    limit: int,
) -> tuple[RelationAdjacencyEntry, ...]:
    normalized_anchor_target_type = require_non_empty("anchor_target_type", anchor_target_type)
    normalized_anchor_target_id = require_non_empty("anchor_target_id", anchor_target_id)
    normalized_relation_type = require_non_empty("relation_type", relation_type)
    normalized_before_sequence = validate_positive_integer("before_sequence", before_sequence)
    normalized_limit = validate_positive_integer("limit", limit)

    try:
        connection = connect_readonly_database(path)
        try:
            rows = connection.execute(
                """
                SELECT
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
                FROM relation_adjacency
                WHERE anchor_target_type = ?
                    AND anchor_target_id = ?
                    AND relation_type = ?
                    AND source_event_sequence < ?
                ORDER BY source_event_sequence DESC, relation_id DESC
                LIMIT ?
                """,
                (
                    normalized_anchor_target_type,
                    normalized_anchor_target_id,
                    normalized_relation_type,
                    normalized_before_sequence,
                    normalized_limit,
                ),
            ).fetchall()
            return tuple(relation_adjacency_entry_from_row(row) for row in rows)
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise RelationReadError(str(exc)) from exc
```

Do not add conversation-specific SQL or a transcript projection.

- [ ] **Step 4: Run relation-adjacency tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_relation_adjacency -v
```

Expected: pass.

- [ ] **Step 5: Commit generic relation-adjacency reads**

Run:

```bash
git add branespace/data_layer/sqlite/relations/store.py tests/test_relation_adjacency.py
git commit -m "Add descending relation adjacency windows"
```

Expected: commit succeeds.

## Task 4: Local Main Conversation App-Service

**Files:**

- Create: `branespace/app/services/conversations/main_conversation.py`
- Create: `tests/test_local_main_conversation.py`
- Modify: `branespace/app/services/conversations/dtos.py`
- Modify: `branespace/app/services/conversations/__init__.py`
- Modify: `branespace/app/services/conversations/commands.py`

- [ ] **Step 1: Write failing DTO and app-service tests**

Create `tests/test_local_main_conversation.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from branespace.app.services.conversations import (
    CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
    ensure_local_main_conversation,
    inspect_local_main_conversation,
    read_local_main_conversation_latest_window,
    read_local_main_conversation_older_window,
)
from branespace.app.services.conversations.commands import append_text_message
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    SQLiteUnitOfWork,
    TransactionError,
)
from branespace.kernel.domain.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.services.branes.service import BraneRegistryService


class LocalMainConversationServiceTests(unittest.TestCase):
    def test_ensure_creates_local_main_once_and_reuses_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            created = ensure_local_main_conversation(
                home=app_home,
                plugin_source_roots=(PROJECT_ROOT / "plugins",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="user",
            )
            reused = ensure_local_main_conversation(
                home=app_home,
                plugin_source_roots=(PROJECT_ROOT / "plugins",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="user",
            )

        self.assertEqual(created.state, "created")
        self.assertEqual(reused.state, "found")
        self.assertEqual(created.conversation_id, reused.conversation_id)
        self.assertEqual(created.relation_type, CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE)
        self.assertIsNone(created.database_error)
        self.assertIsNone(reused.database_error)

    def test_ensure_requires_trusted_local_origin_and_initialized_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(RuntimeError, "not allowed"):
                ensure_local_main_conversation(
                    home=app_home,
                    plugin_source_roots=(PROJECT_ROOT / "plugins",),
                    command_origin="local_http",
                    actor_id=None,
                )

            with self.assertRaisesRegex(RuntimeError, "not initialized"):
                ensure_local_main_conversation(
                    home=app_home,
                    plugin_source_roots=(PROJECT_ROOT / "plugins",),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id=None,
                )

    def test_inspect_reports_ambiguous_valid_designations_without_selecting(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            create_manual_main_designation(app_home)
            create_manual_main_designation(app_home)

            result = inspect_local_main_conversation(home=app_home)

        self.assertEqual(result.state, "ambiguous_main_conversation")
        self.assertIsNone(result.conversation_id)
        self.assertEqual(result.designation_count, 2)

    def test_inspect_reports_missing_or_wrong_type_designation_without_repairing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            with closing(connect_database(database_path(app_home))) as connection:
                registry = brane_service(connection)
                message = registry.create_brane(brane_type="core.message", actor_id=None)
                create_main_designation_relation(registry, message.id)

            result = inspect_local_main_conversation(home=app_home)
            ensured = ensure_local_main_conversation(
                home=app_home,
                plugin_source_roots=(PROJECT_ROOT / "plugins",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=None,
            )

        self.assertEqual(result.state, "designation_target_wrong_type")
        self.assertEqual(ensured.state, "designation_target_wrong_type")
        self.assertIsNone(ensured.conversation_id)

    def test_latest_and_older_windows_return_bounded_main_messages_oldest_to_newest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            main = ensure_local_main_conversation(
                home=app_home,
                plugin_source_roots=(PROJECT_ROOT / "plugins",),
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=None,
            )
            assert main.conversation_id is not None
            for index in range(5):
                append_text_message(
                    home=app_home,
                    plugin_source_roots=(PROJECT_ROOT / "plugins",),
                    conversation_id=main.conversation_id,
                    text=f"message {index}",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id=None,
                )

            latest = read_local_main_conversation_latest_window(
                home=app_home,
                limit=2,
                include_content=True,
            )
            older = read_local_main_conversation_older_window(
                home=app_home,
                before_cursor=latest.oldest_cursor,
                limit=2,
                include_content=True,
            )

        self.assertEqual(latest.state, "found")
        self.assertEqual(latest.returned_count, 2)
        self.assertEqual(
            [obj.text_blocks[0] for message in latest.messages for obj in message.content_objects],
            ["message 3", "message 4"],
        )
        self.assertTrue(latest.has_older)
        self.assertEqual(older.returned_count, 2)
        self.assertEqual(
            [obj.text_blocks[0] for message in older.messages for obj in message.content_objects],
            ["message 1", "message 2"],
        )
        self.assertTrue(older.has_older)
        self.assertLess(older.newest_cursor or 0, latest.oldest_cursor or 0)


PROJECT_ROOT = Path(__file__).resolve().parents[1]


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_database(app_home)
    return app_home


def brane_service(connection) -> BraneRegistryService:
    return BraneRegistryService(
        branes=SQLiteBraneStore(connection),
        relations=SQLiteRelationStore(connection),
        events=SQLiteEventStore(connection),
        transactions=SQLiteUnitOfWork(connection),
    )


def create_manual_main_designation(app_home: Path) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        registry = brane_service(connection)
        conversation = registry.create_brane(brane_type="core.conversation", actor_id=None)
        create_main_designation_relation(registry, conversation.id)


def create_main_designation_relation(registry: BraneRegistryService, conversation_id: str) -> None:
    registry.create_relation(
        relation_type=CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
        participants=(
            RelationParticipant(
                role="scope",
                target_type=RelationTargetType.PLUGIN,
                target_id="ai.branespace.core.conversations",
                position=1,
            ),
            RelationParticipant(
                role="conversation",
                target_type=RelationTargetType.BRANE,
                target_id=conversation_id,
                position=2,
            ),
        ),
        actor_id=None,
    )


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the failing local main tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_main_conversation -v
```

Expected: fail because the app-service module, DTOs, and exports do not exist.

- [ ] **Step 3: Add DTOs**

In `branespace/app/services/conversations/dtos.py`, add:

```python
@dataclass(frozen=True)
class LocalMainConversationResult:
    app_home: Path
    command_name: str | None
    command_origin: str | None
    state: str
    database_error: str | None
    conversation_id: str | None
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    designation_relation_id: str | None
    relation_type: str | None
    designation_count: int
    diagnostic: str | None


@dataclass(frozen=True)
class LocalMainConversationWindowResult:
    app_home: Path
    database_error: str | None
    state: str
    conversation_id: str | None
    mode: str
    limit: int
    before_cursor: int | None
    returned_count: int
    oldest_cursor: int | None
    newest_cursor: int | None
    has_older: bool
    include_content: bool
    messages: tuple[ConversationWindowMessageResult, ...]
```

Keep the DTOs closed and metadata-first.

- [ ] **Step 4: Extend command policy with main ensure**

In `branespace/app/services/conversations/commands.py`, add:

```python
CONVERSATION_MAIN_ENSURE_COMMAND = "kernel.conversations.main.ensure"
```

Add a `CommandDescriptor` for `CONVERSATION_MAIN_ENSURE_COMMAND` to
`CONVERSATION_COMMAND_POLICY`, with `LOCAL_CLI_COMMAND_ORIGIN` as the only
allowed origin.

- [ ] **Step 5: Implement main_conversation app-service module**

Create `branespace/app/services/conversations/main_conversation.py`:

```python
from __future__ import annotations

from collections.abc import Iterable, Sequence
from contextlib import closing
from pathlib import Path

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
from branespace.data_layer.sqlite.relations.store import (
    RelationAdjacencyEntry,
    RelationReadError,
    SQLiteRelationStore,
    read_relation_adjacency_before_window,
    read_relation_adjacency_latest_window,
    read_relation_results_for_target_by_types,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.branes import (
    Brane,
    BraneValidationError,
    Relation,
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.events import EventValidationError
from branespace.kernel.services.branes.service import BraneRegistryService

from .commands import (
    CONVERSATION_MAIN_ENSURE_COMMAND,
    ConversationCommandError,
    _require_core_conversations_source_contract,
    require_conversation_command_allowed,
)
from .contracts import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
    CORE_CONVERSATIONS_PLUGIN_ID,
)
from .dtos import LocalMainConversationResult, LocalMainConversationWindowResult
from .queries import (
    conversation_window_message,
    validate_limit,
    validate_cursor,
)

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
        extra_required_relation_types=(
            CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,
        ),
    )

    current = _inspect_local_main_conversation(app_home)
    if current.state != "missing":
        return LocalMainConversationResult(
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
                relation = registry.create_relation_in_current_transaction(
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

    return LocalMainConversationResult(
        app_home=app_home,
        command_name=CONVERSATION_MAIN_ENSURE_COMMAND,
        command_origin=command_origin,
        state="created",
        database_error=None,
        conversation_id=conversation.id,
        brane_type=conversation.brane_type,
        source_event_id=conversation.source_event_id,
        created_at=conversation.created_at,
        designation_relation_id=relation.id,
        relation_type=relation.relation_type,
        designation_count=1,
        diagnostic=None,
    )


def inspect_local_main_conversation(*, home: Path | None) -> LocalMainConversationResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return _main_result(
            app_home=app_home,
            state="database_missing",
            database_error="database missing",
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
            state=main.state,
            database_error=main.database_error,
            conversation_id=main.conversation_id,
            mode=LOCAL_MAIN_WINDOW_LATEST_MODE,
            limit=normalized_limit,
            before_cursor=None,
            include_content=include_content,
        )
    try:
        entries = read_relation_adjacency_latest_window(
            database_path(app_home),
            anchor_target_type=RelationTargetType.BRANE.value,
            anchor_target_id=main.conversation_id,
            relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            limit=normalized_limit + 1,
        )
    except RelationReadError as exc:
        return _empty_window(
            app_home=app_home,
            state="relation_read_error",
            database_error=str(exc),
            conversation_id=main.conversation_id,
            mode=LOCAL_MAIN_WINDOW_LATEST_MODE,
            limit=normalized_limit,
            before_cursor=None,
            include_content=include_content,
        )
    return _window_from_descending_entries(
        app_home=app_home,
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
    if normalized_before_cursor is None or normalized_before_cursor <= 0:
        raise ValueError("before_cursor must be positive.")
    main = inspect_local_main_conversation(home=app_home)
    if main.state != "found" or main.conversation_id is None:
        return _empty_window(
            app_home=app_home,
            state=main.state,
            database_error=main.database_error,
            conversation_id=main.conversation_id,
            mode=LOCAL_MAIN_WINDOW_OLDER_BEFORE_MODE,
            limit=normalized_limit,
            before_cursor=normalized_before_cursor,
            include_content=include_content,
        )
    try:
        entries = read_relation_adjacency_before_window(
            database_path(app_home),
            anchor_target_type=RelationTargetType.BRANE.value,
            anchor_target_id=main.conversation_id,
            relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            before_sequence=normalized_before_cursor,
            limit=normalized_limit + 1,
        )
    except RelationReadError as exc:
        return _empty_window(
            app_home=app_home,
            state="relation_read_error",
            database_error=str(exc),
            conversation_id=main.conversation_id,
            mode=LOCAL_MAIN_WINDOW_OLDER_BEFORE_MODE,
            limit=normalized_limit,
            before_cursor=normalized_before_cursor,
            include_content=include_content,
        )
    return _window_from_descending_entries(
        app_home=app_home,
        conversation_id=main.conversation_id,
        mode=LOCAL_MAIN_WINDOW_OLDER_BEFORE_MODE,
        limit=normalized_limit,
        before_cursor=normalized_before_cursor,
        include_content=include_content,
        entries=entries,
    )
```

Continue the same file with these helpers:

```python
def _require_initialized_database(app_home: Path) -> None:
    inspection = inspect_database(database_path(app_home))
    if not inspection.exists or not inspection.reachable or inspection.migration_problem:
        raise ConversationCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )


def _inspect_local_main_conversation(app_home: Path) -> LocalMainConversationResult:
    db_path = database_path(app_home)
    try:
        results = read_relation_results_for_target_by_types(
            db_path,
            target_type=RelationTargetType.PLUGIN.value,
            target_id=CORE_CONVERSATIONS_PLUGIN_ID,
            relation_types=(CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE,),
            limit=LOCAL_MAIN_DESIGNATION_READ_LIMIT,
        )
    except RelationReadError as exc:
        return _main_result(app_home=app_home, state="relation_read_error", database_error=str(exc))

    if not results:
        return _main_result(app_home=app_home, state="missing")

    invalid_states: list[str] = []
    valid: list[tuple[Relation, Brane]] = []
    for result in results:
        if result.error is not None or result.relation is None:
            invalid_states.append("designation_invalid")
            continue
        state, conversation = _conversation_for_designation(db_path, result.relation)
        if state != "found" or conversation is None:
            invalid_states.append(state)
            continue
        valid.append((result.relation, conversation))

    if invalid_states:
        return _main_result(
            app_home=app_home,
            state=invalid_states[0],
            designation_count=len(results),
            diagnostic=invalid_states[0],
        )
    if len(valid) > 1:
        return _main_result(
            app_home=app_home,
            state="ambiguous_main_conversation",
            designation_count=len(valid),
            diagnostic="multiple local main conversation designations exist",
        )
    relation, conversation = valid[0]
    return _main_result(
        app_home=app_home,
        state="found",
        conversation_id=conversation.id,
        brane_type=conversation.brane_type,
        source_event_id=conversation.source_event_id,
        created_at=conversation.created_at,
        designation_relation_id=relation.id,
        relation_type=relation.relation_type,
        designation_count=1,
    )


def _conversation_for_designation(db_path: Path, relation: Relation) -> tuple[str, Brane | None]:
    scope = _participant(
        relation,
        role="scope",
        target_type=RelationTargetType.PLUGIN.value,
        target_id=CORE_CONVERSATIONS_PLUGIN_ID,
    )
    conversation_participant = _participant(
        relation,
        role="conversation",
        target_type=RelationTargetType.BRANE.value,
    )
    if scope is None or conversation_participant is None:
        return "designation_invalid", None
    try:
        conversation = read_brane(db_path, conversation_participant.target_id)
    except (BraneReadError, BraneValidationError):
        return "designation_invalid", None
    if conversation is None:
        return "designation_target_missing", None
    if conversation.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        return "designation_target_wrong_type", None
    return "found", conversation


def _participant(
    relation: Relation,
    *,
    role: str,
    target_type: str,
    target_id: str | None = None,
) -> RelationParticipant | None:
    for participant in relation.participants:
        if participant.role != role:
            continue
        if participant.target_type.value != target_type:
            continue
        if target_id is not None and participant.target_id != target_id:
            continue
        return participant
    return None


def _window_from_descending_entries(
    *,
    app_home: Path,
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
    db_path = database_path(app_home)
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
        database_error=None,
        state="found",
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
    state: str,
    database_error: str | None,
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
        command_name=None,
        command_origin=None,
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
```

If Ruff complains about import ordering or line length, format the code without
changing the semantics.

- [ ] **Step 6: Export functions and DTOs**

In `branespace/app/services/conversations/__init__.py`, export:

```python
CORE_CONVERSATIONS_LOCAL_MAIN_CONVERSATION_RELATION_TYPE
LocalMainConversationResult
LocalMainConversationWindowResult
ensure_local_main_conversation
inspect_local_main_conversation
read_local_main_conversation_latest_window
read_local_main_conversation_older_window
```

- [ ] **Step 7: Run local main tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_local_main_conversation -v
```

Expected: pass.

- [ ] **Step 8: Run related conversation tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_commands tests.test_conversation_queries tests.test_relation_adjacency tests.test_local_main_conversation -v
```

Expected: pass.

- [ ] **Step 9: Commit app-service behavior**

Run:

```bash
git add branespace/app/services/conversations tests/test_local_main_conversation.py
git commit -m "Add local main conversation service"
```

Expected: commit succeeds.

## Task 5: Trusted Local CLI

**Files:**

- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI tests**

Add tests to `tests/test_cli.py` inside `BranespaceCliTests`:

```python
def test_conversations_main_help_describes_ensure_inspect_and_window(self) -> None:
    result = run_cli("conversations", "main", "--help")

    self.assertEqual(result.returncode, 0)
    self.assertIn("ensure", result.stdout)
    self.assertIn("inspect", result.stdout)
    self.assertIn("window", result.stdout)


def test_conversations_main_ensure_creates_and_reuses_main(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"
        run_cli("init", "--home", str(app_home))

        created = run_cli(
            "conversations",
            "main",
            "ensure",
            "--home",
            str(app_home),
        )
        reused = run_cli(
            "conversations",
            "main",
            "ensure",
            "--home",
            str(app_home),
        )

    self.assertEqual(created.returncode, 0)
    self.assertEqual(reused.returncode, 0)
    created_payload = json.loads(created.stdout)
    reused_payload = json.loads(reused.stdout)
    self.assertEqual(created_payload["state"], "created")
    self.assertEqual(reused_payload["state"], "found")
    self.assertEqual(created_payload["conversation_id"], reused_payload["conversation_id"])
    self.assertEqual(
        created_payload["relation_type"],
        "core.conversations.local_main_conversation",
    )


def test_conversations_main_window_latest_and_older_before(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"
        run_cli("init", "--home", str(app_home))
        ensured = run_cli(
            "conversations",
            "main",
            "ensure",
            "--home",
            str(app_home),
        )
        conversation_id = json.loads(ensured.stdout)["conversation_id"]
        for index in range(4):
            run_cli(
                "conversations",
                "append-text-message",
                conversation_id,
                "--home",
                str(app_home),
                "--text",
                f"message {index}",
            )

        latest = run_cli(
            "conversations",
            "main",
            "window",
            "--mode",
            "latest",
            "--limit",
            "2",
            "--include-content",
            "--home",
            str(app_home),
        )
        latest_payload = json.loads(latest.stdout)
        older = run_cli(
            "conversations",
            "main",
            "window",
            "--mode",
            "older-before",
            "--before-cursor",
            str(latest_payload["oldest_cursor"]),
            "--limit",
            "2",
            "--include-content",
            "--home",
            str(app_home),
        )

    self.assertEqual(latest.returncode, 0)
    self.assertEqual(older.returncode, 0)
    older_payload = json.loads(older.stdout)
    self.assertEqual(latest_payload["returned_count"], 2)
    self.assertEqual(older_payload["returned_count"], 2)
    self.assertEqual(
        [
            content["text_blocks"][0]
            for message in latest_payload["messages"]
            for content in message["content_objects"]
        ],
        ["message 2", "message 3"],
    )
    self.assertEqual(
        [
            content["text_blocks"][0]
            for message in older_payload["messages"]
            for content in message["content_objects"]
        ],
        ["message 0", "message 1"],
    )
    self.assertTrue(latest_payload["has_older"])
    self.assertFalse(older_payload["has_older"])


def test_conversations_main_window_rejects_invalid_older_before_cursor_without_home_creation(
    self,
) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = Path(tmpdir) / ".branespace"

        result = run_cli(
            "conversations",
            "main",
            "window",
            "--mode",
            "older-before",
            "--before-cursor",
            "0",
            "--home",
            str(app_home),
        )

    self.assertNotEqual(result.returncode, 0)
    self.assertFalse(app_home.exists())
    self.assertNotIn(str(app_home), result.stderr)
```

- [ ] **Step 2: Run failing CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_conversations_main_help_describes_ensure_inspect_and_window tests.test_cli.BranespaceCliTests.test_conversations_main_ensure_creates_and_reuses_main tests.test_cli.BranespaceCliTests.test_conversations_main_window_latest_and_older_before tests.test_cli.BranespaceCliTests.test_conversations_main_window_rejects_invalid_older_before_cursor_without_home_creation -v
```

Expected: fail because `conversations main` is not wired.

- [ ] **Step 3: Import app-service functions**

In `branespace/app/cli/main.py`, extend the existing conversation imports:

```python
ensure_local_main_conversation,
inspect_local_main_conversation,
read_local_main_conversation_latest_window,
read_local_main_conversation_older_window,
```

Also import the new DTO class names if the JSON printer uses type
annotations.

- [ ] **Step 4: Add parser wiring**

Inside `build_parser()`, add a `main` subtree under `conversations` before
`create-text-message`:

```python
conversations_main_parser = conversation_subcommands.add_parser(
    "main",
    help="Ensure and inspect the trusted local main conversation.",
)
conversations_main_subcommands = conversations_main_parser.add_subparsers(
    dest="conversations_main_command",
    required=True,
)
conversations_main_ensure_parser = conversations_main_subcommands.add_parser(
    "ensure",
    help="Create or reuse the local main conversation.",
)
add_home_argument(conversations_main_ensure_parser)
add_plugin_source_roots_argument(conversations_main_ensure_parser)
conversations_main_ensure_parser.add_argument(
    "--actor-id",
    default=None,
    help="Optional local actor id recording who ensured the main conversation.",
)
conversations_main_ensure_parser.set_defaults(func=run_conversations_main_ensure)

conversations_main_inspect_parser = conversations_main_subcommands.add_parser(
    "inspect",
    help="Inspect the local main conversation designation.",
)
add_home_argument(conversations_main_inspect_parser)
conversations_main_inspect_parser.set_defaults(func=run_conversations_main_inspect)

conversations_main_window_parser = conversations_main_subcommands.add_parser(
    "window",
    help="Fetch a bounded local main conversation window.",
)
add_home_argument(conversations_main_window_parser)
conversations_main_window_parser.add_argument(
    "--mode",
    choices=("latest", "older-before"),
    default="latest",
    help="Window mode. Defaults to latest.",
)
conversations_main_window_parser.add_argument(
    "--before-cursor",
    default=None,
    help="Exclusive oldest loaded cursor for older-before mode.",
)
conversations_main_window_parser.add_argument(
    "--limit",
    default="50",
    help="Maximum messages to return. Defaults to 50.",
)
conversations_main_window_parser.add_argument(
    "--include-content",
    action="store_true",
    help="Reveal valid text blocks from referenced message content objects.",
)
conversations_main_window_parser.set_defaults(func=run_conversations_main_window)
```

- [ ] **Step 5: Update sanitized conversation parse guard**

In `has_malformed_conversation_leaf`, add `main` as an accepted
conversation leaf and validate its subcommands:

```python
def has_malformed_conversation_leaf(argv: Sequence[str]) -> bool:
    if not is_conversation_command_argv(argv) or len(argv) < 2:
        return False
    if argv[1] not in {
        "list",
        "inspect",
        "messages",
        "provenance",
        "main",
        "create-text-message",
        "append-text-message",
        "model-turn",
        "window",
        "-h",
        "--help",
    }:
        return True
    if argv[1] not in {"messages", "provenance", "main"} or len(argv) < 3:
        return False
    if argv[1] == "messages":
        return argv[2] not in {"inspect", "-h", "--help"}
    if argv[1] == "provenance":
        return argv[2] not in {"message", "invocation", "-h", "--help"}
    return argv[2] not in {"ensure", "inspect", "window", "-h", "--help"}
```

- [ ] **Step 6: Add CLI runners and JSON printers**

Add these functions near the existing conversation CLI runners:

```python
def parse_positive_cli_int(label: str, value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as exc:
        raise ValueError(f"{label} must be an integer.") from exc
    if parsed < 1:
        raise ValueError(f"{label} must be greater than zero.")
    return parsed


def run_conversations_main_ensure(args: argparse.Namespace) -> int:
    try:
        result = ensure_local_main_conversation(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print(json.dumps(local_main_conversation_result_to_json(result), sort_keys=True))
    return 0


def run_conversations_main_inspect(args: argparse.Namespace) -> int:
    result = inspect_local_main_conversation(home=args.home)
    print(json.dumps(local_main_conversation_result_to_json(result), sort_keys=True))
    return 0


def run_conversations_main_window(args: argparse.Namespace) -> int:
    try:
        limit = parse_positive_cli_int("limit", args.limit)
        if args.mode == "older-before":
            if args.before_cursor is None:
                print("before-cursor is required for older-before mode.", file=sys.stderr)
                return 2
            before_cursor = parse_positive_cli_int("before-cursor", args.before_cursor)
            result = read_local_main_conversation_older_window(
                home=args.home,
                before_cursor=before_cursor,
                limit=limit,
                include_content=args.include_content,
            )
        else:
            if args.before_cursor is not None:
                print("before-cursor is only accepted for older-before mode.", file=sys.stderr)
                return 2
            result = read_local_main_conversation_latest_window(
                home=args.home,
                limit=limit,
                include_content=args.include_content,
            )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    print(json.dumps(local_main_conversation_window_to_json(result), sort_keys=True))
    return 0
```

Add JSON helpers:

```python
def local_main_conversation_result_to_json(result) -> dict[str, object]:
    return {
        "app_home": str(result.app_home),
        "command_name": result.command_name,
        "command_origin": result.command_origin,
        "state": result.state,
        "database_error": result.database_error,
        "conversation_id": result.conversation_id,
        "brane_type": result.brane_type,
        "source_event_id": result.source_event_id,
        "created_at": result.created_at,
        "designation_relation_id": result.designation_relation_id,
        "relation_type": result.relation_type,
        "designation_count": result.designation_count,
        "diagnostic": result.diagnostic,
    }


def local_main_conversation_window_to_json(result) -> dict[str, object]:
    return {
        "app_home": str(result.app_home),
        "database_error": result.database_error,
        "state": result.state,
        "conversation_id": result.conversation_id,
        "mode": result.mode,
        "limit": result.limit,
        "before_cursor": result.before_cursor,
        "returned_count": result.returned_count,
        "oldest_cursor": result.oldest_cursor,
        "newest_cursor": result.newest_cursor,
        "has_older": result.has_older,
        "include_content": result.include_content,
        "messages": [conversation_window_message_to_json(message) for message in result.messages],
    }
```

Use the existing `conversation_window_message_to_json` helper rather than
duplicating message content serialization.

- [ ] **Step 7: Run CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_conversations_main_help_describes_ensure_inspect_and_window tests.test_cli.BranespaceCliTests.test_conversations_main_ensure_creates_and_reuses_main tests.test_cli.BranespaceCliTests.test_conversations_main_window_latest_and_older_before tests.test_cli.BranespaceCliTests.test_conversations_main_window_rejects_invalid_older_before_cursor_without_home_creation -v
```

Expected: pass.

- [ ] **Step 8: Run full CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli -v
```

Expected: pass.

- [ ] **Step 9: Commit CLI surface**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add trusted local main conversation CLI"
```

Expected: commit succeeds.

## Task 6: Architecture And Performance Guards

**Files:**

- Modify: `tests/test_architecture.py`
- Modify: `tests/test_local_main_conversation.py`
- Modify: `tests/test_relation_adjacency.py`

- [ ] **Step 1: Add architecture guard for ADR-094 scope**

Add a test to `ArchitectureBoundaryTests`:

```python
def test_local_main_conversation_adds_no_http_shell_context_or_transcript_surface(self) -> None:
    forbidden_terms = (
        "core.conversations.local_main_conversation",
        "main_conversation_messages",
        "conversation_messages_latest",
        "current_conversation_id",
        "active_conversation_id",
        "context_composition",
        "compose_context",
        "conversation_context",
        "memory_retrieval",
        "agent_inbox",
    )
    allowed_python_paths = {
        Path("app/services/conversations/contracts.py"),
        Path("app/services/conversations/main_conversation.py"),
        Path("app/services/conversations/__init__.py"),
        Path("app/services/conversations/dtos.py"),
        Path("app/cli/main.py"),
    }
    allowed_plugin_paths = {
        Path("plugins/core.conversations/plugin.json"),
    }
    offenders = []

    for path in python_source_files_under(PACKAGE_ROOT):
        relative = path.relative_to(PACKAGE_ROOT)
        source = path.read_text(encoding="utf-8")
        if relative in allowed_python_paths:
            continue
        for term in forbidden_terms:
            if term in source:
                offenders.append(f"{relative} contains {term}")

    for path in python_source_and_plugin_manifest_files_under(PROJECT_ROOT / "plugins"):
        relative = path.relative_to(PROJECT_ROOT)
        source = path.read_text(encoding="utf-8")
        if relative in allowed_plugin_paths:
            continue
        for term in forbidden_terms:
            if term in source:
                offenders.append(f"{relative} contains {term}")

    http_root = PACKAGE_ROOT / "surfaces" / "http"
    for path in python_source_and_plugin_manifest_files_under(http_root):
        relative = path.relative_to(PROJECT_ROOT)
        source = path.read_text(encoding="utf-8")
        for route_path, method in sorted(registered_http_route_path_methods(path)):
            if "conversation" in route_path.casefold() and "main" in route_path.casefold():
                offenders.append(f"{relative} registers {method} {route_path}")
        for term in forbidden_terms:
            if term in source:
                offenders.append(f"{relative} contains {term}")

    for relative_path, source in shell_web_source_map(include_tests=False).items():
        if "generated" in Path(relative_path).parts:
            continue
        relative = Path("shell") / "web" / "src" / relative_path
        for term in forbidden_terms:
            if term in source:
                offenders.append(f"{relative} contains {term}")

    self.assertEqual(offenders, [])
```

If legitimate test helper references trip this guard, keep the allowlist narrow
and explicit. Do not broadly suppress `tests/`.

- [ ] **Step 2: Add synthetic bounded latest/older test**

In `tests/test_local_main_conversation.py`, add:

```python
def test_latest_and_older_windows_are_bounded_for_long_main_conversation(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        main = ensure_local_main_conversation(
            home=app_home,
            plugin_source_roots=(PROJECT_ROOT / "plugins",),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=None,
        )
        assert main.conversation_id is not None
        for index in range(150):
            append_text_message(
                home=app_home,
                plugin_source_roots=(PROJECT_ROOT / "plugins",),
                conversation_id=main.conversation_id,
                text=f"message {index}",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=None,
            )

        latest = read_local_main_conversation_latest_window(
            home=app_home,
            limit=5,
            include_content=False,
        )
        older = read_local_main_conversation_older_window(
            home=app_home,
            before_cursor=latest.oldest_cursor,
            limit=5,
            include_content=False,
        )

    self.assertEqual(latest.returned_count, 5)
    self.assertEqual(older.returned_count, 5)
    self.assertTrue(latest.has_older)
    self.assertTrue(older.has_older)
    self.assertEqual(len(latest.messages), 5)
    self.assertEqual(len(older.messages), 5)
    self.assertLess(older.newest_cursor or 0, latest.oldest_cursor or 0)
    self.assertTrue(all(message.content_object_count >= 0 for message in latest.messages))
```

This test does not prove every internal row count by itself; it locks in the
public bounded behavior. The relation-adjacency query-plan tests prove the
indexed physical query shape.

- [ ] **Step 3: Run focused architecture and main tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture tests.test_local_main_conversation tests.test_relation_adjacency -v
```

Expected: pass.

- [ ] **Step 4: Commit guards**

Run:

```bash
git add tests/test_architecture.py tests/test_local_main_conversation.py tests/test_relation_adjacency.py
git commit -m "Guard local main conversation boundary"
```

Expected: commit succeeds.

## Task 7: Final Verification

**Files:**

- No expected source changes unless verification exposes a real issue.

- [ ] **Step 1: Run focused ADR-094 suite**

Run:

```bash
.venv/bin/python -m unittest tests.test_relation_adjacency tests.test_local_main_conversation tests.test_cli tests.test_architecture -v
```

Expected: pass.

- [ ] **Step 2: Run lint**

Run:

```bash
.venv/bin/python -m ruff check .
```

Expected: pass.

- [ ] **Step 3: Run format check**

Run:

```bash
.venv/bin/python -m ruff format --check .
```

Expected: pass.

- [ ] **Step 4: Run whitespace check**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 5: Run full test suite**

Run:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Expected: pass.

- [ ] **Step 6: Manual local smoke**

Use a temporary home and verify commands without starting HTTP/Web Shell:

```bash
tmp_home="$(mktemp -d /tmp/branespace-main-conversation-XXXXXX)"
.venv/bin/python -m branespace init --home "$tmp_home"
.venv/bin/python -m branespace conversations main ensure --home "$tmp_home"
.venv/bin/python -m branespace conversations main ensure --home "$tmp_home"
conversation_id="$(.venv/bin/python -m branespace conversations main inspect --home "$tmp_home" | .venv/bin/python -c 'import json,sys; print(json.load(sys.stdin)["conversation_id"])')"
.venv/bin/python -m branespace conversations append-text-message "$conversation_id" --home "$tmp_home" --text "first main message"
.venv/bin/python -m branespace conversations append-text-message "$conversation_id" --home "$tmp_home" --text "second main message"
.venv/bin/python -m branespace conversations main window --mode latest --limit 1 --include-content --home "$tmp_home"
```

Expected:

- first ensure reports `state: created`;
- second ensure reports `state: found`;
- inspect reports the same conversation id;
- latest window returns one message;
- content appears only because `--include-content` was supplied.

If shell quoting makes the `conversation_id` helper awkward, use the printed
JSON manually. Do not turn this into a committed script.

- [ ] **Step 7: Final review**

Request code review over the feature range. The review must check:

- no kernel feature behavior was added;
- no HTTP/Web Shell route was added;
- no transcript table or conversation-specific projection was added;
- latest and older-before reads are physically bounded through
  `relation_adjacency`;
- duplicate/malformed local-main designations are diagnosed, not repaired;
- source plugin manifest remains inert.

Fix any Critical or Important findings before merging.
