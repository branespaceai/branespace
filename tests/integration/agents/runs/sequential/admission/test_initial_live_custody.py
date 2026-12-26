from __future__ import annotations

import copy
import pickle
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialBoundModelEffectCustody,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.production_preparation import (
    _claim_consumed_sequential_run_for_worker_launch,
    _launch_and_prepare_sequential_agent_run_execution,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    SequentialFixtureComputerCurrentnessProof,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.contracts import (
    SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
    SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
    SequentialBoundMemoryInitialOwner,
    _mint_sequential_bound_memory_initial_owner,
)
from branespace.app.services.agents.runs.sequential.preparation.initial import (
    challenge as challenge_service,
)
from branespace.app.services.agents.runs.sequential.preparation.initial import (
    persistence as challenge_persistence,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    PreparedSequentialRunInitialChallenge,
    SequentialRunInitialChallengeState,
    _prepare_local_cli_sequential_run_initial_challenge,
    _present_and_initialize_local_cli_sequential_run,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.currentness import (
    SequentialRunInitialCurrentnessCustody,
    _capture_sequential_run_initial_currentness_custody,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.session import (
    initialization as session_service,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.computer_executions.custody.live_challenge_owners import (
    revoke_live_computer_challenge_owner,
)
from branespace.app.services.memory.operation_coordination.profiles.failures import (
    _MemoryProfileCoordinationUnavailable,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugin_settings.store import (
    PluginSettingsReadError,
    SQLitePluginSettingsStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunPrepareResult,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
    build_sequential_run_prepare_result,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SequentialRunComputerLimits,
    SequentialRunComputerPolicy,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_DOCUMENT_KEY,
    PLUGIN_SETTINGS_SCOPE_TYPE,
)
from tests.support.agents.sequential.memory_runtime import (
    SequentialBoundMemoryAdmission,
    SequentialBoundMemoryCoordination,
    finalize_sequential_bound_memory_coordination,
    prepare_sequential_bound_memory_admission,
)
from tests.support.agents.sequential.runtime import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    AGENT_VERSION,
    _binding,
    sequential_runtime_fixture,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault

_TOKEN = "AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8"
_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
)


@dataclass(slots=True)
class _LiveArrangement:
    base: object
    binding: SequentialAgentRunBinding
    prepare_result: SequentialRunPrepareResult
    authority_scope_name: str
    currentness: SequentialRunInitialCurrentnessCustody
    computer_policy: SequentialRunComputerPolicy
    computer_limits: SequentialRunComputerLimits
    worker_settings: AgentRunSequentialWorkerSettings
    prepared: PreparedSequentialRunInitialChallenge
    memory_owner: SequentialBoundMemoryInitialOwner
    memory_admission: SequentialBoundMemoryAdmission
    memory_coordination: SequentialBoundMemoryCoordination
    issued_at: str
    accessed_at: str
    approved_at: str
    consumed_at: str


class _ApprovingTerminal:
    def __enter__(self) -> _ApprovingTerminal:
        return self

    def __exit__(self, *_values: object) -> None:
        return None

    def present_and_confirm_prepared(
        self,
        *,
        display_bytes: bytes,
        expected_phrase: bytes,
    ) -> bool:
        if b"Memory: bound" not in display_bytes or not expected_phrase.startswith(b"run "):
            raise AssertionError("bound initial Run plan was not presented exactly")
        return True


class SequentialAgentInitialLiveCustodyTests(unittest.TestCase):
    def test_bound_owner_and_exact_envelope_reach_private_production_preparation(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            with self.assertRaises(TypeError):
                copy.copy(arranged.memory_owner)
            with self.assertRaises(TypeError):
                pickle.dumps(arranged.memory_owner)
            with ThreadPoolExecutor(max_workers=1) as executor:
                wrong_thread = executor.submit(
                    arranged.memory_owner.inspect_for_consumption,
                    challenge=arranged.prepared.challenge,
                    prepare_result=arranged.prepare_result,
                    binding=arranged.binding,
                    authority_scope=arranged.currentness.authority_scope,
                ).result()
            self.assertEqual(wrong_thread, "memory_owner_unavailable")
            self.assertEqual(arranged.memory_owner._state, "ready")  # noqa: SLF001

            result = _present(arranged)
            self.assertIs(result.state, SequentialRunInitialChallengeState.INITIALIZED)
            self.assertIsNotNone(result.live_custody)
            assert result.live_custody is not None
            launch_claim = _claim_consumed_sequential_run_for_worker_launch(result.live_custody)
            gates = ComputerExecutionProcessGates()
            prepared_execution = None
            try:
                with closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection:
                    launched = _launch_and_prepare_sequential_agent_run_execution(
                        launch_claim=launch_claim,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                    )
                    self.assertEqual(launched.state, "prepared")
                    self.assertIsNotNone(launched.custody)
                    assert launched.custody is not None
                    custody = launched.custody
                    prepared_execution = custody._claim_execution()
                    self.assertEqual(
                        prepared_execution.computer_plan.payload["delegation_expires_at"],
                        prepared_execution.session.delegation.scope.expires_at,
                    )
                    observe = prepared_execution.memory_observe_owner
                    self.assertIsNotNone(observe)
                    assert observe is not None
                    self.assertIs(
                        observe._envelope,  # noqa: SLF001 - exact custody conformance
                        arranged.memory_owner._envelope,  # noqa: SLF001
                    )
                    self.assertIs(
                        launch_claim._consumed_claim.prepare_result,  # noqa: SLF001
                        arranged.prepare_result,
                    )
                    duplicate = _launch_and_prepare_sequential_agent_run_execution(
                        launch_claim=launch_claim,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                    )
                    self.assertEqual(duplicate.state, "unavailable")
            finally:
                if prepared_execution is not None:
                    if prepared_execution.memory_recall_owner is not None:
                        prepared_execution.memory_recall_owner.revoke()
                    if prepared_execution.memory_observe_owner is not None:
                        prepared_execution.memory_observe_owner.revoke()
                if prepared_execution is not None and not prepared_execution.worker.is_closed:
                    with suppress(BaseException):
                        prepared_execution.worker.terminate()
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_every_proven_live_drift_cas_invalidates_before_new_lifecycle(self) -> None:
        codes = (
            SequentialRunSupervisedChallengeInvalidationCode.GENERATION_CHANGED,
            SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
            SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED,
            SequentialRunSupervisedChallengeInvalidationCode.POLICY_CHANGED,
            SequentialRunSupervisedChallengeInvalidationCode.LIMITS_CHANGED,
            SequentialRunSupervisedChallengeInvalidationCode.PREDICATE_CHANGED,
            SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE,
        )
        for code in codes:
            with (
                self.subTest(code=code.value),
                tempfile.TemporaryDirectory() as temporary,
                _arranged_live_bound(Path(temporary)) as arranged,
            ):
                before = _lifecycle_counts(arranged.base.app_home)
                with _live_drift(arranged, code):
                    result = _present(arranged)

                self.assertIs(result.state, SequentialRunInitialChallengeState.DENIED)
                self.assertIsNotNone(result.challenge)
                assert result.challenge is not None
                self.assertIs(result.challenge.invalidation_code, code)
                self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)
                self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001

    def test_unavailable_currentness_leaves_approved_row_and_lifecycle_unchanged(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)
            with patch(
                "branespace.app.services.agents.runs.sequential.preparation.initial.currentness._inspect_sequential_agent_runtime_currentness",
                return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_UNAVAILABLE,
            ):
                result = _present(arranged)
            self.assertIs(result.state, SequentialRunInitialChallengeState.UNAVAILABLE)
            durable = read_durable_sequential_run_challenge(
                app_home=arranged.base.app_home,
                challenge_id=arranged.prepared.challenge.challenge_id,
            )
            self.assertIsNotNone(durable)
            assert durable is not None
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.APPROVED)
            self.assertIsNone(durable.invalidation_code)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_fresh_settings_transitions_are_drift_and_read_failure_is_no_mutation(self) -> None:
        transitions = ("null_to_set", "set_changed", "set_deleted", "document_changed")
        for transition in transitions:
            revision = None if transition == "null_to_set" else "settings-r1"
            with (
                self.subTest(transition=transition),
                tempfile.TemporaryDirectory() as temporary,
                _arranged_live_bound(Path(temporary), settings_revision=revision) as arranged,
            ):
                before = _lifecycle_counts(arranged.base.app_home)
                _mutate_settings(arranged, transition)
                result = _present(arranged)
                self.assertIs(result.state, SequentialRunInitialChallengeState.DENIED)
                assert result.challenge is not None
                self.assertIs(
                    result.challenge.invalidation_code,
                    SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
                )
                self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)
            with patch.object(
                SQLitePluginSettingsStore,
                "get",
                side_effect=PluginSettingsReadError("injected read failure"),
            ):
                result = _present(arranged)
            self.assertIs(result.state, SequentialRunInitialChallengeState.UNAVAILABLE)
            durable = read_durable_sequential_run_challenge(
                app_home=arranged.base.app_home,
                challenge_id=arranged.prepared.challenge.challenge_id,
            )
            assert durable is not None
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.APPROVED)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)

    def test_settings_change_after_live_check_invalidates_inside_consumption_transaction(
        self,
    ) -> None:
        cases = (
            ("set_changed", "settings-r1"),
            ("null_to_set", None),
        )
        for transition, revision in cases:
            with (
                self.subTest(transition=transition),
                tempfile.TemporaryDirectory() as temporary,
                _arranged_live_bound(Path(temporary), settings_revision=revision) as arranged,
            ):
                before = _lifecycle_counts(arranged.base.app_home)
                initializer = challenge_service._consume_approved_challenge_and_initialize_sequential_agent_session

                def change_settings_then_initialize(
                    *,
                    _transition: str = transition,
                    _initializer=initializer,
                    **values: object,
                ):
                    _mutate_settings(arranged, _transition)
                    return _initializer(**values)

                with patch.object(
                    challenge_service,
                    "_consume_approved_challenge_and_initialize_sequential_agent_session",
                    side_effect=change_settings_then_initialize,
                ):
                    result = _present(arranged)

                self.assertIs(result.state, SequentialRunInitialChallengeState.DENIED)
                self.assertIsNone(result.live_custody)
                assert result.challenge is not None
                self.assertIs(
                    result.challenge.state,
                    SequentialRunSupervisedChallengeState.INVALIDATED,
                )
                self.assertIs(
                    result.challenge.invalidation_code,
                    SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
                )
                self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)
                self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001

    def test_settings_drift_invalidation_readback_failure_is_outcome_unknown(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary), settings_revision="settings-r1") as arranged,
        ):
            before = _lifecycle_counts(arranged.base.app_home)
            initializer = challenge_service._consume_approved_challenge_and_initialize_sequential_agent_session

            def change_settings_then_initialize(**values: object):
                _mutate_settings(arranged, "set_changed")
                return initializer(**values)

            with (
                patch.object(
                    challenge_service,
                    "_consume_approved_challenge_and_initialize_sequential_agent_session",
                    side_effect=change_settings_then_initialize,
                ),
                patch.object(
                    session_service,
                    "_strict_sequential_run_challenge_readback",
                    side_effect=RuntimeError("injected invalidation readback failure"),
                ),
            ):
                result = _present(arranged)

            self.assertIs(
                result.state,
                SequentialRunInitialChallengeState.OUTCOME_UNKNOWN,
            )
            self.assertIsNone(result.live_custody)
            self.assertEqual(_lifecycle_counts(arranged.base.app_home), before)
            durable = read_durable_sequential_run_challenge(
                app_home=arranged.base.app_home,
                challenge_id=arranged.prepared.challenge.challenge_id,
            )
            assert durable is not None
            self.assertIs(durable.state, SequentialRunSupervisedChallengeState.INVALIDATED)
            self.assertIs(
                durable.invalidation_code,
                SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
            )
            self.assertEqual(arranged.memory_owner._state, "revoked")  # noqa: SLF001

    def test_non_null_settings_snapshot_reaches_exact_worker_semantic_input(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary), settings_revision="settings-r1") as arranged,
        ):
            result = _present(arranged)
            self.assertIs(result.state, SequentialRunInitialChallengeState.INITIALIZED)
            assert result.live_custody is not None
            claim = _claim_consumed_sequential_run_for_worker_launch(result.live_custody)
            gates = ComputerExecutionProcessGates()
            prepared_execution = None
            try:
                with closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection:
                    launched = _launch_and_prepare_sequential_agent_run_execution(
                        launch_claim=claim,
                        computer_process_gates=gates,
                        event_reader=SQLiteEventStore(connection),
                    )
                    self.assertEqual(launched.state, "prepared")
                    assert launched.custody is not None
                    prepared_execution = launched.custody._claim_execution()
                    self.assertEqual(
                        prepared_execution.semantic_input.provider_context["plugin_settings"],
                        arranged.worker_settings.payload,
                    )
            finally:
                if prepared_execution is not None:
                    if not prepared_execution.worker.is_closed:
                        with suppress(BaseException):
                            prepared_execution.worker.terminate()
                    if prepared_execution.memory_recall_owner is not None:
                        prepared_execution.memory_recall_owner.revoke()
                    if prepared_execution.memory_observe_owner is not None:
                        prepared_execution.memory_observe_owner.revoke()
                gates.finish_shutdown(timeout_seconds=0.0)

    def test_false_model_class_or_egress_is_rejected_before_challenge_persistence(self) -> None:
        cases = (
            {
                "model_provider_class": "cloud_api",
                "model_data_egress_class": "external_provider",
            },
            {
                "model_provider_class": "local_runtime",
                "model_data_egress_class": "local_process",
            },
        )
        for overrides in cases:
            with (
                self.subTest(overrides=overrides),
                tempfile.TemporaryDirectory() as temporary,
                self.assertRaises(RuntimeError),
                _arranged_live_bound(Path(temporary), **overrides),
            ):
                pass

    def test_post_memory_transfer_fault_revokes_both_lanes_and_is_outcome_unknown(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_live_bound(Path(temporary)) as arranged,
        ):
            with patch.object(
                SequentialRunInitialCurrentnessCustody,
                "transfer_after_readback",
                side_effect=RuntimeError("injected post-Memory transfer fault"),
            ):
                result = _present(arranged)

            self.assertIs(
                result.state,
                SequentialRunInitialChallengeState.OUTCOME_UNKNOWN,
            )
            with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                arranged.memory_coordination.recall_prepared_owner._revalidate_ready()
            with self.assertRaises(_MemoryProfileCoordinationUnavailable):
                arranged.memory_coordination.observe_prepared_owner._revalidate_ready()


@contextmanager
def _arranged_live_bound(
    root: Path,
    *,
    settings_revision: str | None = None,
    model_provider_class: str | None = None,
    model_data_egress_class: str | None = None,
):
    with sequential_runtime_fixture(
        root,
        handler_source=_SOURCE,
        memory_mode="bound",
        consumed_challenge_token=_TOKEN,
    ) as base:
        runtime = base.mounted_runtime.loading_result
        facet = next(
            candidate
            for candidate in runtime.agent_run_sequential_worker_facets
            if candidate.provider_id == AGENT_PROVIDER_ID
        )
        admission = prepare_sequential_bound_memory_admission(
            fixture=base,
            mounted_runtime=base.mounted_runtime,
            worker_facet=facet,
            caller_plugin_id=AGENT_PLUGIN_ID,
        )
        coordination = None
        challenge = None
        try:
            binding = _binding(
                runtime=runtime,
                child=base.model_child,
                computer_binding=base.computer_resource.binding,
                requirement_digest=facet.runtime_requirement.digest,
                recipe=facet.worker_launch_recipe,
                memory_admission=admission,
            )
            worker_settings = base.worker_settings
            if settings_revision is not None:
                settings_document = {"fixture_mode": "initial"}
                with closing(connect_existing_database(database_path(base.app_home))) as connection:
                    SQLitePluginSettingsStore(connection).upsert(
                        plugin_id=AGENT_PLUGIN_ID,
                        plugin_version=AGENT_VERSION,
                        manifest_digest=facet.worker_launch_recipe.activated_manifest_digest,
                        revision=settings_revision,
                        settings=settings_document,
                    )
                    connection.commit()
                binding = SequentialAgentRunBinding(
                    {
                        **binding.payload,
                        "agent_settings_revision": settings_revision,
                    }
                )
                worker_settings = AgentRunSequentialWorkerSettings(
                    {
                        **base.worker_settings.payload,
                        "revision": settings_revision,
                        "settings": settings_document,
                    }
                )
            (
                issued,
                accessed,
                approved,
                consumed,
                challenge_expires,
                delegation_expires,
            ) = _times()
            computer_plan = AgentRunSequentialComputerPlan(
                {
                    **base.computer_plan.payload,
                    "delegation_expires_at": delegation_expires,
                }
            )
            authority_scope_name = f"app_home:{base.app_home}"
            prepare_result = _prepare_result(
                base=base,
                binding=binding,
                computer_plan=computer_plan,
                authority_scope_name=authority_scope_name,
                issued_at=issued,
                challenge_expires_at=challenge_expires,
                model_provider_class=model_provider_class,
                model_data_egress_class=model_data_egress_class,
            )
            initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
            authority = sequential_agent_run_authority_scope(
                initiator=initiator,
                binding=binding,
                plan_commitment=prepare_result.plan_commitment,
            )
            coordination = finalize_sequential_bound_memory_coordination(
                fixture=base,
                mounted_runtime=base.mounted_runtime,
                admission=admission,
                binding=binding,
                authority_scope=authority,
            )
            memory_owner = _mint_sequential_bound_memory_initial_owner(
                app_home=base.app_home,
                plugin_source_roots=(base.source_root,),
                mounted_runtime=base.mounted_runtime,
                prebinding_admission=admission.initial_challenge_prebinding,
                recall_prepared_owner=coordination.recall_prepared_owner,
                observe_prepared_owner=coordination.observe_prepared_owner,
                execution_identity=coordination.execution_identity,
                binding=binding,
                authority_scope=authority,
                prepare_result=prepare_result,
                request=base.request,
            )
            model = SequentialBoundModelEffectCustody(
                app_home=base.app_home,
                plugin_source_roots=(base.source_root,),
                child=base.model_child,
                vault=RecordingReadWriteVault(),
            )
            currentness = _capture_sequential_run_initial_currentness_custody(
                app_home=base.app_home,
                plugin_source_roots=(base.source_root,),
                mounted_runtime=base.mounted_runtime,
                runtime_scope=base.runtime_scope,
                initiator=initiator,
                binding=binding,
                authority_scope=authority,
                prepare_result=prepare_result,
                request=base.request,
                worker_settings=worker_settings,
                computer_plan=computer_plan,
                worker_recipe=facet.worker_launch_recipe,
                computer=base.computer_resource,
                model=model,
                image_generation=None,
                web_search=None,
                memory_owner=memory_owner,
            )
            with patch.object(
                challenge_persistence,
                "_transaction_utc_timestamp",
                return_value=issued,
            ):
                prepared = _prepare_local_cli_sequential_run_initial_challenge(
                    app_home=base.app_home,
                    authority_scope=authority_scope_name,
                    prepare_result=prepare_result,
                    binding=binding,
                    computer_policy=base.computer_resource.policy,
                    computer_limits=base.computer_resource.limits,
                    live_currentness=currentness,
                    now=issued,
                )
            challenge = prepared.challenge
            if challenge is None:
                raise AssertionError("live initial challenge did not prepare")
            yield _LiveArrangement(
                base=base,
                binding=binding,
                prepare_result=prepare_result,
                authority_scope_name=authority_scope_name,
                currentness=currentness,
                computer_policy=base.computer_resource.policy,
                computer_limits=base.computer_resource.limits,
                worker_settings=worker_settings,
                prepared=prepared,
                memory_owner=memory_owner,
                memory_admission=admission,
                memory_coordination=coordination,
                issued_at=issued,
                accessed_at=accessed,
                approved_at=approved,
                consumed_at=consumed,
            )
        finally:
            try:
                if challenge is not None:
                    revoke_live_computer_challenge_owner(
                        app_home=base.app_home,
                        authority_scope=challenge.payload["authority_scope"],
                        physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
                        challenge_id=challenge.challenge_id,
                        profile="sequential",
                    )
            finally:
                if coordination is not None:
                    coordination.revoke()
                else:
                    admission.revoke()


def _prepare_result(
    *,
    base: object,
    binding: SequentialAgentRunBinding,
    computer_plan: AgentRunSequentialComputerPlan,
    authority_scope_name: str,
    issued_at: str,
    challenge_expires_at: str,
    model_provider_class: str | None = None,
    model_data_egress_class: str | None = None,
) -> SequentialRunPrepareResult:
    request_payload = binding.payload
    predicates = computer_plan.payload["approved_predicates"]
    prepare_request = SequentialRunPrepareRequest(
        {
            "schema_id": SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 1,
            "agent_provider_id": request_payload["agent_provider_id"],
            "model_provider_id": request_payload["model_provider_id"],
            "model_id": request_payload["model_id"],
            "presenter_session_id": None,
            "memory_mode": "bound",
            "memory_recall_provider_id": request_payload["memory_recall_provider_id"],
            "memory_observe_provider_id": request_payload["memory_observe_provider_id"],
            "memory_scope_id": request_payload["memory_scope_id"],
            "resource_reference": request_payload["computer_binding"]["resource_reference"],
            "computer_cwd": computer_plan.payload["approved_cwd"],
            "computer_predicates": predicates,
            "computer_allowance": computer_plan.payload["allowance_total"],
            "delegation_lifetime_seconds": (
                base.computer_resource.policy.payload["delegation_lifetime_seconds"]
            ),
            "request": base.request.payload,
        }
    )
    descriptor = (
        base.computer_resource._prepared_resource_for_currentness().mounted_resource.descriptor
    )
    packet = new_sequential_run_challenge_packet(
        challenge_id=str(uuid4()),
        safe_computer_resource_descriptor=descriptor,
        prepare_request=prepare_request,
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
    )
    model_scope = base.model_child.authority_scope.payload
    policy = base.computer_resource.policy
    plan = SequentialRunDisplayedPlan(
        {
            "schema_id": SEQUENTIAL_RUN_DISPLAYED_PLAN_SCHEMA_ID,
            "schema_version": 1,
            "execution_profile": "agent.run.sequential.trusted_host.v1",
            "challenge_id": packet.challenge_id,
            "invocation_id": str(uuid4()),
            "host_generation_id": request_payload["host_generation_id"],
            "command_name": "kernel.agent_runs.invoke",
            "command_origin": "local.cli",
            "actor_id": "local.node.operator",
            "authority_scope": authority_scope_name,
            "presenter_id": policy.payload["presenter_id"],
            "approval_method": policy.payload["approval_method"],
            "warning_id": policy.payload["warning_id"],
            "presenter_nonce": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
            "presenter_session_id": None,
            "agent_worker_trust_class": "trusted_local_plugin",
            "agent_worker_containment": "none",
            "agent_provider_id": request_payload["agent_provider_id"],
            "agent_provider_plugin_id": request_payload["agent_provider_plugin_id"],
            "agent_runtime_artifact_revision": request_payload["agent_runtime_artifact_revision"],
            "model_provider_id": request_payload["model_provider_id"],
            "model_provider_plugin_id": request_payload["model_provider_plugin_id"],
            "model_id": request_payload["model_id"],
            "model_provider_class": (
                model_scope["provider"]["provider_class"]
                if model_provider_class is None
                else model_provider_class
            ),
            "model_data_egress_class": (
                model_scope["data_egress"]["class"]
                if model_data_egress_class is None
                else model_data_egress_class
            ),
            "memory_mode": "bound",
            "memory_plugin_id": request_payload["memory_plugin_id"],
            "memory_recall_provider_id": request_payload["memory_recall_provider_id"],
            "memory_observe_provider_id": request_payload["memory_observe_provider_id"],
            "memory_scope_id": request_payload["memory_scope_id"],
            "resource_reference": descriptor.resource_reference,
            "resource_descriptor_digest": descriptor.descriptor_digest,
            "principal_class": "current_user",
            "computer_cwd": computer_plan.payload["approved_cwd"],
            "computer_predicates": predicates,
            "computer_allowance": computer_plan.payload["allowance_total"],
            "delegation_lifetime_seconds": policy.payload["delegation_lifetime_seconds"],
            "concurrency": 1,
            "agent_binding_digest": binding.digest,
            "computer_binding_digest": binding.computer_binding_digest,
            "policy_digest": base.computer_resource.policy.digest,
            "limits_digest": base.computer_resource.limits.digest,
            "computer_output_flow_id": computer_plan.payload["computer_output_flow_id"],
            "issued_at": issued_at,
            "challenge_expires_at": challenge_expires_at,
            "request_schema_id": "agent.run.request.v1",
            "request": base.request.payload,
        }
    )
    return build_sequential_run_prepare_result(packet, plan)


def _present(arranged: _LiveArrangement):
    with (
        patch.object(
            challenge_service,
            "_current_utc_timestamp",
            side_effect=(
                arranged.accessed_at,
                arranged.approved_at,
                arranged.consumed_at,
            ),
        ),
        patch(
            "branespace.app.services.agents.runs.sequential.preparation.initial.presenter.open_local_computer_execution_controlling_terminal",
            return_value=_ApprovingTerminal(),
        ),
        patch.object(
            challenge_persistence,
            "_transaction_utc_timestamp",
            return_value=arranged.approved_at,
        ),
        patch.object(
            session_service,
            "_transaction_utc_timestamp",
            return_value=arranged.consumed_at,
        ),
    ):
        return _present_and_initialize_local_cli_sequential_run(
            app_home=arranged.base.app_home,
            prepared=arranged.prepared,
            binding=arranged.binding,
            computer_policy=arranged.computer_policy,
            computer_limits=arranged.computer_limits,
        )


@contextmanager
def _live_drift(
    arranged: _LiveArrangement,
    code: SequentialRunSupervisedChallengeInvalidationCode,
):
    if code is SequentialRunSupervisedChallengeInvalidationCode.GENERATION_CHANGED:
        catalog = arranged.base.mounted_runtime.computer_resources
        original = catalog._host_generation_id  # noqa: SLF001
        catalog._host_generation_id = str(uuid4())  # noqa: SLF001
        try:
            yield
        finally:
            catalog._host_generation_id = original  # noqa: SLF001
        return
    if code is SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED:
        with patch(
            "branespace.app.services.agents.runs.sequential.preparation.initial.currentness._inspect_sequential_agent_runtime_currentness",
            return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
        ):
            yield
        return
    if code is SequentialRunSupervisedChallengeInvalidationCode.COMPUTER_BINDING_CHANGED:
        with patch.object(
            SequentialFixtureComputerCurrentnessProof,
            "inspect_initial_computer_currentness",
            return_value=SEQUENTIAL_EXECUTION_CURRENTNESS_DENIED,
        ):
            yield
        return
    if code is SequentialRunSupervisedChallengeInvalidationCode.POLICY_CHANGED:
        resource = arranged.base.computer_resource
        original = resource._policy  # noqa: SLF001
        seconds = original.payload["delegation_lifetime_seconds"]
        replacement = SequentialRunComputerPolicy(
            {
                **original.payload,
                "delegation_lifetime_seconds": seconds + 1 if seconds < 3_600 else seconds - 1,
            }
        )
        resource._policy = replacement  # noqa: SLF001
        try:
            yield
        finally:
            resource._policy = original  # noqa: SLF001
        return
    if code is SequentialRunSupervisedChallengeInvalidationCode.LIMITS_CHANGED:
        resource = arranged.base.computer_resource
        original = resource._limits  # noqa: SLF001
        deadline = original.payload["deadline_milliseconds"]
        replacement = SequentialRunComputerLimits(
            {
                **original.payload,
                "deadline_milliseconds": (deadline + 1 if deadline < 120_000 else deadline - 1),
            }
        )
        resource._limits = replacement  # noqa: SLF001
        try:
            yield
        finally:
            resource._limits = original  # noqa: SLF001
        return
    if code is SequentialRunSupervisedChallengeInvalidationCode.PREDICATE_CHANGED:
        composition = arranged.currentness._composition  # noqa: SLF001
        original = composition.computer_plan
        payload = dict(original.payload)
        predicates = [dict(item) for item in payload["approved_predicates"]]
        requirement = predicates[0]["approval_requirement"]
        predicates[0]["approval_requirement"] = (
            "per_operation" if requirement == "run_delegated" else "run_delegated"
        )
        payload["approved_predicates"] = predicates
        object.__setattr__(
            composition,
            "computer_plan",
            AgentRunSequentialComputerPlan(payload),
        )
        try:
            yield
        finally:
            object.__setattr__(composition, "computer_plan", original)
        return
    if code is SequentialRunSupervisedChallengeInvalidationCode.MEMORY_OWNER_UNAVAILABLE:
        arranged.memory_owner.revoke()
        yield
        return
    raise AssertionError(f"unsupported live drift case: {code.value}")


def _mutate_settings(arranged: _LiveArrangement, transition: str) -> None:
    with closing(connect_existing_database(database_path(arranged.base.app_home))) as connection:
        if transition == "set_deleted":
            connection.execute(
                """
                DELETE FROM settings
                WHERE scope_type = ? AND scope_id = ? AND key = ?
                """,
                (
                    PLUGIN_SETTINGS_SCOPE_TYPE,
                    AGENT_PLUGIN_ID,
                    PLUGIN_SETTINGS_DOCUMENT_KEY,
                ),
            )
        else:
            revision = "settings-r2" if transition == "set_changed" else "settings-r1"
            settings = {
                "fixture_mode": ("changed" if transition == "document_changed" else transition)
            }
            SQLitePluginSettingsStore(connection).upsert(
                plugin_id=AGENT_PLUGIN_ID,
                plugin_version=AGENT_VERSION,
                manifest_digest=arranged.worker_settings.payload["manifest_digest"],
                revision=revision,
                settings=settings,
            )
        connection.commit()


def _times() -> tuple[str, str, str, str, str, str]:
    issued = datetime.now(UTC).replace(microsecond=0) - timedelta(seconds=3)
    values = (
        issued,
        issued + timedelta(seconds=1),
        issued + timedelta(seconds=2),
        issued + timedelta(seconds=3),
        issued + timedelta(seconds=300),
        issued + timedelta(seconds=17),
    )
    return tuple(value.strftime("%Y-%m-%dT%H:%M:%SZ") for value in values)  # type: ignore[return-value]


def _lifecycle_counts(app_home: Path) -> tuple[int, int, int]:
    with closing(connect_existing_database(database_path(app_home))) as connection:
        return tuple(
            connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("jobs", "runs", "agent_run_sequential_delegations")
        )  # type: ignore[return-value]


if __name__ == "__main__":
    unittest.main()
