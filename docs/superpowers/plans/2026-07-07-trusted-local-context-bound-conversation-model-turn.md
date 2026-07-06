# Trusted Local Context-Bound Conversation Model Turn Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR-102 as a separate trusted-local context-bound conversation model turn.

**Architecture:** Keep the existing submitted-text-only `conversations model-turn` unchanged. Add a sibling conversation app-service operation that reuses ADR-096 context preview selection before submitted-message append, sends selected prior text blocks plus the submitted text through `model.infer.request.v1`, and records input provenance for every included message. Keep the slice app-service/CLI only: no HTTP, Web Shell, runtime context assembly, profiles, resolvers, `ContextPacket`, or `ContextTrace`.

**Tech Stack:** Python 3.14, dataclasses, SQLite-backed app services, local object store, argparse CLI, unittest, ruff.

---

## Scope

Build only:

```text
branespace conversations context-model-turn <conversation-id>
```

The operation is a trusted local explicit command. It fails cleanly when no prior context is selected. It does not mutate the existing `conversations model-turn` behavior.

## File Map

- Modify: `branespace/app/services/model_inference/commands.py`
  Add a multi-text-block request payload builder and keep the existing single-text helper as a wrapper.
- Modify: `branespace/app/services/model_inference/__init__.py`
  Export the new request payload builder.
- Modify: `tests/test_model_inference_local_invocation.py`
  Add focused tests for multi-block request construction and validation.
- Modify: `branespace/app/services/conversations/commands.py`
  Add `CONVERSATION_CONTEXT_MODEL_TURN_COMMAND`.
- Modify: `branespace/app/services/conversations/dtos.py`
  Add `ContextBoundConversationModelTurnResult`.
- Create: `branespace/app/services/conversations/context_model_turns.py`
  Implement the ADR-102 app-service operation.
- Modify: `branespace/app/services/conversations/__init__.py`
  Export the new command constant, DTO, reason constants, and runner.
- Create: `tests/test_conversation_context_model_turns.py`
  App-service tests for success, empty-context failure, sequencing, provenance, provider failure, and content secrecy.
- Modify: `branespace/app/cli/main.py`
  Add `conversations context-model-turn`, argument parsing, service call, and JSON printer.
- Modify: `tests/test_cli.py`
  Add CLI tests for success metadata, explicit output reveal, empty-context failure, and metadata-only output.
- Modify: `tests/test_architecture.py`
  Add guards for no HTTP/Web Shell/context runtime/profile drift and preserve the old model-turn no-context-preview guard.
- Modify: `docs/adr/ADR-102-trusted-local-context-bound-conversation-model-turn-boundary.md`
  Mark implementation status after code is complete.

## Task 1: Multi-Block Model Inference Request Builder

**Files:**
- Modify: `tests/test_model_inference_local_invocation.py`
- Modify: `branespace/app/services/model_inference/commands.py`
- Modify: `branespace/app/services/model_inference/__init__.py`

- [ ] **Step 1: Write the failing model request builder tests**

Add these tests to `LocalModelInferenceInvocationTests` in `tests/test_model_inference_local_invocation.py`:

```python
    def test_request_payload_builds_multiple_text_blocks_contract(self) -> None:
        from branespace.app.services.model_inference import (
            local_model_inference_request_payload_from_text_blocks,
        )

        payload = local_model_inference_request_payload_from_text_blocks(
            input_text_blocks=("prior context", "submitted text"),
            model_id="deterministic.echo",
        )

        self.assertEqual(
            payload,
            {
                "schema_version": 1,
                "input": [
                    {
                        "type": "text",
                        "text": "prior context",
                    },
                    {
                        "type": "text",
                        "text": "submitted text",
                    },
                ],
                "generation": {},
                "model": {
                    "requested_model_id": "deterministic.echo",
                },
                "metadata": {},
            },
        )

    def test_request_payload_rejects_empty_multiple_text_blocks_without_echoing(self) -> None:
        from branespace.app.services.model_inference import (
            local_model_inference_request_payload_from_text_blocks,
        )

        invalid_cases = (
            (),
            ("",),
            ("valid", ""),
            (" \n\t ",),
        )
        for input_text_blocks in invalid_cases:
            with (
                self.subTest(input_text_blocks=input_text_blocks),
                self.assertRaisesRegex(ValueError, "model input text blocks must be non-empty."),
            ) as raised:
                local_model_inference_request_payload_from_text_blocks(
                    input_text_blocks=input_text_blocks,
                    model_id="deterministic.echo",
                )

            self.assertNotIn("valid", str(raised.exception))
```

- [ ] **Step 2: Run the focused tests and confirm the expected failure**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_model_inference_local_invocation.LocalModelInferenceInvocationTests.test_request_payload_builds_multiple_text_blocks_contract \
  tests.test_model_inference_local_invocation.LocalModelInferenceInvocationTests.test_request_payload_rejects_empty_multiple_text_blocks_without_echoing
```

Expected: fail because `local_model_inference_request_payload_from_text_blocks` is not exported.

- [ ] **Step 3: Add the minimal multi-block request builder**

In `branespace/app/services/model_inference/commands.py`, add this constant near `LOCAL_MODEL_INPUT_EMPTY_REASON`:

```python
LOCAL_MODEL_INPUT_BLOCKS_EMPTY_REASON = "model input text blocks must be non-empty."
```

Replace `local_model_inference_request_payload` with a wrapper and add the new helper:

```python
def local_model_inference_request_payload_from_text_blocks(
    *,
    input_text_blocks: Iterable[str],
    model_id: str,
) -> dict[str, Any]:
    normalized_blocks = tuple(input_text_blocks)
    if not normalized_blocks:
        raise ValueError(LOCAL_MODEL_INPUT_BLOCKS_EMPTY_REASON)
    if any(not isinstance(text, str) or not text.strip() for text in normalized_blocks):
        raise ValueError(LOCAL_MODEL_INPUT_BLOCKS_EMPTY_REASON)

    payload = {
        "schema_version": MODEL_INFER_REQUEST_SCHEMA_VERSION,
        "input": [
            {
                "type": "text",
                "text": text,
            }
            for text in normalized_blocks
        ],
        "generation": {},
        "model": {
            "requested_model_id": model_id,
        },
        "metadata": {},
    }
    request = ModelInferenceRequest.from_payload(payload)
    compatible_payload = to_json_compatible(request.payload)
    if not isinstance(compatible_payload, dict):
        raise ValueError("model inference request payload must be a JSON object.")
    return compatible_payload


def local_model_inference_request_payload(
    *,
    input_text: str,
    model_id: str,
) -> dict[str, Any]:
    if not isinstance(input_text, str) or not input_text.strip():
        raise ValueError(LOCAL_MODEL_INPUT_EMPTY_REASON)
    return local_model_inference_request_payload_from_text_blocks(
        input_text_blocks=(input_text,),
        model_id=model_id,
    )
```

In `branespace/app/services/model_inference/__init__.py`, export:

```python
from .commands import local_model_inference_request_payload_from_text_blocks
```

and add `"local_model_inference_request_payload_from_text_blocks"` to `__all__`.

- [ ] **Step 4: Run focused model inference tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_model_inference_local_invocation tests.test_model_inference_contract
```

Expected: all tests pass.

- [ ] **Step 5: Commit Task 1**

Run:

```bash
git add branespace/app/services/model_inference/commands.py \
  branespace/app/services/model_inference/__init__.py \
  tests/test_model_inference_local_invocation.py
git commit -m "Support multi-block model inference requests"
```

## Task 2: Context-Bound Conversation Model Turn App Service

**Files:**
- Modify: `branespace/app/services/conversations/commands.py`
- Modify: `branespace/app/services/conversations/dtos.py`
- Create: `branespace/app/services/conversations/context_model_turns.py`
- Modify: `branespace/app/services/conversations/__init__.py`
- Create: `tests/test_conversation_context_model_turns.py`

- [ ] **Step 1: Write failing app-service tests**

Create `tests/test_conversation_context_model_turns.py`:

```python
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.conversations import (
    CONVERSATION_CONTEXT_MODEL_TURN_COMMAND,
    CONVERSATION_CONTEXT_MODEL_TURN_COMPLETED_REASON,
    CONVERSATION_CONTEXT_MODEL_TURN_EMPTY_CONTEXT_REASON,
    append_text_message,
    create_text_message,
    run_context_bound_conversation_model_turn,
    window_conversation_messages,
)
from branespace.app.services.conversations.contracts import (
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.relations.store import read_relations_for_target
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_invocations import MODEL_INVOCATION_COMPLETED_EVENT_TYPE
from tests.test_conversation_model_turns import (
    CONVERSATION_PLUGIN_SOURCE_ROOT,
    message_text_blocks,
)
from tests.test_model_inference_scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_PROVIDER_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)


class ContextBoundConversationModelTurnTests(unittest.TestCase):
    def test_successful_context_bound_turn_uses_prior_context_and_records_input_provenance(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="prior one",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            appended = append_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=created.conversation_id,
                text="prior two",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = run_context_bound_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=created.conversation_id,
                input_text="current question",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                message_limit=5,
                text_character_budget=200,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                reveal_output=False,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
            )
            invocation_relations = read_relations_for_target(
                database_path(app_home),
                target_type="event",
                target_id=result.terminal_event_id or "",
                limit=10,
            )

        self.assertEqual(result.command_name, CONVERSATION_CONTEXT_MODEL_TURN_COMMAND)
        self.assertEqual(result.state, "succeeded")
        self.assertEqual(result.reason, CONVERSATION_CONTEXT_MODEL_TURN_COMPLETED_REASON)
        self.assertEqual(
            result.selected_context_message_ids,
            (created.message_id, appended.message_id),
        )
        self.assertEqual(result.context_included_count, 2)
        self.assertEqual(result.context_omitted_count, 0)
        self.assertIsNotNone(result.submitted_message_id)
        self.assertIsNotNone(result.model_output_message_id)
        self.assertEqual(result.terminal_event_type, MODEL_INVOCATION_COMPLETED_EVENT_TYPE)
        self.assertEqual(result.trace_state, "recorded")
        self.assertEqual(len(result.input_provenance_relation_ids), 3)
        self.assertIsNotNone(result.output_provenance_relation_id)
        self.assertEqual(result.output_text_blocks, ())
        self.assertEqual(window.returned_count, 4)
        self.assertEqual(
            message_text_blocks(window),
            (
                "prior one",
                "prior two",
                "current question",
                "scoped: prior one prior two current question",
            ),
        )
        self.assertEqual(
            sum(
                1
                for relation in invocation_relations
                if relation.relation_type
                == CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE
            ),
            3,
        )
        self.assertNotIn("prior one", repr(result))
        self.assertNotIn("current question", repr(result))
        self.assertNotIn("scoped:", repr(result))

    def test_empty_selected_context_fails_before_submitted_message_append(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="too long for budget",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = run_context_bound_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=created.conversation_id,
                input_text="must not append",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                message_limit=5,
                text_character_budget=1,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
            )

        self.assertEqual(result.state, "failed")
        self.assertEqual(result.reason, CONVERSATION_CONTEXT_MODEL_TURN_EMPTY_CONTEXT_REASON)
        self.assertEqual(result.selected_context_message_ids, ())
        self.assertIsNone(result.submitted_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(message_text_blocks(window), ("too long for budget",))
        self.assertNotIn("must not append", repr(result))

    def test_provider_failure_keeps_submitted_message_and_records_input_provenance_when_terminal_exists(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir), provider_raises=True)
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="prior context",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            result = run_context_bound_conversation_model_turn(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                conversation_id=created.conversation_id,
                input_text="provider fails",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                provider_id=SCOPED_MODEL_PROVIDER_ID,
                model_id="deterministic.echo",
                message_limit=5,
                text_character_budget=200,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
            )

        self.assertEqual(result.state, "failed")
        self.assertIsNotNone(result.submitted_message_id)
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(len(result.input_provenance_relation_ids), 2)
        self.assertEqual(message_text_blocks(window), ("prior context", "provider fails"))

    def test_input_provenance_failure_prevents_output_message(self) -> None:
        import branespace.app.services.conversations.context_model_turns as service

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, plugin_source_root, _ = scoped_fixture(Path(tmpdir))
            plugin_source_roots = (CONVERSATION_PLUGIN_SOURCE_ROOT, plugin_source_root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            created = create_text_message(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                text="prior context",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )

            with patch.object(
                service,
                "record_message_model_invocation_relation",
                side_effect=service.MessageGraphWriteError("forced input provenance failure."),
            ):
                result = run_context_bound_conversation_model_turn(
                    home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    conversation_id=created.conversation_id,
                    input_text="no output should persist",
                    caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                    provider_id=SCOPED_MODEL_PROVIDER_ID,
                    model_id="deterministic.echo",
                    message_limit=5,
                    text_character_budget=200,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )

            window = window_conversation_messages(
                home=app_home,
                conversation_id=created.conversation_id,
                limit=10,
                include_content=True,
            )

        self.assertEqual(result.state, "failed")
        self.assertIsNotNone(result.submitted_message_id)
        self.assertEqual(result.input_provenance_relation_ids, ())
        self.assertIsNone(result.model_output_message_id)
        self.assertEqual(message_text_blocks(window), ("prior context", "no output should persist"))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the app-service tests and confirm the expected failure**

Run:

```bash
.venv/bin/python -m unittest tests.test_conversation_context_model_turns
```

Expected: fail because `run_context_bound_conversation_model_turn` and related exports do not exist.

- [ ] **Step 3: Add command constant and DTO**

In `branespace/app/services/conversations/commands.py`, add:

```python
CONVERSATION_CONTEXT_MODEL_TURN_COMMAND = "kernel.conversations.context_model_turn"
```

Add this descriptor to `CONVERSATION_COMMAND_POLICY`, immediately after
`CONVERSATION_MODEL_TURN_COMMAND`:

```python
        CommandDescriptor(
            name=CONVERSATION_CONTEXT_MODEL_TURN_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
```

In `branespace/app/services/conversations/dtos.py`, add:

```python
@dataclass(frozen=True)
class ContextBoundConversationModelTurnResult:
    app_home: Path
    command_name: str
    command_origin: str
    state: str
    reason: str
    conversation_id: str
    selected_context_message_ids: tuple[str, ...]
    context_requested_message_limit: int
    context_effective_message_limit: int
    context_requested_text_character_budget: int
    context_effective_text_character_budget: int
    context_included_count: int
    context_omitted_count: int
    context_oldest_cursor: int | None
    context_newest_cursor: int | None
    context_has_older: bool
    submitted_message_id: str | None
    submitted_content_object_id: str | None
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
    input_provenance_relation_ids: tuple[str, ...]
    output_provenance_relation_id: str | None
    output_text_blocks: tuple[str, ...]
```

- [ ] **Step 4: Implement the context-bound service module**

Create `branespace/app/services/conversations/context_model_turns.py`.

Start the module with this import block:

```python
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.capability_invocation_traces import (
    TRACE_RECORDED_STATE,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.model_inference import (
    invoke_prepared_model_inference_provider,
    local_model_inference_request_payload_from_text_blocks,
    prepare_model_inference_provider_invocation,
    read_model_invocation_terminal_event_after,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import read_latest_event_sequence
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import (
    ModelInferenceContractValidationError,
    ModelInferenceResponse,
)
from branespace.kernel.domain.model_invocations import MODEL_INVOCATION_COMPLETED_EVENT_TYPE
from branespace.kernel.ports.secrets import SecretVault

from .commands import (
    CONVERSATION_CONTEXT_MODEL_TURN_COMMAND,
    _require_core_conversations_source_contract,
    _require_existing_conversation,
    _require_initialized_database,
    require_conversation_command_allowed,
)
from .context_preview import ContextPreviewResult, preview_context_for_conversation
from .contracts import (
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from .dtos import ContextBoundConversationModelTurnResult
from .message_graph import (
    MessageGraphRecord,
    MessageGraphWriteError,
    record_message_model_invocation_relation,
    record_text_blocks_message_for_conversation,
    record_text_blocks_message_with_model_invocation_relation_for_conversation,
)
from .model_turns import (
    _explicit_provider_id,
    _optional_str_attribute,
    _selected_metadata_from_invocation,
    _selected_metadata_from_prepared,
)
```

The module must define these public constants:

```python
CONVERSATION_CONTEXT_MODEL_TURN_COMPLETED_REASON = (
    "context-bound conversation model turn completed."
)
CONVERSATION_CONTEXT_MODEL_TURN_EMPTY_CONTEXT_REASON = (
    "context-bound conversation model turn selected no prior context."
)
CONVERSATION_CONTEXT_MODEL_TURN_PRE_ADMISSION_FAILED_REASON = (
    "context-bound conversation model turn pre-admission failed."
)
CONVERSATION_CONTEXT_MODEL_TURN_SUBMITTED_MESSAGE_COULD_NOT_BE_RECORDED_REASON = (
    "context-bound conversation model turn submitted message could not be recorded."
)
CONVERSATION_CONTEXT_MODEL_TURN_MODEL_INVOCATION_FAILED_REASON = (
    "context-bound conversation model turn model invocation failed."
)
CONVERSATION_CONTEXT_MODEL_TURN_TRACE_NOT_RECORDED_REASON = (
    "context-bound conversation model turn trace was not recorded."
)
CONVERSATION_CONTEXT_MODEL_TURN_TERMINAL_EVENT_NOT_RECORDED_REASON = (
    "context-bound conversation model turn terminal event was not recorded."
)
CONVERSATION_CONTEXT_MODEL_TURN_INPUT_PROVENANCE_NOT_RECORDED_REASON = (
    "context-bound conversation model turn input provenance was not recorded."
)
CONVERSATION_CONTEXT_MODEL_TURN_OUTPUT_MESSAGE_COULD_NOT_BE_RECORDED_REASON = (
    "context-bound conversation model turn output message could not be recorded."
)
```

Implement:

```python
def run_context_bound_conversation_model_turn(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    conversation_id: str,
    input_text: str,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    message_limit: int,
    text_character_budget: int,
    command_origin: str | None,
    actor_id: str | None = None,
    reveal_output: bool = False,
    vault: SecretVault | None = None,
) -> ContextBoundConversationModelTurnResult:
```

Implementation order:

1. Call `require_conversation_command_allowed(CONVERSATION_CONTEXT_MODEL_TURN_COMMAND, ...)`.
2. Resolve home, source roots, database, source contract, and conversation using existing helpers from `commands.py`.
3. Call `preview_context_for_conversation(..., reveal_selected_text=True)` before appending the submitted message.
4. If preview has `database_error`, `found is False`, `type_error`, or `included_count == 0`, return a failed result before appending.
5. Build `selected_context_message_ids` from included preview messages with non-`None` `message_id`.
6. Build prior text blocks by flattening text blocks from included preview content objects.
7. Build model payload with `local_model_inference_request_payload_from_text_blocks(input_text_blocks=(*prior_text_blocks, input_text), model_id=model_id)`.
8. Reject invalid provider ids using the same `_explicit_provider_id` helper logic as `model_turns.py`.
9. Prepare model inference invocation before submitted-message append.
10. Append submitted text as a durable message with `record_text_blocks_message_for_conversation`.
11. Invoke the prepared model provider and trace it.
12. Read the terminal model invocation event after the pre-invocation sequence.
13. If a terminal exists, record input provenance for all selected context message ids followed by the submitted message id.
14. If invocation failed, return failure with submitted message and input provenance metadata.
15. Require trace recorded, terminal completed, response envelope present, and response valid before output append.
16. Append output and generated-by relation with the existing transaction helper.
17. Return output text only when `reveal_output=True`.

Add private helpers:

```python
def _failed_result(
    *,
    app_home: Path,
    command_origin: str,
    reason: str,
    conversation_id: str,
    selected_model_id: str,
    preview: ContextPreviewResult | None = None,
    selected_context_message_ids: tuple[str, ...] = (),
    submitted_record: MessageGraphRecord | None = None,
    model_invocation_id: str | None = None,
    selected_provider_id: str | None = None,
    selected_provider_plugin_id: str | None = None,
    terminal_event_id: str | None = None,
    terminal_event_type: str | None = None,
    trace_state: str | None = None,
    trace_event_id: str | None = None,
    input_provenance_relation_ids: tuple[str, ...] = (),
) -> ContextBoundConversationModelTurnResult:
    return ContextBoundConversationModelTurnResult(
        app_home=app_home,
        command_name=CONVERSATION_CONTEXT_MODEL_TURN_COMMAND,
        command_origin=command_origin,
        state="failed",
        reason=reason,
        conversation_id=conversation_id,
        selected_context_message_ids=selected_context_message_ids,
        context_requested_message_limit=getattr(preview, "requested_message_limit", 0),
        context_effective_message_limit=getattr(preview, "effective_message_limit", 0),
        context_requested_text_character_budget=getattr(
            preview,
            "requested_text_character_budget",
            0,
        ),
        context_effective_text_character_budget=getattr(
            preview,
            "effective_text_character_budget",
            0,
        ),
        context_included_count=getattr(preview, "included_count", 0),
        context_omitted_count=getattr(preview, "omitted_count", 0),
        context_oldest_cursor=getattr(preview, "oldest_cursor", None),
        context_newest_cursor=getattr(preview, "newest_cursor", None),
        context_has_older=getattr(preview, "has_older", False),
        submitted_message_id=getattr(submitted_record, "message_id", None),
        submitted_content_object_id=getattr(submitted_record, "content_object_id", None),
        model_invocation_id=model_invocation_id,
        selected_provider_id=selected_provider_id,
        selected_provider_plugin_id=selected_provider_plugin_id,
        selected_model_id=selected_model_id,
        terminal_event_id=terminal_event_id,
        terminal_event_type=terminal_event_type,
        trace_state=trace_state,
        trace_event_id=trace_event_id,
        model_output_message_id=None,
        output_content_object_id=None,
        input_provenance_relation_ids=input_provenance_relation_ids,
        output_provenance_relation_id=None,
        output_text_blocks=(),
    )


def _selected_context_message_ids(preview: ContextPreviewResult) -> tuple[str, ...]:
    return tuple(
        message.message_id
        for message in preview.messages
        if message.included and message.message_id is not None
    )


def _selected_context_text_blocks(preview: ContextPreviewResult) -> tuple[str, ...]:
    return tuple(
        block
        for message in preview.messages
        if message.included
        for content in message.content_objects
        for block in content.text_blocks
    )


def _record_input_provenance_relations(
    *,
    app_home: Path,
    message_ids: Iterable[str],
    terminal_event_id: str,
    actor_id: str | None,
) -> tuple[str, ...]:
    relation_ids: list[str] = []
    for message_id in message_ids:
        relation_ids.append(
            record_message_model_invocation_relation(
                app_home=app_home,
                message_id=message_id,
                terminal_event_id=terminal_event_id,
                relation_type=CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
                actor_id=actor_id,
            )
        )
    return tuple(relation_ids)
```

Build the success result directly at the end of `run_context_bound_conversation_model_turn`
with `state="succeeded"`, `reason=CONVERSATION_CONTEXT_MODEL_TURN_COMPLETED_REASON`,
the same preview metadata fields used by `_failed_result`, `output_text_blocks=output_text_blocks`
only when `reveal_output` is true, and `output_text_blocks=()` otherwise.

- [ ] **Step 5: Export the app-service API**

In `branespace/app/services/conversations/__init__.py`, import and export:

```python
CONVERSATION_CONTEXT_MODEL_TURN_COMPLETED_REASON
CONVERSATION_CONTEXT_MODEL_TURN_EMPTY_CONTEXT_REASON
ContextBoundConversationModelTurnResult
run_context_bound_conversation_model_turn
```

Also export `CONVERSATION_CONTEXT_MODEL_TURN_COMMAND` from `.commands`.

- [ ] **Step 6: Run focused app-service tests**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_conversation_context_model_turns \
  tests.test_conversation_model_turns \
  tests.test_conversation_context_preview
```

Expected: all tests pass. The existing `tests.test_conversation_model_turns` output must remain unchanged.

- [ ] **Step 7: Commit Task 2**

Run:

```bash
git add branespace/app/services/conversations/commands.py \
  branespace/app/services/conversations/dtos.py \
  branespace/app/services/conversations/context_model_turns.py \
  branespace/app/services/conversations/__init__.py \
  tests/test_conversation_context_model_turns.py
git commit -m "Add context-bound conversation model turn service"
```

## Task 3: CLI Surface

**Files:**
- Modify: `branespace/app/cli/main.py`
- Modify: `tests/test_cli.py`

- [ ] **Step 1: Write failing CLI tests**

Add tests near the existing conversation model-turn CLI tests in `tests/test_cli.py`:

```python
    def test_conversations_context_model_turn_reports_metadata_without_context_text(self) -> None:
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
                    "cli prior context",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context-model-turn",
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
                    "--message-limit",
                    "5",
                    "--text-character-budget",
                    "200",
                    "--text",
                    "cli current",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["command_name"], "kernel.conversations.context_model_turn")
        self.assertEqual(payload["state"], "succeeded")
        self.assertEqual(payload["context_included_count"], 1)
        self.assertEqual(len(payload["input_provenance_relation_ids"]), 2)
        self.assertEqual(payload["output_text_blocks"], [])
        self.assertNotIn("cli prior context", stdout)
        self.assertNotIn("cli current", stdout)
        self.assertNotIn("scoped:", stdout)

    def test_conversations_context_model_turn_reveals_output_only_with_flag(self) -> None:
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
                    "visible only through output composition",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context-model-turn",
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
                    "reveal current",
                    "--reveal-output",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(
            payload["output_text_blocks"],
            ["scoped: visible only through output composition reveal current"],
        )

    def test_conversations_context_model_turn_empty_context_returns_nonzero_without_append(
        self,
    ) -> None:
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
                    "too large",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context-model-turn",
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
                    "--text-character-budget",
                    "1",
                    "--text",
                    "must not append",
                ]
            )

        self.assertEqual(code, 1)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["state"], "failed")
        self.assertEqual(
            payload["reason"],
            "context-bound conversation model turn selected no prior context.",
        )
        self.assertIsNone(payload["submitted_message_id"])
        self.assertNotIn("must not append", stdout)
```

- [ ] **Step 2: Run the CLI tests and confirm the expected failure**

Run:

```bash
.venv/bin/python -m unittest \
  tests.test_cli.BranespaceCliTests.test_conversations_context_model_turn_reports_metadata_without_context_text \
  tests.test_cli.BranespaceCliTests.test_conversations_context_model_turn_reveals_output_only_with_flag \
  tests.test_cli.BranespaceCliTests.test_conversations_context_model_turn_empty_context_returns_nonzero_without_append
```

Expected: fail because the CLI subcommand does not exist.

- [ ] **Step 3: Add CLI parser and runner**

In `branespace/app/cli/main.py`, import:

```python
ContextBoundConversationModelTurnResult
run_context_bound_conversation_model_turn
```

Add a parser next to `conversations model-turn`:

```python
    conversations_context_model_turn_parser = conversation_subcommands.add_parser(
        "context-model-turn",
        help="Run one trusted local context-bound conversation model turn.",
    )
    conversations_context_model_turn_parser.add_argument(
        "conversation_id",
        help="Conversation brane id to append the trusted local context-bound model turn to.",
    )
    add_home_argument(conversations_context_model_turn_parser)
    add_plugin_source_roots_argument(conversations_context_model_turn_parser)
    conversations_context_model_turn_parser.add_argument(
        "--caller-plugin-id",
        required=True,
        help="Caller plugin id requesting trusted local model inference.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--provider-id",
        required=True,
        help="Explicit model provider id for the trusted local turn.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--model-id",
        required=True,
        help="Explicit model id for the trusted local turn.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--message-limit",
        default=str(DEFAULT_CONTEXT_MESSAGE_LIMIT),
        help="Maximum prior messages to consider for context.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--text-character-budget",
        default=str(DEFAULT_CONTEXT_TEXT_CHARACTER_BUDGET),
        help="Maximum prior context text characters to include.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--text",
        default=None,
        help="Text content to submit. If omitted, stdin is read.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--actor-id",
        default=None,
        help="Optional local actor id recording who submitted the input message.",
    )
    conversations_context_model_turn_parser.add_argument(
        "--reveal-output",
        action="store_true",
        help="Reveal model output text blocks in trusted local CLI JSON.",
    )
    conversations_context_model_turn_parser.set_defaults(
        func=run_conversations_context_model_turn
    )
```

Add `"context-model-turn"` to `has_malformed_conversation_leaf`.

Add runner:

```python
def run_conversations_context_model_turn(args: argparse.Namespace) -> int:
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
        result = run_context_bound_conversation_model_turn(
            home=args.home,
            plugin_source_roots=plugin_source_roots_from_args(args),
            conversation_id=args.conversation_id,
            input_text=conversation_text_from_args(args),
            caller_plugin_id=args.caller_plugin_id,
            provider_id=args.provider_id,
            model_id=args.model_id,
            message_limit=message_limit,
            text_character_budget=text_character_budget,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            actor_id=args.actor_id,
            reveal_output=args.reveal_output,
        )
    except ConversationCommandError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print_context_bound_conversation_model_turn_result(result)
    return 0 if result.state == "succeeded" else 1
```

- [ ] **Step 4: Add CLI JSON printer**

Add:

```python
def print_context_bound_conversation_model_turn_result(
    result: ContextBoundConversationModelTurnResult,
) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "command_name": result.command_name,
                "command_origin": result.command_origin,
                "state": result.state,
                "reason": result.reason,
                "conversation_id": result.conversation_id,
                "selected_context_message_ids": list(result.selected_context_message_ids),
                "context_requested_message_limit": result.context_requested_message_limit,
                "context_effective_message_limit": result.context_effective_message_limit,
                "context_requested_text_character_budget": (
                    result.context_requested_text_character_budget
                ),
                "context_effective_text_character_budget": (
                    result.context_effective_text_character_budget
                ),
                "context_included_count": result.context_included_count,
                "context_omitted_count": result.context_omitted_count,
                "context_oldest_cursor": result.context_oldest_cursor,
                "context_newest_cursor": result.context_newest_cursor,
                "context_has_older": result.context_has_older,
                "submitted_message_id": result.submitted_message_id,
                "submitted_content_object_id": result.submitted_content_object_id,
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
                "input_provenance_relation_ids": list(result.input_provenance_relation_ids),
                "output_provenance_relation_id": result.output_provenance_relation_id,
                "output_text_blocks": list(result.output_text_blocks),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )
```

- [ ] **Step 5: Run focused CLI tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_cli.BranespaceCliTests
```

Expected: all CLI tests pass.

- [ ] **Step 6: Commit Task 3**

Run:

```bash
git add branespace/app/cli/main.py tests/test_cli.py
git commit -m "Add context-bound conversation model turn CLI"
```

## Task 4: Architecture Guards And ADR Status

**Files:**
- Modify: `tests/test_architecture.py`
- Modify: `docs/adr/ADR-102-trusted-local-context-bound-conversation-model-turn-boundary.md`

- [ ] **Step 1: Add architecture guard tests**

In `tests/test_architecture.py`, add a test near existing conversation model-turn/context-preview guards:

```python
    def test_context_bound_conversation_model_turn_has_no_http_shell_or_runtime_context_surface(
        self,
    ) -> None:
        forbidden_terms = (
            "context-model-turn",
            "run_context_bound_conversation_model_turn",
            "CONVERSATION_CONTEXT_MODEL_TURN_COMMAND",
            "kernel.conversations.context_model_turn",
            "ContextBoundConversationModelTurnResult",
        )
        offenders = []

        http_roots = (
            PACKAGE_ROOT / "surfaces" / "http",
            PACKAGE_ROOT / "app" / "server",
        )
        for path in sorted(
            path for root in http_roots if root.exists() for path in root.rglob("*.py")
        ):
            source = path.read_text(encoding="utf-8")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                normalized_route_path = route_path.casefold()
                if "conversation" in normalized_route_path and "context" in normalized_route_path:
                    offenders.append(
                        f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                    )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_context_bound_conversation_model_turn_does_not_add_profile_or_runtime_context_terms(
        self,
    ) -> None:
        checked_paths = (
            PACKAGE_ROOT / "app" / "services" / "conversations" / "context_model_turns.py",
            PACKAGE_ROOT / "app" / "cli" / "main.py",
        )
        forbidden_terms = (
            "ContextAssemblyProfile",
            "ContextBindingPlan",
            "ContextPacket",
            "ContextTrace",
            "context_profile",
            "context_binding_plan",
            "context.contributor",
            "context.composer",
            "load_plugin_runtime_providers",
        )
        offenders = []

        for path in checked_paths:
            source = path.read_text(encoding="utf-8")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        self.assertEqual(offenders, [])
```

Keep `test_context_preview_adds_no_kernel_http_shell_provider_or_model_turn_drift` strict: the old `model_turns.py` must not import `context_preview`.

- [ ] **Step 2: Mark ADR-102 implemented**

In `docs/adr/ADR-102-trusted-local-context-bound-conversation-model-turn-boundary.md`, change the implementation status paragraph to:

```markdown
Implementation status: implemented as a separate trusted local app-service
and CLI command. No HTTP route, Web Shell behavior, runtime context assembly
provider, profile brane, binding plan table, resolver, `ContextPacket`,
`ContextTrace`, memory, search, compaction, tool use, agent runtime, prompt
template, system prompt, assistant identity, message role model, or provider
default is accepted by this ADR.
```

- [ ] **Step 3: Run focused architecture tests**

Run:

```bash
.venv/bin/python -m unittest tests.test_architecture
```

Expected: all architecture tests pass.

- [ ] **Step 4: Run full verification**

Run:

```bash
.venv/bin/python -m unittest
.venv/bin/ruff check .
git diff --check
```

Expected:

- full suite passes;
- ruff reports `All checks passed!`;
- `git diff --check` emits no output.

- [ ] **Step 5: Commit Task 4**

Run:

```bash
git add tests/test_architecture.py \
  docs/adr/ADR-102-trusted-local-context-bound-conversation-model-turn-boundary.md
git commit -m "Guard context-bound conversation model turn boundary"
```

## Execution Notes

- Use TDD for each task. Write the failing test first, run it, then implement the smallest code that makes it pass.
- Do not change `run_conversation_model_turn` behavior except imports or shared helper extraction if a focused test requires it.
- Do not add HTTP routes, Web Shell code, migrations, runtime context providers, profile storage, binding plan storage, provider defaults, model defaults, memory, search, compaction, prompt templates, or role semantics.
- If implementation pressure suggests storing a context packet or context trace, stop and write a new ADR instead.

## Self-Review

Spec coverage:

- ADR-102 separate explicit operation: Task 2 and Task 3.
- Existing submitted-text-only command unchanged: Task 2 focused regression and Task 4 guard.
- Context selection before submitted-message append: Task 2 success and empty-context tests.
- Empty context fails cleanly: Task 2 and Task 3 empty-context tests.
- Multi-block `model.infer.request.v1`: Task 1.
- Provenance for every included message: Task 2 success test and implementation helper.
- Metadata-first CLI result: Task 3.
- No runtime context/profile/Web Shell/HTTP drift: Task 4.

Placeholder scan:

- No actionable placeholder wording remains in task instructions.

Type consistency:

- Public service name: `run_context_bound_conversation_model_turn`.
- CLI command: `conversations context-model-turn`.
- Command constant: `CONVERSATION_CONTEXT_MODEL_TURN_COMMAND`.
- DTO: `ContextBoundConversationModelTurnResult`.
