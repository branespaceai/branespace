from __future__ import annotations

import base64
import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.services.agents.runs.core.context import (
    AgentRunConversationHistorySource,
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
from branespace.app.services.agents.sequential_presets.legacy_computer_selection import (
    LegacyV4ComputerSelectionLineageUnavailable,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    AgentSessionSequentialRunResult,
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.extensions.runtime.computer.computer_mount_state import (
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunCompositionPresetDocumentV4,
    SequentialAgentRunCompositionPresetDocumentV5,
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.agents.sessions.session_run_limits import (
    SequentialConversationRunLimits,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    AgentSessionTurnState,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from tests.support.computer.resources.bindings import observed_posix_resource

HOST_GENERATION_ID = "10000000-0000-4000-8000-000000000001"
PRESENTER_SESSION_ID = "20000000-0000-4000-8000-000000000002"
SUCCESSOR_SESSION_ID = "20000000-0000-4000-8000-000000000003"
SECOND_SUCCESSOR_SESSION_ID = "20000000-0000-4000-8000-000000000004"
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

    def _resolve_submission(
        self,
        *,
        delegation_lifetime_seconds: int,
        shell_origin: str = SHELL_ORIGIN,
        authority_scope: str = AUTHORITY_SCOPE,
    ) -> str | None:
        return self.runner.resolve_presenter_session_for_turn_submission(
            web_presenter_session_id=PRESENTER_SESSION_ID,
            shell_origin=shell_origin,
            authority_scope=authority_scope,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
        )

    def _invoke_text_turn(
        self,
        claimed: SimpleNamespace,
        workspace: AgentSessionOperationWorkspace,
        *,
        goal: str = "Hello.",
    ) -> AgentSessionSequentialRunResult:
        return self.runner.invoke(
            claimed=claimed,  # type: ignore[arg-type]
            goal_text_blocks=(goal,),
            artifact_blocks=(),
            conversation_history=AgentRunConversationHistorySource(messages=(), truncated=False),
            workspace=workspace,
            activity_sink=lambda _kind, _payload: None,
        )

    def test_presenter_runway_uses_the_captured_delegation_lifetime(self) -> None:
        self.clock.value = datetime(2026, 8, 28, 17, 0, 1, tzinfo=UTC)
        self.assertIsNone(self._resolve_submission(delegation_lifetime_seconds=3600))
        self.assertEqual(
            self._resolve_submission(delegation_lifetime_seconds=900), PRESENTER_SESSION_ID
        )

    def test_invalid_predispatch_envelope_is_a_known_failure(self) -> None:
        custody = _UnexpectedPreparationCustody()
        self.runner._challenge_custody = custody
        claimed = _turn_input()
        preset = SimpleNamespace(document=_preset_document_v5())

        with TemporaryDirectory() as temporary_directory:
            workspace = _workspace(Path(temporary_directory))
            with patch.object(self.runner, "_current_preset", return_value=preset):
                result = self._invoke_text_turn(claimed, workspace, goal="invalid \ud800 text")

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "sequential_run_preparation_unavailable")
        self.assertFalse(result.outcome_unknown)
        self.assertEqual(custody.calls, 0)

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
                result = self._invoke_text_turn(claimed, workspace)

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "sequential_run_preparation_unavailable")
        self.assertFalse(result.outcome_unknown)
        self.assertEqual(custody.calls, 0)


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


def _turn_input(
    *,
    execution_profile: str = AGENT_SESSION_SEQUENTIAL_TOOLS_EXECUTION_PROFILE,
    selection: SimpleNamespace | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        web_presenter_session_id=PRESENTER_SESSION_ID,
        execution_profile=execution_profile,
        turn_id="30000000-0000-4000-8000-000000000001",
        conversation_id="30000000-0000-4000-8000-000000000002",
        selection=_accepted_selection() if selection is None else selection,
        conversation_authority_agent_provider_id="agent.test",
        conversation_authority_agent_provider_plugin_id="plugin.agent.test",
        accepted_event_id="30000000-0000-4000-8000-000000000003",
        claimed_generation_id="30000000-0000-4000-8000-000000000004",
    )


def _claimed_turn() -> SimpleNamespace:
    turn = _turn_input()
    turn.state = AgentSessionTurnState.RUNNING
    return turn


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
