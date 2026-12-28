from __future__ import annotations

import base64
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from branespace.app.services.agents.runs.sequential.callbacks.native import (
    callback as native_tool_callback,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.callback import (
    SequentialNativeToolCallbackIdentity,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.custody import (
    SequentialImageDraftCustody,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.tools.native import bound_invocations
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_MAX_CONTENT_CHUNK_BYTES,
    IMAGE_GENERATE_REQUEST_SCHEMA_ID,
    IMAGE_GENERATE_RESPONSE_SCHEMA_ID,
    ImageGenerationResponse,
)
from tests.unit.app.services.agent_tools.test_bound_invocations import (
    _CALLER_PLUGIN_ID,
)
from tests.unit.app.services.agent_tools.test_bound_invocations import _prepared as _prepared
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


_RUN_ID = "33333333-3333-4333-8333-333333333333"


def _workspace(root: Path, *, ordinal: int) -> AgentSessionOperationWorkspace:
    return AgentSessionOperationWorkspace.prepare(
        home=ensure_home(root / ".branespace"),
        turn_id=f"00000000-0000-4000-8000-{ordinal:012d}",
        attachments=(),
    )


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


if __name__ == "__main__":
    unittest.main()
