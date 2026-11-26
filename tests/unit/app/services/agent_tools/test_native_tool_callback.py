from __future__ import annotations

import base64
import hashlib
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.callbacks.native import (
    callback as native_tool_callback,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialImageGenerationCallback,
    SequentialNativeToolCallbackIdentity,
    SequentialNativeToolCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.custody import (
    SequentialImageDraftCustody,
    SequentialNativeToolEffectCustody,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.tools.native import bound_invocations
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.agents.runs.agent_run_artifacts import (
    AGENT_RUN_ARTIFACT_MAX_AGGREGATE_CONTENT_BYTES,
    AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES,
    AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_native_tool_facts import (
    SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import Move, MoveState
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CAPABILITY_NAME,
    IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES,
    IMAGE_GENERATE_REQUEST_SCHEMA_ID,
    IMAGE_GENERATE_RESPONSE_SCHEMA_ID,
    ImageGenerationResponse,
)
from tests.unit.app.services.agent_tools.test_bound_invocations import (
    _CALLER_PLUGIN_ID,
    _current,
    _image_response,
    _prepared,
    _provider_result,
)
from tools.repository.repository_paths import REPOSITORY_ROOT


class NativeToolImportTests(unittest.TestCase):
    def test_bound_invocations_and_callbacks_import_in_either_order(self) -> None:
        modules = (bound_invocations.__name__, native_tool_callback.__name__)
        script = "import importlib, sys; [importlib.import_module(name) for name in sys.argv[1:]]"
        for order in (modules, modules[::-1]):
            with self.subTest(order=order):
                result = subprocess.run(
                    [sys.executable, "-B", "-c", script, *order],
                    cwd=REPOSITORY_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)


class SequentialImageDraftCustodyTests(unittest.TestCase):
    def test_duplicate_and_fifth_workspace_names_are_rejected_before_reservation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = _workspace(Path(temporary), ordinal=1)
            outputs = workspace.outputs
            (outputs / "existing.png").write_bytes(b"x")
            custody = SequentialImageDraftCustody(
                output_workspace=workspace,
                workspace_required=True,
            )

            self.assertFalse(custody.reserve("existing.png"))
            self.assertTrue(custody.reserve("generated.png"))

            for name in ("one.txt", "two.txt", "three.txt"):
                (outputs / name).write_bytes(b"x")
            self.assertFalse(custody.reserve("fifth.png"))

    def test_full_generic_workspace_aggregate_leaves_native_image_headroom(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = _workspace(Path(temporary), ordinal=2)
            outputs = workspace.outputs
            sizes = (
                AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES,
                AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES,
                AGENT_RUN_ARTIFACT_MAX_AGGREGATE_CONTENT_BYTES
                - (2 * AGENT_RUN_ARTIFACT_MAX_CONTENT_BYTES),
            )
            for ordinal, size in enumerate(sizes, start=1):
                (outputs / f"existing-{ordinal}.bin").write_bytes(b"x" * size)
            custody = SequentialImageDraftCustody(
                output_workspace=workspace,
                workspace_required=True,
            )

            self.assertTrue(custody.reserve("generated.png"))

    def test_image_reservation_requires_capacity_for_maximum_valid_response(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = _workspace(Path(temporary), ordinal=5)
            _sparse_output(workspace.outputs / "one.bin", 1)
            constrained = SequentialImageDraftCustody(
                output_workspace=workspace,
                workspace_required=True,
            )
            self.assertTrue(constrained.reserve("first.png"))
            constrained.retain_reserved(
                _response(
                    "first.png",
                    content=_png_of_size(AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES),
                )
            )

            self.assertFalse(constrained.reserve("second.png"))

    def test_duplicate_native_name_is_rejected_and_success_claims_exact_bytes(self) -> None:
        custody = SequentialImageDraftCustody()

        self.assertTrue(custody.reserve("generated.png"))
        self.assertFalse(custody.reserve("generated.png"))
        response = _response("generated.png")
        custody.retain_reserved(response)

        drafts = custody.claim_after_success()
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0].display_name, "generated.png")
        self.assertEqual(drafts[0].content, response.content)
        with self.assertRaises(RuntimeError):
            custody.claim_after_success()

    def test_unreadable_or_replaced_workspace_directory_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = _workspace(Path(temporary), ordinal=3)
            custody = SequentialImageDraftCustody(
                output_workspace=workspace,
                workspace_required=True,
            )
            workspace.outputs.rmdir()

            self.assertFalse(custody.reserve("generated.png"))

    def test_zero_byte_workspace_output_is_valid_for_image_preflight(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            workspace = _workspace(Path(temporary), ordinal=4)
            (workspace.outputs / "empty.txt").write_bytes(b"")
            custody = SequentialImageDraftCustody(
                output_workspace=workspace,
                workspace_required=True,
            )

            self.assertTrue(custody.reserve("generated.png"))

    def test_missing_required_workspace_rejects_before_provider_effect(self) -> None:
        custody = SequentialImageDraftCustody(workspace_required=True)

        self.assertFalse(custody.reserve("generated.png"))


class SequentialNativeToolCallbackBridgeTests(unittest.TestCase):
    def setUp(self):
        self.storage = object.__new__(RunStorage)
        self.storage._phase = None
        read = patch.object(
            RunStorage, "read", side_effect=AssertionError("Caller borrowed native effect facts")
        )
        read.start()
        self.addCleanup(read.stop)

    def test_insufficient_workspace_headroom_rejects_before_provider_dispatch(self) -> None:
        prepared = _prepared(IMAGE_GENERATE_CAPABILITY_NAME)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workspace = _workspace(root, ordinal=7)
            _sparse_output(workspace.outputs / "one.bin", 1)
            image_drafts = SequentialImageDraftCustody(
                output_workspace=workspace,
                workspace_required=True,
            )
            self.assertTrue(image_drafts.reserve("first.png"))
            image_drafts.retain_reserved(
                _response(
                    "first.png",
                    content=_png_of_size(AGENT_RUN_ARTIFACT_PUBLICATION_MAX_CONTENT_BYTES),
                )
            )
            callback = SequentialImageGenerationCallback(
                identity=_identity(),
                session=_CurrentSession(),
                storage=self.storage,
                ledger_for_phase=lambda phase: object(),
                lifecycle=_EffectLifecycle(),
                custody=SequentialNativeToolEffectCustody(
                    app_home=ensure_home(root / "provider-home"),
                    plugin_source_roots=(),
                    mounted_runtime=object.__new__(MountedPluginRuntime),
                    prepared=prepared,
                    vault=None,
                    image_drafts=image_drafts,
                ),
            )

            with (
                patch.object(bound_invocations, "invoke_bound_image_generation") as invoke,
                self.assertRaises(SequentialNativeToolCallbackUnavailable) as raised,
            ):
                callback.invoke(prompt="Draw one circle.", display_name="circle.png")

        self.assertEqual(raised.exception.reason_code, "unavailable")
        invoke.assert_not_called()

    def test_image_callback_reaches_bound_provider_membrane_with_real_custody(self) -> None:
        prepared = _prepared(IMAGE_GENERATE_CAPABILITY_NAME)
        session = _CurrentSession()
        lifecycle = _EffectLifecycle()
        vault = object()
        captured: dict[str, object] = {}

        def invoke_membrane(**kwargs):
            captured.update(kwargs)
            self.assertIs(kwargs["vault"], vault)
            self.assertEqual(kwargs["bound_connection_type_id"], "example.provider.api")
            self.assertIsNone(kwargs["pre_handler_check"]())
            return _provider_result(kwargs, data=_image_response(prepared))

        with (
            tempfile.TemporaryDirectory() as temporary,
            patch.object(
                bound_invocations,
                "_inspect_current_native_tool",
                return_value=_current(prepared),
            ),
            patch.object(
                bound_invocations,
                "_invoke_provider_handler_membrane",
                side_effect=invoke_membrane,
            ),
        ):
            custody = SequentialImageDraftCustody()
            callback = SequentialImageGenerationCallback(
                identity=_identity(),
                session=session,
                storage=self.storage,
                ledger_for_phase=lambda phase: object(),
                lifecycle=lifecycle,
                custody=SequentialNativeToolEffectCustody(
                    app_home=Path(temporary),
                    plugin_source_roots=(),
                    mounted_runtime=object.__new__(MountedPluginRuntime),
                    prepared=prepared,
                    vault=vault,
                    image_drafts=custody,
                ),
            )
            result = callback.invoke(
                prompt=" Draw one blue circle. ",
                display_name="circle.png",
            )

        self.assertEqual(result["artifact"]["display_name"], "circle.png")
        self.assertEqual(captured["preparation"].caller_plugin_id, _CALLER_PLUGIN_ID)
        self.assertEqual(captured["request_envelope"].payload["prompt"], " Draw one blue circle. ")
        self.assertEqual(custody.claim_after_success()[0].content, _image_response_bytes())


class _CurrentSession:
    def require_callback_delegation_revision(self, **values) -> int:
        del values
        return 1

    def native_tool_effect_currentness(
        self,
        *,
        storage,
        role,
        run_id,
        move_id,
        callback_ordinal,
        binding_digest,
        worker_generation_id,
    ) -> None:
        if storage._phase is not None:
            raise AssertionError("Native currentness must own its acquisition.")
        return None


class _EffectLifecycle:
    def invoke_image_generation(self, *, move_metadata, facts, execute_effect):
        move = Move(
            id=str(uuid4()),
            run_id=_RUN_ID,
            sequence=1,
            move_type="agent.run.image_generation.v1",
            state=MoveState.RUNNING,
            payload=move_metadata,
            created_at="2026-08-29T12:00:00Z",
            updated_at="2026-08-29T12:00:00Z",
        )
        intent = native_tool_callback.SequentialMoveIntentEvidence(
            role=native_tool_callback.SequentialMoveRole.IMAGE_GENERATION,
            intent_event_id="intent-event",
        )
        facts._captured_intent = Event(
            sequence=1,
            id=intent.intent_event_id,
            event_type=SEQUENTIAL_NATIVE_TOOL_INTENT_EVENT_TYPE,
            actor_id=_CALLER_PLUGIN_ID,
            source="ai.branespace.core.agent_run.sequential_native_tool",
            payload={},
            created_at="2026-08-29T12:00:00Z",
        )
        effect = execute_effect(move=move, intent=intent)
        terminal = replace(
            move,
            state=effect.terminal_state,
            updated_at="2026-08-29T12:00:01Z",
        )
        return native_tool_callback.SequentialMoveCallbackResult(
            callback_ordinal=1,
            role=native_tool_callback.SequentialMoveRole.IMAGE_GENERATION,
            move=terminal,
            intent=intent,
            terminal=native_tool_callback.SequentialMoveTerminalEvidence(
                role=native_tool_callback.SequentialMoveRole.IMAGE_GENERATION,
                terminal_event_ids=(),
                relation_id=None,
            ),
            value=effect.value,
        )


_RUN_ID = "33333333-3333-4333-8333-333333333333"


def _workspace(root: Path, *, ordinal: int) -> AgentSessionOperationWorkspace:
    return AgentSessionOperationWorkspace.prepare(
        home=ensure_home(root / ".branespace"),
        turn_id=f"00000000-0000-4000-8000-{ordinal:012d}",
        attachments=(),
    )


def _sparse_output(path: Path, size: int) -> None:
    with path.open("wb") as stream:
        stream.truncate(size)


def _identity() -> SequentialNativeToolCallbackIdentity:
    return SequentialNativeToolCallbackIdentity(
        invocation_id="44444444-4444-4444-8444-444444444444",
        job_id="55555555-5555-4555-8555-555555555555",
        run_id=_RUN_ID,
        agent_provider_id="fixture.agent",
        agent_provider_plugin_id=_CALLER_PLUGIN_ID,
        binding_digest="sha256:" + "1" * 64,
        authority_scope_schema_id="agent.run.sequential.authority_scope.v1",
        authority_scope_digest="sha256:" + "2" * 64,
        delegation_id="66666666-6666-4666-8666-666666666666",
        delegation_scope_digest="sha256:" + "3" * 64,
        delegation_revision_at_admission=1,
        worker_generation_id="77777777-7777-4777-8777-777777777777",
        execution_profile="agent.run.sequential.conversation_tools_trusted_host.v2",
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        role=native_tool_callback.SequentialMoveRole.IMAGE_GENERATION,
    )


def _image_response_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\nunit-test"


def _response(
    display_name: str,
    *,
    content: bytes = b"\x89PNG\r\n\x1a\nfixture",
) -> ImageGenerationResponse:
    return ImageGenerationResponse.from_payload(
        {
            "schema_version": 2,
            "image": {
                "display_name": display_name,
                "media_type": "image/png",
                "encoding": "base64_chunks",
                "data_base64_chunks": [
                    base64.b64encode(
                        content[offset : offset + IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES]
                    ).decode("ascii")
                    for offset in range(0, len(content), IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES)
                ],
                "size_bytes": len(content),
                "sha256": "sha256:" + hashlib.sha256(content).hexdigest(),
            },
            "provider_trace": {
                "provider_id": "fixture.image",
                "provider_plugin_id": "ai.fixture.image",
                "request_schema": IMAGE_GENERATE_REQUEST_SCHEMA_ID,
                "response_schema": IMAGE_GENERATE_RESPONSE_SCHEMA_ID,
            },
        }
    )


def _png_of_size(size: int) -> bytes:
    return b"\x89PNG\r\n\x1a\n" + (b"x" * (size - 8))


if __name__ == "__main__":
    unittest.main()
