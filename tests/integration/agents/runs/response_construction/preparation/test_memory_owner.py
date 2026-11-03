from __future__ import annotations

import copy
import gc
import pickle
import tempfile
import types
import unittest
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.initial.memory_owner import (
    SequentialResponseConstructionBoundMemoryInitialOwner,
    SequentialResponseConstructionBoundMemoryRunCustody,
    _mint_sequential_response_construction_bound_memory_initial_owner,
    _require_sequential_response_construction_initial_memory_owner_mode,
)
from branespace.app.services.agents.runs.sequential.construction.memory.runtime_handoff import (
    _open_sequential_response_construction_memory_runtime_handoff,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    SequentialRunDelegationScopeSeed,
)
from branespace.app.services.agents.runs.sequential.preparation.session.fixture_initialization import (
    _initialize_sequential_agent_session_for_test_fixture,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_custody import (
    SequentialRunResponseConstructionConsumedChallengeClaim,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionApprovalDecision,
    SequentialRunResponseConstructionDisplayedPlan,
    SequentialRunResponseConstructionPrepareRequest,
    SequentialRunResponseConstructionPrepareResult,
    build_sequential_run_response_construction_prepare_result,
    new_sequential_run_response_construction_challenge_packet,
    parse_sequential_run_response_construction_prepare_result,
    sequential_run_response_construction_cli_approval_phrase,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    approve_sequential_run_response_construction_challenge,
    consume_sequential_run_response_construction_challenge,
    new_prepared_sequential_run_response_construction_challenge,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_custody import (
    SequentialRunConsumedChallengeClaim,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    validate_sequential_run_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.support.agents.sequential.computer_policy import (
    delegation_times as _delegation_times,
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
    _binding,
    sequential_runtime_fixture,
)
from tests.support.secrets.recording_vault import RecordingReadWriteVault
from tests.unit.agents.run_contracts.test_sequential_response_construction_challenge_plans import (
    _TOKEN,
    _plan_payload,
    _prepare_payload,
)
from tests.unit.agents.run_contracts.test_sequential_run_challenges import (
    _fixture as _v1_challenge_fixture,
)

_SOURCE = (
    "def handle(request, context):\n"
    "    return {'schema_version': 1, 'output': "
    "[{'type': 'text', 'text': request['goal'][0]['text']}]}\n"
)
_ISSUED_AT = "2026-07-26T12:00:00Z"
_APPROVED_AT = "2026-07-26T12:00:01Z"
_CONSUMED_AT = "2026-07-26T12:00:02Z"
_EXPIRES_AT = "2026-07-26T12:05:00Z"


@dataclass(slots=True)
class _BoundArrangement:
    base: object
    binding: SequentialAgentRunBinding
    authority_scope: SequentialAgentRunAuthorityScope
    prepare_result: SequentialRunResponseConstructionPrepareResult
    challenge: SequentialRunResponseConstructionSupervisedChallenge
    owner: SequentialResponseConstructionBoundMemoryInitialOwner
    admission: SequentialBoundMemoryAdmission
    coordination: SequentialBoundMemoryCoordination


class SequentialResponseConstructionInitialMemoryOwnerTests(unittest.TestCase):
    def test_disabled_mode_is_exact_none_and_prepares_no_selected_v2_memory_owner(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            sequential_runtime_fixture(
                Path(temporary),
                handler_source=_SOURCE,
                memory_mode="disabled",
                consumed_challenge_token=_TOKEN,
            ) as base,
        ):
            result = _v2_prepare_result(base=base, binding=base.binding)
            authority = _authority(base=base, binding=base.binding, prepare_result=result)

            self.assertIs(
                _require_sequential_response_construction_initial_memory_owner_mode(
                    binding=base.binding,
                    authority_scope=authority,
                    prepare_result=result,
                    memory_owner=None,
                ),
                None,
            )
            impossible_owner = object.__new__(SequentialResponseConstructionBoundMemoryInitialOwner)
            with self.assertRaises(RuntimeError):
                _require_sequential_response_construction_initial_memory_owner_mode(
                    binding=base.binding,
                    authority_scope=authority,
                    prepare_result=result,
                    memory_owner=impossible_owner,
                )

    def test_bound_owner_is_exact_v2_thread_affine_and_content_separated(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary)) as arranged,
        ):
            owner = arranged.owner
            self.assertIs(type(owner), SequentialResponseConstructionBoundMemoryInitialOwner)
            self.assertIs(owner.prepare_result, arranged.prepare_result)
            self.assertIs(
                _require_sequential_response_construction_initial_memory_owner_mode(
                    binding=arranged.binding,
                    authority_scope=arranged.authority_scope,
                    prepare_result=arranged.prepare_result,
                    memory_owner=owner,
                ),
                owner,
            )
            self.assertEqual(
                owner.inspect_for_consumption(
                    challenge=arranged.challenge,
                    prepare_result=arranged.prepare_result,
                    binding=arranged.binding,
                    authority_scope=arranged.authority_scope,
                ),
                "current",
            )
            with ThreadPoolExecutor(max_workers=1) as executor:
                wrong_thread = executor.submit(
                    owner.inspect_for_consumption,
                    challenge=arranged.challenge,
                    prepare_result=arranged.prepare_result,
                    binding=arranged.binding,
                    authority_scope=arranged.authority_scope,
                ).result()
            self.assertEqual(wrong_thread, "memory_owner_unavailable")
            self.assertEqual(owner._state, "ready")  # noqa: SLF001

            for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.subTest(operation=operation.__name__), self.assertRaises(TypeError):
                    operation(owner)

            recall, observe = owner._exact_plans_for_consumption_fence(  # noqa: SLF001
                prepare_result=arranged.prepare_result,
                binding=arranged.binding,
                authority_scope=arranged.authority_scope,
            )
            self.assertIs(recall, arranged.admission.recall_admitted.plan)
            self.assertIs(observe, arranged.admission.observe_admitted.plan)

            memory_request = owner._envelope.request.payload  # noqa: SLF001
            self.assertEqual(memory_request["input"], arranged.base.request.payload["goal"])
            forbidden = (
                _TOKEN,
                "response_construction_selection",
                "response_construction_display",
                "com.example.response.redact",
                "com.example.response.strip_links",
            )
            provider_frame = repr(to_json_compatible(memory_request))
            for value in forbidden:
                self.assertNotIn(value, provider_frame)

    def test_exact_v2_claim_transfers_once_and_cross_family_values_reject(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary)) as arranged,
        ):
            _, _, v1_result, v1_challenge = _v1_challenge_fixture()
            v1_bytes = canonical_json_bytes(v1_result.to_transport_payload())
            validate_sequential_run_challenge_prepare_result(
                v1_challenge,
                prepare_result=v1_result,
            )
            self.assertEqual(
                canonical_json_bytes(v1_result.to_transport_payload()),
                v1_bytes,
            )
            with self.assertRaises(RuntimeError):
                _require_sequential_response_construction_initial_memory_owner_mode(
                    binding=arranged.binding,
                    authority_scope=arranged.authority_scope,
                    prepare_result=v1_result,  # type: ignore[arg-type]
                    memory_owner=arranged.owner,
                )
            self.assertEqual(
                arranged.owner.inspect_for_consumption(
                    challenge=v1_challenge,  # type: ignore[arg-type]
                    prepare_result=arranged.prepare_result,
                    binding=arranged.binding,
                    authority_scope=arranged.authority_scope,
                ),
                "memory_owner_unavailable",
            )
            self.assertEqual(
                arranged.owner.inspect_for_consumption(
                    challenge=arranged.challenge,
                    prepare_result=v1_result,  # type: ignore[arg-type]
                    binding=arranged.binding,
                    authority_scope=arranged.authority_scope,
                ),
                "memory_owner_unavailable",
            )

            approved = _approve(arranged)
            session = _initialize_session(arranged, approved=approved)
            consumed, claim = _consume(arranged, approved=approved, session=session)
            self.assertEqual(
                arranged.owner.inspect_for_consumption(
                    challenge=approved,
                    prepare_result=arranged.prepare_result,
                    binding=arranged.binding,
                    authority_scope=arranged.authority_scope,
                ),
                "current",
            )
            arranged.owner.claim_for_consumption(
                challenge=approved,
                prepare_result=arranged.prepare_result,
                binding=arranged.binding,
                authority_scope=arranged.authority_scope,
            )
            with self.assertRaises(RuntimeError):
                arranged.owner.claim_for_consumption(
                    challenge=approved,
                    prepare_result=arranged.prepare_result,
                    binding=arranged.binding,
                    authority_scope=arranged.authority_scope,
                )
            v1_claim = object.__new__(SequentialRunConsumedChallengeClaim)
            with self.assertRaises(RuntimeError):
                arranged.owner.transfer_after_readback(
                    consumed_claim=v1_claim,  # type: ignore[arg-type]
                )
            duplicate_result = parse_sequential_run_response_construction_prepare_result(
                arranged.prepare_result.to_transport_payload()
            )
            duplicate_claim = SequentialRunResponseConstructionConsumedChallengeClaim(
                challenge=consumed,
                prepare_result=duplicate_result,
            )
            with self.assertRaises(RuntimeError):
                arranged.owner.transfer_after_readback(consumed_claim=duplicate_claim)

            retained_envelope = arranged.owner._envelope  # noqa: SLF001
            custody = arranged.owner.transfer_after_readback(consumed_claim=claim)
            self.assertIs(type(custody), SequentialResponseConstructionBoundMemoryRunCustody)
            self.assertEqual(custody.challenge_id, consumed.challenge_id)
            custody._require_exact_consumed_live_correlation(  # noqa: SLF001
                challenge=consumed,
                binding=arranged.binding,
                authority_scope=arranged.authority_scope,
            )
            self.assertIsNone(arranged.owner._prepare_result)  # noqa: SLF001
            self.assertFalse(hasattr(custody, "_consumed_claim"))
            _assert_private_graph_excludes(
                self,
                roots=(arranged.owner, custody),
                forbidden_objects=(arranged.prepare_result, claim, duplicate_result),
                forbidden_text=_TOKEN,
            )
            try:
                _ = arranged.owner.prepare_result
            except RuntimeError as error:
                _assert_exception_graph_excludes(
                    self,
                    error=error,
                    forbidden_objects=(arranged.prepare_result, claim),
                    forbidden_text=_TOKEN,
                )
            else:
                self.fail("spent initial owner exposed its v2 prepare result")
            with self.assertRaises(RuntimeError):
                arranged.owner.transfer_after_readback(consumed_claim=claim)
            with self.assertRaises(RuntimeError):
                custody._require_exact_consumed_live_correlation(  # noqa: SLF001
                    challenge=arranged.challenge,
                    binding=arranged.binding,
                    authority_scope=arranged.authority_scope,
                )
            with ThreadPoolExecutor(max_workers=1) as executor:
                wrong_thread = executor.submit(_read_challenge_id, custody).result()
            self.assertIs(type(wrong_thread), RuntimeError)
            for operation in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.subTest(operation=operation.__name__), self.assertRaises(TypeError):
                    operation(custody)
            runtime = None
            destination = _open_sequential_response_construction_memory_runtime_handoff()
            try:
                with closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection:
                    event_reader = SQLiteEventStore(connection)
                    with ThreadPoolExecutor(max_workers=1) as executor:
                        wrong_thread_runtime = executor.submit(
                            custody._build_runtime_owners,  # noqa: SLF001
                            session=session,
                            event_reader=event_reader,
                            vault=RecordingReadWriteVault(),
                            destination=destination,
                        )
                    with self.assertRaises(RuntimeError):
                        wrong_thread_runtime.result()
                    custody._build_runtime_owners(  # noqa: SLF001
                        session=session,
                        event_reader=event_reader,
                        vault=RecordingReadWriteVault(),
                        destination=destination,
                    )
                    runtime = destination._claim()  # noqa: SLF001
                    self.assertIs(destination._claim(), runtime)  # noqa: SLF001
                    destination._acknowledge(runtime=runtime)  # noqa: SLF001
                    self.assertIs(
                        runtime.observe_owner._envelope,  # noqa: SLF001
                        retained_envelope,
                    )
                    self.assertIsNone(arranged.owner._envelope)  # noqa: SLF001
                    frame = repr(
                        to_json_compatible(runtime.observe_owner._envelope.request.payload)  # noqa: SLF001
                    )
                    self.assertNotIn(_TOKEN, frame)
                    self.assertNotIn("response_construction", frame)
                    with self.assertRaises(RuntimeError):
                        custody._build_runtime_owners(  # noqa: SLF001
                            session=session,
                            event_reader=SQLiteEventStore(connection),
                            vault=RecordingReadWriteVault(),
                            destination=destination,
                        )
            finally:
                if runtime is not None:
                    runtime._revoke_before_execution_custody()  # noqa: SLF001

    def test_initial_transfer_cleanup_retains_each_failure_for_retry(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged_bound(Path(temporary)) as arranged,
        ):
            approved = _approve(arranged)
            session = _initialize_session(arranged, approved=approved)
            _consumed, claim = _consume(arranged, approved=approved, session=session)
            arranged.owner.claim_for_consumption(
                challenge=approved,
                prepare_result=arranged.prepare_result,
                binding=arranged.binding,
                authority_scope=arranged.authority_scope,
            )
            fence = arranged.owner._generation_fence  # noqa: SLF001
            recall = arranged.owner._recall_owner  # noqa: SLF001
            capsule = recall._PreparedMemoryProfileCoordination__capsule  # noqa: SLF001
            semantic_claim = (
                capsule._VolatileMemoryProfilePlanCoordinationCapsule__admission_custody[  # noqa: SLF001
                    0
                ].semantic_claim
            )
            revoke_semantic_claim = type(semantic_claim)._revoke  # noqa: SLF001
            semantic_attempts = 0

            def fail_target_semantic_claim_once(owner: object) -> None:
                nonlocal semantic_attempts
                if owner is semantic_claim:
                    semantic_attempts += 1
                    if semantic_attempts == 1:
                        raise RuntimeError("semantic claim")
                revoke_semantic_claim(owner)

            custody = arranged.owner.transfer_after_readback(consumed_claim=claim)
            self.assertIs(custody._generation_fence, fence)  # noqa: SLF001
            with (
                patch.object(
                    type(fence),
                    "_release_for_sequential_response_construction_cleanup",
                    autospec=True,
                    side_effect=[RuntimeError("fence"), None],
                ),
                patch.object(
                    type(semantic_claim),
                    "_revoke",
                    new=fail_target_semantic_claim_once,
                ),
            ):
                with self.assertRaises(RuntimeError):
                    custody.revoke_before_runtime_transfer()
                self.assertEqual(custody._state, "cleanup_pending")  # noqa: SLF001
                self.assertIs(custody._recall_owner, recall)  # noqa: SLF001
                self.assertIsNone(custody._observe_owner)  # noqa: SLF001
                self.assertIs(custody._generation_fence, fence)  # noqa: SLF001
                custody.revoke_before_runtime_transfer()
            self.assertEqual(custody._state, "revoked")  # noqa: SLF001


def _run_custody(
    arranged: _BoundArrangement,
) -> tuple[
    SequentialResponseConstructionBoundMemoryRunCustody, InitializedSequentialAgentSessionClaim
]:
    approved = _approve(arranged)
    session = _initialize_session(arranged, approved=approved)
    _consumed, claim = _consume(arranged, approved=approved, session=session)
    arranged.owner.claim_for_consumption(
        challenge=approved,
        prepare_result=arranged.prepare_result,
        binding=arranged.binding,
        authority_scope=arranged.authority_scope,
    )
    return arranged.owner.transfer_after_readback(consumed_claim=claim), session


def _read_challenge_id(
    custody: SequentialResponseConstructionBoundMemoryRunCustody,
) -> str | Exception:
    try:
        return custody.challenge_id
    except Exception as error:
        return error


@contextmanager
def _arranged_bound(root: Path, *, acknowledge_source: bool = True) -> Iterator[_BoundArrangement]:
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
        owner = None
        try:
            binding = _binding(
                runtime=runtime,
                child=base.model_child,
                computer_binding=base.computer_resource.binding,
                requirement_digest=facet.runtime_requirement.digest,
                recipe=facet.worker_launch_recipe,
                memory_admission=admission,
            )
            result = _v2_prepare_result(base=base, binding=binding)
            authority = _authority(base=base, binding=binding, prepare_result=result)
            coordination = finalize_sequential_bound_memory_coordination(
                fixture=base,
                mounted_runtime=base.mounted_runtime,
                admission=admission,
                binding=binding,
                authority_scope=authority,
            )
            owner = _mint_sequential_response_construction_bound_memory_initial_owner(
                app_home=base.app_home,
                plugin_source_roots=(base.source_root,),
                mounted_runtime=base.mounted_runtime,
                prebinding_admission=admission.initial_challenge_prebinding,
                recall_prepared_owner=coordination.recall_prepared_owner,
                observe_prepared_owner=coordination.observe_prepared_owner,
                execution_identity=coordination.execution_identity,
                binding=binding,
                authority_scope=authority,
                prepare_result=result,
                request=base.request,
            )
            source_fence, source_receipt = owner._source_generation_fence_for_preparation_ack()  # noqa: SLF001
            if acknowledge_source:
                admission.initial_challenge_prebinding._acknowledge_response_construction_initial_owner_transfer(  # noqa: E501, SLF001
                    fence=source_fence,
                    receipt=source_receipt,
                )
            challenge = new_prepared_sequential_run_response_construction_challenge(
                result,
                physical_resource_lock_id=binding.computer_binding["physical_resource_lock_id"],
            )
            yield _BoundArrangement(
                base=base,
                binding=binding,
                authority_scope=authority,
                prepare_result=result,
                challenge=challenge,
                owner=owner,
                admission=admission,
                coordination=coordination,
            )
        finally:
            if owner is not None:
                with suppress(BaseException):
                    owner.revoke()
            if coordination is not None:
                coordination.revoke()
            else:
                admission.revoke()


def _v2_prepare_result(
    *,
    base: object,
    binding: SequentialAgentRunBinding,
) -> SequentialRunResponseConstructionPrepareResult:
    descriptor = (
        base.computer_resource._prepared_resource_for_currentness().mounted_resource.descriptor
    )
    computer_plan = base.computer_plan.payload
    policy = base.computer_resource.policy.payload
    bound = binding.payload
    prepare_payload = _prepare_payload()
    prepare_payload.update(
        {
            "agent_provider_id": bound["agent_provider_id"],
            "model_provider_id": bound["model_provider_id"],
            "model_id": bound["model_id"],
            "memory_mode": bound["memory_mode"],
            "memory_recall_provider_id": bound["memory_recall_provider_id"],
            "memory_observe_provider_id": bound["memory_observe_provider_id"],
            "memory_scope_id": bound["memory_scope_id"],
            "resource_reference": descriptor.resource_reference,
            "computer_cwd": computer_plan["approved_cwd"],
            "computer_predicates": to_json_compatible(computer_plan["approved_predicates"]),
            "computer_allowance": computer_plan["allowance_total"],
            "delegation_lifetime_seconds": policy["delegation_lifetime_seconds"],
            "request": to_json_compatible(base.request.payload),
        }
    )
    prepare = SequentialRunResponseConstructionPrepareRequest(prepare_payload)
    packet = new_sequential_run_response_construction_challenge_packet(
        challenge_id="00000000-0000-4000-8000-000000000001",
        safe_computer_resource_descriptor=descriptor,
        prepare_request=prepare,
        challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
    )
    model_scope = base.model_child.authority_scope.payload
    plan_payload = _plan_payload(descriptor_digest=descriptor.descriptor_digest)
    plan_payload.update(
        {
            "authority_scope": f"app_home:{base.app_home}",
            "host_generation_id": bound["host_generation_id"],
            "agent_provider_id": bound["agent_provider_id"],
            "agent_provider_plugin_id": bound["agent_provider_plugin_id"],
            "agent_runtime_artifact_revision": bound["agent_runtime_artifact_revision"],
            "model_provider_id": bound["model_provider_id"],
            "model_provider_plugin_id": bound["model_provider_plugin_id"],
            "model_id": bound["model_id"],
            "model_provider_class": model_scope["provider"]["provider_class"],
            "model_data_egress_class": model_scope["data_egress"]["class"],
            "memory_mode": bound["memory_mode"],
            "memory_plugin_id": bound["memory_plugin_id"],
            "memory_recall_provider_id": bound["memory_recall_provider_id"],
            "memory_observe_provider_id": bound["memory_observe_provider_id"],
            "memory_scope_id": bound["memory_scope_id"],
            "resource_reference": descriptor.resource_reference,
            "computer_cwd": computer_plan["approved_cwd"],
            "computer_predicates": to_json_compatible(computer_plan["approved_predicates"]),
            "computer_allowance": computer_plan["allowance_total"],
            "delegation_lifetime_seconds": policy["delegation_lifetime_seconds"],
            "agent_binding_digest": binding.digest,
            "computer_binding_digest": binding.computer_binding_digest,
            "policy_digest": base.computer_resource.policy.digest,
            "limits_digest": base.computer_resource.limits.digest,
            "computer_output_flow_id": computer_plan["computer_output_flow_id"],
            "issued_at": _ISSUED_AT,
            "challenge_expires_at": _EXPIRES_AT,
            "request": to_json_compatible(base.request.payload),
        }
    )
    plan = SequentialRunResponseConstructionDisplayedPlan(plan_payload)
    return build_sequential_run_response_construction_prepare_result(packet, plan)


def _authority(
    *,
    base: object,
    binding: SequentialAgentRunBinding,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
) -> SequentialAgentRunAuthorityScope:
    del base
    return sequential_agent_run_authority_scope(
        initiator=AgentRunInitiator.for_local_operator(command_origin="local.cli"),
        binding=binding,
        plan_commitment=prepare_result.plan_commitment,
    )


def _approve(
    arranged: _BoundArrangement,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    packet = arranged.prepare_result.challenge_packet
    decision = SequentialRunResponseConstructionApprovalDecision(
        challenge_packet=packet,
        decision=SequentialRunApprovalDecisionValue.APPROVE,
    )
    return approve_sequential_run_response_construction_challenge(
        arranged.challenge,
        prepare_result=arranged.prepare_result,
        decision=decision,
        approval_phrase=sequential_run_response_construction_cli_approval_phrase(
            arranged.prepare_result.plan_commitment
        ),
        transitioned_at=_APPROVED_AT,
    )


def _initialize_session(
    arranged: _BoundArrangement,
    *,
    approved: SequentialRunResponseConstructionSupervisedChallenge,
) -> InitializedSequentialAgentSessionClaim:
    computer = arranged.binding.computer_binding
    delegation_times = _delegation_times()
    initialized = _initialize_sequential_agent_session_for_test_fixture(
        app_home=arranged.base.app_home,
        storage_provider=arranged.base.computer_resource._storage_provider,
        initiator=AgentRunInitiator.for_local_operator(command_origin="local.cli"),
        binding=arranged.binding,
        authority_scope=arranged.authority_scope,
        delegation_scope_seed=SequentialRunDelegationScopeSeed(
            challenge_id=approved.challenge_id,
            invocation_id=approved.payload["invocation_id"],
            command_origin=approved.payload["command_origin"],
            authority_scope=approved.payload["authority_scope"],
            agent_binding_digest=arranged.binding.digest,
            computer_binding_digest=arranged.binding.computer_binding_digest,
            physical_resource_lock_id=computer["physical_resource_lock_id"],
            principal_digest=computer["principal_digest"],
            policy_digest=arranged.base.computer_resource.policy.digest,
            limits_digest=arranged.base.computer_resource.limits.digest,
            predicate_count=approved.payload["predicate_count"],
            plan_commitment=arranged.prepare_result.plan_commitment,
            allowance_total=approved.payload["computer_allowance"],
            issued_at=delegation_times[0],
            approved_at=delegation_times[1],
            consumed_at=delegation_times[2],
            expires_at=delegation_times[3],
        ),
        computer_policy=arranged.base.computer_resource.policy,
        computer_limits=arranged.base.computer_resource.limits,
    )
    if initialized.custody is None:
        raise AssertionError("selected-v2 Memory session fixture did not initialize")
    return initialized.custody.claim_for_worker_launch()


def _consume(
    arranged: _BoundArrangement,
    *,
    approved: SequentialRunResponseConstructionSupervisedChallenge,
    session: InitializedSequentialAgentSessionClaim,
) -> tuple[
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionConsumedChallengeClaim,
]:
    consumed = consume_sequential_run_response_construction_challenge(
        approved,
        prepare_result=arranged.prepare_result,
        job_id=session.job.id,
        run_id=session.run.id,
        delegation_id=session.delegation.delegation_id,
        transitioned_at=_CONSUMED_AT,
    )
    return (
        consumed,
        SequentialRunResponseConstructionConsumedChallengeClaim(
            challenge=consumed,
            prepare_result=arranged.prepare_result,
        ),
    )


def _assert_private_graph_excludes(
    test: unittest.TestCase,
    *,
    roots: tuple[object, ...],
    forbidden_objects: tuple[object, ...],
    forbidden_text: str,
) -> None:
    queue = list(roots)
    seen: set[int] = set()
    skipped = (
        type,
        types.ModuleType,
        types.FunctionType,
        types.MethodType,
        types.BuiltinFunctionType,
        types.BuiltinMethodType,
    )
    while queue:
        value = queue.pop()
        identity = id(value)
        if identity in seen:
            continue
        seen.add(identity)
        test.assertLess(len(seen), 100_000, "private custody graph was unexpectedly broad")
        for forbidden in forbidden_objects:
            test.assertIsNot(value, forbidden)
        if type(value) is str:
            test.assertNotIn(forbidden_text, value)
            continue
        if value is None or isinstance(value, skipped):
            continue
        queue.extend(gc.get_referents(value))


def _assert_exception_graph_excludes(
    test: unittest.TestCase,
    *,
    error: BaseException,
    forbidden_objects: tuple[object, ...],
    forbidden_text: str,
) -> None:
    exceptions: list[BaseException] = [error]
    seen: set[int] = set()
    while exceptions:
        current = exceptions.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        test.assertNotIn(forbidden_text, repr(current.args))
        if current.__cause__ is not None:
            exceptions.append(current.__cause__)
        if current.__context__ is not None:
            exceptions.append(current.__context__)
        traceback = current.__traceback__
        while traceback is not None:
            filename = traceback.tb_frame.f_code.co_filename.replace("\\", "/")
            if "/branespace/branespace/" in filename:
                _assert_private_graph_excludes(
                    test,
                    roots=tuple(traceback.tb_frame.f_locals.values()),
                    forbidden_objects=forbidden_objects,
                    forbidden_text=forbidden_text,
                )
            traceback = traceback.tb_next


if __name__ == "__main__":
    unittest.main()
