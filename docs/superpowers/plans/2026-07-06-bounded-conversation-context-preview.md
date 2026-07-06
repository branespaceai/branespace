# Bounded Conversation Context Preview Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-096 by adding a read-only trusted local context preview for existing conversations.

**Architecture:** Add a plugin-shaped app-service bridge under `branespace.app.services.conversations` that reads a bounded latest relation-adjacency window, decodes only bounded candidate message content, applies whole-message text budgets newest-first, and returns metadata-first DTOs. Expose it through trusted local CLI JSON only. Do not change model-turn execution, call providers, add HTTP/Web Shell behavior, add migrations, or put context composition in the kernel.

**Tech Stack:** Python 3.14, dataclasses, SQLite read adapters, local object store, argparse CLI, unittest, ruff.

---

## Scope

Build only:

```text
branespace conversations context preview <conversation-id>
```

The command returns a context-selection packet. It does not produce a prompt, call a provider, append events, create branes, create relations, write objects, activate plugins, load runtime plugins, or reveal selected text unless `--reveal-selected-text` is supplied.

## File Map

- Modify: `branespace/app/services/conversations/commands.py`
  Add the trusted local command descriptor `kernel.conversations.context.preview`.
- Modify: `branespace/app/services/conversations/dtos.py`
  Add context-preview DTOs.
- Create: `branespace/app/services/conversations/context_preview.py`
  Implement read-only bounded context preview.
- Modify: `branespace/app/services/conversations/__init__.py`
  Export DTOs, constants, and `preview_context_for_conversation`.
- Modify: `branespace/app/cli/main.py`
  Add `conversations context preview`, sanitized parsing, handler, and JSON printer.
- Create: `tests/test_conversation_context_preview.py`
  App-service tests for bounded selection, metadata-only output, explicit reveal, invalid inputs, read-only behavior, and corrupt content handling.
- Modify: `tests/test_cli.py`
  CLI tests for help text, metadata-only context preview, explicit reveal, and sanitized invalid input.
- Modify: `tests/test_architecture.py`
  Add `context_preview.py` to the app-services allow-list and guard against kernel/HTTP/Web Shell/provider/model-turn drift.
- Modify: `docs/adr/ADR-096-bounded-conversation-context-composition-boundary.md`
  Mark implementation status notes after completion.
- Modify: `docs/superpowers/specs/2026-07-06-bounded-conversation-context-composition-boundary-design.md`
  Mark implementation status notes after completion.

## Naming Constraint

Do not introduce the exact snake-case symbol `conversation_context` in Python source. The existing ADR-094 local-main guard intentionally forbids that term. Use these names:

```text
context_preview.py
ContextPreviewResult
ContextPreviewMessageResult
ContextPreviewContentResult
preview_context_for_conversation
```

## Task 1: App-Service Tests

**Files:**
- Create: `tests/test_conversation_context_preview.py`

- [ ] **Step 1: Write the failing app-service tests**

Create `tests/test_conversation_context_preview.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.conversations.context_preview as context_preview_service
from branespace.app.services.conversations import (
    ConversationCommandError,
    append_text_message,
    create_text_message,
    preview_context_for_conversation,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path, initialize_database
from branespace.data_layer.sqlite.events.store import read_events_after
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOTS = (PROJECT_ROOT / "plugins",)


class ConversationContextPreviewTests(unittest.TestCase):
    def test_preview_selects_newest_whole_messages_and_hides_text_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_four_messages(app_home)

            result = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                message_limit=4,
                text_character_budget=4,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=False,
            )

        self.assertIsNone(result.database_error)
        self.assertTrue(result.found)
        self.assertEqual(result.mode, "latest")
        self.assertEqual(result.effective_message_limit, 4)
        self.assertEqual(result.effective_text_character_budget, 4)
        self.assertEqual(result.fetched_count, 4)
        self.assertEqual(result.candidate_count, 4)
        self.assertEqual(result.included_count, 2)
        self.assertEqual(result.omitted_count, 2)
        self.assertTrue(result.has_older is False)
        self.assertEqual([message.included for message in result.messages], [False, False, True, True])
        self.assertEqual(
            [message.omission_reason for message in result.messages],
            ["text_budget_exceeded", "text_budget_exceeded", None, None],
        )
        self.assertEqual([message.text_character_count for message in result.messages], [2, 2, 2, 2])
        self.assertEqual(
            [
                content.text_blocks
                for message in result.messages
                for content in message.content_objects
            ],
            [(), (), (), ()],
        )
        self.assertNotIn("m0", repr(result))
        self.assertNotIn("m1", repr(result))
        self.assertNotIn("m2", repr(result))
        self.assertNotIn("m3", repr(result))

    def test_preview_reveals_only_selected_text_when_explicitly_requested(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_four_messages(app_home)

            result = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                message_limit=4,
                text_character_budget=4,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=True,
            )

        self.assertEqual(
            [
                content.text_blocks
                for message in result.messages
                for content in message.content_objects
            ],
            [(), (), ("m2",), ("m3",)],
        )

    def test_preview_uses_bounded_latest_adjacency_read_and_remains_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = seed_four_messages(app_home)
            before_events = read_events_after(database_path(app_home), after_sequence=0, limit=100)
            original_latest = context_preview_service.read_relation_adjacency_latest_window
            observed_limits: list[int] = []

            def recording_latest_window(*args, **kwargs):
                observed_limits.append(kwargs["limit"])
                return original_latest(*args, **kwargs)

            with patch.object(
                context_preview_service,
                "read_relation_adjacency_latest_window",
                side_effect=recording_latest_window,
            ):
                result = preview_context_for_conversation(
                    home=app_home,
                    conversation_id=created.conversation_id,
                    message_limit=3,
                    text_character_budget=6,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            after_events = read_events_after(database_path(app_home), after_sequence=0, limit=100)

        self.assertEqual(observed_limits, [4])
        self.assertEqual(result.fetched_count, 4)
        self.assertEqual(result.candidate_count, 3)
        self.assertEqual(before_events, after_events)

    def test_preview_rejects_invalid_origin_and_limits_without_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(ConversationCommandError, "not allowed"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=1,
                    text_character_budget=1,
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                )
            with self.assertRaisesRegex(ValueError, "message_limit must be positive"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=0,
                    text_character_budget=1,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
            with self.assertRaisesRegex(ValueError, "text_character_budget must be positive"):
                preview_context_for_conversation(
                    home=app_home,
                    conversation_id="missing",
                    message_limit=1,
                    text_character_budget=0,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

        self.assertFalse(app_home.exists())

    def test_preview_reports_missing_and_wrong_type_conversations_without_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="message brane text",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            missing = preview_context_for_conversation(
                home=app_home,
                conversation_id="missing-conversation",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            wrong_type = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.message_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

        self.assertFalse(missing.found)
        self.assertIsNone(missing.type_error)
        self.assertEqual(missing.messages, ())
        self.assertTrue(wrong_type.found)
        self.assertEqual(wrong_type.type_error, "expected core.conversation")
        self.assertEqual(wrong_type.messages, ())
        self.assertNotIn("message brane text", repr(wrong_type))

    def test_preview_omits_corrupt_content_without_echoing_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)
            created = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="safe before corruption",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            object_path = (
                app_home
                / "objects"
                / "sha256"
                / created.content_object_id[:2]
                / created.content_object_id
            )
            object_path.write_bytes(b"corrupt secret preview bytes")

            result = preview_context_for_conversation(
                home=app_home,
                conversation_id=created.conversation_id,
                message_limit=1,
                text_character_budget=100,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_selected_text=True,
            )

        self.assertEqual(result.included_count, 0)
        self.assertEqual(result.omitted_count, 1)
        self.assertEqual(result.messages[0].omission_reason, "content_unavailable")
        self.assertEqual(result.messages[0].content_objects[0].content_state, "integrity_error")
        self.assertEqual(result.messages[0].content_objects[0].text_blocks, ())
        self.assertNotIn("corrupt secret preview bytes", repr(result))
        self.assertNotIn("safe before corruption", repr(result))


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_database(app_home)
    return app_home


def seed_four_messages(app_home: Path):
    created = create_text_message(
        home=app_home,
        plugin_source_roots=PLUGIN_SOURCE_ROOTS,
        text="m0",
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    for text in ("m1", "m2", "m3"):
        append_text_message(
            home=app_home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            conversation_id=created.conversation_id,
            text=text,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
    return created


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the app-service tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_context_preview -v
```

Expected: fail with an import error for `preview_context_for_conversation` or `branespace.app.services.conversations.context_preview`.

## Task 2: DTOs And Trusted Command Descriptor

**Files:**
- Modify: `branespace/app/services/conversations/dtos.py`
- Modify: `branespace/app/services/conversations/commands.py`

- [ ] **Step 1: Add context-preview DTOs**

Append these dataclasses to `branespace/app/services/conversations/dtos.py`:

```python
@dataclass(frozen=True)
class ContextPreviewContentResult:
    relation_id: str
    object_id: str | None
    content_state: str
    content_schema_id: str | None
    text_block_count: int
    text_character_count: int
    content_error: str | None
    text_blocks: tuple[str, ...]


@dataclass(frozen=True)
class ContextPreviewMessageResult:
    relation_id: str
    relation_type: str
    source_event_id: str
    source_event_sequence: int
    message_id: str | None
    relation_error: str | None
    included: bool
    omission_reason: str | None
    text_character_count: int
    content_objects: tuple[ContextPreviewContentResult, ...]


@dataclass(frozen=True)
class ContextPreviewResult:
    app_home: Path
    command_name: str
    command_origin: str
    database_error: str | None
    conversation_id: str
    found: bool
    brane_type: str | None
    source_event_id: str | None
    created_at: str | None
    type_error: str | None
    mode: str
    requested_message_limit: int
    effective_message_limit: int
    requested_text_character_budget: int
    effective_text_character_budget: int
    fetched_count: int
    candidate_count: int
    included_count: int
    omitted_count: int
    oldest_cursor: int | None
    newest_cursor: int | None
    has_older: bool
    reveal_selected_text: bool
    messages: tuple[ContextPreviewMessageResult, ...]
```

- [ ] **Step 2: Add the trusted command descriptor**

In `branespace/app/services/conversations/commands.py`, add this constant beside the existing command constants:

```python
CONVERSATION_CONTEXT_PREVIEW_COMMAND = "kernel.conversations.context.preview"
```

Add this descriptor to `CONVERSATION_COMMAND_POLICY`:

```python
CommandDescriptor(
    name=CONVERSATION_CONTEXT_PREVIEW_COMMAND,
    allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
),
```

- [ ] **Step 3: Run the app-service tests to verify the import failure changes**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_context_preview -v
```

Expected: fail because `preview_context_for_conversation` is not implemented or exported yet.

- [ ] **Step 4: Commit DTOs and command descriptor**

Run:

```bash
git add branespace/app/services/conversations/dtos.py \
  branespace/app/services/conversations/commands.py \
  tests/test_conversation_context_preview.py
git commit -m "Add conversation context preview test contract"
```

## Task 3: Context Preview App Service

**Files:**
- Create: `branespace/app/services/conversations/context_preview.py`
- Modify: `branespace/app/services/conversations/__init__.py`
- Test: `tests/test_conversation_context_preview.py`

- [ ] **Step 1: Create the focused context preview module**

Create `branespace/app/services/conversations/context_preview.py`:

```python
from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.branes.store import BraneReadError, read_brane
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    database_path,
)
from branespace.data_layer.sqlite.relations.store import (
    RelationAdjacencyEntry,
    RelationReadError,
    read_relation_adjacency_latest_window,
)
from branespace.kernel.domain.branes import Brane, BraneValidationError, RelationTargetType
from branespace.kernel.domain.message_content import MESSAGE_CONTENT_SCHEMA_ID

from .commands import (
    CONVERSATION_CONTEXT_PREVIEW_COMMAND,
    ConversationCommandError,
    require_conversation_command_allowed,
)
from .contracts import CORE_CONVERSATION_BRANE_TYPE, CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE
from .dtos import (
    ContextPreviewContentResult,
    ContextPreviewMessageResult,
    ContextPreviewResult,
)
from .queries import conversation_window_message, validate_limit

CONTEXT_PREVIEW_MODE_LATEST = "latest"
DEFAULT_CONTEXT_MESSAGE_LIMIT = 20
MAX_CONTEXT_MESSAGE_LIMIT = 100
DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET = 12_000
MAX_CONTEXT_TEXT_CHARACTER_BUDGET = 200_000


def preview_context_for_conversation(
    *,
    home: Path | None,
    conversation_id: str,
    command_origin: str | None,
    message_limit: int = DEFAULT_CONTEXT_MESSAGE_LIMIT,
    text_character_budget: int = DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET,
    reveal_selected_text: bool = False,
) -> ContextPreviewResult:
    require_conversation_command_allowed(
        CONVERSATION_CONTEXT_PREVIEW_COMMAND,
        command_origin,
        actor_id=None,
    )
    app_home = resolve_home(home)
    normalized_message_limit = validate_context_message_limit(message_limit)
    normalized_text_budget = validate_text_character_budget(text_character_budget)
    db_path = database_path(app_home)
    if not db_path.is_file():
        return empty_context_preview(
            app_home=app_home,
            command_origin=command_origin,
            conversation_id=conversation_id,
            database_error="database missing",
            message_limit=normalized_message_limit,
            text_character_budget=normalized_text_budget,
            reveal_selected_text=reveal_selected_text,
        )

    try:
        brane = read_brane(db_path, conversation_id)
    except (BraneReadError, BraneValidationError, *DATABASE_OPERATION_ERRORS) as exc:
        return empty_context_preview(
            app_home=app_home,
            command_origin=command_origin,
            conversation_id=conversation_id,
            database_error=str(exc),
            message_limit=normalized_message_limit,
            text_character_budget=normalized_text_budget,
            reveal_selected_text=reveal_selected_text,
        )
    if brane is None:
        return empty_context_preview(
            app_home=app_home,
            command_origin=command_origin,
            conversation_id=conversation_id,
            database_error=None,
            message_limit=normalized_message_limit,
            text_character_budget=normalized_text_budget,
            reveal_selected_text=reveal_selected_text,
        )
    if brane.brane_type != CORE_CONVERSATION_BRANE_TYPE:
        return empty_context_preview(
            app_home=app_home,
            command_origin=command_origin,
            conversation_id=conversation_id,
            database_error=None,
            message_limit=normalized_message_limit,
            text_character_budget=normalized_text_budget,
            reveal_selected_text=reveal_selected_text,
            found=True,
            brane=brane,
            type_error=f"expected {CORE_CONVERSATION_BRANE_TYPE}",
        )

    try:
        entries = read_relation_adjacency_latest_window(
            db_path,
            anchor_target_type=RelationTargetType.BRANE.value,
            anchor_target_id=conversation_id,
            relation_type=CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE,
            limit=normalized_message_limit + 1,
        )
    except RelationReadError as exc:
        return empty_context_preview(
            app_home=app_home,
            command_origin=command_origin,
            conversation_id=conversation_id,
            database_error=str(exc),
            message_limit=normalized_message_limit,
            text_character_budget=normalized_text_budget,
            reveal_selected_text=reveal_selected_text,
            found=True,
            brane=brane,
        )

    object_store = LocalObjectStore(root=app_home / "objects")
    candidate_entries = entries[:normalized_message_limit]
    candidates_desc = tuple(
        context_candidate_from_entry(
            entry,
            db_path=db_path,
            conversation_id=conversation_id,
            object_store=object_store,
        )
        for entry in candidate_entries
    )
    selected_desc = select_candidates_newest_first(
        candidates_desc,
        text_character_budget=normalized_text_budget,
        reveal_selected_text=reveal_selected_text,
    )
    messages = tuple(reversed(selected_desc))
    included = tuple(message for message in messages if message.included)

    return ContextPreviewResult(
        app_home=app_home,
        command_name=CONVERSATION_CONTEXT_PREVIEW_COMMAND,
        command_origin=command_origin or "<missing>",
        database_error=None,
        conversation_id=conversation_id,
        found=True,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
        type_error=None,
        mode=CONTEXT_PREVIEW_MODE_LATEST,
        requested_message_limit=message_limit,
        effective_message_limit=normalized_message_limit,
        requested_text_character_budget=text_character_budget,
        effective_text_character_budget=normalized_text_budget,
        fetched_count=len(entries),
        candidate_count=len(candidate_entries),
        included_count=len(included),
        omitted_count=len(messages) - len(included),
        oldest_cursor=min((message.source_event_sequence for message in included), default=None),
        newest_cursor=max((message.source_event_sequence for message in included), default=None),
        has_older=len(entries) > normalized_message_limit,
        reveal_selected_text=reveal_selected_text,
        messages=messages,
    )


def validate_context_message_limit(value: int) -> int:
    try:
        return validate_limit(value)
    except ValueError as exc:
        message = str(exc).replace("limit", "message_limit")
        raise ValueError(message) from exc


def validate_text_character_budget(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("text_character_budget must be an integer.")
    if value < 1:
        raise ValueError("text_character_budget must be positive.")
    if value > MAX_CONTEXT_TEXT_CHARACTER_BUDGET:
        raise ValueError(
            f"text_character_budget must not exceed {MAX_CONTEXT_TEXT_CHARACTER_BUDGET}."
        )
    return value
```

- [ ] **Step 2: Add candidate conversion and budget selection helpers**

Append this code to `context_preview.py`:

```python
def context_candidate_from_entry(
    entry: RelationAdjacencyEntry,
    *,
    db_path: Path,
    conversation_id: str,
    object_store: LocalObjectStore,
) -> ContextPreviewMessageResult:
    window_message = conversation_window_message(
        entry,
        db_path=db_path,
        conversation_id=conversation_id,
        object_store=object_store,
        include_content=True,
    )
    content_objects = tuple(
        ContextPreviewContentResult(
            relation_id=content.relation_id,
            object_id=content.object_id,
            content_state=content.content_state,
            content_schema_id=content.content_schema_id,
            text_block_count=len(content.text_blocks),
            text_character_count=sum(len(block) for block in content.text_blocks),
            content_error=content.content_error,
            text_blocks=content.text_blocks,
        )
        for content in window_message.content_objects
    )
    return ContextPreviewMessageResult(
        relation_id=window_message.relation_id,
        relation_type=window_message.relation_type,
        source_event_id=window_message.source_event_id,
        source_event_sequence=window_message.source_event_sequence,
        message_id=window_message.message_id,
        relation_error=window_message.relation_error,
        included=False,
        omission_reason=None,
        text_character_count=sum(content.text_character_count for content in content_objects),
        content_objects=content_objects,
    )


def select_candidates_newest_first(
    candidates: tuple[ContextPreviewMessageResult, ...],
    *,
    text_character_budget: int,
    reveal_selected_text: bool,
) -> tuple[ContextPreviewMessageResult, ...]:
    remaining = text_character_budget
    selected: list[ContextPreviewMessageResult] = []
    for candidate in candidates:
        omission_reason = candidate_omission_reason(candidate, remaining)
        included = omission_reason is None
        if included:
            remaining -= candidate.text_character_count
        selected.append(
            context_message_result(
                candidate,
                included=included,
                omission_reason=omission_reason,
                reveal_text=reveal_selected_text and included,
            )
        )
    return tuple(selected)


def candidate_omission_reason(
    candidate: ContextPreviewMessageResult,
    remaining_budget: int,
) -> str | None:
    if candidate.relation_error is not None or candidate.message_id is None:
        return "message_unavailable"
    if not candidate.content_objects:
        return "content_unavailable"
    if any(
        content.content_state != "valid"
        or content.content_schema_id != MESSAGE_CONTENT_SCHEMA_ID
        for content in candidate.content_objects
    ):
        return "content_unavailable"
    if candidate.text_character_count > remaining_budget:
        return "text_budget_exceeded"
    return None


def context_message_result(
    candidate: ContextPreviewMessageResult,
    *,
    included: bool,
    omission_reason: str | None,
    reveal_text: bool,
) -> ContextPreviewMessageResult:
    return ContextPreviewMessageResult(
        relation_id=candidate.relation_id,
        relation_type=candidate.relation_type,
        source_event_id=candidate.source_event_id,
        source_event_sequence=candidate.source_event_sequence,
        message_id=candidate.message_id,
        relation_error=candidate.relation_error,
        included=included,
        omission_reason=omission_reason,
        text_character_count=candidate.text_character_count,
        content_objects=tuple(
            ContextPreviewContentResult(
                relation_id=content.relation_id,
                object_id=content.object_id,
                content_state=content.content_state,
                content_schema_id=content.content_schema_id,
                text_block_count=content.text_block_count,
                text_character_count=content.text_character_count,
                content_error=content.content_error,
                text_blocks=content.text_blocks if reveal_text else (),
            )
            for content in candidate.content_objects
        ),
    )
```

- [ ] **Step 3: Add empty-result helper**

Append this code to `context_preview.py`:

```python
def empty_context_preview(
    *,
    app_home: Path,
    command_origin: str | None,
    conversation_id: str,
    database_error: str | None,
    message_limit: int,
    text_character_budget: int,
    reveal_selected_text: bool,
    found: bool = False,
    brane: Brane | None = None,
    type_error: str | None = None,
) -> ContextPreviewResult:
    return ContextPreviewResult(
        app_home=app_home,
        command_name=CONVERSATION_CONTEXT_PREVIEW_COMMAND,
        command_origin=command_origin or "<missing>",
        database_error=database_error,
        conversation_id=conversation_id,
        found=found,
        brane_type=None if brane is None else brane.brane_type,
        source_event_id=None if brane is None else brane.source_event_id,
        created_at=None if brane is None else brane.created_at,
        type_error=type_error,
        mode=CONTEXT_PREVIEW_MODE_LATEST,
        requested_message_limit=message_limit,
        effective_message_limit=message_limit,
        requested_text_character_budget=text_character_budget,
        effective_text_character_budget=text_character_budget,
        fetched_count=0,
        candidate_count=0,
        included_count=0,
        omitted_count=0,
        oldest_cursor=None,
        newest_cursor=None,
        has_older=False,
        reveal_selected_text=reveal_selected_text,
        messages=(),
    )
```

- [ ] **Step 4: Export the service and DTOs**

In `branespace/app/services/conversations/__init__.py`, add imports:

```python
    CONVERSATION_CONTEXT_PREVIEW_COMMAND,
```

from `.commands`, add DTO imports:

```python
    ContextPreviewContentResult,
    ContextPreviewMessageResult,
    ContextPreviewResult,
```

from `.dtos`, add:

```python
from .context_preview import (
    DEFAULT_CONTEXT_MESSAGE_LIMIT,
    DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET,
    MAX_CONTEXT_MESSAGE_LIMIT,
    MAX_CONTEXT_TEXT_CHARACTER_BUDGET,
    preview_context_for_conversation,
)
```

Add the same names to `__all__`.

- [ ] **Step 5: Run the app-service tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_context_preview -v
```

Expected: all tests in `tests.test_conversation_context_preview` pass.

- [ ] **Step 6: Run adjacent conversation query tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_queries tests.test_local_main_conversation -v
```

Expected: all tests pass.

- [ ] **Step 7: Commit the app-service implementation**

Run:

```bash
git add branespace/app/services/conversations/dtos.py \
  branespace/app/services/conversations/commands.py \
  branespace/app/services/conversations/context_preview.py \
  branespace/app/services/conversations/__init__.py \
  tests/test_conversation_context_preview.py
git commit -m "Add bounded conversation context preview service"
```

## Task 4: CLI Context Preview

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Add failing CLI tests**

Append these tests to `BranespaceCliTests` in `tests/test_cli.py` near the other conversation CLI tests:

```python
    def test_conversations_context_help_describes_preview(self) -> None:
        code, stdout, stderr = self.run_cli(["conversations", "context", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("preview", stdout)

    def test_conversations_context_preview_returns_metadata_without_text_by_default(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "m0",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            for text in ("m1", "m2", "m3"):
                append_code, append_stdout, append_stderr = self.run_cli(
                    [
                        "conversations",
                        "append-text-message",
                        created["conversation_id"],
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                        "--text",
                        text,
                    ]
                )
                self.assertEqual(append_code, 0, append_stdout + append_stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context",
                    "preview",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--message-limit",
                    "4",
                    "--text-character-budget",
                    "4",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["command_name"], "kernel.conversations.context.preview")
        self.assertEqual(payload["conversation_id"], created["conversation_id"])
        self.assertEqual(payload["included_count"], 2)
        self.assertEqual(payload["omitted_count"], 2)
        self.assertEqual(
            [message["included"] for message in payload["messages"]],
            [False, False, True, True],
        )
        self.assertNotIn("m0", stdout)
        self.assertNotIn("m1", stdout)
        self.assertNotIn("m2", stdout)
        self.assertNotIn("m3", stdout)

    def test_conversations_context_preview_reveals_selected_text_only_when_requested(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "m0",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            for text in ("m1", "m2", "m3"):
                append_code, append_stdout, append_stderr = self.run_cli(
                    [
                        "conversations",
                        "append-text-message",
                        created["conversation_id"],
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                        "--text",
                        text,
                    ]
                )
                self.assertEqual(append_code, 0, append_stdout + append_stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context",
                    "preview",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--message-limit",
                    "4",
                    "--text-character-budget",
                    "4",
                    "--reveal-selected-text",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(
            [
                content["text_blocks"]
                for message in payload["messages"]
                for content in message["content_objects"]
            ],
            [[], [], ["m2"], ["m3"]],
        )

    def test_conversations_context_preview_rejects_invalid_budget_without_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context",
                    "preview",
                    "missing",
                    "--home",
                    str(app_home),
                    "--text-character-budget",
                    "0",
                ]
            )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertFalse(app_home.exists())
        self.assertIn("text-character-budget must be greater than zero.", stderr)
        self.assertNotIn(str(app_home), stderr)
```

- [ ] **Step 2: Run the CLI tests to verify they fail**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_cli.BranespaceCliTests.test_conversations_context_help_describes_preview \
  tests.test_cli.BranespaceCliTests.test_conversations_context_preview_returns_metadata_without_text_by_default \
  tests.test_cli.BranespaceCliTests.test_conversations_context_preview_reveals_selected_text_only_when_requested \
  tests.test_cli.BranespaceCliTests.test_conversations_context_preview_rejects_invalid_budget_without_home_creation \
  -v
```

Expected: fail because `conversations context` is not registered.

- [ ] **Step 3: Add CLI imports**

In `branespace/app/cli/main.py`, extend the conversations import block with:

```python
    DEFAULT_CONTEXT_MESSAGE_LIMIT,
    DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET,
    MAX_CONTEXT_MESSAGE_LIMIT,
    MAX_CONTEXT_TEXT_CHARACTER_BUDGET,
    ContextPreviewResult,
    preview_context_for_conversation,
```

- [ ] **Step 4: Register the parser**

After the `conversations main` parser block and before `conversations create-text-message`, add:

```python
    conversations_context_parser = conversation_subcommands.add_parser(
        "context",
        help="Preview bounded trusted local conversation context.",
    )
    conversations_context_subcommands = conversations_context_parser.add_subparsers(
        dest="conversations_context_command",
        required=True,
    )
    conversations_context_preview_parser = conversations_context_subcommands.add_parser(
        "preview",
        help="Preview selected conversation context without calling a provider.",
    )
    conversations_context_preview_parser.add_argument(
        "conversation_id",
        help="Conversation brane id to preview.",
    )
    add_home_argument(conversations_context_preview_parser)
    conversations_context_preview_parser.add_argument(
        "--message-limit",
        default=str(DEFAULT_CONTEXT_MESSAGE_LIMIT),
        help=f"Maximum candidate messages. Defaults to {DEFAULT_CONTEXT_MESSAGE_LIMIT}.",
    )
    conversations_context_preview_parser.add_argument(
        "--text-character-budget",
        default=str(DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET),
        help=(
            "Maximum selected text characters. "
            f"Defaults to {DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET}."
        ),
    )
    conversations_context_preview_parser.add_argument(
        "--reveal-selected-text",
        action="store_true",
        help="Reveal selected text blocks in trusted local CLI JSON.",
    )
    conversations_context_preview_parser.set_defaults(
        func=run_conversations_context_preview,
    )
```

- [ ] **Step 5: Extend sanitized conversation leaf parsing**

In `has_malformed_conversation_leaf()`, include `"context"` in the top-level allowed set and handle its subcommands:

```python
        "context",
```

Then change the nested group condition and context branch to:

```python
    if argv[1] not in {"messages", "provenance", "main", "context"} or len(argv) < 3:
        return False
    if argv[1] == "messages":
        return argv[2] not in {"inspect", "-h", "--help"}
    if argv[1] == "provenance":
        return argv[2] not in {"message", "invocation", "-h", "--help"}
    if argv[1] == "context":
        return argv[2] not in {"preview", "-h", "--help"}
    return argv[2] not in {"ensure", "inspect", "window", "-h", "--help"}
```

- [ ] **Step 6: Add CLI handler and printer**

Near the other `run_conversations_*` functions, add:

```python
def run_conversations_context_preview(args: argparse.Namespace) -> int:
    try:
        message_limit = parse_positive_cli_int(
            "message-limit",
            args.message_limit,
            max_value=MAX_CONTEXT_MESSAGE_LIMIT,
        )
        text_character_budget = parse_positive_cli_int(
            "text-character-budget",
            args.text_character_budget,
            max_value=MAX_CONTEXT_TEXT_CHARACTER_BUDGET,
        )
        result = preview_context_for_conversation(
            home=args.home,
            conversation_id=args.conversation_id,
            message_limit=message_limit,
            text_character_budget=text_character_budget,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            reveal_selected_text=args.reveal_selected_text,
        )
    except (ConversationCommandError, ValueError) as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_context_preview_result(result)
    return 0
```

Near the other JSON printers, add:

```python
def print_context_preview_result(result: ContextPreviewResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "database_error": result.database_error,
                "conversation_id": result.conversation_id,
                "found": result.found,
                "brane_type": result.brane_type,
                "source_event_id": result.source_event_id,
                "created_at": result.created_at,
                "type_error": result.type_error,
                "mode": result.mode,
                "requested_message_limit": result.requested_message_limit,
                "effective_message_limit": result.effective_message_limit,
                "requested_text_character_budget": result.requested_text_character_budget,
                "effective_text_character_budget": result.effective_text_character_budget,
                "fetched_count": result.fetched_count,
                "candidate_count": result.candidate_count,
                "included_count": result.included_count,
                "omitted_count": result.omitted_count,
                "oldest_cursor": result.oldest_cursor,
                "newest_cursor": result.newest_cursor,
                "has_older": result.has_older,
                "reveal_selected_text": result.reveal_selected_text,
                "messages": [
                    {
                        "relation_id": message.relation_id,
                        "relation_type": message.relation_type,
                        "source_event_id": message.source_event_id,
                        "source_event_sequence": message.source_event_sequence,
                        "message_id": message.message_id,
                        "relation_error": message.relation_error,
                        "included": message.included,
                        "omission_reason": message.omission_reason,
                        "text_character_count": message.text_character_count,
                        "content_objects": [
                            {
                                "relation_id": content.relation_id,
                                "object_id": content.object_id,
                                "content_state": content.content_state,
                                "content_schema_id": content.content_schema_id,
                                "text_block_count": content.text_block_count,
                                "text_character_count": content.text_character_count,
                                "content_error": content.content_error,
                                "text_blocks": list(content.text_blocks),
                            }
                            for content in message.content_objects
                        ],
                    }
                    for message in result.messages
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )
```

- [ ] **Step 7: Run focused CLI tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_cli.BranespaceCliTests.test_conversations_context_help_describes_preview \
  tests.test_cli.BranespaceCliTests.test_conversations_context_preview_returns_metadata_without_text_by_default \
  tests.test_cli.BranespaceCliTests.test_conversations_context_preview_reveals_selected_text_only_when_requested \
  tests.test_cli.BranespaceCliTests.test_conversations_context_preview_rejects_invalid_budget_without_home_creation \
  -v
```

Expected: all four tests pass.

- [ ] **Step 8: Run conversation CLI regression tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests -v
```

Expected: all CLI tests pass.

- [ ] **Step 9: Commit CLI support**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add trusted local conversation context preview CLI"
```

## Task 5: Architecture Guards

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Allow the new app-service module**

In `test_app_services_use_explicit_package_layout`, add `"context_preview.py"` to the `Path("app/services/conversations")` allow-list:

```python
            Path("app/services/conversations"): {
                "context_preview.py",
                "contracts.py",
                "main_conversation.py",
                "message_graph.py",
                "model_turns.py",
                "provenance_queries.py",
            },
```

- [ ] **Step 2: Add a context-preview boundary guard**

Add this test near the existing local-main conversation architecture guard:

```python
    def test_context_preview_adds_no_kernel_http_shell_provider_or_model_turn_drift(
        self,
    ) -> None:
        forbidden_kernel_terms = (
            "context_preview",
            "preview_context_for_conversation",
            "ContextPreviewResult",
            "CONVERSATION_CONTEXT_PREVIEW_COMMAND",
        )
        offenders = []

        for path in python_source_files():
            if (PACKAGE_ROOT / "kernel") not in path.parents:
                continue
            source = path.read_text(encoding="utf-8")
            for term in forbidden_kernel_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        http_roots = (
            PACKAGE_ROOT / "surfaces" / "http",
            PACKAGE_ROOT / "app" / "server",
        )
        http_terms = (
            "context_preview",
            "preview_context_for_conversation",
            "ContextPreviewResult",
            "CONVERSATION_CONTEXT_PREVIEW_COMMAND",
            "conversations/context",
            "context/preview",
        )
        for path in sorted(
            path for root in http_roots if root.exists() for path in root.rglob("*.py")
        ):
            source = path.read_text(encoding="utf-8")
            for term in http_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                normalized_route_path = route_path.casefold()
                if "conversation" in normalized_route_path and "context" in normalized_route_path:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            relative = Path("shell") / "web" / "src" / relative_path
            for term in http_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        model_turn_source = (
            PACKAGE_ROOT / "app" / "services" / "conversations" / "model_turns.py"
        ).read_text(encoding="utf-8")
        for term in (
            "context_preview",
            "preview_context_for_conversation",
            "ContextPreviewResult",
        ):
            if term in model_turn_source:
                offenders.append(f"model_turns.py contains {term}")

        provider_terms = (
            "invoke_prepared_model_inference_provider",
            "invoke_local_model_inference",
            "prepare_model_inference_provider_invocation",
        )
        context_preview_source = (
            PACKAGE_ROOT / "app" / "services" / "conversations" / "context_preview.py"
        ).read_text(encoding="utf-8")
        for term in provider_terms:
            if term in context_preview_source:
                offenders.append(f"context_preview.py contains {term}")

        self.assertEqual(offenders, [])
```

- [ ] **Step 3: Run architecture tests to verify the guard**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture -v
```

Expected: all architecture tests pass.

- [ ] **Step 4: Commit architecture guards**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard conversation context preview boundary"
```

## Task 6: Documentation Status And Final Verification

**Files:**
- Modify: `docs/adr/ADR-096-bounded-conversation-context-composition-boundary.md`
- Modify: `docs/superpowers/specs/2026-07-06-bounded-conversation-context-composition-boundary-design.md`

- [ ] **Step 1: Add implementation note to ADR-096**

In `docs/adr/ADR-096-bounded-conversation-context-composition-boundary.md`, add this paragraph under `## Status` after `Accepted`:

```markdown
Implementation status: implemented as a trusted local read-only app-service
and CLI context preview. Context-backed model turns remain deferred.
```

- [ ] **Step 2: Add implementation note to the companion spec**

In `docs/superpowers/specs/2026-07-06-bounded-conversation-context-composition-boundary-design.md`, add this paragraph under `## Status` after the accepted design sentence:

```markdown
Implementation status: implemented as a trusted local read-only context
preview. Provider execution and durable context provenance remain deferred.
```

- [ ] **Step 3: Run focused verification**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_conversation_context_preview \
  tests.test_conversation_queries \
  tests.test_local_main_conversation \
  tests.test_cli.BranespaceCliTests \
  tests.test_architecture \
  -v
```

Expected: all tests pass.

- [ ] **Step 4: Run formatting and whitespace verification**

Run:

```bash
ruff check .
ruff format --check .
git diff --check
```

Expected:

```text
All checks passed!
```

from `ruff check .`, `ruff format --check .` reports all files formatted, and `git diff --check` has no output.

- [ ] **Step 5: Run stale wording scan**

Run:

```bash
rg -n "Draft for review|Proposed|If ADR-096 is accepted|after approval|Next Step After Approval" \
  docs/adr/ADR-096-bounded-conversation-context-composition-boundary.md \
  docs/superpowers/specs/2026-07-06-bounded-conversation-context-composition-boundary-design.md
```

Expected: no matches.

- [ ] **Step 6: Commit docs and final verification status**

Run:

```bash
git add docs/adr/ADR-096-bounded-conversation-context-composition-boundary.md \
  docs/superpowers/specs/2026-07-06-bounded-conversation-context-composition-boundary-design.md \
  docs/superpowers/plans/2026-07-06-bounded-conversation-context-preview.md
git commit -m "Plan bounded conversation context preview"
```

## Final Verification Before Merge

- [ ] Run the full suite:

```bash
.venv/bin/python -m unittest discover -s tests -v
```

Expected: all tests pass.

- [ ] Run final status:

```bash
git status --short --branch
git log --oneline -8
```

Expected: clean feature branch with the context-preview implementation commits at the top.
