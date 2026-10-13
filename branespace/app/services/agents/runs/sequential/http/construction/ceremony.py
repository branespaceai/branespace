"""Exact selected-v2 local HTTP preparation and approval ceremony."""

from __future__ import annotations

import hmac
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.sequential.construction.initial.challenge_contracts import (
    ApprovedSequentialRunResponseConstructionInitialChallenge,
    PreparedLocalHttpSequentialResponseConstructionRun,
    PreparedSequentialRunResponseConstructionInitialChallenge,
    SequentialRunResponseConstructionInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_memory import (
    _inspect_initial_memory_owner,
    _mint_initial_registry_owner,
    _require_exact_initial_memory_owner,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_persistence import (
    SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError,
    SequentialRunResponseConstructionChallengePersistenceUnavailableError,
    SequentialRunResponseConstructionWebChallengeDecisionReceipt,
    access_durable_sequential_run_response_construction_challenge,
    apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt,
    invalidate_durable_sequential_run_response_construction_challenge,
    prepare_durable_sequential_run_response_construction_challenge,
    read_durable_sequential_run_response_construction_challenge,
)
from branespace.app.services.agents.runs.sequential.construction.initial.currentness import (
    CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN,
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.attempt import (
    _SequentialResponseConstructionPreparationAttemptOwner,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.owner import (
    PreparedSequentialRunResponseConstructionComposition,
    SequentialRunResponseConstructionPreparationState,
    _InitialChallengeRegistrationCustody,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.preparation import (
    _prepare_sequential_run_response_construction,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _SequentialPreparationSurface,
)
from branespace.app.services.computer_executions.custody.live_challenge_owners import (
    live_computer_challenge_transition,
    reconcile_live_computer_challenge_owner,
    register_sequential_live_computer_challenge_owner,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeOperationScope,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterProof,
    WebShellPresenterProofRejectedError,
    WebShellPresenterProofTarget,
    WebShellPresenterValidationError,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_custody import (
    SequentialRunResponseConstructionChallengeTokenCustody,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionChallengePacket,
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    new_prepared_sequential_run_response_construction_challenge,
    validate_sequential_run_response_construction_approval_result_challenge,
    validate_sequential_run_response_construction_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    SequentialRunApprovalDecisionResult,
    SequentialRunApprovalDecisionResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SequentialRunApprovalDecisionValue,
    SequentialRunSupervisedChallengeState,
    new_sequential_run_approval_decision_result,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePreparationResult,
    SequentialRunChallengePreparationState,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

_CEREMONY_UNAVAILABLE = "selected v2 local HTTP ceremony is unavailable."


def _prepare_and_register_local_http_response_construction_challenge(
    *,
    source: PreparedLocalHttpSequentialResponseConstructionRun,
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    surface: _SequentialPreparationSurface,
    selection: AgentRunSequentialResponseConstructionSelection,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    vault: SecretVault,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    memory_selectors: tuple[object, object, object] | None,
    resource_reference: str,
    computer_cwd: str,
    computer_predicates: Sequence[Mapping[str, Any]],
    computer_allowance: int,
    delegation_lifetime_seconds: int,
    request_payload: Any,
) -> SequentialRunResponseConstructionInitialChallengePreparationState:
    """Publish one prepared HTTP source or leave its caller-retained cleanup live."""

    composition: PreparedSequentialRunResponseConstructionComposition | None = None
    registration: _InitialChallengeRegistrationCustody | None = None
    try:
        if (
            type(source) is not PreparedLocalHttpSequentialResponseConstructionRun
            or type(attempt) is not _SequentialResponseConstructionPreparationAttemptOwner
            or type(surface) is not _SequentialPreparationSurface
        ):
            raise TypeError
        preparation = _prepare_sequential_run_response_construction(
            attempt=attempt,
            surface=surface,
            selection=selection,
            home=home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            runtime_scope=runtime_scope,
            vault=vault,
            agent_provider_id=agent_provider_id,
            model_provider_id=model_provider_id,
            model_id=model_id,
            memory_selectors=memory_selectors,
            resource_reference=resource_reference,
            computer_cwd=computer_cwd,
            computer_predicates=computer_predicates,
            computer_allowance=computer_allowance,
            delegation_lifetime_seconds=delegation_lifetime_seconds,
            request_payload=request_payload,
        )
        if preparation.state is not SequentialRunResponseConstructionPreparationState.PREPARED:
            return _settled_preparation_failure(attempt, state=preparation.state)
        composition = attempt.claim_prepared()
        registration = composition._claim_for_initial_challenge(surface=surface)
        source._bind_preparation_registration(registration=registration)
        state = _register_prepared_http_source(
            source=source,
            registration=registration,
            surface=surface,
        )
        if state is not SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED:
            return _settled_registration_failure(attempt, state=state)
        attempt.acknowledge_registration(
            prepared=composition,
            registration=registration,
        )
        return state
    except BaseException:
        if _source_is_ready(source):
            try:
                if composition is not None and registration is not None:
                    attempt.acknowledge_registration(
                        prepared=composition,
                        registration=registration,
                    )
                else:
                    attempt.settle_cleanup()
            except BaseException:
                return SequentialRunResponseConstructionInitialChallengePreparationState.CLEANUP_REQUIRED
            return SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED
        try:
            attempt.settle_cleanup()
        except BaseException:
            return (
                SequentialRunResponseConstructionInitialChallengePreparationState.CLEANUP_REQUIRED
            )
        return SequentialRunResponseConstructionInitialChallengePreparationState.UNAVAILABLE


def _apply_verified_web_local_http_response_construction_decision(
    *,
    source: PreparedLocalHttpSequentialResponseConstructionRun,
    destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
    surface: _SequentialPreparationSurface,
    host_generation_id: str,
    challenge_packet: SequentialRunResponseConstructionChallengePacket,
    decision: SequentialRunApprovalDecisionValue,
    presenter_proof: WebShellPresenterProof,
    now: str,
) -> tuple[SequentialRunApprovalDecisionResult, bool]:
    """Verify one Web proof and publish exact approved custody when proven."""

    challenge_id = _challenge_id(source, challenge_packet)
    try:
        values = source._bind_for_verified_approval(destination)
        (
            app_home,
            prepare_result,
            prepared,
            binding,
            authority_scope,
            computer_policy,
            computer_limits,
            memory_owner,
            already_published,
        ) = values
        _require_exact_packet(challenge_packet, expected=prepare_result.challenge_packet)
        _require_web_surface(
            surface,
            host_generation_id=host_generation_id,
            prepare_result=prepare_result,
            presenter_proof=presenter_proof,
            decision=decision,
        )
        challenge, token, currentness = _prepared_parts(prepared)
        currentness._require_exact_initial_inputs(
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
        )
        _require_exact_initial_memory_owner(
            binding=binding,
            authority_scope=authority_scope,
            prepare_result=prepare_result,
            memory_owner=memory_owner,
        )
        current = read_durable_sequential_run_response_construction_challenge(
            app_home=app_home,
            **currentness._storage_inputs(app_home),
            challenge_id=challenge_id,
        )
        if current is None:
            raise ValueError
        token.validate_snapshot(current)
        if current.state is SequentialRunSupervisedChallengeState.APPROVED:
            _publish_approved(source, destination=destination, challenge=current)
            return _decision_result(current, already=True), True
        terminal = _terminal_decision_result(current)
        if terminal is not None:
            return terminal, False
        if already_published or current != challenge:
            raise ValueError
        current = access_durable_sequential_run_response_construction_challenge(
            app_home=app_home,
            **currentness._storage_inputs(app_home),
            challenge_id=challenge_id,
            now=now,
        )
        if current is None:
            raise ValueError
        token.validate_snapshot(current)
        terminal = _terminal_decision_result(current)
        if terminal is not None:
            return terminal, False
        if current != challenge:
            raise ValueError
        inspection = currentness.inspect_before_approval(challenge=current)
        if inspection.state == "drift":
            invalidated = _invalidate_for_drift(
                app_home=app_home,
                currentness=currentness,
                expected=current,
                invalidation_code=inspection.invalidation_code,
                now=now,
            )
            token.validate_snapshot(invalidated)
            return _decision_result(invalidated, already=True), False
        if inspection is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
            raise ValueError
        memory_inspection = _inspect_initial_memory_owner(
            challenge=current,
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
            memory_owner=memory_owner,
        )
        if memory_inspection.state == "drift":
            invalidated = _invalidate_for_drift(
                app_home=app_home,
                currentness=currentness,
                expected=current,
                invalidation_code=memory_inspection.invalidation_code,
                now=now,
            )
            token.validate_snapshot(invalidated)
            return _decision_result(invalidated, already=True), False
        if memory_inspection is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
            raise ValueError
        registry = surface.presenter_registry
        target = _web_target(
            surface=surface,
            prepare_result=prepare_result,
            challenge=current,
            decision=decision,
        )

        def approval_cas() -> SequentialRunResponseConstructionWebChallengeDecisionReceipt:
            return apply_verified_web_sequential_run_response_construction_challenge_decision_with_receipt(
                app_home=app_home,
                **currentness._storage_inputs(app_home),
                expected=current,
                prepare_result=prepare_result,
                decision=decision,
                transitioned_at=now,
            )

        receipt = registry.apply_verified_proof(
            proof=presenter_proof,
            target=target,
            host_generation_id=host_generation_id,
            approval_cas=approval_cas,
        )
        result = _result_from_web_receipt(receipt=receipt, decision=decision)
        decided = receipt.challenge
        if decided.state is SequentialRunSupervisedChallengeState.APPROVED:
            _publish_approved(source, destination=destination, challenge=decided)
            return result, True
        return result, False
    except SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError:
        return _result(
            challenge_id, SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN
        ), False
    except (
        SequentialRunResponseConstructionChallengePersistenceUnavailableError,
        WebShellPresenterProofRejectedError,
        WebShellPresenterValidationError,
    ):
        return _result(challenge_id, SequentialRunApprovalDecisionResultState.UNAVAILABLE), False
    except BaseException:
        return _result(challenge_id, SequentialRunApprovalDecisionResultState.UNAVAILABLE), False


def _classify_local_http_response_construction_decision(
    *,
    source: PreparedLocalHttpSequentialResponseConstructionRun,
    destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
    challenge_packet: SequentialRunResponseConstructionChallengePacket,
    now: str,
) -> tuple[SequentialRunApprovalDecisionResult, bool]:
    """Read only the exact durable decision and publish approved custody if proven."""

    challenge_id = _challenge_id(source, challenge_packet)
    try:
        values = source._bind_for_verified_approval(destination)
        app_home, prepare_result, prepared, *_private, already_published = values
        _require_exact_packet(challenge_packet, expected=prepare_result.challenge_packet)
        _challenge, token, currentness = _prepared_parts(prepared)
        current = access_durable_sequential_run_response_construction_challenge(
            app_home=app_home,
            **currentness._storage_inputs(app_home),
            challenge_id=challenge_id,
            now=now,
        )
        if current is None:
            raise ValueError
        token.validate_snapshot(current)
        if current.state is SequentialRunSupervisedChallengeState.APPROVED:
            _publish_approved(source, destination=destination, challenge=current)
            return _decision_result(current, already=already_published), True
        terminal = _terminal_decision_result(current)
        if terminal is not None:
            return terminal, False
        return _result(challenge_id, SequentialRunApprovalDecisionResultState.UNAVAILABLE), False
    except SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError:
        return _result(
            challenge_id, SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN
        ), False
    except BaseException:
        return _result(challenge_id, SequentialRunApprovalDecisionResultState.UNAVAILABLE), False


def _preflight_local_http_response_construction_start(
    *,
    source: PreparedLocalHttpSequentialResponseConstructionRun,
    destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
    challenge_packet: SequentialRunResponseConstructionChallengePacket,
    verified_authority_scope: str,
    now: str,
) -> SequentialHttpConstructionStartIdempotencyInput:
    """Derive the exact approved v2 start input without consuming live custody."""

    values = source._bind_for_verified_approval(destination)
    app_home, prepare_result, prepared, binding, *_rest, published = values
    if not published:
        raise RuntimeError(_CEREMONY_UNAVAILABLE) from None
    _require_exact_packet(challenge_packet, expected=prepare_result.challenge_packet)
    challenge, token, currentness = _prepared_parts(prepared)
    if type(verified_authority_scope) is not str or not hmac.compare_digest(
        verified_authority_scope.encode("utf-8"),
        challenge.payload["authority_scope"].encode("utf-8"),
    ):
        raise RuntimeError(_CEREMONY_UNAVAILABLE) from None
    current = read_durable_sequential_run_response_construction_challenge(
        app_home=app_home,
        **currentness._storage_inputs(app_home),
        challenge_id=challenge.challenge_id,
    )
    if current is None or current.state is not SequentialRunSupervisedChallengeState.APPROVED:
        raise RuntimeError(_CEREMONY_UNAVAILABLE) from None
    token.validate_snapshot(current)
    if _timestamp(current.payload["expires_at"]) <= _timestamp(now):
        raise RuntimeError(_CEREMONY_UNAVAILABLE) from None
    validate_sequential_run_response_construction_challenge_prepare_result(
        current,
        prepare_result=prepare_result,
    )
    plan = prepare_result.plan.payload
    return SequentialHttpConstructionStartIdempotencyInput(
        {
            "command_origin": "local.http",
            "authority_scope": verified_authority_scope,
            "challenge_id": current.challenge_id,
            "invocation_id": plan["invocation_id"],
            "execution_profile": plan["execution_profile"],
            "binding_digest": binding.digest,
            "plan_commitment": prepare_result.plan_commitment,
            "response_construction_display_digest": plan["response_construction_display_digest"],
            "sink_adapter_id": plan["response_construction"]["sink_adapter_id"],
        }
    )


def _register_prepared_http_source(
    *,
    source: PreparedLocalHttpSequentialResponseConstructionRun,
    registration: _InitialChallengeRegistrationCustody,
    surface: _SequentialPreparationSurface,
) -> SequentialRunResponseConstructionInitialChallengePreparationState:
    inputs = registration._borrow_for_initial_challenge(surface=surface)
    inputs.currentness._require_exact_initial_inputs(
        prepare_result=inputs.prepare_result,
        binding=inputs.binding,
        authority_scope=inputs.outer_authority,
        computer_policy=inputs.computer_policy,
        computer_limits=inputs.computer_limits,
    )
    _require_exact_initial_memory_owner(
        binding=inputs.binding,
        authority_scope=inputs.outer_authority,
        prepare_result=inputs.prepare_result,
        memory_owner=inputs.memory_owner,
    )
    challenge = new_prepared_sequential_run_response_construction_challenge(
        inputs.prepare_result,
        physical_resource_lock_id=inputs.binding.computer_binding["physical_resource_lock_id"],
    )
    with live_computer_challenge_transition(
        app_home=inputs.app_home,
        authority_scope=challenge.payload["authority_scope"],
        physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
    ):
        try:
            persisted = prepare_durable_sequential_run_response_construction_challenge(
                app_home=inputs.app_home,
                **inputs.currentness._storage_inputs(inputs.app_home),
                challenge=challenge,
                now=inputs.issued_at,
            )
        except SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError:
            current = read_durable_sequential_run_response_construction_challenge(
                app_home=inputs.app_home,
                **inputs.currentness._storage_inputs(inputs.app_home),
                challenge_id=challenge.challenge_id,
            )
            if current != challenge:
                raise
            persisted = SequentialRunChallengePreparationResult(
                state=SequentialRunChallengePreparationState.PREPARED,
                challenge=current,
            )
        reconcile_live_computer_challenge_owner(
            app_home=inputs.app_home,
            **inputs.currentness._storage_inputs(inputs.app_home),
            authority_scope=challenge.payload["authority_scope"],
            physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
        )
        state = SequentialRunResponseConstructionInitialChallengePreparationState(
            persisted.state.value
        )
        if persisted.state is not SequentialRunChallengePreparationState.PREPARED:
            registration.revoke_before_registered()
            return state
        if persisted.challenge != challenge:
            raise RuntimeError(_CEREMONY_UNAVAILABLE)
        token = SequentialRunResponseConstructionChallengeTokenCustody(
            prepare_result=inputs.prepare_result,
            prepared_challenge=persisted.challenge,
        )
        registry_owner = _mint_initial_registry_owner(
            currentness=inputs.currentness,
            memory_owner=inputs.memory_owner,
        )
        register_sequential_live_computer_challenge_owner(
            app_home=inputs.app_home,
            **inputs.currentness._storage_inputs(inputs.app_home),
            authority_scope=challenge.payload["authority_scope"],
            physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
            challenge_id=challenge.challenge_id,
            expires_at=challenge.payload["expires_at"],
            owner=registry_owner,
            utc_clock=lambda: datetime.now(UTC),
        )
        prepared = PreparedSequentialRunResponseConstructionInitialChallenge(
            state=state,
            challenge=persisted.challenge,
            token_custody=token,
            live_currentness=inputs.currentness,
            memory_owner=inputs.memory_owner,
        )
        deposit_values = {
            "registration": registration,
            "app_home": inputs.app_home,
            "prepare_result": inputs.prepare_result,
            "prepared_challenge": prepared,
            "binding": inputs.binding,
            "authority_scope": inputs.outer_authority,
            "computer_policy": inputs.computer_policy,
            "computer_limits": inputs.computer_limits,
            "memory_owner": inputs.memory_owner,
        }
        try:
            source._deposit_registered_preparation(**deposit_values)
        except BaseException:
            source._deposit_registered_preparation(**deposit_values)
        try:
            registration.transfer_after_registered()
        except BaseException:
            with registration._lock:
                if registration._state != "transferred":
                    raise
        try:
            source._publish_registered_preparation(registration=registration)
        except BaseException:
            source._publish_registered_preparation(registration=registration)
        return state


def _settled_preparation_failure(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    *,
    state: SequentialRunResponseConstructionPreparationState,
) -> SequentialRunResponseConstructionInitialChallengePreparationState:
    projected = (
        SequentialRunResponseConstructionInitialChallengePreparationState.CLEANUP_REQUIRED
        if state is SequentialRunResponseConstructionPreparationState.CLEANUP_REQUIRED
        else SequentialRunResponseConstructionInitialChallengePreparationState.UNAVAILABLE
    )
    try:
        attempt.settle_cleanup()
    except BaseException:
        return SequentialRunResponseConstructionInitialChallengePreparationState.CLEANUP_REQUIRED
    return projected


def _settled_registration_failure(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
    *,
    state: SequentialRunResponseConstructionInitialChallengePreparationState,
) -> SequentialRunResponseConstructionInitialChallengePreparationState:
    try:
        attempt.settle_cleanup()
    except BaseException:
        return SequentialRunResponseConstructionInitialChallengePreparationState.CLEANUP_REQUIRED
    return state


def _source_is_ready(source: object) -> bool:
    try:
        if type(source) is not PreparedLocalHttpSequentialResponseConstructionRun:
            return False
        with source._lock:
            return source._state == "ready"
    except BaseException:
        return False


def _prepared_parts(
    prepared: object,
) -> tuple[
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionChallengeTokenCustody,
    object,
]:
    if type(prepared) is not PreparedSequentialRunResponseConstructionInitialChallenge:
        raise TypeError(_CEREMONY_UNAVAILABLE)
    challenge = prepared.challenge
    token = prepared.token_custody
    currentness = prepared.live_currentness
    if (
        type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
        or type(token) is not SequentialRunResponseConstructionChallengeTokenCustody
    ):
        raise TypeError(_CEREMONY_UNAVAILABLE)
    return challenge, token, currentness


def _publish_approved(
    source: PreparedLocalHttpSequentialResponseConstructionRun,
    *,
    destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
) -> None:
    source._deposit_approved(destination, challenge)
    source._publish_approved(destination)


def _invalidate_for_drift(
    *,
    app_home: Path,
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    invalidation_code: (
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode | None
    ),
    now: str,
) -> SequentialRunResponseConstructionSupervisedChallenge:
    if invalidation_code is None:
        raise ValueError(_CEREMONY_UNAVAILABLE)
    invalidated = invalidate_durable_sequential_run_response_construction_challenge(
        app_home=app_home,
        **currentness._storage_inputs(app_home),
        expected=expected,
        invalidation_code=invalidation_code,
        transitioned_at=now,
    )
    if (
        invalidated.state is not SequentialRunSupervisedChallengeState.INVALIDATED
        or invalidated.invalidation_code is not invalidation_code
    ):
        raise RuntimeError(_CEREMONY_UNAVAILABLE)
    return invalidated


def _require_web_surface(
    surface: _SequentialPreparationSurface,
    *,
    host_generation_id: str,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    presenter_proof: WebShellPresenterProof,
    decision: SequentialRunApprovalDecisionValue,
) -> None:
    plan = prepare_result.plan.payload
    if (
        type(surface) is not _SequentialPreparationSurface
        or type(surface.presenter_registry) is not InMemoryWebShellPresenterRegistry
        or type(surface.presenter_session_id) is not str
        or type(surface.shell_origin) is not str
        or type(host_generation_id) is not str
        or plan["host_generation_id"] != host_generation_id
        or plan["presenter_session_id"] != surface.presenter_session_id
        or type(presenter_proof) is not WebShellPresenterProof
        or type(decision) is not SequentialRunApprovalDecisionValue
    ):
        raise TypeError(_CEREMONY_UNAVAILABLE)


def _web_target(
    *,
    surface: _SequentialPreparationSurface,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    decision: SequentialRunApprovalDecisionValue,
) -> WebShellPresenterProofTarget:
    return WebShellPresenterProofTarget(
        presenter_session_id=surface.presenter_session_id,
        target_kind="run_plan",
        target_id=challenge.challenge_id,
        decision=decision.value,
        target_commitment=prepare_result.plan_commitment,
        fingerprint=prepare_result.fingerprint,
        actor_id=SEQUENTIAL_RUN_ACTOR_ID,
        authority_scope=challenge.payload["authority_scope"],
        shell_origin=surface.shell_origin,
        presenter_nonce=challenge.payload["presenter_nonce"],
        issued_at=challenge.payload["issued_at"],
        expires_at=challenge.payload["expires_at"],
    )


def _result_from_web_receipt(
    *,
    receipt: SequentialRunResponseConstructionWebChallengeDecisionReceipt,
    decision: SequentialRunApprovalDecisionValue,
) -> SequentialRunApprovalDecisionResult:
    if (
        type(receipt) is not SequentialRunResponseConstructionWebChallengeDecisionReceipt
        or type(decision) is not SequentialRunApprovalDecisionValue
    ):
        raise TypeError(_CEREMONY_UNAVAILABLE)
    challenge = receipt.challenge
    if receipt.applied:
        if (
            decision is SequentialRunApprovalDecisionValue.APPROVE
            and challenge.state is SequentialRunSupervisedChallengeState.APPROVED
        ):
            return _decision_result(challenge, already=False)
        if (
            decision is SequentialRunApprovalDecisionValue.DENY
            and challenge.state is SequentialRunSupervisedChallengeState.INVALIDATED
            and challenge.invalidation_code
            is SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED
        ):
            return _decision_result(challenge, already=False)
        return _result(
            challenge.challenge_id,
            SequentialRunApprovalDecisionResultState.OUTCOME_UNKNOWN,
        )
    return _decision_result(challenge, already=True)


def _decision_result(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
    *,
    already: bool,
) -> SequentialRunApprovalDecisionResult:
    if already:
        state = SequentialRunApprovalDecisionResultState.ALREADY_DECIDED
    elif challenge.state is SequentialRunSupervisedChallengeState.APPROVED:
        state = SequentialRunApprovalDecisionResultState.APPROVED
    elif challenge.state is SequentialRunSupervisedChallengeState.EXPIRED:
        state = SequentialRunApprovalDecisionResultState.EXPIRED
    elif (
        challenge.state is SequentialRunSupervisedChallengeState.INVALIDATED
        and challenge.invalidation_code
        is SequentialRunResponseConstructionSupervisedChallengeInvalidationCode.PRESENTER_DENIED
    ):
        state = SequentialRunApprovalDecisionResultState.DENIED
    else:
        state = SequentialRunApprovalDecisionResultState.ALREADY_DECIDED
    result = _result(challenge.challenge_id, state)
    validate_sequential_run_response_construction_approval_result_challenge(
        result,
        challenge=challenge,
    )
    return result


def _terminal_decision_result(
    challenge: SequentialRunResponseConstructionSupervisedChallenge,
) -> SequentialRunApprovalDecisionResult | None:
    if challenge.state is SequentialRunSupervisedChallengeState.EXPIRED:
        return _decision_result(challenge, already=False)
    if challenge.state is SequentialRunSupervisedChallengeState.INVALIDATED:
        return _decision_result(challenge, already=False)
    if challenge.state is not SequentialRunSupervisedChallengeState.PREPARED:
        return _decision_result(challenge, already=True)
    return None


def _challenge_id(
    source: object,
    challenge_packet: object,
) -> str:
    if (
        type(source) is not PreparedLocalHttpSequentialResponseConstructionRun
        or type(challenge_packet) is not SequentialRunResponseConstructionChallengePacket
    ):
        raise TypeError(_CEREMONY_UNAVAILABLE) from None
    return challenge_packet.challenge_id


def _require_exact_packet(
    value: object,
    *,
    expected: SequentialRunResponseConstructionChallengePacket,
) -> None:
    if (
        type(value) is not SequentialRunResponseConstructionChallengePacket
        or type(expected) is not SequentialRunResponseConstructionChallengePacket
        or not hmac.compare_digest(
            canonical_json_bytes(value.to_transport_payload()),
            canonical_json_bytes(expected.to_transport_payload()),
        )
    ):
        raise ValueError(_CEREMONY_UNAVAILABLE)


def _result(
    challenge_id: str,
    state: SequentialRunApprovalDecisionResultState,
) -> SequentialRunApprovalDecisionResult:
    return new_sequential_run_approval_decision_result(
        challenge_id=challenge_id,
        state=state,
    )


def _timestamp(value: object) -> datetime:
    if type(value) is not str:
        raise ValueError(_CEREMONY_UNAVAILABLE)
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError(_CEREMONY_UNAVAILABLE)
    return parsed


__all__: tuple[str, ...] = ()
