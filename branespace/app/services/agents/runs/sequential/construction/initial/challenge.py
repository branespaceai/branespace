from __future__ import annotations

from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path

from branespace.app.runtime.computer.execution_terminal import (
    ComputerExecutionControllingTerminalInputError,
    ComputerExecutionControllingTerminalUnavailableError,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.owner import (
    _InitialChallengeRegistrationCustody,
)
from branespace.app.services.agents.runs.sequential.http.owner.authority_scope import (
    authority_scope_resolves_to_home,
    constant_time_text_equal,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _LOCAL_CLI_SURFACE,
)
from branespace.app.services.computer_executions.custody.live_challenge_owners import (
    live_computer_challenge_transition,
    reconcile_live_computer_challenge_owner,
    register_sequential_live_computer_challenge_owner,
    revoke_live_computer_challenge_owner,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_custody import (
    SequentialRunResponseConstructionChallengeTokenCustody,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    sequential_run_response_construction_cli_approval_phrase,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    SequentialRunResponseConstructionSupervisedChallenge,
    SequentialRunResponseConstructionSupervisedChallengeInvalidationCode,
    new_prepared_sequential_run_response_construction_challenge,
    validate_sequential_run_response_construction_challenge_prepare_result,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePreparationState,
)

from . import (
    challenge_contracts as _owner_contracts,
)
from .approved_session_handoff import (
    _complete_prepared_response_construction_approval_abandon,
    _deposit_approved_response_construction_session_handoff,
    _publish_approved_response_construction_session_handoff,
    _record_prepared_response_construction_presenter_decision,
)
from .challenge_contracts import (
    _APPROVAL_DENIED_INVALIDATION_CODES,
    ApprovedSequentialRunResponseConstructionInitialChallenge,
    LocalCliSequentialResponseConstructionInitialChallengePreparationResult,
    PreparedLocalCliSequentialResponseConstructionRun,
    PreparedSequentialRunResponseConstructionInitialChallenge,
    SequentialRunResponseConstructionInitialChallengePreparationState,
    SequentialRunResponseConstructionInitialChallengeResult,
    SequentialRunResponseConstructionInitialChallengeState,
)
from .challenge_memory import (
    _inspect_initial_memory_owner,
    _mint_initial_registry_owner,
    _require_exact_initial_memory_owner,
    _revoke_initial_memory_owner,
)
from .challenge_persistence import (
    SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError,
    SequentialRunResponseConstructionChallengePersistenceUnavailableError,
    access_durable_sequential_run_response_construction_challenge,
    apply_cli_sequential_run_response_construction_challenge_decision_with_receipt,
    invalidate_durable_sequential_run_response_construction_challenge,
    prepare_durable_sequential_run_response_construction_challenge,
    read_durable_sequential_run_response_construction_challenge,
)
from .challenge_presenter import (
    LocalSequentialRunResponseConstructionInitialChallengePresenter,
)
from .currentness import (
    CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN,
    SequentialRunResponseConstructionInitialCurrentnessCustody,
)
from .memory_owner import (
    SequentialResponseConstructionBoundMemoryInitialOwner,
)

_CHALLENGE_UNAVAILABLE = "selected v2 initial Run challenge is unavailable."
_REGISTRATION_CLEANUP_PENDING = object()
_PRESENTATION_INTERRUPTED = object()
PreparedLocalHttpSequentialResponseConstructionRun = (
    _owner_contracts.PreparedLocalHttpSequentialResponseConstructionRun
)
_mint_prepared_local_cli_sequential_response_construction_run = (
    _owner_contracts._mint_prepared_local_cli_sequential_response_construction_run
)
_open_approved_sequential_response_construction_initial_challenge = (
    _owner_contracts._open_approved_sequential_response_construction_initial_challenge
)
_open_prepared_local_http_sequential_response_construction_run = (
    _owner_contracts._open_prepared_local_http_sequential_response_construction_run
)


_ResultState = SequentialRunResponseConstructionInitialChallengeState


def _approved_challenge_admits_local_http_start(
    owner: object,
    *,
    app_home: Path,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
) -> bool:
    if (
        type(owner) is not ApprovedSequentialRunResponseConstructionInitialChallenge
        or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
        or not _owner_contracts._challenge_owner_context_is_current(owner)
    ):
        return False
    try:
        with owner._lock:
            return _owner_contracts._challenge_owner_context_is_current(
                owner
            ) and _approved_challenge_admits_local_http_start_locked(
                owner,
                app_home=app_home,
                command_input=command_input,
            )
    except BaseException:
        return False


def _approved_challenge_admits_local_http_start_locked(
    owner: ApprovedSequentialRunResponseConstructionInitialChallenge,
    *,
    app_home: Path,
    command_input: SequentialHttpConstructionStartIdempotencyInput,
) -> bool:
    try:
        challenge = owner._challenge
        binding = owner._binding
        authority = owner._authority_scope
        source = owner._source
        token = owner._token_custody
        currentness = owner._currentness
        if (
            owner._state != "published"
            or owner._session_handoff is not None
            or type(source) is not PreparedLocalHttpSequentialResponseConstructionRun
            or source._state != "approved_published"
            or source._approval_destination is not owner
            or owner._source_seal is None
            or source._approval_seal is not owner._source_seal
            or type(challenge) is not SequentialRunResponseConstructionSupervisedChallenge
            or challenge.state is not SequentialRunSupervisedChallengeState.APPROVED
            or type(binding) is not SequentialAgentRunBinding
            or type(authority) is not SequentialAgentRunAuthorityScope
            or type(token) is not SequentialRunResponseConstructionChallengeTokenCustody
            or token.claimed
            or type(currentness) is not SequentialRunResponseConstructionInitialCurrentnessCustody
            or currentness._state != "ready"
            or currentness._prepared_owner_claimed != "approved"
            or not isinstance(app_home, Path)
            or not isinstance(owner._app_home, Path)
            or not isinstance(source._app_home, Path)
        ):
            return False
        home = resolve_home(app_home)
        if resolve_home(owner._app_home) != home or resolve_home(source._app_home) != home:
            return False
        payload = command_input.payload
        approved = challenge.payload
        validate_sequential_run_response_construction_challenge_prepare_result(
            challenge,
            prepare_result=source._prepare_result,
        )
        return (
            authority_scope_resolves_to_home(command_input.authority_scope, app_home=home)
            and constant_time_text_equal(
                command_input.authority_scope,
                approved["authority_scope"],
            )
            and payload["command_origin"] == LOCAL_HTTP_COMMAND_ORIGIN
            and approved["command_origin"] == LOCAL_HTTP_COMMAND_ORIGIN
            and command_input.challenge_id == challenge.challenge_id
            and command_input.invocation_id == approved["invocation_id"]
            and command_input.execution_profile == approved["execution_profile"]
            and command_input.binding_digest == binding.digest
            and command_input.binding_digest == approved["agent_binding_digest"]
            and command_input.plan_commitment == approved["plan_commitment"]
            and command_input.response_construction_display_digest
            == approved["response_construction_display_digest"]
            and command_input.sink_adapter_id
            == approved["response_construction"]["sink_adapter_id"]
            and authority.payload["binding_digest"] == command_input.binding_digest
            and authority.payload["plan_commitment"] == command_input.plan_commitment
            and authority.payload["execution_profile"] == command_input.execution_profile
            and source._binding is binding
            and source._authority_scope is authority
            and source._prepared_challenge.token_custody is token
            and source._prepared_challenge.live_currentness is currentness
        )
    except BaseException:
        return False


def _prepare_local_cli_sequential_run_response_construction_initial_challenge(
    *,
    registration_custody: _InitialChallengeRegistrationCustody,
) -> LocalCliSequentialResponseConstructionInitialChallengePreparationResult:
    prepared = _prepare_local_cli_initial_challenge_attempt(registration_custody)
    if prepared is _REGISTRATION_CLEANUP_PENDING:
        if type(registration_custody) is not _InitialChallengeRegistrationCustody:
            del registration_custody, prepared
            raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None
        return _preparation_result(
            SequentialRunResponseConstructionInitialChallengePreparationState.CLEANUP_REQUIRED,
            registration_custody=registration_custody,
        )
    del registration_custody
    return prepared  # type: ignore[return-value]


def _prepare_local_cli_initial_challenge_attempt(
    registration_custody: _InitialChallengeRegistrationCustody,
) -> LocalCliSequentialResponseConstructionInitialChallengePreparationResult | object:
    committed = False
    registered = False
    try:
        if type(registration_custody) is not _InitialChallengeRegistrationCustody:
            raise ValueError
        inputs = registration_custody._borrow_for_initial_challenge(
            surface=_LOCAL_CLI_SURFACE,
        )
        app_home = inputs.app_home
        prepare_result = inputs.prepare_result
        binding = inputs.binding
        outer_authority = inputs.outer_authority
        computer_policy = inputs.computer_policy
        computer_limits = inputs.computer_limits
        live_currentness = inputs.currentness
        memory_owner = inputs.memory_owner
        now = inputs.issued_at
        live_currentness._require_exact_initial_inputs(
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=outer_authority,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
        )
        _require_exact_initial_memory_owner(
            binding=binding,
            authority_scope=outer_authority,
            prepare_result=prepare_result,
            memory_owner=memory_owner,
        )
        challenge = new_prepared_sequential_run_response_construction_challenge(
            prepare_result,
            physical_resource_lock_id=binding.computer_binding["physical_resource_lock_id"],
        )
        with live_computer_challenge_transition(
            app_home=app_home,
            authority_scope=challenge.payload["authority_scope"],
            physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
        ):
            persisted = prepare_durable_sequential_run_response_construction_challenge(
                app_home=app_home,
                **live_currentness._storage_inputs(app_home),
                challenge=challenge,
                now=now,
            )
            committed = persisted.state is SequentialRunChallengePreparationState.PREPARED
            reconcile_live_computer_challenge_owner(
                app_home=app_home,
                **live_currentness._storage_inputs(app_home),
                authority_scope=challenge.payload["authority_scope"],
                physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
            )
            state = SequentialRunResponseConstructionInitialChallengePreparationState(
                persisted.state.value
            )
            if persisted.state is not SequentialRunChallengePreparationState.PREPARED:
                try:
                    registration_custody.revoke_before_registered()
                except BaseException:
                    return _REGISTRATION_CLEANUP_PENDING
                return _preparation_result(state)
            if persisted.challenge != challenge:
                raise RuntimeError
            custody = SequentialRunResponseConstructionChallengeTokenCustody(
                prepare_result=prepare_result,
                prepared_challenge=persisted.challenge,
            )
            registry_owner = _mint_initial_registry_owner(
                currentness=live_currentness,
                memory_owner=memory_owner,
            )
            register_sequential_live_computer_challenge_owner(
                app_home=app_home,
                **live_currentness._storage_inputs(app_home),
                authority_scope=challenge.payload["authority_scope"],
                physical_resource_lock_id=challenge.payload["physical_resource_lock_id"],
                challenge_id=challenge.challenge_id,
                expires_at=challenge.payload["expires_at"],
                owner=registry_owner,
                utc_clock=lambda: datetime.now(UTC),
            )
            registered = True
            registration_custody.transfer_after_registered()
            prepared_challenge = PreparedSequentialRunResponseConstructionInitialChallenge(
                state=state,
                challenge=persisted.challenge,
                token_custody=custody,
                live_currentness=live_currentness,
                memory_owner=memory_owner,
            )
            prepared_owner = _mint_prepared_local_cli_sequential_response_construction_run(
                app_home=app_home,
                prepare_result=prepare_result,
                prepared_challenge=prepared_challenge,
                binding=binding,
                authority_scope=outer_authority,
                computer_policy=computer_policy,
                computer_limits=computer_limits,
                memory_owner=memory_owner,
            )
            return LocalCliSequentialResponseConstructionInitialChallengePreparationResult(
                state=state,
                prepared=prepared_owner,
            )
    except SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError:
        state = SequentialRunResponseConstructionInitialChallengePreparationState.OUTCOME_UNKNOWN
    except SequentialRunResponseConstructionChallengePersistenceUnavailableError:
        state = SequentialRunResponseConstructionInitialChallengePreparationState.UNAVAILABLE
    except BaseException:
        state = (
            SequentialRunResponseConstructionInitialChallengePreparationState.OUTCOME_UNKNOWN
            if committed
            else SequentialRunResponseConstructionInitialChallengePreparationState.UNAVAILABLE
        )
    if not registered:
        try:
            registration_custody.revoke_before_registered()
        except BaseException:
            return _REGISTRATION_CLEANUP_PENDING
    return _preparation_result(state)


def _present_and_approve_local_cli_sequential_response_construction_run(
    prepared: PreparedLocalCliSequentialResponseConstructionRun,
    *,
    approved_destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
) -> SequentialRunResponseConstructionInitialChallengeResult:
    result = _present_and_approve_local_cli_initial_challenge_attempt(
        prepared,
        approved_destination=approved_destination,
    )
    del prepared, approved_destination
    if result is _PRESENTATION_INTERRUPTED:
        raise RuntimeError(_CHALLENGE_UNAVAILABLE) from None
    return result  # type: ignore[return-value]


def _present_and_approve_local_cli_initial_challenge_attempt(
    prepared: PreparedLocalCliSequentialResponseConstructionRun,
    *,
    approved_destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
) -> SequentialRunResponseConstructionInitialChallengeResult | object:
    try:
        (
            app_home,
            prepared_challenge,
            binding,
            authority_scope,
            computer_policy,
            computer_limits,
            memory_owner,
            presenter_approved,
            already_published,
        ) = prepared._claim_for_presentation(destination=approved_destination)
        challenge = prepared_challenge.challenge
        custody = prepared_challenge.token_custody
        currentness = prepared_challenge.live_currentness
        prepare_result = custody.prepare_result
    except Exception:
        return _result(_ResultState.UNAVAILABLE)

    def finish_terminal(
        state: SequentialRunResponseConstructionInitialChallengeState,
        *,
        durable: SequentialRunResponseConstructionSupervisedChallenge | None = None,
    ) -> SequentialRunResponseConstructionInitialChallengeResult:
        if state not in {_ResultState.APPROVAL_DENIED, _ResultState.CHALLENGE_EXPIRED}:
            return _result(state)
        _revoke_registered(app_home=app_home, registered=challenge)
        _revoke_currentness(currentness)
        _revoke_initial_memory_owner(memory_owner)
        _complete_prepared_response_construction_approval_abandon(
            prepared,
            destination=approved_destination,
        )
        return _result(state, challenge=durable)

    if already_published:
        return _result(_ResultState.APPROVED)

    try:
        currentness._require_exact_initial_inputs(
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
            computer_policy=computer_policy,
            computer_limits=computer_limits,
        )
        immutable = read_durable_sequential_run_response_construction_challenge(
            app_home=app_home,
            **currentness._storage_inputs(app_home),
            challenge_id=custody.challenge_id,
        )
        durable_approved = immutable.state is SequentialRunSupervisedChallengeState.APPROVED
        if durable_approved:
            if presenter_approved is not True:
                return _result(_ResultState.UNAVAILABLE)
            custody.validate_snapshot(immutable)
            accessed = immutable
        else:
            terminal = _terminal_state(
                immutable,
                expected=SequentialRunSupervisedChallengeState.PREPARED,
            )
            if terminal is not None:
                return finish_terminal(terminal, durable=immutable)
            if immutable != challenge:
                return _result(_ResultState.UNAVAILABLE)
            custody.validate_snapshot(immutable)
            accessed = access_durable_sequential_run_response_construction_challenge(
                app_home=app_home,
                **currentness._storage_inputs(app_home),
                challenge_id=custody.challenge_id,
                now=_current_utc_timestamp(),
            )
            terminal = _terminal_state(
                accessed,
                expected=SequentialRunSupervisedChallengeState.PREPARED,
            )
            if terminal is not None:
                return finish_terminal(terminal, durable=accessed)
            if accessed != challenge:
                return _result(_ResultState.UNAVAILABLE)
            custody.validate_snapshot(accessed)
            inspection = currentness.inspect_before_approval(challenge=accessed)
            if inspection.state == "unavailable":
                return _result(_ResultState.UNAVAILABLE)
            if inspection.state == "drift":
                return _invalidate_and_abandon(
                    app_home=app_home,
                    expected=accessed,
                    invalidation_code=inspection.invalidation_code,
                    currentness=currentness,
                    memory_owner=memory_owner,
                    prepared=prepared,
                    approved_destination=approved_destination,
                )
            if inspection is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
                return _result(_ResultState.UNAVAILABLE)
            memory_inspection = _inspect_initial_memory_owner(
                challenge=accessed,
                prepare_result=prepare_result,
                binding=binding,
                authority_scope=authority_scope,
                memory_owner=memory_owner,
            )
            if memory_inspection.state == "drift":
                return _invalidate_and_abandon(
                    app_home=app_home,
                    expected=accessed,
                    invalidation_code=memory_inspection.invalidation_code,
                    currentness=currentness,
                    memory_owner=memory_owner,
                    prepared=prepared,
                    approved_destination=approved_destination,
                )
            if memory_inspection is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
                return _result(_ResultState.UNAVAILABLE)
            if presenter_approved is None:
                presenter_approved = (
                    LocalSequentialRunResponseConstructionInitialChallengePresenter().present(
                        prepare_result
                    )
                )
                if not _record_prepared_response_construction_presenter_decision(
                    prepared,
                    destination=approved_destination,
                    approved=presenter_approved,
                ):
                    return _result(_ResultState.UNAVAILABLE)
            elif type(presenter_approved) is not bool:
                return _result(_ResultState.UNAVAILABLE)
    except SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError:
        return _result(_ResultState.OUTCOME_UNKNOWN)
    except (
        ComputerExecutionControllingTerminalInputError,
        ComputerExecutionControllingTerminalUnavailableError,
        SequentialRunResponseConstructionChallengePersistenceUnavailableError,
    ):
        return _result(_ResultState.UNAVAILABLE)
    except Exception:
        return _result(_ResultState.UNAVAILABLE)
    except BaseException:
        return _PRESENTATION_INTERRUPTED

    try:
        if durable_approved:
            current = accessed
        else:
            receipt = (
                apply_cli_sequential_run_response_construction_challenge_decision_with_receipt(
                    app_home=app_home,
                    **currentness._storage_inputs(app_home),
                    expected=accessed,
                    prepare_result=prepare_result,
                    approval_phrase=(
                        sequential_run_response_construction_cli_approval_phrase(
                            prepare_result.plan_commitment
                        )
                        if presenter_approved
                        else None
                    ),
                    transitioned_at=_current_utc_timestamp(),
                )
            )
            decided = receipt.challenge
            if not receipt.applied:
                state = (
                    _ResultState.CHALLENGE_EXPIRED
                    if decided.state is SequentialRunSupervisedChallengeState.EXPIRED
                    else _ResultState.UNAVAILABLE
                )
                if state is _ResultState.CHALLENGE_EXPIRED:
                    return finish_terminal(state, durable=decided)
                return _result(state)
            terminal = _terminal_state(
                decided,
                expected=SequentialRunSupervisedChallengeState.APPROVED,
            )
            if terminal is not None:
                return finish_terminal(terminal, durable=decided)
            custody.validate_snapshot(decided)
            current = access_durable_sequential_run_response_construction_challenge(
                app_home=app_home,
                **currentness._storage_inputs(app_home),
                challenge_id=decided.challenge_id,
                now=_current_utc_timestamp(),
            )
            terminal = _terminal_state(
                current,
                expected=SequentialRunSupervisedChallengeState.APPROVED,
            )
            if terminal is not None:
                return finish_terminal(terminal, durable=current)
            if current != decided:
                return _result(_ResultState.UNAVAILABLE)
            custody.validate_snapshot(current)
        inspection = currentness.inspect_before_consumption(challenge=current)
        if inspection.state == "unavailable":
            return _result(_ResultState.UNAVAILABLE)
        if inspection.state == "drift":
            return _invalidate_and_abandon(
                app_home=app_home,
                expected=current,
                invalidation_code=inspection.invalidation_code,
                currentness=currentness,
                memory_owner=memory_owner,
                prepared=prepared,
                approved_destination=approved_destination,
            )
        if inspection is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
            return _result(_ResultState.UNAVAILABLE)
        memory_inspection = _inspect_initial_memory_owner(
            challenge=current,
            prepare_result=prepare_result,
            binding=binding,
            authority_scope=authority_scope,
            memory_owner=memory_owner,
        )
        if memory_inspection.state == "drift":
            return _invalidate_and_abandon(
                app_home=app_home,
                expected=current,
                invalidation_code=memory_inspection.invalidation_code,
                currentness=currentness,
                memory_owner=memory_owner,
                prepared=prepared,
                approved_destination=approved_destination,
            )
        if memory_inspection is not CURRENT_RESPONSE_CONSTRUCTION_INITIAL_RUN:
            return _result(_ResultState.UNAVAILABLE)
        if not _deposit_approved_response_construction_session_handoff(
            prepared,
            destination=approved_destination,
            challenge=current,
        ) or not _publish_approved_response_construction_session_handoff(
            prepared,
            destination=approved_destination,
        ):
            return _result(_ResultState.OUTCOME_UNKNOWN)
        return _result(_ResultState.APPROVED)
    except SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError:
        return _result(_ResultState.OUTCOME_UNKNOWN)
    except SequentialRunResponseConstructionChallengePersistenceUnavailableError:
        return _result(_ResultState.UNAVAILABLE)
    except Exception:
        return _result(_ResultState.UNAVAILABLE)
    except BaseException:
        return _PRESENTATION_INTERRUPTED


def _invalidate_and_abandon(
    *,
    app_home: Path,
    expected: SequentialRunResponseConstructionSupervisedChallenge,
    invalidation_code: (
        SequentialRunResponseConstructionSupervisedChallengeInvalidationCode | None
    ),
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
    memory_owner: SequentialResponseConstructionBoundMemoryInitialOwner | None,
    prepared: PreparedLocalCliSequentialResponseConstructionRun,
    approved_destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
) -> SequentialRunResponseConstructionInitialChallengeResult:
    if invalidation_code is None:
        return _result(_ResultState.UNAVAILABLE)
    try:
        invalidated = invalidate_durable_sequential_run_response_construction_challenge(
            app_home=app_home,
            **currentness._storage_inputs(app_home),
            expected=expected,
            invalidation_code=invalidation_code,
            transitioned_at=_current_utc_timestamp(),
        )
        state = (
            _ResultState.APPROVAL_DENIED
            if (
                invalidated.state is SequentialRunSupervisedChallengeState.INVALIDATED
                and invalidated.invalidation_code is invalidation_code
            )
            else _ResultState.UNAVAILABLE
        )
        challenge = invalidated
    except SequentialRunResponseConstructionChallengePersistenceOutcomeUnknownError:
        state = _ResultState.OUTCOME_UNKNOWN
        challenge = None
    except Exception:
        state = _ResultState.UNAVAILABLE
        challenge = None
    if state is _ResultState.APPROVAL_DENIED:
        _revoke_registered(app_home=app_home, registered=expected)
        _revoke_currentness(currentness)
        _revoke_initial_memory_owner(memory_owner)
        _complete_prepared_response_construction_approval_abandon(
            prepared,
            destination=approved_destination,
        )
    return _result(state, challenge=challenge)


def _terminal_state(
    challenge: SequentialRunResponseConstructionSupervisedChallenge | None,
    *,
    expected: SequentialRunSupervisedChallengeState,
) -> SequentialRunResponseConstructionInitialChallengeState | None:
    if challenge is None:
        return _ResultState.UNAVAILABLE
    if challenge.state is SequentialRunSupervisedChallengeState.EXPIRED:
        return _ResultState.CHALLENGE_EXPIRED
    if (
        challenge.state is SequentialRunSupervisedChallengeState.INVALIDATED
        and challenge.invalidation_code in _APPROVAL_DENIED_INVALIDATION_CODES
    ):
        return _ResultState.APPROVAL_DENIED
    if challenge.state is not expected:
        return _ResultState.UNAVAILABLE
    return None


def _preparation_result(
    state: SequentialRunResponseConstructionInitialChallengePreparationState,
    *,
    registration_custody: _InitialChallengeRegistrationCustody | None = None,
) -> LocalCliSequentialResponseConstructionInitialChallengePreparationResult:
    return LocalCliSequentialResponseConstructionInitialChallengePreparationResult(
        state=state,
        cleanup_custody=registration_custody,
    )


def _result(
    state: SequentialRunResponseConstructionInitialChallengeState,
    *,
    challenge: SequentialRunResponseConstructionSupervisedChallenge | None = None,
) -> SequentialRunResponseConstructionInitialChallengeResult:
    if state not in {_ResultState.APPROVAL_DENIED, _ResultState.CHALLENGE_EXPIRED}:
        challenge = None
    return SequentialRunResponseConstructionInitialChallengeResult(
        state=state,
        challenge=challenge,
    )


def _revoke_registered(
    *,
    app_home: Path,
    registered: SequentialRunResponseConstructionSupervisedChallenge,
) -> None:
    with suppress(Exception):
        revoke_live_computer_challenge_owner(
            app_home=app_home,
            authority_scope=registered.payload["authority_scope"],
            physical_resource_lock_id=registered.payload["physical_resource_lock_id"],
            challenge_id=registered.challenge_id,
            profile="sequential",
        )


def _revoke_currentness(
    currentness: SequentialRunResponseConstructionInitialCurrentnessCustody,
) -> None:
    with suppress(Exception):
        currentness._revoke_for_live_challenge_registry()


def _current_utc_timestamp() -> str:
    return datetime.now(UTC).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


__all__: tuple[str, ...] = ()
