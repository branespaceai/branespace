from __future__ import annotations

import base64
import hashlib
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySource,
    AgentRunConversationHistorySourceMessage,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    LocalHttpSequentialRunPreparationReason,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _local_http_surface,
    _resolve_presenter_session,
)
from branespace.app.services.agents.sequential_presets.legacy_computer_selection import (
    LegacyV4ComputerSelectionLineageUnavailable,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.extensions.runtime.computer.computer_mount_state import (
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetStatus,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetDocumentV2,
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetDocumentV5,
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_MAX_AGENT_REQUEST_BYTES,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AgentSessionTurnState,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from tests.support.computer.resources.bindings import observed_posix_resource

HOST_GENERATION_ID = "10000000-0000-4000-8000-000000000001"
PRESENTER_SESSION_ID = "20000000-0000-4000-8000-000000000002"
SUCCESSOR_SESSION_ID = "20000000-0000-4000-8000-000000000003"
SECOND_SUCCESSOR_SESSION_ID = "20000000-0000-4000-8000-000000000004"
UNKNOWN_SESSION_ID = "20000000-0000-4000-8000-000000000009"
SHELL_ORIGIN = "http://127.0.0.1:5173"
AUTHORITY_SCOPE = "app_home:/tmp/brane-home"
HANDOFF_CODE = base64.urlsafe_b64encode(b"h" * 32).rstrip(b"=").decode("ascii")
COMPUTER_SELECTION_ID = ComputerSelectionId("sha256:" + ("c" * 64))
CURRENT_COMPUTER_RESOURCE_REFERENCE = "40000000-0000-4000-8000-000000000002"


class UtcClock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


class SequentialPresenterBindingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = UtcClock(datetime(2026, 8, 28, 10, 0, 0, tzinfo=UTC))
        session_ids = iter(
            (PRESENTER_SESSION_ID, SUCCESSOR_SESSION_ID, SECOND_SUCCESSOR_SESSION_ID)
        )
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            handoff_code=HANDOFF_CODE,
            monotonic_now=lambda: 1.0,
            utc_now=self.clock,
            random_bytes=lambda count: b"k" * count,
            new_uuid=lambda: next(session_ids),
        )
        self.session = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF_CODE),
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        self.runner = ProductionAgentSessionSequentialRunner(
            app_home=Path("/tmp/unused-branespace-presenter-test"),
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
            shell_origin=SHELL_ORIGIN,
            presenter_registry=self.registry,
            runtime_snapshot=SimpleNamespace(
                _publication_metadata=SimpleNamespace(
                    home=Path("/tmp/unused-branespace-presenter-test").resolve(),
                    storage_provider=Mock(),
                    history=Mock(),
                )
            ),
            computer_resources=_ComputerResources(),  # type: ignore[arg-type]
            challenge_custody=None,  # type: ignore[arg-type]
            command_coordinator=None,  # type: ignore[arg-type]
            generated_artifact_handoff=SequentialGeneratedArtifactHandoff(),
        )
        self.quarantine_snapshot = patch(
            "branespace.app.services.agents.sessions.runtime.sequential_runtime."
            "durable_quarantined_computer_resource_lock_ids",
            return_value=(),
        )
        self.quarantine_snapshot.start()
        limits_patch = patch.object(
            self.runner, "_run_limits", return_value=SequentialConversationRunLimits(16, 1800)
        )
        self.run_limits = limits_patch.start()
        self.addCleanup(limits_patch.stop)

    def tearDown(self) -> None:
        self.quarantine_snapshot.stop()
        self.registry.close()

    def test_submission_preflight_binds_exact_session_or_authenticated_successor(self) -> None:
        self.assertEqual(
            self.runner.resolve_presenter_session_for_turn_submission(
                web_presenter_session_id=PRESENTER_SESSION_ID,
                shell_origin=SHELL_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                delegation_lifetime_seconds=1800,
            ),
            PRESENTER_SESSION_ID,
        )

        successor = self.registry.reissue_from_active_session(
            presenter_session_id=self.session.presenter_session_id,
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )

        self.assertEqual(
            self.runner.resolve_presenter_session_for_turn_submission(
                web_presenter_session_id=PRESENTER_SESSION_ID,
                shell_origin=SHELL_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                delegation_lifetime_seconds=1800,
            ),
            successor.presenter_session_id,
        )

    def test_presenter_runway_uses_the_captured_delegation_lifetime(self) -> None:
        self.clock.value = datetime(2026, 8, 28, 17, 0, 1, tzinfo=UTC)
        selection = dict(
            web_presenter_session_id=PRESENTER_SESSION_ID,
            shell_origin=SHELL_ORIGIN,
            authority_scope=AUTHORITY_SCOPE,
        )
        self.assertIsNone(
            self.runner.resolve_presenter_session_for_turn_submission(
                **selection, delegation_lifetime_seconds=3600
            )
        )
        self.assertEqual(
            self.runner.resolve_presenter_session_for_turn_submission(
                **selection, delegation_lifetime_seconds=900
            ),
            PRESENTER_SESSION_ID,
        )

    def test_worker_uses_only_canonical_captured_limits(self) -> None:
        self.run_limits.return_value = SequentialConversationRunLimits(4, 900)
        custody = _CapturePreparationCustody()
        self.runner._challenge_custody = custody
        claimed = _claimed_turn()
        with (
            TemporaryDirectory() as temporary_directory,
            patch.object(
                self.runner,
                "_current_preset",
                return_value=SimpleNamespace(document=_preset_document_v5()),
            ),
        ):
            self.runner.invoke(
                claimed=claimed,
                goal_text_blocks=("Hello.",),
                artifact_blocks=(),
                conversation_history=AgentRunConversationHistorySource(
                    messages=(), truncated=False
                ),
                workspace=_workspace(Path(temporary_directory)),
                activity_sink=lambda *_args: None,
            )
        self.assertEqual(custody.request.payload["computer_allowance"], 4)
        self.assertEqual(custody.request.payload["delegation_lifetime_seconds"], 900)

    def test_submission_preflight_rejects_wrong_context_or_insufficient_runway(self) -> None:
        self.assertIsNone(
            self.runner.resolve_presenter_session_for_turn_submission(
                web_presenter_session_id=PRESENTER_SESSION_ID,
                shell_origin="http://localhost:5173",
                authority_scope=AUTHORITY_SCOPE,
                delegation_lifetime_seconds=1800,
            )
        )
        self.assertIsNone(
            self.runner.resolve_presenter_session_for_turn_submission(
                web_presenter_session_id=PRESENTER_SESSION_ID,
                shell_origin=SHELL_ORIGIN,
                authority_scope="app_home:/tmp/other",
                delegation_lifetime_seconds=1800,
            )
        )
        self.clock.value = datetime(2026, 8, 28, 17, 25, 1, tzinfo=UTC)
        self.assertIsNone(
            self.runner.resolve_presenter_session_for_turn_submission(
                web_presenter_session_id=PRESENTER_SESSION_ID,
                shell_origin=SHELL_ORIGIN,
                authority_scope=AUTHORITY_SCOPE,
                delegation_lifetime_seconds=1800,
            )
        )

    def test_worker_never_substitutes_the_sole_unrelated_active_session(self) -> None:
        result = self.runner.invoke(
            claimed=SimpleNamespace(
                web_presenter_session_id=UNKNOWN_SESSION_ID,
                execution_profile=AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
            ),  # type: ignore[arg-type]
            goal_text_blocks=("Hello.",),
            artifact_blocks=(),
            conversation_history=object(),  # type: ignore[arg-type]
            workspace=object(),  # type: ignore[arg-type]
            activity_sink=lambda _kind, _payload: None,
        )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "web_operation_presenter_unavailable")

    def test_worker_preserves_root_across_rotation_at_preparation_boundary(self) -> None:
        first_successor = self.registry.reissue_from_active_session(
            presenter_session_id=PRESENTER_SESSION_ID,
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        custody = _RotateAtPreparationBoundary(
            registry=self.registry,
            clock=self.clock,
            active_session_id=first_successor.presenter_session_id,
            preparation_reason=(
                LocalHttpSequentialRunPreparationReason.MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH
            ),
        )
        self.runner._challenge_custody = custody
        claimed = SimpleNamespace(
            web_presenter_session_id=PRESENTER_SESSION_ID,
            execution_profile=AGENT_SESSION_SEQUENTIAL_CONTEXTUAL_TOOLS_EXECUTION_PROFILE,
            turn_id="30000000-0000-4000-8000-000000000001",
            conversation_id="30000000-0000-4000-8000-000000000002",
            selection=_accepted_selection(),
            conversation_authority_agent_provider_id="agent.test",
            conversation_authority_agent_provider_plugin_id="plugin.agent.test",
            accepted_event_id="30000000-0000-4000-8000-000000000003",
            claimed_generation_id="30000000-0000-4000-8000-000000000004",
        )
        preset = SimpleNamespace(
            document=_preset_document_v5(),
        )

        with TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            inputs = root / "inputs"
            work = root / "work"
            outputs = root / "outputs"
            for directory in (inputs, work, outputs):
                directory.mkdir()
            workspace = AgentSessionOperationWorkspace(
                root=root,
                inputs=inputs,
                work=work,
                outputs=outputs,
                _outputs_device=0,
                _outputs_inode=0,
            )
            artifact_content = b"i" * 1_725_839
            with patch.object(self.runner, "_current_preset", return_value=preset):
                result = self.runner.invoke(
                    claimed=claimed,  # type: ignore[arg-type]
                    goal_text_blocks=(
                        "I wonder what would John Von Neumann say on C++ or superstring theory. ",
                    ),
                    artifact_blocks=(
                        {
                            "type": "artifact",
                            "artifact_id": "50000000-0000-4000-8000-000000000001",
                            "artifact_version_id": "50000000-0000-4000-8000-000000000002",
                            "content_object_id": hashlib.sha256(artifact_content).hexdigest(),
                            "display_name": "generated-image.png",
                            "media_type": "image/png",
                            "size_bytes": len(artifact_content),
                            "encoding": "base64",
                            "data": base64.b64encode(artifact_content).decode("ascii"),
                        },
                    ),
                    conversation_history=AgentRunConversationHistorySource(
                        messages=(
                            AgentRunConversationHistorySourceMessage(
                                message_id="60000000-0000-4000-8000-000000000001",
                                role="user",
                                text_blocks=("Earlier message. ",),
                                content_object_id=hashlib.sha256(b"Earlier message. ").hexdigest(),
                            ),
                        ),
                        truncated=False,
                    ),
                    workspace=workspace,
                    activity_sink=lambda _kind, _payload: None,
                )

        self.assertEqual(
            result.reason_code,
            "memory_active_generation_vector_space_mismatch",
        )
        self.assertNotIn("attachments", custody.request.payload["request"])
        self.assertLess(
            len(canonical_json_bytes(custody.request.payload["request"])),
            SEQUENTIAL_RUN_MAX_AGENT_REQUEST_BYTES,
        )
        self.assertEqual(
            custody.artifact_inputs[0]["data"],
            base64.b64encode(artifact_content).decode("ascii"),
        )
        self.assertEqual(
            custody.request.payload["request"]["goal"][0]["text"],
            "I wonder what would John Von Neumann say on C++ or superstring theory. ",
        )
        self.assertEqual(
            custody.request.payload["request"]["metadata"]["branespace.conversation_context.v2"],
            {
                "schema_version": 2,
                "message_count": 1,
                "coverage_digest": (
                    "sha256:68bfae50d0d73514b3f8dcbfe36fc285df8d733bfe4fabf59ebdfac6efe061ea"
                ),
            },
        )
        self.assertNotIn(
            b"Earlier message.", canonical_json_bytes(custody.request.payload["request"])
        )
        self.assertEqual(
            custody.request.payload["presenter_session_id"],
            PRESENTER_SESSION_ID,
        )
        self.assertEqual(
            custody.request.payload["resource_reference"],
            CURRENT_COMPUTER_RESOURCE_REFERENCE,
        )
        self.assertNotIn("computer_selection_id", custody.request.payload)
        self.assertEqual(custody.successor.presenter_session_id, SECOND_SUCCESSOR_SESSION_ID)
        self.assertEqual(
            custody.presenter_binding.presenter_session_id,
            PRESENTER_SESSION_ID,
        )
        self.assertEqual(
            custody.presenter_binding.expires_at,
            custody.successor.expires_at,
        )

    def test_worker_prepares_accepted_model_override_with_preset_native_tools(self) -> None:
        custody = _CapturePreparationCustody()
        self.runner._challenge_custody = custody
        claimed = SimpleNamespace(
            web_presenter_session_id=PRESENTER_SESSION_ID,
            execution_profile=AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
            turn_id="30000000-0000-4000-8000-000000000001",
            conversation_id="30000000-0000-4000-8000-000000000002",
            selection=_accepted_selection(model_id="model-override"),
            conversation_authority_agent_provider_id="agent.test",
            conversation_authority_agent_provider_plugin_id="plugin.agent.test",
            accepted_event_id="30000000-0000-4000-8000-000000000003",
            claimed_generation_id="30000000-0000-4000-8000-000000000004",
        )
        native_tool_selection = {
            "image_generation_provider_id": "fixture.image",
            "image_generation_provider_plugin_id": "plugin.image.test",
            "image_generation_model_id": "fixture:image-model",
            "web_search_provider_id": "fixture.web",
            "web_search_provider_plugin_id": "plugin.web.test",
            "web_search_model_id": "fixture:web-model",
        }
        preset = SimpleNamespace(
            document=_preset_document_v5(**native_tool_selection),
        )

        with TemporaryDirectory() as temporary_directory:
            workspace = _workspace(Path(temporary_directory))
            with patch.object(self.runner, "_current_preset", return_value=preset):
                result = self.runner.invoke(
                    claimed=claimed,  # type: ignore[arg-type]
                    goal_text_blocks=("Hello.",),
                    artifact_blocks=(),
                    conversation_history=AgentRunConversationHistorySource(
                        messages=(),
                        truncated=False,
                    ),
                    workspace=workspace,
                    activity_sink=lambda _kind, _payload: None,
                )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(
            result.reason_code,
            "memory_active_generation_vector_space_mismatch",
        )
        self.assertEqual(preset.document.model_id, "model-1")
        self.assertEqual(custody.request.payload["agent_provider_id"], "agent.test")
        self.assertEqual(custody.request.payload["model_provider_id"], "model.test")
        self.assertEqual(custody.request.payload["model_id"], "model-override")
        self.assertEqual(
            {
                field_name: custody.request.payload[field_name]
                for field_name in native_tool_selection
            },
            native_tool_selection,
        )

    def test_invalid_predispatch_envelope_is_a_known_failure(self) -> None:
        custody = _UnexpectedPreparationCustody()
        self.runner._challenge_custody = custody
        claimed = SimpleNamespace(
            web_presenter_session_id=PRESENTER_SESSION_ID,
            execution_profile=AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
            turn_id="30000000-0000-4000-8000-000000000001",
            conversation_id="30000000-0000-4000-8000-000000000002",
            selection=_accepted_selection(),
            conversation_authority_agent_provider_id="agent.test",
            conversation_authority_agent_provider_plugin_id="plugin.agent.test",
            accepted_event_id="30000000-0000-4000-8000-000000000003",
            claimed_generation_id="30000000-0000-4000-8000-000000000004",
        )
        preset = SimpleNamespace(
            document=_preset_document_v5(),
        )

        with TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            inputs = root / "inputs"
            work = root / "work"
            outputs = root / "outputs"
            for directory in (inputs, work, outputs):
                directory.mkdir()
            workspace = AgentSessionOperationWorkspace(
                root=root,
                inputs=inputs,
                work=work,
                outputs=outputs,
                _outputs_device=0,
                _outputs_inode=0,
            )
            with patch.object(self.runner, "_current_preset", return_value=preset):
                result = self.runner.invoke(
                    claimed=claimed,  # type: ignore[arg-type]
                    goal_text_blocks=("invalid \ud800 text",),
                    artifact_blocks=(),
                    conversation_history=AgentRunConversationHistorySource(
                        messages=(),
                        truncated=False,
                    ),
                    workspace=workspace,
                    activity_sink=lambda _kind, _payload: None,
                )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "sequential_run_preparation_unavailable")
        self.assertFalse(result.outcome_unknown)
        self.assertEqual(custody.calls, 0)

    def test_unavailable_current_computer_selection_cannot_reach_challenge_custody(
        self,
    ) -> None:
        claimed = _claimed_turn()
        preset = SimpleNamespace(document=_preset_document_v5())

        with TemporaryDirectory() as temporary_directory:
            workspace = _workspace(Path(temporary_directory))
            for computer_resources in (
                _UnavailableComputerResources(),
                _ScopeUnavailableComputerResources(),
            ):
                with self.subTest(computer_resources=type(computer_resources).__name__):
                    custody = _UnexpectedPreparationCustody()
                    self.runner._challenge_custody = custody
                    self.runner._computer_resources = computer_resources
                    with patch.object(self.runner, "_current_preset", return_value=preset):
                        result = self.runner.invoke(
                            claimed=claimed,  # type: ignore[arg-type]
                            goal_text_blocks=("Hello.",),
                            artifact_blocks=(),
                            conversation_history=AgentRunConversationHistorySource(
                                messages=(),
                                truncated=False,
                            ),
                            workspace=workspace,
                            activity_sink=lambda _kind, _payload: None,
                        )

                    self.assertEqual(result.state, "unavailable")
                    self.assertEqual(
                        result.reason_code,
                        "sequential_run_preparation_unavailable",
                    )
                    self.assertFalse(result.outcome_unknown)
                    self.assertEqual(custody.calls, 0)

    def test_queued_v4_preset_with_current_reference_reaches_normal_preparation(self) -> None:
        custody = _CapturePreparationCustody()
        self.runner._challenge_custody = custody
        claimed = _claimed_turn()
        preset = SimpleNamespace(
            preset_id=claimed.selection.preset_id,
            revision=claimed.selection.preset_revision,
            document=_preset_document_v4(
                computer_resource_reference=CURRENT_COMPUTER_RESOURCE_REFERENCE,
            ),
        )

        with TemporaryDirectory() as temporary_directory:
            workspace = _workspace(Path(temporary_directory))
            with patch.object(self.runner, "_current_preset", return_value=preset):
                result = self.runner.invoke(
                    claimed=claimed,  # type: ignore[arg-type]
                    goal_text_blocks=("Hello.",),
                    artifact_blocks=(),
                    conversation_history=AgentRunConversationHistorySource(
                        messages=(),
                        truncated=False,
                    ),
                    workspace=workspace,
                    activity_sink=lambda _kind, _payload: None,
                )

        self.assertEqual(
            result.reason_code,
            "memory_active_generation_vector_space_mismatch",
        )
        self.assertEqual(
            custody.request.payload["resource_reference"],
            CURRENT_COMPUTER_RESOURCE_REFERENCE,
        )

    def test_queued_v4_managed_lineage_resolves_to_current_reference(self) -> None:
        custody = _CapturePreparationCustody()
        self.runner._challenge_custody = custody
        claimed = _claimed_turn()
        preset = SimpleNamespace(
            preset_id=claimed.selection.preset_id,
            revision=claimed.selection.preset_revision,
            document=_preset_document_v4(),
        )

        with TemporaryDirectory() as temporary_directory:
            workspace = _workspace(Path(temporary_directory))
            with (
                patch.object(self.runner, "_current_preset", return_value=preset),
                patch(
                    "branespace.app.services.agents.sessions.runtime.sequential_runtime."
                    "resolve_legacy_v4_computer_selection_from_managed_lineage",
                    return_value=COMPUTER_SELECTION_ID,
                ) as resolve_lineage,
            ):
                result = self.runner.invoke(
                    claimed=claimed,  # type: ignore[arg-type]
                    goal_text_blocks=("Hello.",),
                    artifact_blocks=(),
                    conversation_history=AgentRunConversationHistorySource(
                        messages=(),
                        truncated=False,
                    ),
                    workspace=workspace,
                    activity_sink=lambda _kind, _payload: None,
                )

        self.assertEqual(
            result.reason_code,
            "memory_active_generation_vector_space_mismatch",
        )
        self.assertEqual(
            custody.request.payload["resource_reference"],
            CURRENT_COMPUTER_RESOURCE_REFERENCE,
        )
        resolve_lineage.assert_called_once_with(
            storage_provider=self.runner._storage_provider,
            preset_id=claimed.selection.preset_id,
            preset_revision=claimed.selection.preset_revision,
            computer_resource_reference="40000000-0000-4000-8000-000000000001",
        )

    def test_unproven_queued_v4_lineage_cannot_reach_challenge_custody(self) -> None:
        custody = _UnexpectedPreparationCustody()
        self.runner._challenge_custody = custody
        claimed = _claimed_turn()
        preset = SimpleNamespace(
            preset_id=claimed.selection.preset_id,
            revision=claimed.selection.preset_revision,
            document=_preset_document_v4(),
        )

        with TemporaryDirectory() as temporary_directory:
            workspace = _workspace(Path(temporary_directory))
            with (
                patch.object(self.runner, "_current_preset", return_value=preset),
                patch(
                    "branespace.app.services.agents.sessions.runtime.sequential_runtime."
                    "resolve_legacy_v4_computer_selection_from_managed_lineage",
                    side_effect=LegacyV4ComputerSelectionLineageUnavailable(
                        "legacy v4 computer selection lineage is unavailable."
                    ),
                ),
            ):
                result = self.runner.invoke(
                    claimed=claimed,  # type: ignore[arg-type]
                    goal_text_blocks=("Hello.",),
                    artifact_blocks=(),
                    conversation_history=AgentRunConversationHistorySource(
                        messages=(),
                        truncated=False,
                    ),
                    workspace=workspace,
                    activity_sink=lambda _kind, _payload: None,
                )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "sequential_run_preparation_unavailable")
        self.assertFalse(result.outcome_unknown)
        self.assertEqual(custody.calls, 0)

    def test_turn_revalidation_requires_the_same_current_computer_resolution(self) -> None:
        custody = _CapturePreparationCustody()
        self.runner._challenge_custody = custody
        self.runner._computer_resources = _ComputerResources()
        claimed = _claimed_turn()
        preset = SimpleNamespace(
            preset_id=claimed.selection.preset_id,
            revision=claimed.selection.preset_revision,
            status=AgentRunCompositionPresetStatus.ACTIVE,
            document=_preset_document_v5(),
        )
        history = AgentRunConversationHistorySource(messages=(), truncated=False)

        with TemporaryDirectory() as temporary_directory:
            workspace = _workspace(Path(temporary_directory))
            with patch.object(self.runner, "_current_preset", return_value=preset):
                self.runner.invoke(
                    claimed=claimed,  # type: ignore[arg-type]
                    goal_text_blocks=("Hello.",),
                    artifact_blocks=(),
                    conversation_history=history,
                    workspace=workspace,
                    activity_sink=lambda _kind, _payload: None,
                )
            session = Mock()
            session.sequential_presets.get.return_value = preset
            with patch.object(self.runner, "_require_turn", return_value=claimed):
                self.runner._revalidate_turn(
                    session,
                    scope=object(),
                    claimed=claimed,  # type: ignore[arg-type]
                    prepare_request=custody.request,
                    conversation_history=history,
                    workspace=workspace,
                )
                self.run_limits.return_value = SequentialConversationRunLimits(1, 900)
                with self.assertRaisesRegex(
                    RuntimeError, "durable conversation turn selection changed"
                ):
                    self.runner._revalidate_turn(
                        session,
                        scope=object(),
                        claimed=claimed,
                        prepare_request=custody.request,
                        conversation_history=history,
                        workspace=workspace,
                    )
                self.run_limits.return_value = SequentialConversationRunLimits(16, 1800)
                self.runner._computer_resources = _ChangedComputerResources()
                with self.assertRaisesRegex(
                    RuntimeError,
                    "durable conversation turn selection changed",
                ):
                    self.runner._revalidate_turn(
                        session,
                        scope=object(),
                        claimed=claimed,  # type: ignore[arg-type]
                        prepare_request=custody.request,
                        conversation_history=history,
                        workspace=workspace,
                    )
                self.runner._computer_resources = _UnavailableComputerResources()
                with self.assertRaises(MountedComputerResourcesUnavailable):
                    self.runner._revalidate_turn(
                        session,
                        scope=object(),
                        claimed=claimed,  # type: ignore[arg-type]
                        prepare_request=custody.request,
                        conversation_history=history,
                        workspace=workspace,
                    )

    def test_retained_v2_preset_cannot_reach_challenge_custody(self) -> None:
        custody = _UnexpectedPreparationCustody()
        self.runner._challenge_custody = custody
        claimed = SimpleNamespace(
            web_presenter_session_id=PRESENTER_SESSION_ID,
            execution_profile=AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
            turn_id="30000000-0000-4000-8000-000000000001",
            conversation_id="30000000-0000-4000-8000-000000000002",
            selection=_accepted_selection(),
            conversation_authority_agent_provider_id="agent.test",
            conversation_authority_agent_provider_plugin_id="plugin.agent.test",
            accepted_event_id="30000000-0000-4000-8000-000000000003",
            claimed_generation_id="30000000-0000-4000-8000-000000000004",
        )
        preset = SimpleNamespace(
            document=SequentialAgentRunCompositionPresetDocumentV2(
                **_preset_document_fields(),
            ),
        )

        with TemporaryDirectory() as temporary_directory:
            workspace = _workspace(Path(temporary_directory))
            with patch.object(self.runner, "_current_preset", return_value=preset):
                result = self.runner.invoke(
                    claimed=claimed,  # type: ignore[arg-type]
                    goal_text_blocks=("Hello.",),
                    artifact_blocks=(),
                    conversation_history=AgentRunConversationHistorySource(
                        messages=(),
                        truncated=False,
                    ),
                    workspace=workspace,
                    activity_sink=lambda _kind, _payload: None,
                )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "sequential_run_preparation_unavailable")
        self.assertEqual(custody.calls, 0)


class _RotateAtPreparationBoundary:
    def __init__(
        self,
        *,
        registry: InMemoryWebShellPresenterRegistry,
        clock: UtcClock,
        active_session_id: str,
        preparation_reason: LocalHttpSequentialRunPreparationReason,
    ) -> None:
        self._registry = registry
        self._clock = clock
        self._active_session_id = active_session_id
        self._preparation_reason = preparation_reason
        self.request = None
        self.successor = None
        self.presenter_binding = None
        self.artifact_inputs = ()

    def prepare(self, request):
        del request
        raise AssertionError("session runner must not use the generic preparation route")

    def prepare_conversation(self, request, *, artifact_inputs=()):
        self.request = request
        self.artifact_inputs = artifact_inputs
        self.successor = self._registry.reissue_from_active_session(
            presenter_session_id=self._active_session_id,
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=HOST_GENERATION_ID,
        )
        surface = _local_http_surface(
            verified_authority_scope=AUTHORITY_SCOPE,
            shell_origin=SHELL_ORIGIN,
            presenter_registry=self._registry,
            presenter_session_id=request.payload["presenter_session_id"],
            computer_predicates=request.payload["computer_predicates"],
        )
        self.presenter_binding = _resolve_presenter_session(
            surface,
            mounted_runtime=SimpleNamespace(
                computer_resources=SimpleNamespace(host_generation_id=HOST_GENERATION_ID)
            ),
            challenge_expires=self._clock.value + timedelta(seconds=300),
            delegation_lifetime_seconds=1_800,
        )
        return SimpleNamespace(
            state=SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            reason=self._preparation_reason,
            prepare_result=None,
        )


class _UnexpectedPreparationCustody:
    def __init__(self) -> None:
        self.calls = 0

    def prepare_conversation(self, _request, *, artifact_inputs=()):
        del artifact_inputs
        self.calls += 1
        raise AssertionError("invalid pre-dispatch envelope reached challenge custody")


class _CapturePreparationCustody:
    def __init__(self) -> None:
        self.request = None

    def prepare(self, request):
        del request
        raise AssertionError("session runner must not use the generic preparation route")

    def prepare_conversation(self, request, *, artifact_inputs=()):
        del artifact_inputs
        self.request = request
        return SimpleNamespace(
            state=SequentialRunInitialChallengePreparationState.UNAVAILABLE,
            reason=(
                LocalHttpSequentialRunPreparationReason.MEMORY_ACTIVE_GENERATION_VECTOR_SPACE_MISMATCH
            ),
            prepare_result=None,
        )


class _ComputerResources:
    inspect_ready_selection = staticmethod(observed_posix_resource)

    def resolve_current_selection_id_for_resource_reference(
        self,
        *,
        resource_reference: str,
        durable_quarantined_physical_resource_lock_ids=(),
    ) -> ComputerSelectionId:
        if resource_reference != CURRENT_COMPUTER_RESOURCE_REFERENCE:
            raise MountedComputerResourcesUnavailable("mounted computer resources unavailable.")
        if tuple(durable_quarantined_physical_resource_lock_ids):
            raise AssertionError("unexpected computer quarantine")
        return COMPUTER_SELECTION_ID

    def resolve_current_resource_reference_for_selection(
        self,
        *,
        selection_id: ComputerSelectionId,
        durable_quarantined_physical_resource_lock_ids=(),
    ) -> str:
        if selection_id != COMPUTER_SELECTION_ID:
            raise AssertionError("unexpected computer selection")
        if tuple(durable_quarantined_physical_resource_lock_ids):
            raise AssertionError("unexpected computer quarantine")
        return CURRENT_COMPUTER_RESOURCE_REFERENCE


class _UnavailableComputerResources:
    def resolve_current_resource_reference_for_selection(self, **_kwargs) -> str:
        raise MountedComputerResourcesUnavailable("mounted computer resources unavailable.")


class _ScopeUnavailableComputerResources:
    def resolve_current_resource_reference_for_selection(self, **_kwargs) -> str:
        raise PluginRuntimeOperationScopeUnavailable(
            "plugin runtime operation scope is unavailable."
        )


class _ChangedComputerResources(_ComputerResources):
    def resolve_current_resource_reference_for_selection(self, **_kwargs) -> str:
        return "40000000-0000-4000-8000-000000000003"


def _accepted_selection(*, model_id: str = "model-1") -> SimpleNamespace:
    return SimpleNamespace(
        preset_id="preset_" + ("1" * 32),
        preset_revision="rev_" + ("2" * 32),
        agent_provider_id="agent.test",
        agent_provider_plugin_id="plugin.agent.test",
        model_provider_id="model.test",
        model_provider_plugin_id="plugin.model.test",
        model_id=model_id,
    )


def _claimed_turn() -> SimpleNamespace:
    return SimpleNamespace(
        web_presenter_session_id=PRESENTER_SESSION_ID,
        execution_profile=AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
        turn_id="30000000-0000-4000-8000-000000000001",
        conversation_id="30000000-0000-4000-8000-000000000002",
        selection=_accepted_selection(),
        conversation_authority_agent_provider_id="agent.test",
        conversation_authority_agent_provider_plugin_id="plugin.agent.test",
        accepted_event_id="30000000-0000-4000-8000-000000000003",
        claimed_generation_id="30000000-0000-4000-8000-000000000004",
        state=AgentSessionTurnState.RUNNING,
    )


def _preset_document_fields() -> dict[str, object]:
    return {
        "display_name": "Standard agent",
        "agent_provider_id": "agent.test",
        "agent_provider_plugin_id": "plugin.agent.test",
        "model_provider_id": "model.test",
        "model_provider_plugin_id": "plugin.model.test",
        "model_id": "model-1",
        "memory_mode": SequentialAgentRunMemoryMode.DISABLED,
        "memory_plugin_id": None,
        "memory_recall_provider_id": None,
        "memory_observe_provider_id": None,
        "memory_scope_id": None,
        "computer_resource_reference": "40000000-0000-4000-8000-000000000001",
        "image_generation_provider_id": None,
        "image_generation_provider_plugin_id": None,
        "image_generation_model_id": None,
        "web_search_provider_id": None,
        "web_search_provider_plugin_id": None,
        "web_search_model_id": None,
    }


def _preset_document_v4(
    **overrides: object,
) -> SequentialAgentRunCompositionPresetDocumentV4:
    fields = _preset_document_fields()
    fields.update(overrides)
    return SequentialAgentRunCompositionPresetDocumentV4(**fields)


def _preset_document_v5(
    **overrides: object,
) -> SequentialAgentRunCompositionPresetDocumentV5:
    fields = _preset_document_fields()
    fields.pop("computer_resource_reference")
    fields["computer_selection_id"] = COMPUTER_SELECTION_ID
    fields.update(overrides)
    return SequentialAgentRunCompositionPresetDocumentV5(**fields)


def _workspace(root: Path) -> AgentSessionOperationWorkspace:
    inputs = root / "inputs"
    work = root / "work"
    outputs = root / "outputs"
    for directory in (inputs, work, outputs):
        directory.mkdir()
    return AgentSessionOperationWorkspace(
        root=root,
        inputs=inputs,
        work=work,
        outputs=outputs,
        _outputs_device=0,
        _outputs_inode=0,
    )


if __name__ == "__main__":
    unittest.main()
