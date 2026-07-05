# Trusted Local Conversation Model Turn Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-092 by adding a trusted local app-service and CLI command that appends one user message, invokes `model.infer`, and appends one model-output message with durable message/invocation provenance relations.

**Architecture:** Keep the kernel unchanged. The implementation composes existing app-service conversation graph writes and model inference invocation, adds only source contract declarations and small generic/event read helpers, and keeps HTTP/Web Shell, roles, history assembly, agents, memory, streaming, defaults, and transcript tables out of scope.

**Tech Stack:** Python, SQLite, existing app-service modules, source plugin manifests, `unittest`, Ruff.

---

## Scope Check

This plan implements only ADR-092:

- accepted source vocabulary for message/model-invocation provenance;
- a bounded way to find the model invocation terminal event created during one command;
- reusable conversation message graph helpers for text-block message content;
- trusted local model-turn orchestration under `branespace.app.services.conversations`;
- CLI wiring under `branespace conversations model-turn`;
- metadata-first output with explicit output reveal.

This plan does not implement:

- HTTP routes;
- Web Shell behavior;
- assistant identity;
- message roles or participants;
- conversation history assembly into model context;
- memory, embeddings, search, tools, agents, or streaming;
- provider/model defaults;
- retries, cancellation, or recovery;
- main, infinite, current, active, inbox, or project conversation semantics.

## File Structure

Create:

- `branespace/app/services/model_inference/invocation_event_queries.py`
  Reads the terminal `kernel.model.invocation.*` event for one invocation from
  events appended after a known sequence.
- `branespace/app/services/conversations/message_graph.py`
  Owns reusable trusted local message graph writes for text-block content and
  message/model-invocation provenance relations.
- `branespace/app/services/conversations/model_turns.py`
  Owns ADR-092 orchestration and DTO construction.
- `tests/test_model_inference_invocation_event_queries.py`
  Focused tests for model invocation terminal-event readback.
- `tests/test_conversation_model_turns.py`
  Focused app-service tests for ADR-092 success and failure boundaries.

Modify:

- `plugins/core.conversations/plugin.json`
  Adds the two inert relation type declarations.
- `branespace/app/services/conversations/contracts.py`
  Adds relation constants for model-turn provenance.
- `branespace/kernel/domain/message_content.py`
  Adds constructor helpers for multiple text blocks using the existing v1
  validator.
- `branespace/data_layer/sqlite/events/store.py`
  Adds `read_latest_event_sequence`.
- `branespace/app/services/conversations/commands.py`
  Reuses `message_graph.py` for existing create/append behavior where narrow
  and low-risk.
- `branespace/app/services/conversations/dtos.py`
  Adds model-turn result DTO.
- `branespace/app/services/conversations/__init__.py`
  Exports the model-turn service and DTO.
- `branespace/app/services/model_inference/__init__.py`
  Exports terminal-event readback DTO/helper for tests and app-service callers.
- `branespace/app/cli/main.py`
  Adds `branespace conversations model-turn`.
- `tests/test_message_content.py`
  Covers multi-block content construction.
- `tests/test_events.py`
  Covers latest event sequence readback.
- `tests/test_plugin_source_catalog.py`
  Verifies source catalog exposes the new relation declarations.
- `tests/test_architecture.py`
  Guards against transcript tables, HTTP/Web Shell routes, and direct plugin
  imports for the new slice.
- `tests/test_cli.py`
  Covers model-turn CLI output, explicit reveal, and sanitized failures.

## Task 1: Accept Source Vocabulary And Content-Block Constructor

**Files:**

- Modify: `plugins/core.conversations/plugin.json`
- Modify: `branespace/app/services/conversations/contracts.py`
- Modify: `branespace/kernel/domain/message_content.py`
- Modify: `tests/test_plugin_source_catalog.py`
- Modify: `tests/test_architecture.py`
- Modify: `tests/test_message_content.py`

- [ ] **Step 1: Write failing source catalog tests**

In `tests/test_plugin_source_catalog.py`, extend the core conversations
relation assertions so the expected relation set is exactly:

```python
{
    "core.conversation.has_message",
    "core.message.has_content_object",
    "core.message.used_as_model_invocation_input",
    "core.message.generated_by_model_invocation",
}
```

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_source_catalog -v
```

Expected: fail because the two provenance relation names are not declared.

- [ ] **Step 2: Add source contract constants and manifest declarations**

Update `branespace/app/services/conversations/contracts.py`:

```python
CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE = (
    "core.message.used_as_model_invocation_input"
)
CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE = (
    "core.message.generated_by_model_invocation"
)
```

Update `plugins/core.conversations/plugin.json` `relation_types` to:

```json
[
  "core.conversation.has_message",
  "core.message.has_content_object",
  "core.message.used_as_model_invocation_input",
  "core.message.generated_by_model_invocation"
]
```

Run:

```bash
.venv/bin/python -m unittest tests.test_plugin_source_catalog -v
```

Expected: pass.

- [ ] **Step 3: Write failing message-content multi-block test**

In `tests/test_message_content.py`, add:

```python
def test_message_content_bytes_from_text_blocks_preserves_block_order(self) -> None:
    content = message_content_bytes_from_text_blocks(("first", "second"))

    payload = message_content_payload_from_bytes(content)

    self.assertEqual(payload["schema_id"], "core.message.content.v1")
    self.assertEqual(
        payload["blocks"],
        (
            {"type": "text", "text": "first"},
            {"type": "text", "text": "second"},
        ),
    )
    self.assertEqual(
        content,
        (
            b'{"blocks":[{"text":"first","type":"text"},'
            b'{"text":"second","type":"text"}],"schema_id":"core.message.content.v1"}'
        ),
    )
```

Also add a rejection test:

```python
def test_message_content_bytes_from_text_blocks_rejects_empty_blocks(self) -> None:
    with self.assertRaises(MessageContentValidationError):
        message_content_bytes_from_text_blocks(("valid", ""))
```

Run:

```bash
.venv/bin/python -m unittest tests.test_message_content -v
```

Expected: fail because `message_content_bytes_from_text_blocks` does not
exist.

- [ ] **Step 4: Implement multi-block constructor**

In `branespace/kernel/domain/message_content.py`, add:

```python
def message_content_payload_from_text_blocks(text_blocks: Sequence[str]) -> Mapping[str, Any]:
    if isinstance(text_blocks, str | bytes | bytearray):
        raise MessageContentValidationError("text blocks must be a non-empty array.")
    return validate_message_content_payload(
        {
            "schema_id": MESSAGE_CONTENT_SCHEMA_ID,
            "blocks": [
                {
                    "type": MESSAGE_CONTENT_TEXT_BLOCK_TYPE,
                    "text": text,
                }
                for text in text_blocks
            ],
        }
    )


def message_content_bytes_from_text_blocks(text_blocks: Sequence[str]) -> bytes:
    return encode_message_content_payload(message_content_payload_from_text_blocks(text_blocks))
```

Update `message_content_payload_from_text` and
`message_content_bytes_from_text` to call the new helpers:

```python
def message_content_payload_from_text(text: str) -> Mapping[str, Any]:
    return message_content_payload_from_text_blocks((text,))


def message_content_bytes_from_text(text: str) -> bytes:
    return message_content_bytes_from_text_blocks((text,))
```

Run:

```bash
.venv/bin/python -m unittest tests.test_message_content -v
```

Expected: pass.

- [ ] **Step 5: Add architecture guard for source-only declarations**

In `tests/test_architecture.py`, extend the core conversations source catalog
guard to assert:

```python
self.assertIn(
    "core.message.used_as_model_invocation_input",
    core_conversations_manifest["relation_types"],
)
self.assertIn(
    "core.message.generated_by_model_invocation",
    core_conversations_manifest["relation_types"],
)
self.assertEqual(core_conversations_manifest["entrypoints"], {})
self.assertEqual(core_conversations_manifest["capabilities"]["provides"], [])
self.assertEqual(core_conversations_manifest["capabilities"]["requires"], [])
```

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: pass after the manifest change.

- [ ] **Step 6: Commit source vocabulary**

Run:

```bash
git add plugins/core.conversations/plugin.json \
  branespace/app/services/conversations/contracts.py \
  branespace/kernel/domain/message_content.py \
  tests/test_plugin_source_catalog.py \
  tests/test_architecture.py \
  tests/test_message_content.py
git commit -m "Declare conversation model invocation provenance contracts"
```

## Task 2: Add Bounded Model Invocation Terminal Event Readback

**Files:**

- Modify: `branespace/data_layer/sqlite/events/store.py`
- Create: `branespace/app/services/model_inference/invocation_event_queries.py`
- Modify: `branespace/app/services/model_inference/__init__.py`
- Modify: `tests/test_events.py`
- Create: `tests/test_model_inference_invocation_event_queries.py`

- [ ] **Step 1: Write failing latest event sequence test**

In `tests/test_events.py`, add:

```python
def test_read_latest_event_sequence_returns_zero_for_empty_ledger(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(app_home)

        sequence = read_latest_event_sequence(database_path(app_home))

    self.assertEqual(sequence, 0)


def test_read_latest_event_sequence_returns_current_max_sequence(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = ensure_home(Path(tmpdir) / ".branespace")
        initialize_database(app_home)
        with closing(connect_database(database_path(app_home))) as connection:
            store = SQLiteEventStore(connection)
            store.append(event_type="kernel.first", actor_id=None, source="test", payload={})
            second = store.append(
                event_type="kernel.second",
                actor_id=None,
                source="test",
                payload={},
            )

        sequence = read_latest_event_sequence(database_path(app_home))

    self.assertEqual(sequence, second.sequence)
```

Run:

```bash
.venv/bin/python -m unittest tests.test_events -v
```

Expected: fail because `read_latest_event_sequence` does not exist.

- [ ] **Step 2: Implement latest event sequence readback**

In `branespace/data_layer/sqlite/events/store.py`, add:

```python
def read_latest_event_sequence(path: Path) -> int:
    try:
        connection = connect_readonly_database(path)
        try:
            row = connection.execute(
                "SELECT COALESCE(MAX(sequence), 0) AS latest_sequence FROM events"
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise EventReadError(str(exc)) from exc
    return int(row["latest_sequence"])
```

Run:

```bash
.venv/bin/python -m unittest tests.test_events -v
```

Expected: pass.

- [ ] **Step 3: Write failing terminal-event query tests**

Create `tests/test_model_inference_invocation_event_queries.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.model_inference.invocation_event_queries import (
    read_model_invocation_terminal_event_after,
)
from branespace.app.services.model_inference.invocation_events import (
    MODEL_PROVIDER_FAILED_REASON,
    MODEL_RESPONSE_VALID_REASON,
    model_invocation_context_from_prepared,
    record_model_invocation_terminal_event,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import read_latest_event_sequence
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
)
from tests.test_model_inference_invocation_events import prepared_scoped_invocation
from tests.test_model_inference_scoped_authority import (
    grant_scoped_model_infer,
    scoped_fixture,
)


class ModelInferenceInvocationEventQueryTests(unittest.TestCase):
    def test_reads_completed_terminal_event_for_invocation_after_sequence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None
            before = read_latest_event_sequence(database_path(app_home))
            completed = record_model_invocation_terminal_event(
                app_home=app_home,
                context=context,
                terminal_state="completed",
                terminal_reason=MODEL_RESPONSE_VALID_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            )

            result = read_model_invocation_terminal_event_after(
                database_path(app_home),
                invocation_id=context.invocation_id,
                after_sequence=before,
            )

        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.event_id, completed.id)
        self.assertEqual(result.sequence, completed.sequence)
        self.assertEqual(result.event_type, MODEL_INVOCATION_COMPLETED_EVENT_TYPE)
        self.assertEqual(result.terminal_state, "completed")

    def test_ignores_terminal_event_before_sequence_and_other_invocation_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            prepared = prepared_scoped_invocation(app_home, plugin_source_root)
            context = model_invocation_context_from_prepared(prepared)
            assert context is not None
            record_model_invocation_terminal_event(
                app_home=app_home,
                context=context,
                terminal_state="failed",
                terminal_reason=MODEL_PROVIDER_FAILED_REASON,
                provider_error_type="provider_error",
                provider_error_reason=MODEL_PROVIDER_FAILED_REASON,
                response_error=None,
            )
            after = read_latest_event_sequence(database_path(app_home))

            result = read_model_invocation_terminal_event_after(
                database_path(app_home),
                invocation_id=context.invocation_id,
                after_sequence=after,
            )
            other = read_model_invocation_terminal_event_after(
                database_path(app_home),
                invocation_id="different-invocation",
                after_sequence=0,
            )

        self.assertIsNone(result)
        self.assertIsNone(other)
```

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_invocation_event_queries -v
```

Expected: fail because `invocation_event_queries.py` does not exist.

- [ ] **Step 4: Implement terminal-event query helper**

Create `branespace/app/services/model_inference/invocation_event_queries.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from branespace.data_layer.sqlite.events.store import read_event_results_by_types_after
from branespace.kernel.domain.events import require_non_empty
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)

_TERMINAL_EVENT_TYPES = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)


@dataclass(frozen=True)
class ModelInvocationTerminalEventResult:
    sequence: int
    event_id: str
    event_type: str
    terminal_state: str


def read_model_invocation_terminal_event_after(
    path: Path,
    *,
    invocation_id: str,
    after_sequence: int,
) -> ModelInvocationTerminalEventResult | None:
    normalized_invocation_id = require_non_empty("invocation_id", invocation_id)
    results = read_event_results_by_types_after(
        path,
        event_types=_TERMINAL_EVENT_TYPES,
        after_sequence=after_sequence,
        limit=50,
    )
    matches: list[ModelInvocationTerminalEventResult] = []
    for result in results:
        if result.event is None:
            continue
        payload = result.event.payload
        if payload.get("invocation_id") != normalized_invocation_id:
            continue
        terminal_state = payload.get("terminal_state")
        if not isinstance(terminal_state, str):
            continue
        matches.append(
            ModelInvocationTerminalEventResult(
                sequence=result.sequence,
                event_id=result.event_id,
                event_type=result.event_type,
                terminal_state=terminal_state,
            )
        )
    if not matches:
        return None
    return matches[-1]
```

Export the helper from `branespace/app/services/model_inference/__init__.py`:

```python
from .invocation_event_queries import (
    ModelInvocationTerminalEventResult,
    read_model_invocation_terminal_event_after,
)
```

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_invocation_event_queries -v
```

Expected: pass.

- [ ] **Step 5: Run focused model event tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_events tests.test_model_inference_invocation_events tests.test_model_inference_invocation_event_queries -v
```

Expected: pass.

- [ ] **Step 6: Commit terminal-event readback**

Run:

```bash
git add branespace/data_layer/sqlite/events/store.py \
  branespace/app/services/model_inference/invocation_event_queries.py \
  branespace/app/services/model_inference/__init__.py \
  tests/test_events.py \
  tests/test_model_inference_invocation_event_queries.py
git commit -m "Add model invocation terminal event readback"
```

## Task 3: Extract Reusable Conversation Message Graph Writes

**Files:**

- Create: `branespace/app/services/conversations/message_graph.py`
- Modify: `branespace/app/services/conversations/commands.py`
- Modify: `branespace/app/services/conversations/dtos.py`
- Modify: `tests/test_conversation_commands.py`

- [ ] **Step 1: Write failing provenance graph tests**

In `tests/test_conversation_commands.py`, add tests that call a new helper
directly:

```python
def test_record_message_model_invocation_relation_links_message_to_event(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home = initialized_home(tmpdir)
        created = create_text_message(
            home=app_home,
            plugin_source_roots=(PROJECT_ROOT / "plugins",),
            text="input relation source",
            command_origin="local.cli",
        )
        event = append_fixture_event(app_home, event_type="kernel.model.invocation.completed")

        relation_id = record_message_model_invocation_relation(
            app_home=app_home,
            message_id=created.message_id,
            terminal_event_id=event.id,
            relation_type=CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
            actor_id="ai.branespace.core.local_model_caller",
        )

        relations = read_relations_for_target(
            database_path(app_home),
            target_type="brane",
            target_id=created.message_id,
            limit=10,
        )
    self.assertIn(relation_id, {relation.id for relation in relations})
```

Add helper imports for:

```python
from branespace.app.services.conversations.message_graph import (
    record_message_model_invocation_relation,
)
from branespace.app.services.conversations.contracts import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
```

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_commands -v
```

Expected: fail because `message_graph.py` does not exist.

- [ ] **Step 2: Create `message_graph.py` DTO and text-block writer**

Create `branespace/app/services/conversations/message_graph.py` with:

```python
from __future__ import annotations

from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_database,
    database_path,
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
from branespace.kernel.domain.events import EventValidationError
from branespace.kernel.domain.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    MessageContentValidationError,
    message_content_bytes_from_text_blocks,
)
from branespace.kernel.domain.objects import ObjectStoreIntegrityError
from branespace.kernel.services.branes.service import BraneRegistryService

from .contracts import (
    CORE_CONVERSATION_BRANE_TYPE,
    CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
    CORE_MESSAGE_BRANE_TYPE,
    CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE,
)

MESSAGE_GRAPH_OPERATION_ERRORS = (
    BraneValidationError,
    EventValidationError,
    TransactionError,
    *DATABASE_OPERATION_ERRORS,
)


class MessageGraphWriteError(RuntimeError):
    """Raised when trusted local message graph facts cannot be recorded."""


@dataclass(frozen=True)
class MessageGraphRecord:
    message_id: str
    content_object_id: str
    content_size_bytes: int
    conversation_message_relation_id: str
    message_content_relation_id: str
    content_schema_id: str = MESSAGE_CONTENT_SCHEMA_ID
```

Add `record_text_blocks_message_for_conversation` by moving the current
`commands.py` `_record_text_message_for_conversation` graph write into this
module and changing the text input to:

```python
text_blocks: Sequence[str]
content_bytes = message_content_bytes_from_text_blocks(tuple(text_blocks))
```

When catching validation or persistence errors, raise:

```python
MessageGraphWriteError("message content is invalid.")
MessageGraphWriteError("message content object could not be stored.")
MessageGraphWriteError("conversation graph could not be recorded.")
```

- [ ] **Step 3: Add provenance relation writer**

In `message_graph.py`, add:

```python
def record_message_model_invocation_relation(
    *,
    app_home: Path,
    message_id: str,
    terminal_event_id: str,
    relation_type: str,
    actor_id: str | None,
) -> str:
    try:
        with closing(connect_database(database_path(app_home))) as connection:
            registry = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=SQLiteRelationStore(connection),
                events=SQLiteEventStore(connection),
                transactions=SQLiteUnitOfWork(connection),
            )
            with SQLiteUnitOfWork(connection).transaction():
                message = registry.get_brane(message_id)
                if message is None or message.brane_type != CORE_MESSAGE_BRANE_TYPE:
                    raise BraneValidationError("expected core.message.")
                relation = registry.create_relation_in_current_transaction(
                    relation_type=relation_type,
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
                    actor_id=actor_id,
                )
    except MESSAGE_GRAPH_OPERATION_ERRORS:
        raise MessageGraphWriteError("message provenance relation could not be recorded.") from None
    return relation.id
```

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_commands -v
```

Expected: the new provenance test passes.

- [ ] **Step 4: Refactor existing append path onto graph helper**

In `branespace/app/services/conversations/commands.py`, replace the body of
`_record_text_message_for_conversation` with a call to:

```python
record = record_text_blocks_message_for_conversation(
    app_home=app_home,
    conversation_id=conversation_id,
    text_blocks=(text,),
    actor_id=actor_id,
)
return (
    record.message_id,
    record.content_object_id,
    record.content_size_bytes,
    record.conversation_message_relation_id,
    record.message_content_relation_id,
)
```

Import:

```python
from .message_graph import MessageGraphWriteError, record_text_blocks_message_for_conversation
```

Catch `MessageGraphWriteError` in `_record_text_message_for_conversation` and
raise `ConversationCommandError(str(exc))`.

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_commands tests.test_conversation_queries tests.test_cli -v
```

Expected: pass.

- [ ] **Step 5: Commit message graph helper**

Run:

```bash
git add branespace/app/services/conversations/message_graph.py \
  branespace/app/services/conversations/commands.py \
  branespace/app/services/conversations/dtos.py \
  tests/test_conversation_commands.py
git commit -m "Extract trusted conversation message graph writes"
```

## Task 4: Implement Trusted Local Conversation Model Turn App Service

**Files:**

- Create: `branespace/app/services/conversations/model_turns.py`
- Modify: `branespace/app/services/conversations/dtos.py`
- Modify: `branespace/app/services/conversations/__init__.py`
- Modify: `tests/test_conversation_model_turns.py`

- [ ] **Step 1: Write failing success test**

Create `tests/test_conversation_model_turns.py` with a success test:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.conversations import (
    create_text_message,
    run_conversation_model_turn,
    window_conversation_messages,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import read_events_by_type
from branespace.data_layer.sqlite.relations.store import read_relations_for_target
from branespace.kernel.domain.branes import RelationTargetType
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from tests.test_model_inference_scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)


class ConversationModelTurnTests(unittest.TestCase):
    def test_successful_turn_appends_user_and_model_output_with_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
                text="seed",
                command_origin="local.cli",
            )

            result = run_conversation_model_turn(
                home=app_home,
                plugin_source_roots=(plugin_source_root,),
                conversation_id=created.conversation_id,
                input_text="hello turn",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                command_origin="local.cli",
                actor_id="local-user",
                reveal_output=False,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
            )
            events = read_events_by_type(
                database_path(app_home),
                event_types=(
                    MODEL_INVOCATION_STARTED_EVENT_TYPE,
                    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                ),
            )
            output_relations = read_relations_for_target(
                database_path(app_home),
                target_type=RelationTargetType.BRANE.value,
                target_id=result.model_output_message_id,
                limit=10,
            )

        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.reason, "conversation model turn completed.")
        self.assertIsNotNone(result.user_message_id)
        self.assertIsNotNone(result.model_output_message_id)
        self.assertIsNotNone(result.input_provenance_relation_id)
        self.assertIsNotNone(result.output_provenance_relation_id)
        self.assertEqual(result.output_text_blocks, ())
        self.assertEqual(window.returned_count, 3)
        revealed = [
            text
            for message in window.messages
            for content in message.content_objects
            for text in content.text_blocks
        ]
        self.assertEqual(revealed, ["seed", "hello turn", "scoped: hello turn"])
        self.assertEqual(
            [event.event_type for event in events],
            [MODEL_INVOCATION_STARTED_EVENT_TYPE, MODEL_INVOCATION_COMPLETED_EVENT_TYPE],
        )
        self.assertIn(
            "core.message.generated_by_model_invocation",
            {relation.relation_type for relation in output_relations},
        )
```

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_model_turns -v
```

Expected: fail because `run_conversation_model_turn` does not exist.

- [ ] **Step 2: Add model-turn DTO**

In `branespace/app/services/conversations/dtos.py`, add:

```python
@dataclass(frozen=True)
class ConversationModelTurnResult:
    app_home: Path
    command_name: str
    command_origin: str
    state: str
    reason: str
    conversation_id: str
    user_message_id: str | None
    user_content_object_id: str | None
    model_invocation_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_model_id: str
    terminal_event_id: str | None
    terminal_event_type: str | None
    trace_state: str | None
    trace_event_id: str | None
    model_output_message_id: str | None
    output_content_object_id: str | None
    input_provenance_relation_id: str | None
    output_provenance_relation_id: str | None
    output_text_blocks: tuple[str, ...]
```

- [ ] **Step 3: Implement pre-admission helper**

Create `branespace/app/services/conversations/model_turns.py` and define:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.model_inference import (
    invoke_model_inference_with_trace,
    local_model_inference_request_payload,
)
from branespace.app.services.model_inference.invocation_event_queries import (
    read_model_invocation_terminal_event_after,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.data_layer.sqlite.events.store import read_latest_event_sequence
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import ModelInferenceResponse
from branespace.kernel.domain.model_invocations import MODEL_INVOCATION_COMPLETED_EVENT_TYPE
from branespace.kernel.ports.secrets import SecretVault

from .commands import (
    CONVERSATION_COMMAND_POLICY,
    ConversationCommandError,
    _require_core_conversations_source_contract,
    _require_existing_conversation,
    require_conversation_command_allowed,
)
from .contracts import (
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from .dtos import ConversationModelTurnResult
from .message_graph import (
    MessageGraphWriteError,
    record_message_model_invocation_relation,
    record_text_blocks_message_for_conversation,
)

CONVERSATION_MODEL_TURN_COMMAND = "kernel.conversations.model_turn"
CONVERSATION_MODEL_TURN_COMPLETED_REASON = "conversation model turn completed."
```

Add `CONVERSATION_MODEL_TURN_COMMAND` to `CONVERSATION_COMMAND_POLICY`
descriptors in `commands.py` or define a separate policy in `model_turns.py`
with `LOCAL_CLI_COMMAND_ORIGIN`.

In `run_conversation_model_turn`, validate before mutation:

```python
require_conversation_command_allowed(CONVERSATION_MODEL_TURN_COMMAND, command_origin, actor_id)
app_home = resolve_home(home)
_require_core_conversations_source_contract(plugin_source_roots)
_require_existing_conversation(app_home, conversation_id)
payload = local_model_inference_request_payload(input_text=input_text, model_id=model_id)
```

Call `invoke_model_inference_with_trace` only after appending the user message.
Use `read_latest_event_sequence(database_path(app_home))` immediately before
the model invocation.

- [ ] **Step 4: Implement successful turn path**

In `run_conversation_model_turn`, after pre-admission:

```python
user_record = record_text_blocks_message_for_conversation(
    app_home=app_home,
    conversation_id=conversation_id,
    text_blocks=(input_text,),
    actor_id=actor_id,
)
before_model_events = read_latest_event_sequence(database_path(app_home))
traced = invoke_model_inference_with_trace(
    home=app_home,
    caller_plugin_id=caller_plugin_id,
    command_origin=command_origin or LOCAL_CLI_COMMAND_ORIGIN,
    payload=payload,
    provider_id=provider_id,
    plugin_source_roots=plugin_source_roots,
    vault=vault,
)
invocation = traced.invocation_result
request_envelope = invocation.request_envelope
invocation_id = getattr(request_envelope, "invocation_id", None)
terminal = (
    read_model_invocation_terminal_event_after(
        database_path(app_home),
        invocation_id=invocation_id,
        after_sequence=before_model_events,
    )
    if isinstance(invocation_id, str)
    else None
)
```

Record the input provenance relation when `terminal is not None`.

Only append output when:

```python
invocation.invocation_state == "succeeded"
traced.trace_state == "recorded"
terminal is not None
terminal.event_type == MODEL_INVOCATION_COMPLETED_EVENT_TYPE
```

Then derive:

```python
response = ModelInferenceResponse.from_payload(invocation.response_envelope.data)
text_outputs = response.text_outputs
```

Append output:

```python
output_record = record_text_blocks_message_for_conversation(
    app_home=app_home,
    conversation_id=conversation_id,
    text_blocks=text_outputs,
    actor_id=caller_plugin_id,
)
output_relation_id = record_message_model_invocation_relation(
    app_home=app_home,
    message_id=output_record.message_id,
    terminal_event_id=terminal.event_id,
    relation_type=CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
    actor_id=caller_plugin_id,
)
```

Return `ConversationModelTurnResult` with `output_text_blocks=()` unless
`reveal_output=True`; when revealing, set `output_text_blocks=text_outputs`.

- [ ] **Step 5: Implement failure result helper**

Add a local helper:

```python
def _failed_result(
    *,
    app_home: Path,
    command_origin: str | None,
    conversation_id: str,
    selected_model_id: str,
    reason: str,
    user_record: MessageGraphRecord | None = None,
    invocation_id: str | None = None,
    selected_provider_id: str | None = None,
    selected_provider_plugin_id: str | None = None,
    terminal_event_id: str | None = None,
    terminal_event_type: str | None = None,
    trace_state: str | None = None,
    trace_event_id: str | None = None,
    input_provenance_relation_id: str | None = None,
) -> ConversationModelTurnResult:
    return ConversationModelTurnResult(
        app_home=app_home,
        command_name=CONVERSATION_MODEL_TURN_COMMAND,
        command_origin=command_origin if command_origin is not None else "<missing>",
        state="failed",
        reason=reason,
        conversation_id=conversation_id,
        user_message_id=None if user_record is None else user_record.message_id,
        user_content_object_id=None if user_record is None else user_record.content_object_id,
        model_invocation_id=invocation_id,
        selected_provider_id=selected_provider_id,
        selected_provider_plugin_id=selected_provider_plugin_id,
        selected_model_id=selected_model_id,
        terminal_event_id=terminal_event_id,
        terminal_event_type=terminal_event_type,
        trace_state=trace_state,
        trace_event_id=trace_event_id,
        model_output_message_id=None,
        output_content_object_id=None,
        input_provenance_relation_id=input_provenance_relation_id,
        output_provenance_relation_id=None,
        output_text_blocks=(),
    )
```

Use sanitized reasons:

```python
"conversation model turn pre-admission failed."
"conversation model turn user message could not be recorded."
"conversation model turn model invocation failed."
"conversation model turn trace was not recorded."
"conversation model turn terminal event was not recorded."
"conversation model turn output message could not be recorded."
```

- [ ] **Step 6: Add failure boundary tests**

In `tests/test_conversation_model_turns.py`, add:

```python
def test_authority_denial_appends_no_user_message(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
        created = create_text_message(
            home=app_home,
            plugin_source_roots=(plugin_source_root,),
            text="seed",
            command_origin="local.cli",
        )

        result = run_conversation_model_turn(
            home=app_home,
            plugin_source_roots=(plugin_source_root,),
            conversation_id=created.conversation_id,
            input_text="blocked turn",
            caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
            provider_id=SCOPED_MODEL_PROVIDER_ID,
            model_id="deterministic.echo",
            command_origin="local.cli",
        )
        window = window_conversation_messages(
            home=app_home,
            conversation_id=created.conversation_id,
            limit=10,
            include_content=True,
        )

    self.assertEqual(result.state, "failed")
    self.assertIsNone(result.user_message_id)
    self.assertEqual(window.returned_count, 1)
```

Add:

```python
def test_provider_failure_keeps_user_message_without_output_message(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        app_home, plugin_source_root, _ = scoped_fixture(
            Path(tmpdir),
            provider_raises=True,
        )
        grant_scoped_model_infer(app_home, model_id="deterministic.echo")
        created = create_text_message(
            home=app_home,
            plugin_source_roots=(plugin_source_root,),
            text="seed",
            command_origin="local.cli",
        )

        result = run_conversation_model_turn(
            home=app_home,
            plugin_source_roots=(plugin_source_root,),
            conversation_id=created.conversation_id,
            input_text="provider fail",
            caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
            provider_id=SCOPED_MODEL_PROVIDER_ID,
            model_id="deterministic.echo",
            command_origin="local.cli",
        )
        window = window_conversation_messages(
            home=app_home,
            conversation_id=created.conversation_id,
            limit=10,
            include_content=True,
        )

    self.assertEqual(result.state, "failed")
    self.assertIsNotNone(result.user_message_id)
    self.assertIsNone(result.model_output_message_id)
    self.assertEqual(window.returned_count, 2)
```

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_model_turns -v
```

Expected: pass.

- [ ] **Step 7: Export service**

Update `branespace/app/services/conversations/__init__.py`:

```python
from .model_turns import (
    CONVERSATION_MODEL_TURN_COMMAND,
    run_conversation_model_turn,
)
from .dtos import ConversationModelTurnResult
```

Add to `__all__`:

```python
"CONVERSATION_MODEL_TURN_COMMAND",
"ConversationModelTurnResult",
"run_conversation_model_turn",
```

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_model_turns -v
```

Expected: pass.

- [ ] **Step 8: Commit app-service model turn**

Run:

```bash
git add branespace/app/services/conversations/model_turns.py \
  branespace/app/services/conversations/dtos.py \
  branespace/app/services/conversations/__init__.py \
  tests/test_conversation_model_turns.py
git commit -m "Add trusted local conversation model turn service"
```

## Task 5: Add Trusted Local CLI Command

**Files:**

- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI success test**

In `tests/test_cli.py`, add:

```python
def test_conversations_model_turn_reports_metadata_without_revealing_output_by_default(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home, plugin_source_root, _ = scoped_fixture(root)
        grant_scoped_model_infer(app_home, model_id="deterministic.echo")
        create_code, create_stdout, create_stderr = self.run_cli(
            [
                "conversations",
                "create-text-message",
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
                "--text",
                "seed cli turn",
            ]
        )
        self.assertEqual(create_code, 0, create_stdout + create_stderr)
        created = loads(create_stdout)

        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "model-turn",
                created["conversation_id"],
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
                "--caller-plugin-id",
                SCOPED_MODEL_CALLER_PLUGIN_ID,
                "--provider-id",
                SCOPED_MODEL_PROVIDER_ID,
                "--model-id",
                "deterministic.echo",
                "--text",
                "hello cli turn",
            ]
        )

    self.assertEqual(code, 0, stdout + stderr)
    self.assertEqual(stderr, "")
    payload = loads(stdout)
    self.assertEqual(payload["state"], "succeeded")
    self.assertRegex(payload["user_message_id"], r"^[0-9a-f-]{36}$")
    self.assertRegex(payload["model_output_message_id"], r"^[0-9a-f-]{36}$")
    self.assertEqual(payload["output_text_blocks"], [])
    self.assertNotIn("hello cli turn", stdout)
    self.assertNotIn("scoped: hello cli turn", stdout)
```

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.CliTests.test_conversations_model_turn_reports_metadata_without_revealing_output_by_default -v
```

Expected: fail because the CLI command does not exist.

- [ ] **Step 2: Add parser and runner**

In `branespace/app/cli/main.py`, under the conversations subcommands, add:

```python
conversations_model_turn_parser = conversation_subcommands.add_parser(
    "model-turn",
    help="Run one trusted local conversation model turn.",
)
conversations_model_turn_parser.add_argument(
    "conversation_id",
    help="Existing core.conversation brane id.",
)
add_home_argument(conversations_model_turn_parser)
add_plugin_source_roots_argument(conversations_model_turn_parser)
conversations_model_turn_parser.add_argument("--caller-plugin-id", required=True)
conversations_model_turn_parser.add_argument("--provider-id", required=True)
conversations_model_turn_parser.add_argument("--model-id", required=True)
conversations_model_turn_parser.add_argument("--text")
conversations_model_turn_parser.add_argument("--actor-id")
conversations_model_turn_parser.add_argument(
    "--reveal-output",
    action="store_true",
    help="Reveal generated output text in trusted local output.",
)
conversations_model_turn_parser.set_defaults(func=run_conversations_model_turn)
```

Add runner:

```python
def run_conversations_model_turn(args: argparse.Namespace) -> int:
    text = args.text if args.text is not None else sys.stdin.read()
    try:
        result = run_conversation_model_turn(
            home=args.home,
            plugin_source_roots=args.plugin_source_roots,
            conversation_id=args.conversation_id,
            input_text=text,
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
            reveal_output=args.reveal_output,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    print_conversation_model_turn_result(result)
    return 0 if result.state == "succeeded" else 1
```

Add JSON printer:

```python
def print_conversation_model_turn_result(result: ConversationModelTurnResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "state": result.state,
                "reason": result.reason,
                "conversation_id": result.conversation_id,
                "user_message_id": result.user_message_id,
                "user_content_object_id": result.user_content_object_id,
                "model_invocation_id": result.model_invocation_id,
                "selected_provider_id": result.selected_provider_id,
                "selected_provider_plugin_id": result.selected_provider_plugin_id,
                "selected_model_id": result.selected_model_id,
                "terminal_event_id": result.terminal_event_id,
                "terminal_event_type": result.terminal_event_type,
                "trace_state": result.trace_state,
                "trace_event_id": result.trace_event_id,
                "model_output_message_id": result.model_output_message_id,
                "output_content_object_id": result.output_content_object_id,
                "input_provenance_relation_id": result.input_provenance_relation_id,
                "output_provenance_relation_id": result.output_provenance_relation_id,
                "output_text_blocks": list(result.output_text_blocks),
            },
            indent=2,
            sort_keys=True,
        )
    )
```

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.CliTests.test_conversations_model_turn_reports_metadata_without_revealing_output_by_default -v
```

Expected: pass.

- [ ] **Step 3: Add explicit reveal and failure CLI tests**

In `tests/test_cli.py`, add:

```python
def test_conversations_model_turn_reveals_output_only_with_flag(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home, plugin_source_root, _ = scoped_fixture(root)
        grant_scoped_model_infer(app_home, model_id="deterministic.echo")
        create_code, create_stdout, create_stderr = self.run_cli(
            [
                "conversations",
                "create-text-message",
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
                "--text",
                "seed reveal",
            ]
        )
        self.assertEqual(create_code, 0, create_stdout + create_stderr)
        created = loads(create_stdout)

        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "model-turn",
                created["conversation_id"],
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
                "--caller-plugin-id",
                SCOPED_MODEL_CALLER_PLUGIN_ID,
                "--provider-id",
                SCOPED_MODEL_PROVIDER_ID,
                "--model-id",
                "deterministic.echo",
                "--text",
                "hello reveal",
                "--reveal-output",
            ]
        )

    self.assertEqual(code, 0, stdout + stderr)
    self.assertEqual(stderr, "")
    payload = loads(stdout)
    self.assertEqual(payload["state"], "succeeded")
    self.assertEqual(payload["output_text_blocks"], ["scoped: hello reveal"])
```

Add:

```python
def test_conversations_model_turn_authority_denial_returns_nonzero_without_echoing_text(self) -> None:
    with tempfile.TemporaryDirectory() as tmpdir:
        root = Path(tmpdir)
        app_home, plugin_source_root, _ = scoped_fixture(root)
        create_code, create_stdout, create_stderr = self.run_cli(
            [
                "conversations",
                "create-text-message",
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
                "--text",
                "seed blocked",
            ]
        )
        self.assertEqual(create_code, 0, create_stdout + create_stderr)
        created = loads(create_stdout)

        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "model-turn",
                created["conversation_id"],
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
                "--caller-plugin-id",
                SCOPED_MODEL_CALLER_PLUGIN_ID,
                "--provider-id",
                SCOPED_MODEL_PROVIDER_ID,
                "--model-id",
                "deterministic.echo",
                "--text",
                "blocked secret text",
            ]
        )

    self.assertEqual(code, 1)
    self.assertEqual(stderr, "")
    payload = loads(stdout)
    self.assertEqual(payload["state"], "failed")
    self.assertNotIn("blocked secret text", stdout)
    self.assertNotIn("blocked secret text", stderr)
```

Run:

```bash
.venv/bin/python -m unittest tests.test_cli -v
```

Expected: pass.

- [ ] **Step 4: Commit CLI command**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add trusted local conversation model turn CLI"
```

## Task 6: Architecture Guards And Full Verification

**Files:**

- Modify: `tests/test_architecture.py`
- Review: `docs/adr/ADR-092-trusted-local-conversation-model-turn-boundary.md`
- Review: `docs/superpowers/specs/2026-07-05-trusted-local-conversation-model-turn-boundary-design.md`

- [ ] **Step 1: Add architecture guard for no HTTP/Web Shell route**

In `tests/test_architecture.py`, add or extend a guard:

```python
def test_conversation_model_turn_has_no_http_or_web_shell_surface(self) -> None:
    forbidden_patterns = (
        "model-turn",
        "run_conversation_model_turn",
        "CONVERSATION_MODEL_TURN_COMMAND",
    )
    http_files = list((PROJECT_ROOT / "branespace" / "surfaces" / "http").rglob("*.py"))
    shell_files = list((PROJECT_ROOT / "shell").rglob("*")) if (PROJECT_ROOT / "shell").exists() else []
    for path in [*http_files, *[p for p in shell_files if p.is_file()]]:
        text = path.read_text(encoding="utf-8")
        for pattern in forbidden_patterns:
            self.assertNotIn(pattern, text, str(path))
```

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: pass.

- [ ] **Step 2: Add architecture guard for no transcript table**

In `tests/test_architecture.py`, add:

```python
def test_conversation_model_turn_does_not_add_transcript_table(self) -> None:
    migration_text = "\n".join(
        path.read_text(encoding="utf-8")
        for path in (PROJECT_ROOT / "branespace" / "data_layer" / "sqlite" / "migrations").glob("*.sql")
    )
    forbidden = (
        "conversation_messages",
        "message_transcript",
        "chat_messages",
        "assistant_messages",
    )
    for token in forbidden:
        self.assertNotIn(token, migration_text)
```

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: pass.

- [ ] **Step 3: Run focused verification**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_message_content \
  tests.test_events \
  tests.test_model_inference_invocation_events \
  tests.test_model_inference_invocation_event_queries \
  tests.test_conversation_commands \
  tests.test_conversation_queries \
  tests.test_conversation_model_turns \
  tests.test_cli \
  tests.test_architecture \
  -v
```

Expected: all tests pass.

- [ ] **Step 4: Run full verification**

Run:

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m ruff check .
.venv/bin/python -m ruff format --check .
git diff --check
```

Expected: all commands pass.

- [ ] **Step 5: Commit final guards**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard conversation model turn boundary"
```

## Execution Notes

Run the implementation on a feature branch such as:

```bash
git switch -c codex/conversation-model-turn
```

Keep commits task-sized. If any task reveals that terminal event ids need to
flow directly through model inference DTOs instead of readback, stop and
re-evaluate the design before widening generic invocation result types.
