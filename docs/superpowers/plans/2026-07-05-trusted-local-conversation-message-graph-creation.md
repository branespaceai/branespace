# Trusted Local Conversation Message Graph Creation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add the first trusted local command path that creates one conversation brane, one message brane, one canonical `core.message.content.v1` object, and the two accepted conversation/message/content relations.

**Architecture:** Keep the kernel generic. Add a small message-content payload contract under `branespace.kernel.domain`, add current-transaction helper methods to the existing generic brane registry service, and compose the graph from a transport-neutral app service under `branespace.app.services.conversations`. Expose only a trusted local CLI command; do not add HTTP, Web Shell, provider, model, memory, artifact, projection, or plugin runtime behavior.

**Tech Stack:** Python, unittest, SQLite, existing local object store, existing generic brane/relation/event stores, existing command policy, ruff.

---

## File Structure

- Create: `branespace/kernel/domain/message_content.py`
  - Owns the closed `core.message.content.v1` payload validator and canonical byte encoder.
  - Does not import app, data layer, object store, model inference, plugins, or HTTP.
- Modify: `branespace/kernel/services/branes/service.py`
  - Adds `create_brane_in_current_transaction` and `create_relation_in_current_transaction`.
  - Existing `create_brane` and `create_relation` remain public transaction-opening APIs.
- Create: `branespace/app/services/conversations/__init__.py`
  - Exports the trusted local conversation command API and DTO.
- Create: `branespace/app/services/conversations/dtos.py`
  - Defines sanitized result DTOs. No message text is returned.
- Create: `branespace/app/services/conversations/commands.py`
  - Performs command admission, source contract checks, canonical object write, and graph creation.
  - Reads source plugin manifests as data only.
- Modify: `branespace/app/cli/main.py`
  - Adds `branespace conversations create-text-message`.
  - Adds conversation commands to sanitized argparse error handling.
- Create: `tests/test_message_content.py`
  - Unit tests for the message content envelope.
- Modify: `tests/test_branes.py`
  - Unit tests proving current-transaction brane helpers do not open nested transactions.
- Create: `tests/test_conversation_commands.py`
  - Integration tests for the trusted local graph creation service.
- Modify: `tests/test_cli.py`
  - CLI command, output, stdin, and sanitized parse-error tests.
- Modify: `tests/test_architecture.py`
  - Guard that the first graph creation slice does not add HTTP, Web Shell, provider, memory, artifact, or plugin runtime behavior.

Do not modify:

- `branespace/data_layer/sqlite/migrations/**`
- `branespace/surfaces/http/**`
- `branespace/app/server/**`
- `plugins/**`
- `shell/**`
- provider runtime plugins

## Task 1: Message Content Envelope Domain Contract

**Files:**
- Create: `tests/test_message_content.py`
- Create: `branespace/kernel/domain/message_content.py`

- [ ] **Step 1: Add failing tests for the accepted envelope**

Create `tests/test_message_content.py`:

```python
from __future__ import annotations

import unittest
from types import MappingProxyType

from branespace.kernel.domain.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    MessageContentValidationError,
    encode_message_content_payload,
    message_content_bytes_from_text,
    message_content_payload_from_text,
    validate_message_content_payload,
)


class MessageContentEnvelopeTests(unittest.TestCase):
    def test_text_payload_from_text_builds_closed_v1_envelope(self) -> None:
        payload = message_content_payload_from_text("Hello")

        self.assertEqual(MESSAGE_CONTENT_SCHEMA_ID, "core.message.content.v1")
        self.assertEqual(
            payload,
            {
                "schema_id": "core.message.content.v1",
                "blocks": [
                    {
                        "type": "text",
                        "text": "Hello",
                    },
                ],
            },
        )
        self.assertIsInstance(payload, MappingProxyType)

    def test_encode_message_content_payload_uses_canonical_utf8_json(self) -> None:
        payload = {
            "schema_id": "core.message.content.v1",
            "blocks": [
                {
                    "type": "text",
                    "text": "Hello",
                },
            ],
        }

        encoded = encode_message_content_payload(payload)

        self.assertEqual(
            encoded,
            b'{"blocks":[{"text":"Hello","type":"text"}],"schema_id":"core.message.content.v1"}',
        )

    def test_message_content_bytes_from_text_preserves_padding(self) -> None:
        encoded = message_content_bytes_from_text("  Hello \n")

        self.assertEqual(
            encoded,
            b'{"blocks":[{"text":"  Hello \\n","type":"text"}],"schema_id":"core.message.content.v1"}',
        )

    def test_validate_accepts_multiple_ordered_text_blocks(self) -> None:
        payload = validate_message_content_payload(
            {
                "schema_id": "core.message.content.v1",
                "blocks": [
                    {"type": "text", "text": "first"},
                    {"type": "text", "text": "second"},
                ],
            }
        )

        self.assertEqual(
            [block["text"] for block in payload["blocks"]],
            ["first", "second"],
        )

    def test_validate_rejects_unsupported_top_level_fields(self) -> None:
        with self.assertRaisesRegex(
            MessageContentValidationError,
            "message content fields are invalid.",
        ):
            validate_message_content_payload(
                {
                    "schema_id": "core.message.content.v1",
                    "blocks": [{"type": "text", "text": "Hello"}],
                    "metadata": {},
                }
            )

    def test_validate_rejects_missing_or_unsupported_schema_id(self) -> None:
        invalid_payloads = (
            {"blocks": [{"type": "text", "text": "Hello"}]},
            {
                "schema_id": "core.message.content.v2",
                "blocks": [{"type": "text", "text": "Hello"}],
            },
            {
                "schema_id": " core.message.content.v1",
                "blocks": [{"type": "text", "text": "Hello"}],
            },
        )

        for payload in invalid_payloads:
            with self.subTest(payload=payload), self.assertRaisesRegex(
                MessageContentValidationError,
                "schema_id is unsupported.",
            ):
                validate_message_content_payload(payload)

    def test_validate_rejects_empty_or_non_array_blocks(self) -> None:
        invalid_blocks = ([], "text", None, {"type": "text", "text": "Hello"})

        for blocks in invalid_blocks:
            with self.subTest(blocks=blocks), self.assertRaisesRegex(
                MessageContentValidationError,
                "blocks must be a non-empty array.",
            ):
                validate_message_content_payload(
                    {
                        "schema_id": "core.message.content.v1",
                        "blocks": blocks,
                    }
                )

    def test_validate_rejects_non_text_blocks_and_extra_block_fields(self) -> None:
        invalid_blocks = (
            {"type": "image", "text": "not yet"},
            {"type": "text", "text": "Hello", "mime_type": "text/plain"},
            {"type": "text"},
        )

        for block in invalid_blocks:
            with self.subTest(block=block), self.assertRaises(MessageContentValidationError):
                validate_message_content_payload(
                    {
                        "schema_id": "core.message.content.v1",
                        "blocks": [block],
                    }
                )

    def test_validate_rejects_empty_text_but_allows_whitespace_only_text(self) -> None:
        with self.assertRaisesRegex(
            MessageContentValidationError,
            "block text must be non-empty.",
        ):
            validate_message_content_payload(
                {
                    "schema_id": "core.message.content.v1",
                    "blocks": [{"type": "text", "text": ""}],
                }
            )

        payload = validate_message_content_payload(
            {
                "schema_id": "core.message.content.v1",
                "blocks": [{"type": "text", "text": " \n\t "}],
            }
        )

        self.assertEqual(payload["blocks"][0]["text"], " \n\t ")

    def test_validation_errors_do_not_echo_text_content(self) -> None:
        sensitive_text = "do not echo this message"

        try:
            validate_message_content_payload(
                {
                    "schema_id": "core.message.content.v1",
                    "blocks": [{"type": "text", "text": sensitive_text, "extra": True}],
                }
            )
        except MessageContentValidationError as exc:
            self.assertNotIn(sensitive_text, str(exc))
        else:
            self.fail("expected validation error")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new tests and verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_message_content -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'branespace.kernel.domain.message_content'`.

- [ ] **Step 3: Implement the minimal domain contract**

Create `branespace/kernel/domain/message_content.py`:

```python
from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from branespace.kernel.domain.json_values import (
    JsonValueValidationError,
    freeze_json_like,
    to_json_compatible,
)

MESSAGE_CONTENT_SCHEMA_ID = "core.message.content.v1"
MESSAGE_CONTENT_TEXT_BLOCK_TYPE = "text"

_MESSAGE_CONTENT_FIELDS = frozenset(("schema_id", "blocks"))
_TEXT_BLOCK_FIELDS = frozenset(("type", "text"))


class MessageContentValidationError(ValueError):
    """Raised when message content object bytes violate the v1 envelope."""


def message_content_payload_from_text(text: str) -> Mapping[str, Any]:
    return validate_message_content_payload(
        {
            "schema_id": MESSAGE_CONTENT_SCHEMA_ID,
            "blocks": [
                {
                    "type": MESSAGE_CONTENT_TEXT_BLOCK_TYPE,
                    "text": text,
                }
            ],
        }
    )


def message_content_bytes_from_text(text: str) -> bytes:
    return encode_message_content_payload(message_content_payload_from_text(text))


def encode_message_content_payload(payload: Any) -> bytes:
    validated = validate_message_content_payload(payload)
    compatible = to_json_compatible(validated)
    return json.dumps(
        compatible,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")


def validate_message_content_payload(payload: Any) -> Mapping[str, Any]:
    contract_payload = _json_object(payload, "message content")
    _require_exact_fields(
        contract_payload,
        _MESSAGE_CONTENT_FIELDS,
        "message content",
    )
    if contract_payload["schema_id"] != MESSAGE_CONTENT_SCHEMA_ID:
        raise MessageContentValidationError("schema_id is unsupported.")
    _validate_blocks(contract_payload["blocks"])
    return freeze_json_like(contract_payload)


def _json_object(value: Any, field_name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise MessageContentValidationError(f"{field_name} must be a JSON object.")
    try:
        compatible_value = to_json_compatible(value)
    except JsonValueValidationError as exc:
        raise MessageContentValidationError(
            f"{field_name} must be JSON-compatible.",
        ) from exc
    if not isinstance(compatible_value, dict):
        raise MessageContentValidationError(f"{field_name} must be a JSON object.")
    return compatible_value


def _require_exact_fields(
    value: Mapping[str, Any],
    expected_fields: frozenset[str],
    field_name: str,
) -> None:
    if set(value) != expected_fields:
        raise MessageContentValidationError(f"{field_name} fields are invalid.")


def _validate_blocks(value: Any) -> None:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        raise MessageContentValidationError("blocks must be a non-empty array.")
    if not value:
        raise MessageContentValidationError("blocks must be a non-empty array.")

    for block in value:
        if not isinstance(block, Mapping):
            raise MessageContentValidationError("blocks must contain objects.")
        _require_exact_fields(block, _TEXT_BLOCK_FIELDS, "block")
        if block["type"] != MESSAGE_CONTENT_TEXT_BLOCK_TYPE:
            raise MessageContentValidationError("block type is unsupported.")
        text = block["text"]
        if not isinstance(text, str):
            raise MessageContentValidationError("block text must be a string.")
        if text == "":
            raise MessageContentValidationError("block text must be non-empty.")
```

- [ ] **Step 4: Run the message content tests and verify they pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_message_content -v
```

Expected: PASS, all tests in `MessageContentEnvelopeTests`.

- [ ] **Step 5: Commit the domain contract**

Run:

```bash
git add branespace/kernel/domain/message_content.py tests/test_message_content.py
git commit -m "Add message content envelope contract"
```

## Task 2: Current-Transaction Brane Registry Helpers

**Files:**
- Modify: `tests/test_branes.py`
- Modify: `branespace/kernel/services/branes/service.py`

- [ ] **Step 1: Add failing tests for non-nested brane/relation helpers**

In `tests/test_branes.py`, add these tests inside `BraneRegistryServiceTests` after `test_create_relation_appends_event_and_preserves_contract_metadata`:

```python
    def test_create_brane_in_current_transaction_does_not_start_nested_transaction(
        self,
    ) -> None:
        store = FakeBraneRegistry()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = BraneRegistryService(
            branes=store,
            relations=store,
            events=events,
            transactions=transactions,
        )

        with transactions.transaction():
            brane = service.create_brane_in_current_transaction(
                brane_type="core.conversation",
                actor_id="user",
            )

        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(brane.brane_type, "core.conversation")
        self.assertEqual(store.branes[brane.id], brane)
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], "kernel.brane.created")
        self.assertEqual(
            events.appended[0]["payload"],
            {"brane_id": brane.id, "brane_type": "core.conversation"},
        )

    def test_create_relation_in_current_transaction_does_not_start_nested_transaction(
        self,
    ) -> None:
        store = FakeBraneRegistry()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = BraneRegistryService(
            branes=store,
            relations=store,
            events=events,
            transactions=transactions,
        )
        conversation = service.create_brane(brane_type="core.conversation", actor_id=None)
        message = service.create_brane(brane_type="core.message", actor_id=None)
        events.appended.clear()
        transactions.calls.clear()

        with transactions.transaction():
            relation = service.create_relation_in_current_transaction(
                relation_type="core.conversation.has_message",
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
                actor_id="user",
            )

        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(relation.relation_type, "core.conversation.has_message")
        self.assertEqual(store.relations[relation.id], relation)
        self.assertEqual(len(events.appended), 1)
        self.assertEqual(events.appended[0]["event_type"], "kernel.relation.created")
        self.assertEqual(
            events.appended[0]["payload"]["participants"],
            [
                {
                    "role": "conversation",
                    "target_type": "brane",
                    "target_id": conversation.id,
                    "position": 1,
                },
                {
                    "role": "message",
                    "target_type": "brane",
                    "target_id": message.id,
                    "position": 2,
                },
            ],
        )
```

- [ ] **Step 2: Run the focused brane tests and verify they fail**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_branes.BraneRegistryServiceTests.test_create_brane_in_current_transaction_does_not_start_nested_transaction \
  tests.test_branes.BraneRegistryServiceTests.test_create_relation_in_current_transaction_does_not_start_nested_transaction \
  -v
```

Expected: FAIL with `AttributeError` for the missing helper methods.

- [ ] **Step 3: Add current-transaction helpers**

In `branespace/kernel/services/branes/service.py`, replace the body of `create_brane` and add `create_brane_in_current_transaction` immediately after it:

```python
    def create_brane(self, *, brane_type: str, actor_id: str | None) -> Brane:
        with self._transactions.transaction():
            return self.create_brane_in_current_transaction(
                brane_type=brane_type,
                actor_id=actor_id,
            )

    def create_brane_in_current_transaction(
        self,
        *,
        brane_type: str,
        actor_id: str | None,
    ) -> Brane:
        normalized_brane_type = require_non_empty("brane_type", brane_type)
        brane_id = new_id()

        event = self._events.append(
            event_type=BRANE_CREATED_EVENT_TYPE,
            actor_id=actor_id,
            source=BRANE_EVENT_SOURCE,
            payload={"brane_id": brane_id, "brane_type": normalized_brane_type},
        )
        return self._branes.create_brane(
            brane_id=brane_id,
            brane_type=normalized_brane_type,
            source_event_id=event.id,
        )
```

In the same file, replace the body of `create_relation` and add `create_relation_in_current_transaction` immediately after it:

```python
    def create_relation(
        self,
        *,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        actor_id: str | None,
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation:
        with self._transactions.transaction():
            return self.create_relation_in_current_transaction(
                relation_type=relation_type,
                participants=participants,
                actor_id=actor_id,
                weight=weight,
                schema_version=schema_version,
            )

    def create_relation_in_current_transaction(
        self,
        *,
        relation_type: str,
        participants: Sequence[RelationParticipant],
        actor_id: str | None,
        weight: float = 1.0,
        schema_version: int = 1,
    ) -> Relation:
        normalized_relation_type = require_non_empty("relation_type", relation_type)
        normalized_participants = tuple(participants)
        validate_relation_participants(normalized_participants)
        normalized_weight = validate_relation_weight(weight)
        normalized_schema_version = validate_relation_schema_version(schema_version)
        relation_id = new_id()

        for participant in normalized_participants:
            if (
                participant.target_type is RelationTargetType.BRANE
                and self._branes.get_brane(participant.target_id) is None
            ):
                raise BraneValidationError(f"brane not found: {participant.target_id}.")

        event = self._events.append(
            event_type=RELATION_CREATED_EVENT_TYPE,
            actor_id=actor_id,
            source=RELATION_EVENT_SOURCE,
            payload={
                "relation_id": relation_id,
                "relation_type": normalized_relation_type,
                "weight": normalized_weight,
                "schema_version": normalized_schema_version,
                "participants": relation_participants_payload(normalized_participants),
            },
        )
        return self._relations.create_relation(
            relation_id=relation_id,
            relation_type=normalized_relation_type,
            participants=normalized_participants,
            source_event_id=event.id,
            weight=normalized_weight,
            schema_version=normalized_schema_version,
        )
```

- [ ] **Step 4: Run focused and existing brane tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_branes tests.test_branes_sqlite -v
```

Expected: PASS.

- [ ] **Step 5: Commit the brane helper change**

Run:

```bash
git add branespace/kernel/services/branes/service.py tests/test_branes.py
git commit -m "Add current transaction brane registry helpers"
```

## Task 3: Trusted Local Conversation Command Service

**Files:**
- Create: `branespace/app/services/conversations/__init__.py`
- Create: `branespace/app/services/conversations/dtos.py`
- Create: `branespace/app/services/conversations/commands.py`
- Create: `tests/test_conversation_commands.py`

- [ ] **Step 1: Add failing integration tests for graph creation**

Create `tests/test_conversation_commands.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from branespace.app.services.conversations import (
    ConversationCommandError,
    create_text_message,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.branes.store import read_branes
from branespace.data_layer.sqlite.database.manager import database_path, initialize_database
from branespace.data_layer.sqlite.events.store import read_events_after
from branespace.data_layer.sqlite.relations.store import read_relations_for_target
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.objects import ObjectId

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PLUGIN_SOURCE_ROOTS = (PROJECT_ROOT / "plugins",)
CANONICAL_HELLO_BYTES = (
    b'{"blocks":[{"text":"Hello graph","type":"text"}],'
    b'"schema_id":"core.message.content.v1"}'
)


class ConversationCommandTests(unittest.TestCase):
    def test_create_text_message_writes_content_object_and_generic_graph_events(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            result = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text="Hello graph",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id="local-user",
            )

            object_store = LocalObjectStore(root=app_home / "objects")
            content_bytes = object_store.get(ObjectId(result.content_object_id))
            branes = read_branes(database_path(app_home), limit=10)
            conversation_relations = read_relations_for_target(
                database_path(app_home),
                target_type="brane",
                target_id=result.conversation_id,
                limit=10,
            )
            message_relations = read_relations_for_target(
                database_path(app_home),
                target_type="brane",
                target_id=result.message_id,
                limit=10,
            )
            object_relations = read_relations_for_target(
                database_path(app_home),
                target_type="object",
                target_id=result.content_object_id,
                limit=10,
            )
            events = read_events_after(database_path(app_home), after_sequence=0, limit=10)

        self.assertEqual(result.command_name, "kernel.conversations.create_text_message")
        self.assertEqual(result.command_origin, LOCAL_CLI_COMMAND_ORIGIN)
        self.assertEqual(result.content_schema_id, "core.message.content.v1")
        self.assertEqual(result.content_size_bytes, len(CANONICAL_HELLO_BYTES))
        self.assertEqual(content_bytes, CANONICAL_HELLO_BYTES)
        branes_by_id = {brane.id: brane for brane in branes}
        self.assertEqual(set(branes_by_id), {result.conversation_id, result.message_id})
        self.assertEqual(branes_by_id[result.conversation_id].brane_type, "core.conversation")
        self.assertEqual(branes_by_id[result.message_id].brane_type, "core.message")
        self.assertEqual(
            [relation.relation_type for relation in conversation_relations],
            ["core.conversation.has_message"],
        )
        self.assertEqual(
            [relation.relation_type for relation in object_relations],
            ["core.message.has_content_object"],
        )
        self.assertEqual(
            sorted(relation.relation_type for relation in message_relations),
            [
                "core.conversation.has_message",
                "core.message.has_content_object",
            ],
        )
        self.assertEqual(
            [event.event_type for event in events],
            [
                "kernel.brane.created",
                "kernel.brane.created",
                "kernel.relation.created",
                "kernel.relation.created",
            ],
        )
        self.assertTrue(all(event.actor_id == "local-user" for event in events))
        for event in events:
            self.assertNotIn("Hello graph", str(event.payload))

    def test_create_text_message_rejects_missing_source_contract_before_object_write(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            with self.assertRaisesRegex(
                ConversationCommandError,
                "core conversations source contract is unavailable.",
            ):
                create_text_message(
                    home=app_home,
                    plugin_source_roots=(),
                    text="Hello graph",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            branes = read_branes(database_path(app_home), limit=10)
            events = read_events_after(database_path(app_home), after_sequence=0, limit=10)
            object_files = tuple((app_home / "objects").rglob("*"))

        self.assertEqual(branes, ())
        self.assertEqual(events, ())
        self.assertEqual([path for path in object_files if path.is_file()], [])

    def test_create_text_message_allows_whitespace_only_text_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = initialized_home(tmpdir)

            result = create_text_message(
                home=app_home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                text=" \n\t ",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            content_bytes = LocalObjectStore(root=app_home / "objects").get(
                ObjectId(result.content_object_id)
            )

        self.assertEqual(
            content_bytes,
            b'{"blocks":[{"text":" \\n\\t ","type":"text"}],"schema_id":"core.message.content.v1"}',
        )

    def test_create_text_message_rejects_empty_text_without_echoing_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                ConversationCommandError,
                "message content is invalid.",
            ) as raised:
                create_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    text="",
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

        self.assertFalse(app_home.exists())
        self.assertNotIn("text", str(raised.exception).lower())

    def test_create_text_message_denies_local_http_origin_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with self.assertRaisesRegex(
                ConversationCommandError,
                "conversation command is not allowed from this origin.",
            ):
                create_text_message(
                    home=app_home,
                    plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                    text="Hello graph",
                    command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                )

        self.assertFalse(app_home.exists())


def initialized_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_database(app_home)
    return app_home


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the new tests and verify they fail**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_commands -v
```

Expected: FAIL with `ModuleNotFoundError: No module named 'branespace.app.services.conversations'`.

- [ ] **Step 3: Add the sanitized DTO**

Create `branespace/app/services/conversations/dtos.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TextMessageCreationResult:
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

- [ ] **Step 4: Add the conversation command service**

Create `branespace/app/services/conversations/commands.py`:

```python
from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from branespace.app.runtime.plugin_sources import discover_source_plugins
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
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

from .dtos import TextMessageCreationResult

CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND = "kernel.conversations.create_text_message"
CORE_CONVERSATIONS_PLUGIN_ID = "ai.branespace.core.conversations"
CORE_CONVERSATION_BRANE_TYPE = "core.conversation"
CORE_MESSAGE_BRANE_TYPE = "core.message"
CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE = "core.conversation.has_message"
CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE = "core.message.has_content_object"

CONVERSATION_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND,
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

    try:
        stored_object = LocalObjectStore(root=app_home / "objects").put(content_bytes)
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
    except (CommandValidationError, CommandPolicyDenied):
        raise ConversationCommandError(
            "conversation command is not allowed from this origin."
        ) from None


def _require_initialized_database(app_home: Path) -> None:
    if not database_path(app_home).is_file():
        raise ConversationCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )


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
```

- [ ] **Step 5: Export the app service API**

Create `branespace/app/services/conversations/__init__.py`:

```python
from .commands import (
    CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND,
    ConversationCommandError,
    create_text_message,
)
from .dtos import TextMessageCreationResult

__all__ = [
    "CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND",
    "ConversationCommandError",
    "TextMessageCreationResult",
    "create_text_message",
]
```

- [ ] **Step 6: Run the conversation command tests and verify they pass**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_commands -v
```

Expected: PASS.

- [ ] **Step 7: Commit the trusted local app service**

Run:

```bash
git add branespace/app/services/conversations tests/test_conversation_commands.py
git commit -m "Add trusted local conversation graph command"
```

## Task 4: CLI Command And Sanitized Parse Errors

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Add failing CLI tests**

In `tests/test_cli.py`, add the import near the existing app-service imports:

```python
from branespace.app.services.conversations import TextMessageCreationResult
```

Inside `BranespaceCliTests`, add these tests near the model inference CLI tests:

```python
    def test_conversations_help_describes_trusted_local_text_message_creation(self) -> None:
        code, stdout, stderr = self.run_cli(["conversations", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Create trusted local conversation graph entries.", stdout)
        self.assertIn("create-text-message", stdout)

    def test_conversations_create_text_message_reports_graph_ids_without_echoing_text(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "hello cli graph",
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertEqual(stdout.splitlines()[0], "Created text message")
            self.assertIn(f"app_home: {app_home}", stdout)
            self.assertIn("command_name: kernel.conversations.create_text_message", stdout)
            self.assertIn("command_origin: local.cli", stdout)
            self.assertIn("content_schema_id: core.message.content.v1", stdout)
            self.assertRegex(stdout, r"(?m)^conversation_id: [0-9a-f-]{36}$")
            self.assertRegex(stdout, r"(?m)^message_id: [0-9a-f-]{36}$")
            self.assertRegex(stdout, r"(?m)^content_object_id: [0-9a-f]{64}$")
            self.assertRegex(stdout, r"(?m)^content_size_bytes: [1-9][0-9]*$")
            self.assertRegex(
                stdout,
                r"(?m)^conversation_message_relation_id: [0-9a-f-]{36}$",
            )
            self.assertRegex(stdout, r"(?m)^message_content_relation_id: [0-9a-f-]{36}$")
            self.assertNotIn("hello cli graph", stdout)

    def test_conversations_create_text_message_reads_stdin_when_text_is_omitted(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            with patch("sys.stdin", io.StringIO("hello stdin graph")):
                code, stdout, stderr = self.run_cli(
                    [
                        "conversations",
                        "create-text-message",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                    ]
                )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Created text message", stdout)
            self.assertNotIn("hello stdin graph", stdout)

    def test_conversations_create_text_message_rejects_empty_text_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("message content is invalid.", stderr)
            self.assertNotIn("block text", stderr)
            self.assertFalse(app_home.exists())

    def test_conversations_create_text_message_parse_errors_do_not_echo_text(
        self,
    ) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "create-text-message",
                "--text",
                "do not echo this message",
                "--unexpected",
                "do not echo this argument",
            ]
        )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("unrecognized arguments for sensitive command", stderr)
        self.assertNotIn("do not echo this message", stderr)
        self.assertNotIn("do not echo this argument", stderr)
```

- [ ] **Step 2: Run the focused CLI tests and verify they fail**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_cli.BranespaceCliTests.test_conversations_help_describes_trusted_local_text_message_creation \
  tests.test_cli.BranespaceCliTests.test_conversations_create_text_message_reports_graph_ids_without_echoing_text \
  tests.test_cli.BranespaceCliTests.test_conversations_create_text_message_reads_stdin_when_text_is_omitted \
  tests.test_cli.BranespaceCliTests.test_conversations_create_text_message_rejects_empty_text_before_home_creation \
  tests.test_cli.BranespaceCliTests.test_conversations_create_text_message_parse_errors_do_not_echo_text \
  -v
```

Expected: FAIL because `conversations` is not a recognized command.

- [ ] **Step 3: Import the conversation service in the CLI**

In `branespace/app/cli/main.py`, add near the other app-service imports:

```python
from branespace.app.services.conversations import (
    ConversationCommandError,
    TextMessageCreationResult,
    create_text_message,
)
```

- [ ] **Step 4: Add the parser subtree**

In `build_parser`, after the `model-inference` subtree or immediately before it, add:

```python
    conversations_parser = subcommands.add_parser(
        "conversations",
        description="Create trusted local conversation graph entries.",
        help="Create trusted local conversation graph entries.",
    )
    conversation_subcommands = conversations_parser.add_subparsers(
        dest="conversations_command",
        required=True,
    )
    conversations_create_text_parser = conversation_subcommands.add_parser(
        "create-text-message",
        help="Create one conversation, one message, and one text content object.",
    )
    add_home_argument(conversations_create_text_parser)
    add_plugin_source_roots_argument(conversations_create_text_parser)
    conversations_create_text_parser.add_argument(
        "--text",
        default=None,
        help="Text content to store. If omitted, stdin is read.",
    )
    conversations_create_text_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who created the message.",
    )
    conversations_create_text_parser.set_defaults(func=run_conversations_create_text_message)
```

- [ ] **Step 5: Sanitize conversation parse errors**

In `branespace/app/cli/main.py`, add these helper functions after `is_model_inference_authority_command_argv`:

```python
def is_conversation_command_argv(argv: Sequence[str]) -> bool:
    return bool(argv) and argv[0] == "conversations"


def has_malformed_conversation_leaf(argv: Sequence[str]) -> bool:
    if not is_conversation_command_argv(argv) or len(argv) < 2:
        return False
    return argv[1] not in {"create-text-message", "-h", "--help"}
```

Then update `requires_sanitized_parse_errors`:

```python
def requires_sanitized_parse_errors(argv: Sequence[str]) -> bool:
    return (
        is_secret_bearing_command_argv(argv)
        or is_model_inference_authority_command_argv(argv)
        or is_conversation_command_argv(argv)
    )
```

Then update `parse_args`:

```python
def parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = build_parser()
    if requires_sanitized_parse_errors(argv):
        if has_malformed_model_inference_authority_leaf(argv):
            raise_sanitized_parse_error()
        if has_malformed_conversation_leaf(argv):
            raise_sanitized_parse_error()
        if has_inline_secret_stdin_value(argv):
            raise_sanitized_parse_error()
        args, unknown = parser.parse_known_args(argv)
        if unknown:
            raise_sanitized_parse_error()
        return args
    return parser.parse_args(argv)
```

- [ ] **Step 6: Add the CLI runner and printer**

In `branespace/app/cli/main.py`, add near the other `run_*` handlers:

```python
def run_conversations_create_text_message(args: argparse.Namespace) -> int:
    try:
        result = create_text_message(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            text=conversation_text_from_args(args),
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    print_text_message_creation_result(result)
    return 0
```

Add after `model_inference_input_text_from_args`:

```python
def conversation_text_from_args(args: argparse.Namespace) -> str:
    if args.text is not None:
        return args.text
    return sys.stdin.read()
```

Add near the other print helpers:

```python
def print_text_message_creation_result(result: TextMessageCreationResult) -> None:
    print("Created text message")
    print(f"app_home: {result.app_home}")
    print(f"command_name: {result.command_name}")
    print(f"command_origin: {result.command_origin}")
    print(f"content_schema_id: {result.content_schema_id}")
    print(f"conversation_id: {result.conversation_id}")
    print(f"message_id: {result.message_id}")
    print(f"content_object_id: {result.content_object_id}")
    print(f"content_size_bytes: {result.content_size_bytes}")
    print(f"conversation_message_relation_id: {result.conversation_message_relation_id}")
    print(f"message_content_relation_id: {result.message_content_relation_id}")
```

- [ ] **Step 7: Run focused CLI tests and verify they pass**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_cli.BranespaceCliTests.test_conversations_help_describes_trusted_local_text_message_creation \
  tests.test_cli.BranespaceCliTests.test_conversations_create_text_message_reports_graph_ids_without_echoing_text \
  tests.test_cli.BranespaceCliTests.test_conversations_create_text_message_reads_stdin_when_text_is_omitted \
  tests.test_cli.BranespaceCliTests.test_conversations_create_text_message_rejects_empty_text_before_home_creation \
  tests.test_cli.BranespaceCliTests.test_conversations_create_text_message_parse_errors_do_not_echo_text \
  -v
```

Expected: PASS.

- [ ] **Step 8: Commit the CLI command**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add trusted local conversation CLI command"
```

## Task 5: Architecture Guard And Final Verification

**Files:**
- Modify: `tests/test_architecture.py`

- [ ] **Step 1: Add a failing architecture guard for the slice boundary**

In `tests/test_architecture.py`, add this helper near the other file-reading helpers:

```python
def python_source_files_under(root: Path) -> tuple[Path, ...]:
    if not root.exists():
        return ()
    return tuple(
        sorted(
            path
            for path in root.rglob("*.py")
            if "__pycache__" not in path.parts
        )
    )
```

Inside `ArchitectureBoundaryTests`, add this test near the existing core conversations guard:

```python
    def test_trusted_local_conversation_message_creation_has_no_http_shell_or_plugin_runtime_surface(
        self,
    ) -> None:
        forbidden_python_roots = (
            PROJECT_ROOT / "branespace" / "app" / "server",
            PROJECT_ROOT / "branespace" / "surfaces" / "http",
            PROJECT_ROOT / "plugins",
        )
        forbidden_text_roots = (
            PROJECT_ROOT / "shell",
        )
        forbidden_symbols = (
            "create_text_message",
            "CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND",
            "kernel.conversations.create_text_message",
        )

        checked_files: list[str] = []
        for root in forbidden_python_roots:
            for path in python_source_files_under(root):
                relative = str(path.relative_to(PROJECT_ROOT))
                checked_files.append(relative)
                source = path.read_text(encoding="utf-8")
                for symbol in forbidden_symbols:
                    with self.subTest(path=relative, symbol=symbol):
                        self.assertNotIn(symbol, source)

        for root in forbidden_text_roots:
            for path in sorted(root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts or "node_modules" in path.parts:
                    continue
                if path.suffix not in {".ts", ".tsx", ".js", ".jsx", ".css", ".scss", ".md", ".html"}:
                    continue
                relative = str(path.relative_to(PROJECT_ROOT))
                checked_files.append(relative)
                source = path.read_text(encoding="utf-8")
                for symbol in forbidden_symbols:
                    with self.subTest(path=relative, symbol=symbol):
                        self.assertNotIn(symbol, source)

        self.assertTrue(checked_files)
```

- [ ] **Step 2: Run the architecture guard**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture.ArchitectureBoundaryTests.test_trusted_local_conversation_message_creation_has_no_http_shell_or_plugin_runtime_surface -v
```

Expected: PASS if Tasks 1-4 stayed within the approved boundary. If it fails, remove the HTTP, Web Shell, plugin, provider, memory, or artifact coupling rather than weakening the guard.

- [ ] **Step 3: Run focused regression tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_message_content \
  tests.test_branes \
  tests.test_branes_sqlite \
  tests.test_conversation_commands \
  tests.test_cli \
  tests.test_architecture \
  tests.test_plugin_source_catalog \
  -v
```

Expected: PASS.

- [ ] **Step 4: Run full verification**

Run:

```bash
.venv/bin/python -m unittest discover -s tests -v
ruff check branespace/kernel/domain/message_content.py branespace/kernel/services/branes/service.py branespace/app/services/conversations branespace/app/cli/main.py tests/test_message_content.py tests/test_branes.py tests/test_conversation_commands.py tests/test_cli.py tests/test_architecture.py
ruff format --check branespace/kernel/domain/message_content.py branespace/kernel/services/branes/service.py branespace/app/services/conversations branespace/app/cli/main.py tests/test_message_content.py tests/test_branes.py tests/test_conversation_commands.py tests/test_cli.py tests/test_architecture.py
git diff --check
```

Expected:

- unittest exits 0;
- ruff check exits 0;
- ruff format check exits 0;
- `git diff --check` exits 0.

- [ ] **Step 5: Commit the architecture guard**

Run:

```bash
git add tests/test_architecture.py
git commit -m "Guard trusted local conversation boundary"
```

## Scope Review Checklist

This plan implements:

- `core.message.content.v1` validation and canonical bytes;
- text block only;
- non-empty text only, with whitespace preserved;
- content-redacted validation failures;
- trusted local source-contract check for `ai.branespace.core.conversations`;
- content-addressed object write;
- `core.conversation` brane creation;
- `core.message` brane creation;
- `core.conversation.has_message` relation creation;
- `core.message.has_content_object` relation creation;
- generic brane/relation events only;
- CLI-only trusted local command;
- sanitized CLI parser failures for message text.

This plan intentionally does not implement:

- HTTP mutation routes;
- Web Shell behavior;
- conversation list/read APIs;
- message ordering, authorship, editing, deletion, threading, or main/infinite conversation behavior;
- model inference coupling;
- provider routing;
- memory extraction;
- artifacts;
- generated apps;
- multimodal blocks;
- MIME or rendering behavior;
- plugin manifest schema declarations;
- migrations or conversation-specific tables;
- dedicated conversation/message event types.

## Execution Notes

Object storage and SQLite writes are not one physical transaction. The app service writes canonical content-addressed object bytes before the SQLite graph transaction. If the SQLite write fails afterward, the first slice may leave an unreferenced content-addressed object, but it must not leave relations pointing at missing object bytes. Do not add object deletion or garbage collection in this slice.

The trusted local command requires explicit source roots that include `plugins/core.conversations/plugin.json`. This keeps the command contract-based without importing top-level `plugins/` as Python.
