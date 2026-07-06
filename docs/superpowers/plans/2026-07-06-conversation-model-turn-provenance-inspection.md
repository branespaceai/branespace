# Conversation Model Turn Provenance Inspection Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-093 by adding read-only trusted local provenance inspection for messages and terminal model invocation events created by `conversations model-turn`.

**Architecture:** Keep the kernel unchanged. Add one generic SQLite event read helper, then compose existing brane/relation/event facts in a transport-neutral conversation app-service query module; expose the result through CLI JSON only. Do not add HTTP/Web Shell behavior, mutations, migrations, transcript tables, turn projections, roles, authorship, context assembly, provider routing, or content reveal.

**Tech Stack:** Python, SQLite read-only helpers, existing app-service DTOs, existing CLI JSON patterns, `unittest`, Ruff.

---

## Scope Check

This plan implements only ADR-093:

- inspect model-turn provenance from a `core.message` brane id;
- inspect model-turn message links from a terminal `kernel.model.invocation.*`
  event id;
- return metadata-only terminal model invocation event fields;
- expose trusted local CLI commands under `branespace conversations provenance`;
- keep message content reveal in existing message/window reads, not in
  provenance inspection.

This plan does not implement:

- HTTP routes;
- Web Shell behavior;
- mutation commands;
- plugin source discovery changes;
- runtime plugin loading changes;
- migrations;
- transcript tables;
- conversation-turn projection tables;
- roles, authorship, participants, history assembly, memory, agents, tools,
  streaming, retries, defaults, or model routing changes.

## File Structure

Create:

- `branespace/app/services/conversations/provenance_queries.py`
  Transport-neutral read-only query module for ADR-093.
- `tests/test_conversation_model_turn_provenance_queries.py`
  Focused app-service tests for message-anchored and event-anchored
  provenance inspection.

Modify:

- `branespace/data_layer/sqlite/events/store.py`
  Add a generic read-only event lookup by id.
- `branespace/app/services/conversations/dtos.py`
  Add closed metadata DTOs for provenance inspection.
- `branespace/app/services/conversations/__init__.py`
  Export the new read-only query functions and DTOs.
- `branespace/app/cli/main.py`
  Add `conversations provenance message` and
  `conversations provenance invocation`.
- `tests/test_events.py`
  Cover event lookup by id and invalid event materialization.
- `tests/test_cli.py`
  Cover CLI JSON output and metadata-only behavior.
- `tests/test_architecture.py`
  Guard against HTTP/Web Shell/mutation/projection drift.

## Task 1: Accept ADR-093 Docs

**Files:**

- Modify: `docs/adr/ADR-093-trusted-local-conversation-model-turn-provenance-inspection-boundary.md`
- Modify: `docs/superpowers/specs/2026-07-06-conversation-model-turn-provenance-inspection-boundary-design.md`
- Create: `docs/superpowers/plans/2026-07-06-conversation-model-turn-provenance-inspection.md`

- [ ] **Step 1: Verify status wording**

Run:

```bash
rg -n "Draft|approval|Next Step|ADR-093 is accepted" docs/adr/ADR-093-trusted-local-conversation-model-turn-provenance-inspection-boundary.md docs/superpowers/specs/2026-07-06-conversation-model-turn-provenance-inspection-boundary-design.md
```

Expected: no matches.

- [ ] **Step 2: Verify docs whitespace**

Run:

```bash
git diff --check
```

Expected: no output.

- [ ] **Step 3: Commit accepted docs and plan**

Run:

```bash
git add -A
git commit -m "Accept conversation model turn provenance inspection boundary"
```

Expected: commit succeeds.

## Task 2: Generic Event Lookup By Id

**Files:**

- Modify: `branespace/data_layer/sqlite/events/store.py`
- Modify: `tests/test_events.py`

- [ ] **Step 1: Write failing event lookup tests**

Append these tests to `tests/test_events.py` inside the existing event test
class that already initializes a temporary database:

```python
def test_read_event_result_by_id_returns_materialized_event(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = initialized_database_path(tmpdir)
        with closing(connect_database(db_path)) as connection:
            event = SQLiteEventStore(connection).append(
                event_type="kernel.test.event",
                actor_id="tester",
                source="tests",
                payload={"ok": True},
            )

        result = read_event_result_by_id(db_path, event_id=event.id)

    self.assertIsNotNone(result)
    assert result is not None
    self.assertEqual(result.event_id, event.id)
    self.assertEqual(result.event_type, "kernel.test.event")
    self.assertEqual(result.sequence, event.sequence)
    self.assertIsNotNone(result.event)
    self.assertIsNone(result.error)


def test_read_event_result_by_id_returns_bounded_error_for_invalid_payload(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = initialized_database_path(tmpdir)
        with closing(connect_database(db_path)) as connection:
            event = SQLiteEventStore(connection).append(
                event_type="kernel.test.event",
                actor_id="tester",
                source="tests",
                payload={"ok": True},
            )
            connection.execute(
                "UPDATE events SET payload_json = ? WHERE id = ?",
                ("{", event.id),
            )

        result = read_event_result_by_id(db_path, event_id=event.id)

    self.assertIsNotNone(result)
    assert result is not None
    self.assertIsNone(result.event)
    self.assertIsNotNone(result.error)
    self.assertNotIn("{", result.error or "")


def test_read_event_result_by_id_returns_none_for_missing_event(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_path = initialized_database_path(tmpdir)

        result = read_event_result_by_id(db_path, event_id="missing-event")

    self.assertIsNone(result)
```

Add this test-local helper at the bottom of `tests/test_events.py`:

```python
def initialized_database_path(tmpdir: str) -> Path:
    app_home = Path(tmpdir) / "home"
    ensure_home(app_home)
    initialize_database(app_home)
    return database_path(app_home)
```

Import these names when missing:

```python
import tempfile
from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.data_layer.sqlite.events.store import read_event_result_by_id
```

- [ ] **Step 2: Run the failing tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_events -v
```

Expected: fail because `read_event_result_by_id` is not defined.

- [ ] **Step 3: Implement read_event_result_by_id**

In `branespace/data_layer/sqlite/events/store.py`, add:

```python
def read_event_result_by_id(path: Path, *, event_id: str) -> EventReadResult | None:
    normalized_event_id = require_non_empty("event_id", event_id)
    try:
        connection = connect_readonly_database(path)
        try:
            row = connection.execute(
                """
                SELECT sequence, id, event_type, actor_id, source, payload_json, created_at
                FROM events
                WHERE id = ?
                """,
                (normalized_event_id,),
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(str(exc)) from exc
    if row is None:
        return None
    return _event_read_result_from_row(row)
```

Do not add event writes, new indexes, migrations, or event-type filtering in
this helper.

- [ ] **Step 4: Run event tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_events -v
```

Expected: pass.

- [ ] **Step 5: Commit event lookup helper**

Run:

```bash
git add branespace/data_layer/sqlite/events/store.py tests/test_events.py
git commit -m "Add read-only event lookup by id"
```

Expected: commit succeeds.

## Task 3: Conversation Provenance Query DTOs And Service

**Files:**

- Create: `branespace/app/services/conversations/provenance_queries.py`
- Modify: `branespace/app/services/conversations/dtos.py`
- Modify: `branespace/app/services/conversations/__init__.py`
- Create: `tests/test_conversation_model_turn_provenance_queries.py`

- [ ] **Step 1: Write failing app-service tests**

Create `tests/test_conversation_model_turn_provenance_queries.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.conversations import (
    create_text_message,
    inspect_message_model_provenance,
    inspect_model_invocation_message_links,
    run_conversation_model_turn,
)
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.test_conversation_model_turns import CONVERSATION_PLUGIN_SOURCE_ROOT
from tests.test_model_inference_scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)


class ConversationModelTurnProvenanceQueryTests(unittest.TestCase):
    def test_message_anchor_returns_input_and_output_provenance_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed provenance",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            turn = run_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="private input text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            input_result = inspect_message_model_provenance(
                home=app_home,
                message_id=turn.user_message_id or "",
            )
            output_result = inspect_message_model_provenance(
                home=app_home,
                message_id=turn.model_output_message_id or "",
            )

        self.assertIsNone(input_result.database_error)
        self.assertTrue(input_result.found)
        self.assertEqual(input_result.relation_count, 1)
        self.assertEqual(
            input_result.relations[0].relation_type,
            "core.message.used_as_model_invocation_input",
        )
        self.assertEqual(input_result.relations[0].terminal_event_id, turn.terminal_event_id)
        self.assertEqual(input_result.relations[0].terminal_event.terminal_state, "completed")
        self.assertEqual(
            input_result.relations[0].terminal_event.selected_provider_id,
            SCOPED_MODEL_PROVIDER_ID,
        )
        self.assertEqual(output_result.relation_count, 1)
        self.assertEqual(
            output_result.relations[0].relation_type,
            "core.message.generated_by_model_invocation",
        )
        self.assertNotIn("private input text", repr(input_result))
        self.assertNotIn("scoped: private input text", repr(output_result))

    def test_invocation_anchor_returns_linked_input_and_output_messages(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed invocation",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            turn = run_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="invocation private text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_model_invocation_message_links(
                home=app_home,
                terminal_event_id=turn.terminal_event_id or "",
            )

        self.assertIsNone(result.database_error)
        self.assertTrue(result.terminal_event.found)
        self.assertEqual(result.terminal_event.terminal_state, "completed")
        self.assertEqual(result.relation_count, 2)
        self.assertEqual(
            {relation.message_id for relation in result.relations},
            {turn.user_message_id, turn.model_output_message_id},
        )
        self.assertNotIn("invocation private text", repr(result))
        self.assertNotIn("scoped: invocation private text", repr(result))

    def test_missing_database_does_not_create_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / "missing-home"

            result = inspect_message_model_provenance(
                home=app_home,
                message_id="missing-message",
            )

        self.assertEqual(result.database_error, "database missing")
        self.assertFalse(app_home.exists())
        self.assertEqual(result.relation_count, 0)

    def test_wrong_brane_type_reports_type_error_without_relations(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            created = create_text_message(
                home=app_home,
                plugin_source_roots=(CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root),
                text="wrong type private text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = inspect_message_model_provenance(
                home=app_home,
                message_id=created.conversation_id,
            )

        self.assertTrue(result.found)
        self.assertEqual(result.type_error, "expected core.message")
        self.assertEqual(result.relation_count, 0)
        self.assertNotIn("wrong type private text", repr(result))

    def test_malformed_relation_participant_is_reported_per_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed malformed",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            turn = run_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="malformed relation text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with connect_database(database_path(app_home)) as connection:
                connection.execute(
                    """
                    UPDATE relation_participants
                    SET role = 'not_message'
                    WHERE relation_id = ? AND role = 'message'
                    """,
                    (turn.input_provenance_relation_id,),
                )

            result = inspect_model_invocation_message_links(
                home=app_home,
                terminal_event_id=turn.terminal_event_id or "",
            )

        broken = [
            relation
            for relation in result.relations
            if relation.relation_id == turn.input_provenance_relation_id
        ][0]
        self.assertEqual(broken.relation_error, "message participant missing")
        self.assertNotIn("malformed relation text", repr(result))

    def test_invalid_terminal_event_payload_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            seed = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="seed invalid event",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            turn = run_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=seed.conversation_id,
                input_text="invalid event payload text",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            with connect_database(database_path(app_home)) as connection:
                connection.execute(
                    "UPDATE events SET payload_json = ? WHERE id = ?",
                    ('{"invocation_id":"x"}', turn.terminal_event_id),
                )

            result = inspect_message_model_provenance(
                home=app_home,
                message_id=turn.user_message_id or "",
            )

        self.assertEqual(
            result.relations[0].terminal_event.event_error,
            "terminal event payload invalid",
        )
        self.assertNotIn("invalid event payload text", repr(result))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the failing provenance query tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_model_turn_provenance_queries -v
```

Expected: fail because `inspect_message_model_provenance` and
`inspect_model_invocation_message_links` are not exported.

- [ ] **Step 3: Add DTOs**

Append these dataclasses to `branespace/app/services/conversations/dtos.py`:

```python
@dataclass(frozen=True)
class TerminalModelInvocationEventInspectResult:
    event_id: str
    found: bool
    event_type: str | None
    sequence: int | None
    created_at: str | None
    terminal_state: str | None
    caller_plugin_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_model_id: str | None
    request_schema_id: str | None
    response_schema_id: str | None
    provider_class: str | None
    data_egress_class: str | None
    connection_type_id: str | None
    authority_scope_schema_id: str | None
    authority_scope_digest: str | None
    terminal_reason: str | None
    event_error: str | None


@dataclass(frozen=True)
class MessageModelProvenanceRelationResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    created_at: str
    message_id: str | None
    terminal_event_id: str | None
    relation_error: str | None
    terminal_event: TerminalModelInvocationEventInspectResult


@dataclass(frozen=True)
class MessageModelProvenanceInspectResult:
    app_home: Path
    database_error: str | None
    message_id: str
    found: bool
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    type_error: str | None
    relation_count: int
    relations: tuple[MessageModelProvenanceRelationResult, ...]


@dataclass(frozen=True)
class ModelInvocationMessageLinksInspectResult:
    app_home: Path
    database_error: str | None
    terminal_event_id: str
    terminal_event: TerminalModelInvocationEventInspectResult
    relation_count: int
    relations: tuple[MessageModelProvenanceRelationResult, ...]
```

- [ ] **Step 4: Add provenance query module**

Create `branespace/app/services/conversations/provenance_queries.py` with this
module shape:

```python
from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.branes.store import BraneReadError, read_brane
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import EventReadError, read_event_result_by_id
from branespace.data_layer.sqlite.relations.store import RelationReadError, read_relations_for_target
from branespace.kernel.domain.branes import Relation, RelationTargetType, require_non_empty
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
    ModelInvocationValidationError,
    parse_model_invocation_terminal_payload,
)

from .contracts import (
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from .dtos import (
    MessageModelProvenanceInspectResult,
    MessageModelProvenanceRelationResult,
    ModelInvocationMessageLinksInspectResult,
    TerminalModelInvocationEventInspectResult,
)
from .queries import MAX_CONVERSATION_LIMIT, participant_for

PROVENANCE_RELATION_TYPES = (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
)
TERMINAL_MODEL_INVOCATION_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)


def inspect_message_model_provenance(
    *,
    home: Path | None,
    message_id: str,
) -> MessageModelProvenanceInspectResult:
    app_home = resolve_home(home)
    normalized_message_id = require_non_empty("message_id", message_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return MessageModelProvenanceInspectResult(
            app_home=app_home,
            database_error="database missing",
            message_id=normalized_message_id,
            found=False,
            brane_type=None,
            source_event_id=None,
            created_at=None,
            type_error=None,
            relation_count=0,
            relations=(),
        )

    try:
        brane = read_brane(db_path, normalized_message_id)
    except BraneReadError as exc:
        return MessageModelProvenanceInspectResult(
            app_home=app_home,
            database_error=str(exc),
            message_id=normalized_message_id,
            found=False,
            brane_type=None,
            source_event_id=None,
            created_at=None,
            type_error=None,
            relation_count=0,
            relations=(),
        )
    if brane is None:
        return MessageModelProvenanceInspectResult(
            app_home=app_home,
            database_error=None,
            message_id=normalized_message_id,
            found=False,
            brane_type=None,
            source_event_id=None,
            created_at=None,
            type_error=None,
            relation_count=0,
            relations=(),
        )
    if brane.brane_type != CORE_MESSAGE_BRANE_TYPE:
        return MessageModelProvenanceInspectResult(
            app_home=app_home,
            database_error=None,
            message_id=normalized_message_id,
            found=True,
            brane_type=brane.brane_type,
            source_event_id=brane.source_event_id,
            created_at=brane.created_at,
            type_error=f"expected {CORE_MESSAGE_BRANE_TYPE}",
            relation_count=0,
            relations=(),
        )

    try:
        relations = read_relations_for_target(
            db_path,
            target_type=RelationTargetType.BRANE.value,
            target_id=normalized_message_id,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return MessageModelProvenanceInspectResult(
            app_home=app_home,
            database_error=str(exc),
            message_id=normalized_message_id,
            found=True,
            brane_type=brane.brane_type,
            source_event_id=brane.source_event_id,
            created_at=brane.created_at,
            type_error=None,
            relation_count=0,
            relations=(),
        )

    provenance = tuple(
        provenance_relation_result(
            db_path=db_path,
            relation=relation,
            anchor_message_id=normalized_message_id,
            anchor_terminal_event_id=None,
        )
        for relation in relations
        if relation.relation_type in PROVENANCE_RELATION_TYPES
    )
    return MessageModelProvenanceInspectResult(
        app_home=app_home,
        database_error=None,
        message_id=normalized_message_id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=None,
        relation_count=len(provenance),
        relations=provenance,
    )


def inspect_model_invocation_message_links(
    *,
    home: Path | None,
    terminal_event_id: str,
) -> ModelInvocationMessageLinksInspectResult:
    app_home = resolve_home(home)
    normalized_terminal_event_id = require_non_empty("terminal_event_id", terminal_event_id)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return ModelInvocationMessageLinksInspectResult(
            app_home=app_home,
            database_error="database missing",
            terminal_event_id=normalized_terminal_event_id,
            terminal_event=missing_terminal_event(normalized_terminal_event_id),
            relation_count=0,
            relations=(),
        )

    terminal = terminal_event_result(db_path, normalized_terminal_event_id)
    try:
        relations = read_relations_for_target(
            db_path,
            target_type=RelationTargetType.EVENT.value,
            target_id=normalized_terminal_event_id,
            limit=MAX_CONVERSATION_LIMIT,
        )
    except RelationReadError as exc:
        return ModelInvocationMessageLinksInspectResult(
            app_home=app_home,
            database_error=str(exc),
            terminal_event_id=normalized_terminal_event_id,
            terminal_event=terminal,
            relation_count=0,
            relations=(),
        )

    provenance = tuple(
        provenance_relation_result(
            db_path=db_path,
            relation=relation,
            anchor_message_id=None,
            anchor_terminal_event_id=normalized_terminal_event_id,
        )
        for relation in relations
        if relation.relation_type in PROVENANCE_RELATION_TYPES
    )
    return ModelInvocationMessageLinksInspectResult(
        app_home=app_home,
        database_error=None,
        terminal_event_id=normalized_terminal_event_id,
        terminal_event=terminal,
        relation_count=len(provenance),
        relations=provenance,
    )
```

Add helper functions in the same module:

```python
def provenance_relation_result(
    *,
    db_path: Path,
    relation: Relation,
    anchor_message_id: str | None,
    anchor_terminal_event_id: str | None,
) -> MessageModelProvenanceRelationResult:
    message_participant = participant_for(
        relation,
        role="message",
        target_type=RelationTargetType.BRANE.value,
        target_id=anchor_message_id,
    )
    event_participant = participant_for(
        relation,
        role="model_invocation_event",
        target_type=RelationTargetType.EVENT.value,
        target_id=anchor_terminal_event_id,
    )
    relation_error = None
    if message_participant is None:
        relation_error = "message participant missing"
    elif event_participant is None:
        relation_error = "model invocation event participant missing"

    terminal_event_id = None if event_participant is None else event_participant.target_id
    terminal = (
        missing_terminal_event("")
        if terminal_event_id is None
        else terminal_event_result(db_path, terminal_event_id)
    )
    return MessageModelProvenanceRelationResult(
        relation_id=relation.id,
        relation_type=relation.relation_type,
        source_event_id=relation.source_event_id,
        created_at=relation.created_at,
        message_id=None if message_participant is None else message_participant.target_id,
        terminal_event_id=terminal_event_id,
        relation_error=relation_error,
        terminal_event=terminal,
    )


def terminal_event_result(
    db_path: Path,
    event_id: str,
) -> TerminalModelInvocationEventInspectResult:
    try:
        result = read_event_result_by_id(db_path, event_id=event_id)
    except EventReadError:
        return missing_terminal_event(event_id, event_error="terminal event unavailable")
    if result is None:
        return missing_terminal_event(event_id)
    if result.event is None:
        return TerminalModelInvocationEventInspectResult(
            event_id=result.event_id,
            found=True,
            event_type=result.event_type,
            sequence=result.sequence,
            created_at=result.created_at,
            terminal_state=None,
            caller_plugin_id=None,
            selected_provider_id=None,
            selected_provider_plugin_id=None,
            selected_model_id=None,
            request_schema_id=None,
            response_schema_id=None,
            provider_class=None,
            data_egress_class=None,
            connection_type_id=None,
            authority_scope_schema_id=None,
            authority_scope_digest=None,
            terminal_reason=None,
            event_error="terminal event invalid",
        )
    event = result.event
    if event.event_type not in TERMINAL_MODEL_INVOCATION_EVENT_TYPES:
        return terminal_event_error_result(result, "terminal event type unsupported")
    if event.source != MODEL_INVOCATION_EVENT_SOURCE:
        return terminal_event_error_result(result, "terminal event source unsupported")
    try:
        payload = parse_model_invocation_terminal_payload(event.payload)
    except ModelInvocationValidationError:
        return terminal_event_error_result(result, "terminal event payload invalid")

    return TerminalModelInvocationEventInspectResult(
        event_id=result.event_id,
        found=True,
        event_type=result.event_type,
        sequence=result.sequence,
        created_at=result.created_at,
        terminal_state=payload["terminal_state"],
        caller_plugin_id=payload["caller_plugin_id"],
        selected_provider_id=payload["selected_provider_id"],
        selected_provider_plugin_id=payload["selected_provider_plugin_id"],
        selected_model_id=payload["selected_model_id"],
        request_schema_id=payload["request_schema_id"],
        response_schema_id=payload["response_schema_id"],
        provider_class=payload["provider_class"],
        data_egress_class=payload["data_egress_class"],
        connection_type_id=payload["connection_type_id"],
        authority_scope_schema_id=payload["authority_scope_schema_id"],
        authority_scope_digest=payload["authority_scope_digest"],
        terminal_reason=payload["terminal_reason"],
        event_error=None,
    )


def terminal_event_error_result(
    result,
    event_error: str,
) -> TerminalModelInvocationEventInspectResult:
    return TerminalModelInvocationEventInspectResult(
        event_id=result.event_id,
        found=True,
        event_type=result.event_type,
        sequence=result.sequence,
        created_at=result.created_at,
        terminal_state=None,
        caller_plugin_id=None,
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_model_id=None,
        request_schema_id=None,
        response_schema_id=None,
        provider_class=None,
        data_egress_class=None,
        connection_type_id=None,
        authority_scope_schema_id=None,
        authority_scope_digest=None,
        terminal_reason=None,
        event_error=event_error,
    )


def missing_terminal_event(
    event_id: str,
    event_error: str = "terminal event not found",
) -> TerminalModelInvocationEventInspectResult:
    return TerminalModelInvocationEventInspectResult(
        event_id=event_id,
        found=False,
        event_type=None,
        sequence=None,
        created_at=None,
        terminal_state=None,
        caller_plugin_id=None,
        selected_provider_id=None,
        selected_provider_plugin_id=None,
        selected_model_id=None,
        request_schema_id=None,
        response_schema_id=None,
        provider_class=None,
        data_egress_class=None,
        connection_type_id=None,
        authority_scope_schema_id=None,
        authority_scope_digest=None,
        terminal_reason=None,
        event_error=event_error,
    )
```

If Ruff reports an untyped `result`, add:

```python
from branespace.data_layer.sqlite.events.store import EventReadResult
```

and annotate:

```python
def terminal_event_error_result(
    result: EventReadResult,
    event_error: str,
) -> TerminalModelInvocationEventInspectResult:
```

- [ ] **Step 5: Export DTOs and query functions**

In `branespace/app/services/conversations/__init__.py`, add imports:

```python
    MessageModelProvenanceInspectResult,
    MessageModelProvenanceRelationResult,
    ModelInvocationMessageLinksInspectResult,
    TerminalModelInvocationEventInspectResult,
```

and:

```python
from .provenance_queries import (
    inspect_message_model_provenance,
    inspect_model_invocation_message_links,
)
```

Add these names to `__all__`:

```python
    "MessageModelProvenanceInspectResult",
    "MessageModelProvenanceRelationResult",
    "ModelInvocationMessageLinksInspectResult",
    "TerminalModelInvocationEventInspectResult",
    "inspect_message_model_provenance",
    "inspect_model_invocation_message_links",
```

- [ ] **Step 6: Run provenance query tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_model_turn_provenance_queries -v
```

Expected: pass.

- [ ] **Step 7: Commit provenance query service**

Run:

```bash
git add branespace/app/services/conversations/dtos.py \
  branespace/app/services/conversations/__init__.py \
  branespace/app/services/conversations/provenance_queries.py \
  tests/test_conversation_model_turn_provenance_queries.py
git commit -m "Add conversation model turn provenance queries"
```

Expected: commit succeeds.

## Task 4: Trusted Local CLI Provenance Inspection

**Files:**

- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI tests**

Add this test to `tests/test_cli.py` near the existing
`conversations model-turn` tests:

```python
def test_conversations_provenance_message_reports_metadata_only(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home, plugin_source_root, _ = scoped_fixture(root)
        core_plugin_source_root = PROJECT_ROOT / "plugins"
        grant_scoped_model_infer(app_home, model_id="deterministic.echo")
        create_code, create_stdout, create_stderr = self.run_cli(
            [
                "conversations",
                "create-text-message",
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
                "--plugin-source-root",
                str(core_plugin_source_root),
                "--text",
                "seed cli provenance",
            ]
        )
        self.assertEqual(create_code, 0, create_stdout + create_stderr)
        created = loads(create_stdout)
        turn_code, turn_stdout, turn_stderr = self.run_cli(
            [
                "conversations",
                "model-turn",
                created["conversation_id"],
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
                "--plugin-source-root",
                str(core_plugin_source_root),
                "--caller-plugin-id",
                SCOPED_MODEL_CALLER_PLUGIN_ID,
                "--provider-id",
                SCOPED_MODEL_PROVIDER_ID,
                "--model-id",
                "deterministic.echo",
                "--text",
                "private cli provenance",
            ]
        )
        self.assertEqual(turn_code, 0, turn_stdout + turn_stderr)
        turn = loads(turn_stdout)

        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "provenance",
                "message",
                turn["user_message_id"],
                "--home",
                str(app_home),
            ]
        )

    self.assertEqual(code, 0, stdout + stderr)
    self.assertEqual(stderr, "")
    payload = loads(stdout)
    self.assertEqual(payload["message_id"], turn["user_message_id"])
    self.assertEqual(payload["relation_count"], 1)
    self.assertEqual(
        payload["relations"][0]["relation_type"],
        "core.message.used_as_model_invocation_input",
    )
    self.assertEqual(
        payload["relations"][0]["terminal_event"]["selected_provider_id"],
        SCOPED_MODEL_PROVIDER_ID,
    )
    self.assertNotIn("private cli provenance", stdout)
    self.assertNotIn("scoped: private cli provenance", stdout)


def test_conversations_provenance_invocation_reports_linked_messages(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home, plugin_source_root, _ = scoped_fixture(root)
        core_plugin_source_root = PROJECT_ROOT / "plugins"
        grant_scoped_model_infer(app_home, model_id="deterministic.echo")
        create_code, create_stdout, create_stderr = self.run_cli(
            [
                "conversations",
                "create-text-message",
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
                "--plugin-source-root",
                str(core_plugin_source_root),
                "--text",
                "seed cli invocation",
            ]
        )
        self.assertEqual(create_code, 0, create_stdout + create_stderr)
        created = loads(create_stdout)
        turn_code, turn_stdout, turn_stderr = self.run_cli(
            [
                "conversations",
                "model-turn",
                created["conversation_id"],
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
                "--plugin-source-root",
                str(core_plugin_source_root),
                "--caller-plugin-id",
                SCOPED_MODEL_CALLER_PLUGIN_ID,
                "--provider-id",
                SCOPED_MODEL_PROVIDER_ID,
                "--model-id",
                "deterministic.echo",
                "--text",
                "private cli invocation",
            ]
        )
        self.assertEqual(turn_code, 0, turn_stdout + turn_stderr)
        turn = loads(turn_stdout)

        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "provenance",
                "invocation",
                turn["terminal_event_id"],
                "--home",
                str(app_home),
            ]
        )

    self.assertEqual(code, 0, stdout + stderr)
    self.assertEqual(stderr, "")
    payload = loads(stdout)
    self.assertEqual(payload["terminal_event_id"], turn["terminal_event_id"])
    self.assertEqual(payload["relation_count"], 2)
    self.assertEqual(
        {relation["message_id"] for relation in payload["relations"]},
        {turn["user_message_id"], turn["model_output_message_id"]},
    )
    self.assertNotIn("private cli invocation", stdout)
    self.assertNotIn("scoped: private cli invocation", stdout)
```

- [ ] **Step 2: Run failing CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_conversations_provenance_message_reports_metadata_only tests.test_cli.BranespaceCliTests.test_conversations_provenance_invocation_reports_linked_messages -v
```

Expected: fail because `conversations provenance` is not registered.

- [ ] **Step 3: Wire CLI imports**

In `branespace/app/cli/main.py`, extend the conversations import block with:

```python
    MessageModelProvenanceInspectResult,
    MessageModelProvenanceRelationResult,
    ModelInvocationMessageLinksInspectResult,
    TerminalModelInvocationEventInspectResult,
    inspect_message_model_provenance,
    inspect_model_invocation_message_links,
```

- [ ] **Step 4: Register CLI parser**

After the `conversations messages` parser block and before
`create-text-message`, add:

```python
    conversations_provenance_parser = conversation_subcommands.add_parser(
        "provenance",
        help="Inspect trusted local conversation model-turn provenance.",
    )
    conversations_provenance_subcommands = conversations_provenance_parser.add_subparsers(
        dest="conversations_provenance_command",
        required=True,
    )
    conversations_provenance_message_parser = conversations_provenance_subcommands.add_parser(
        "message",
        help="Inspect model invocation provenance for one message brane.",
    )
    conversations_provenance_message_parser.add_argument(
        "message_id",
        help="Message brane id to inspect.",
    )
    add_home_argument(conversations_provenance_message_parser)
    conversations_provenance_message_parser.set_defaults(
        func=run_conversations_provenance_message,
    )

    conversations_provenance_invocation_parser = conversations_provenance_subcommands.add_parser(
        "invocation",
        help="Inspect message links for one terminal model invocation event.",
    )
    conversations_provenance_invocation_parser.add_argument(
        "terminal_event_id",
        help="Terminal model invocation event id to inspect.",
    )
    add_home_argument(conversations_provenance_invocation_parser)
    conversations_provenance_invocation_parser.set_defaults(
        func=run_conversations_provenance_invocation,
    )
```

Do not add plugin source root, provider, model, authority, content reveal, or
mutation flags.

- [ ] **Step 5: Add CLI handlers**

Add these handlers near the other `run_conversations_*` functions:

```python
def run_conversations_provenance_message(args: argparse.Namespace) -> int:
    try:
        result = inspect_message_model_provenance(
            home=args.home,
            message_id=args.message_id,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_message_model_provenance_result(result)
    return 0


def run_conversations_provenance_invocation(args: argparse.Namespace) -> int:
    try:
        result = inspect_model_invocation_message_links(
            home=args.home,
            terminal_event_id=args.terminal_event_id,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_model_invocation_message_links_result(result)
    return 0
```

- [ ] **Step 6: Add JSON printers**

Add these printer helpers near the other conversation result printers:

```python
def print_message_model_provenance_result(
    result: MessageModelProvenanceInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "message_id": result.message_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "relation_count": result.relation_count,
                "relations": [
                    provenance_relation_payload(relation)
                    for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def print_model_invocation_message_links_result(
    result: ModelInvocationMessageLinksInspectResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "terminal_event_id": result.terminal_event_id,
                "terminal_event": terminal_model_invocation_event_payload(
                    result.terminal_event,
                ),
                "relation_count": result.relation_count,
                "relations": [
                    provenance_relation_payload(relation)
                    for relation in result.relations
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def provenance_relation_payload(
    relation: MessageModelProvenanceRelationResult,
) -> dict[str, object]:
    return {
        "relation_id": relation.relation_id,
        "relation_type": relation.relation_type,
        "source_event_id": relation.source_event_id,
        "created_at": relation.created_at,
        "message_id": relation.message_id,
        "terminal_event_id": relation.terminal_event_id,
        "relation_error": relation.relation_error,
        "terminal_event": terminal_model_invocation_event_payload(
            relation.terminal_event,
        ),
    }


def terminal_model_invocation_event_payload(
    event: TerminalModelInvocationEventInspectResult,
) -> dict[str, object]:
    return {
        "event_id": event.event_id,
        "found": event.found,
        "event_type": event.event_type,
        "sequence": event.sequence,
        "created_at": event.created_at,
        "terminal_state": event.terminal_state,
        "caller_plugin_id": event.caller_plugin_id,
        "selected_provider_id": event.selected_provider_id,
        "selected_provider_plugin_id": event.selected_provider_plugin_id,
        "selected_model_id": event.selected_model_id,
        "request_schema_id": event.request_schema_id,
        "response_schema_id": event.response_schema_id,
        "provider_class": event.provider_class,
        "data_egress_class": event.data_egress_class,
        "connection_type_id": event.connection_type_id,
        "authority_scope_schema_id": event.authority_scope_schema_id,
        "authority_scope_digest": event.authority_scope_digest,
        "terminal_reason": event.terminal_reason,
        "event_error": event.event_error,
    }
```

- [ ] **Step 7: Run CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests.test_conversations_provenance_message_reports_metadata_only tests.test_cli.BranespaceCliTests.test_conversations_provenance_invocation_reports_linked_messages -v
```

Expected: pass.

- [ ] **Step 8: Commit CLI provenance inspection**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add trusted local provenance inspection CLI"
```

Expected: commit succeeds.

## Task 5: Architecture Guards And Manual Dogfood Notes

**Files:**

- Modify: `tests/test_architecture.py`
- Modify: `docs/superpowers/specs/2026-07-06-conversation-model-turn-provenance-inspection-boundary-design.md`

- [ ] **Step 1: Add architecture guard**

Add this test near the existing conversation model-turn architecture guards in
`tests/test_architecture.py`:

```python
def test_conversation_model_turn_provenance_inspection_has_no_http_or_web_shell_surface(
    self,
) -> None:
    forbidden_terms = (
        "conversations/provenance",
        "inspect_message_model_provenance",
        "inspect_model_invocation_message_links",
        "MessageModelProvenanceInspectResult",
        "ModelInvocationMessageLinksInspectResult",
    )
    offenders = []

    http_root = PACKAGE_ROOT / "surfaces" / "http"
    for path in python_source_and_plugin_manifest_files_under(http_root):
        relative = path.relative_to(PROJECT_ROOT)
        source = path.read_text(encoding="utf-8")
        for route_path, method in sorted(registered_http_route_path_methods(path)):
            if any(term.casefold() in route_path.casefold() for term in forbidden_terms):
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

- [ ] **Step 2: Add projection/migration guard**

Extend
`test_conversation_read_queries_add_no_conversation_specific_migrations` so
its `forbidden_terms` tuple includes:

```python
            "conversation_turns",
            "model_turns",
            "message_model_provenance",
            "model_invocation_message_links",
```

- [ ] **Step 3: Add manual dogfood checklist to spec**

Append this exact section to
`docs/superpowers/specs/2026-07-06-conversation-model-turn-provenance-inspection-boundary-design.md`:

````markdown
## Manual Dogfood Checklist

After implementation and automated verification, run an isolated local smoke
unless a stable home is explicitly requested:

- create temporary home;
- initialize branespace;
- install, enable, and activate required source plugins;
- configure one provider connection;
- grant exact provider/model authority;
- create one seed conversation;
- run one `conversations model-turn`;
- inspect provenance from the user message;
- inspect provenance from the output message;
- inspect message links from the terminal event;
- verify no command output reveals submitted text or model output unless using
  the existing separate message/window content reveal commands.

The dogfood result is evidence for ADR-093 only. It does not accept HTTP,
Web Shell behavior, provider defaults, model defaults, assistant identity,
roles, history assembly, memory, agents, streaming, or main conversation
semantics.
````

- [ ] **Step 4: Run architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: pass.

- [ ] **Step 5: Commit guards and dogfood notes**

Run:

```bash
git add tests/test_architecture.py \
  docs/superpowers/specs/2026-07-06-conversation-model-turn-provenance-inspection-boundary-design.md
git commit -m "Guard conversation provenance inspection boundary"
```

Expected: commit succeeds.

## Task 6: Focused And Full Verification

**Files:**

- No source edits unless verification finds a bug.

- [ ] **Step 1: Run focused ADR-093 tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_events tests.test_conversation_model_turn_provenance_queries tests.test_cli tests.test_architecture -v
```

Expected: pass.

- [ ] **Step 2: Run Ruff check**

Run:

```bash
.venv/bin/python -m ruff check .
```

Expected: `All checks passed!`

- [ ] **Step 3: Run Ruff format check**

Run:

```bash
.venv/bin/python -m ruff format --check .
```

Expected: all files already formatted.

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

Expected: all tests pass.

- [ ] **Step 6: Commit any verification fixes**

If verification required fixes, run:

```bash
git add -A
git commit -m "Stabilize conversation provenance inspection"
```

Expected: commit succeeds only when there are actual fixes. If no files
changed, skip this commit.

## Task 7: Isolated Manual Dogfood

**Files:**

- No source edits unless dogfood exposes a bug.

- [ ] **Step 1: Create isolated home path**

Run:

```bash
mktemp -d /tmp/branespace-provenance-XXXXXX
```

Expected: prints a temporary directory path. Use that path as `<DOGFOOD_HOME>`
for the remaining steps.

- [ ] **Step 2: Initialize home**

Run:

```bash
.venv/bin/python -m branespace init --home <DOGFOOD_HOME>
```

Expected: initialization succeeds.

- [ ] **Step 3: Prepare source plugins and local model authority**

Use the same provider stack already proven locally for ADR-087 or the
deterministic scoped test fixture if manual provider credentials are not
available. For a true local provider dogfood, use the existing Ollama
connection and authority commands already documented by ADR-087.

Expected: one explicit caller plugin, provider id, and model id are ready for
`conversations model-turn`.

- [ ] **Step 4: Create seed conversation**

Run the existing trusted local command with the chosen plugin source root:

```bash
.venv/bin/python -m branespace conversations create-text-message \
  --home <DOGFOOD_HOME> \
  --plugin-source-root plugins \
  --text "provenance seed"
```

Expected: JSON contains `conversation_id` and `message_id`.

- [ ] **Step 5: Run one model turn**

Run:

```bash
.venv/bin/python -m branespace conversations model-turn <conversation_id> \
  --home <DOGFOOD_HOME> \
  --plugin-source-root plugins \
  --caller-plugin-id <caller_plugin_id> \
  --provider-id <provider_id> \
  --model-id <model_id> \
  --text "provenance dogfood input"
```

Expected: JSON contains `state:"succeeded"`, `user_message_id`,
`model_output_message_id`, `terminal_event_id`,
`input_provenance_relation_id`, and `output_provenance_relation_id`, without
revealing model output text.

- [ ] **Step 6: Inspect user message provenance**

Run:

```bash
.venv/bin/python -m branespace conversations provenance message <user_message_id> \
  --home <DOGFOOD_HOME>
```

Expected: JSON contains relation type
`core.message.used_as_model_invocation_input` and terminal metadata.

- [ ] **Step 7: Inspect output message provenance**

Run:

```bash
.venv/bin/python -m branespace conversations provenance message <model_output_message_id> \
  --home <DOGFOOD_HOME>
```

Expected: JSON contains relation type
`core.message.generated_by_model_invocation` and terminal metadata.

- [ ] **Step 8: Inspect terminal event message links**

Run:

```bash
.venv/bin/python -m branespace conversations provenance invocation <terminal_event_id> \
  --home <DOGFOOD_HOME>
```

Expected: JSON contains both linked message ids and no prompt/output content.

- [ ] **Step 9: Record dogfood outcome in final response**

Report:

```text
Dogfood home: <DOGFOOD_HOME>
Provider path used: <provider_id>/<model_id>
User-message provenance: passed or failed
Output-message provenance: passed or failed
Terminal-event message links: passed or failed
Content leakage check: passed or failed
```

Do not commit local dogfood home data.

## Self-Review Checklist

- ADR-093 app-service reads are metadata-only.
- Message content reveal remains in existing message/window reads only.
- Terminal event metadata comes from ADR-080 payload validation.
- No plugin source roots are required for provenance reads.
- No provider call, secret resolution, authority grant, plugin activation, or
  runtime loading happens in provenance reads.
- No HTTP/Web Shell code changes are part of this plan.
- No migration or projection table is part of this plan.
- TDD order is explicit for event helper, app-service queries, CLI, and guards.
