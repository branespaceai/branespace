"""Managed CLI and Web initial consent using the existing challenge CAS.

No caller-supplied approval Boolean, packet reconstruction, fixture consumption
or worker is admitted here. This owner retains the exact live preparation and
transfers it once, only after canonical initialization and strict readback.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import RLock, current_thread

from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    PreparedFunctionToolInitialConsent,
)
from branespace.app.services.agents.runs.function_tools.preparation.launch_custody import (
    FunctionToolInitialLaunchCustody,
    _transfer_function_tool_initial_launch,
)
from branespace.app.services.agents.runs.sequential.http.owner.initial_challenge import (
    _apply_verified_web_initial_challenge_decision,
    _require_exact_packet,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    SequentialRunInitialChallengePersistenceOutcomeUnknownError,
    SequentialRunInitialChallengePersistenceUnavailableError,
    SequentialRunInitialChallengeShellReviewChanged,
    SequentialRunInitialChallengeStorageBusy,
    SequentialRunInitialChallengeStorageCheckFailed,
    access_durable_sequential_run_challenge,
    apply_cli_sequential_run_challenge_decision_with_receipt,
    apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt,
    prepare_durable_sequential_run_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.presenter import (
    LocalSequentialRunInitialChallengePresenter,
)
from branespace.app.services.agents.runs.sequential.preparation.session.challenge_initialization import (
    _consume_approved_challenge_and_initialize_sequential_agent_session,
    _consumption_authority_drift_in_current_transaction,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    _delegation_scope_seed_for_consumed_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.session.diagnostics import (
    report_run_failure,
)
from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
    require_unbound_function_tool_turn,
)
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.app.services.computer_executions.approvals.shell_selection import (
    REVIEW_REQUIRED_REASON,
)
from branespace.app.services.computer_executions.custody.live_challenge_owners import (
    claim_live_computer_challenge_owner_transition,
    live_computer_challenge_transition,
    reconcile_live_computer_challenge_owner,
    register_sequential_live_computer_challenge_owner,
    release_live_computer_challenge_owner,
    revoke_live_computer_challenge_owner,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterProofRejectedError,
    WebShellPresenterValidationError,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeTokenCustody,
    SequentialRunSupervisedChallenge,
    SequentialRunSupervisedChallengeState,
    new_prepared_sequential_run_challenge,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_PLAN_SCHEMA_ID,
)
from branespace.kernel.domain.tools.agent.values.json_values import tool_value_digest
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengePreparationState,
)

_GUARD = object()
_UNAVAILABLE = "function_tool_initial_owner_unavailable"
_UNKNOWN = "function_tool_initial_owner_outcome_unknown"
_State = SequentialRunInitialChallengeState
_ChallengeState = SequentialRunSupervisedChallengeState


class FunctionToolInitialOwnerUnavailable(RuntimeError):
    """No new Run was proved to commit through this failed operation."""


class FunctionToolInitialOwnerOutcomeUnknown(RuntimeError):
    """A durable initial write may have committed; this is never retry authority."""


class FunctionToolInitialWebDecisionRejected(FunctionToolInitialOwnerUnavailable):
    """The Web packet or proof was refused before any decision CAS."""


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolInitialStartResult:
    state: SequentialRunInitialChallengeState
    challenge: SequentialRunSupervisedChallenge | None = field(default=None, repr=False)
    custody: FunctionToolInitialLaunchCustody | None = field(default=None, repr=False)
    failure_code: str | None = None

    def __post_init__(self):
        if (
            type(self.state) is not SequentialRunInitialChallengeState
            or (
                self.failure_code is not None
                and (
                    type(self.failure_code) is not str
                    or self.failure_code
                    not in {"initial_storage_check_failed", REVIEW_REQUIRED_REASON}
                    or self.state is not _State.UNAVAILABLE
                )
            )
            or (
                self.challenge is not None
                and type(self.challenge) is not SequentialRunSupervisedChallenge
            )
            or (
                (self.state is _State.INITIALIZED)
                != (type(self.custody) is FunctionToolInitialLaunchCustody)
            )
            or (self.custody is not None and self.challenge is None)
            or (
                self.custody is not None
                and (
                    type(self.custody) is not FunctionToolInitialLaunchCustody
                    or self.challenge.state is not _ChallengeState.CONSUMED
                )
            )
        ):
            raise TypeError(_UNAVAILABLE)

    def __repr__(self):
        return f"<function-tool initial start state={self.state.value}>"


class FunctionToolInitialRunOwner:
    """One owning thread from live preparation through exact initial consent."""

    def __init__(self, *, guard, prepared):
        if guard is not _GUARD or type(prepared) is not PreparedFunctionToolInitialConsent:
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
        # Retain the handoff without opening a preliminary presenter read.
        # _prepare validates that same binding in its fresh authority capture
        # before any challenge write; consumption checks again.
        self._prepared = prepared
        self._thread, self._lock = current_thread(), RLock()
        self._state = "ready"
        self._presented = self._consumption_attempted = False
        self._preparation_written = False
        self._initial_proof_digest = None
        self._prepared_authority = None
        self._storage = {
            "storage_provider": runtime_storage_provider(
                prepared.profile.home, prepared.profile.agent.generation
            ),
            "expected_history": prepared.computer._storage_history,
        }
        self._challenge = new_prepared_sequential_run_challenge(
            prepared.prepare_result,
            physical_resource_lock_id=prepared.computer.physical_resource_lock_id,
        )
        self._token = SequentialRunChallengeTokenCustody(
            prepare_result=prepared.prepare_result, prepared_challenge=self._challenge
        )
        self._key = {
            "app_home": prepared.profile.home,
            "authority_scope": self._challenge.payload["authority_scope"],
            "physical_resource_lock_id": self._challenge.payload["physical_resource_lock_id"],
        }
        self._identity = {
            **self._key,
            "challenge_id": self._challenge.challenge_id,
            "profile": "sequential",
        }
        self._runtime_scope = prepared.profile.mounted_runtime.open_operation_scope()

    @property
    def prepare_result(self):
        self._require_ready()
        return self._prepared.prepare_result

    def _prepare(self):
        with live_computer_challenge_transition(**self._key):

            def persist():
                self._require_ready()
                self._prepared_authority = capture_function_tool_initial_authority(self._prepared)
                return prepare_durable_sequential_run_challenge(
                    app_home=self._key["app_home"],
                    **self._storage,
                    challenge=self._challenge,
                    now=self._prepared.prepare_result.plan.payload["issued_at"],
                )

            persisted = self._runtime_scope._run_while_active(persist)
            self._preparation_written = (
                persisted.state is SequentialRunChallengePreparationState.PREPARED
            )
            reconcile_live_computer_challenge_owner(**self._key, **self._storage)
            if persisted.state is not SequentialRunChallengePreparationState.PREPARED:
                raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
            if persisted.challenge != self._challenge:
                raise FunctionToolInitialOwnerOutcomeUnknown(_UNKNOWN)
            try:
                register_sequential_live_computer_challenge_owner(
                    **self._key,
                    **self._storage,
                    challenge_id=self._challenge.challenge_id,
                    expires_at=self._challenge.payload["expires_at"],
                    owner=self,
                    utc_clock=lambda: datetime.now(UTC),
                )
            except Exception:
                raise FunctionToolInitialOwnerOutcomeUnknown(_UNKNOWN) from None

    def present_and_consume(self):
        self._require_ready()
        if self._prepared.prepare_result.plan.payload["command_origin"] != "local.cli":
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
        with self._lock:
            if self._presented:
                raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
            self._presented = True
        return self._start(self._present_and_consume)

    def decide_web_and_consume(self, *, challenge_packet, decision, presenter_proof):
        """Verify the exact Web packet/proof and transfer a consumed Run only once."""
        self._require_ready()
        if (
            self._prepared.prepare_result.plan.payload["command_origin"] != "local.http"
            or self._presented
        ):
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
        return self._start(
            lambda: self._decide_web_and_consume(challenge_packet, decision, presenter_proof)
        )

    def can_consume_web_without_effect_delegation(self):
        """Select the original per-operation plan; this check grants no authority."""
        self._require_ready()
        plan = self._prepared.prepare_result.plan.payload
        return (
            plan["command_origin"] == "local.http"
            and plan["schema_id"] == FUNCTION_TOOL_PLAN_SCHEMA_ID
            and "function_tool_delegations" not in plan
            and "response_construction" not in plan
            and bool(plan["computer_predicates"])
            and all(
                predicate["approval_requirement"] == "per_operation"
                for predicate in plan["computer_predicates"]
            )
            and all(
                binding["effective_policy"]["operation_approval_class"] == "per_operation"
                for binding in plan["function_tool_bindings"]
            )
        )

    def consume_web_without_effect_delegation(self):
        """Continue one accepted Shell Send without approving any later operation."""
        if not self.can_consume_web_without_effect_delegation() or self._presented:
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
        self._presented = True
        return self._start(self._consume_web_without_effect_delegation)

    def consume_remote_without_effect_delegation(self):
        """Admit paired input while retaining a separate ceremony for every effect."""
        from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority
        from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
            require_per_operation_run_plan,
        )

        self._require_ready()
        if type(self._prepared.remote) is not _RemoteTurnAuthority or self._presented:
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
        self._prepared.remote.require_current()
        require_per_operation_run_plan(self._prepared.prepare_result.plan.payload, remote=True)
        self._presented = True
        return self._start(self._consume_web_without_effect_delegation)

    def _consume_web_without_effect_delegation(self):
        # This is only the original expected record. The approval writer below
        # reads/ages the canonical challenge and compares it before its CAS.
        # No read or approval answer is carried across that writer boundary.
        current = self._challenge
        self._token.validate_snapshot(current)
        expected_authority = self._prepared_authority

        def revalidate(connection=None, *, storage=None, scope=None):
            self._require_ready()
            # These are the original preparation's expected records, never a
            # cached current-authority answer. The writer slot rechecks every
            # canonical grant/participant and the exact live preparation; the
            # unchanged consumption transaction independently checks them again.
            if (
                expected_authority is None
                or self._prepared_authority is not expected_authority
                or (
                    _consumption_authority_drift_in_current_transaction(
                        connection=connection, storage=storage, sealed=expected_authority
                    )
                    is not None
                )
            ):
                raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
            self._prepared.require_current(
                _storage_session=storage,
                _transaction_scope=scope,
            )
            require_unbound_function_tool_turn(connection, consent=self._prepared, storage=storage)

        def revalidate_storage(storage, scope):
            storage.require_participants(scope)
            revalidate(storage=storage, scope=scope)

        try:
            receipt = apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt(
                app_home=self._key["app_home"],
                **self._storage,
                expected=current,
                prepare_result=self._prepared.prepare_result,
                storage_authority_revalidator=revalidate_storage,
                _remote_turn=self._prepared.remote,
            )
        except SequentialRunInitialChallengeStorageCheckFailed:
            raise
        except SequentialRunInitialChallengePersistenceUnavailableError:
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE) from None
        except Exception:
            raise FunctionToolInitialOwnerOutcomeUnknown(_UNKNOWN) from None
        return self._consume_decision(receipt, expected_authority=expected_authority)

    def _start(self, operation):
        try:
            result = operation()
        except FunctionToolInitialWebDecisionRejected:
            # No CAS ran; a corrected proof may still decide the same live
            # challenge. This never repeats an approval or consumption attempt.
            raise
        except (
            SequentialRunInitialChallengePersistenceOutcomeUnknownError,
            FunctionToolInitialOwnerOutcomeUnknown,
        ) as error:
            report_run_failure(
                challenge_id=self._challenge.challenge_id, stage="consumption", error=error
            )
            result = FunctionToolInitialStartResult(_State.OUTCOME_UNKNOWN)
        except SequentialRunInitialChallengeStorageCheckFailed as error:
            report_run_failure(
                challenge_id=self._challenge.challenge_id, stage="consumption", error=error
            )
            result = FunctionToolInitialStartResult(
                _State.OUTCOME_UNKNOWN if self._consumption_attempted else _State.UNAVAILABLE,
                failure_code=None
                if self._consumption_attempted
                else REVIEW_REQUIRED_REASON
                if isinstance(error, SequentialRunInitialChallengeShellReviewChanged)
                else "initial_storage_check_failed",
            )
        except Exception as error:
            report_run_failure(
                challenge_id=self._challenge.challenge_id, stage="consumption", error=error
            )
            result = FunctionToolInitialStartResult(
                _State.OUTCOME_UNKNOWN if self._consumption_attempted else _State.UNAVAILABLE
            )
        except BaseException:
            self.close()
            raise
        if result.state is not _State.INITIALIZED:
            self.close()
        return result

    def _present_and_consume(self):
        current = self._read_current()
        if current != self._challenge or current.state is not _ChallengeState.PREPARED:
            return _not_approved(current)
        self._runtime_scope._run_while_active(self._prepared.require_current)
        source = self._prepared.conversation_source
        observations = getattr(getattr(source, "context_owner", None), "prompt_observations", None)
        if observations is not None:
            observations.discard_prompt_facts()
        approved = LocalSequentialRunInitialChallengePresenter().present(
            self._prepared.prepare_result
        )
        if type(approved) is not bool:
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
        self._require_ready()
        receipt = apply_cli_sequential_run_challenge_decision_with_receipt(
            app_home=self._key["app_home"],
            **self._storage,
            expected=current,
            prepare_result=self._prepared.prepare_result,
            approval_phrase=(
                sequential_run_cli_approval_phrase(self._prepared.prepare_result.plan_commitment)
                if approved
                else None
            ),
            transitioned_at=_now(),
        )
        return self._consume_decision(receipt)

    def _decide_web_and_consume(self, packet, decision, proof):
        current = self._read_current()
        if current != self._challenge or current.state is not _ChallengeState.PREPARED:
            return _not_approved(current)
        self._runtime_scope._run_while_active(self._prepared.require_current)
        presenter = self._prepared.computer._web_presenter_context_for_operation_approval()
        if presenter is None:
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
        try:
            _require_exact_packet(packet, expected=self._prepared.prepare_result.challenge_packet)
            receipt = _apply_verified_web_initial_challenge_decision(
                app_home=self._key["app_home"],
                **self._storage,
                expected=current,
                prepare_result=self._prepared.prepare_result,
                registry=presenter.registry,
                presenter_session=presenter.session,
                shell_origin=presenter.shell_origin,
                decision=decision,
                presenter_proof=proof,
            )
        except (
            WebShellPresenterProofRejectedError,
            WebShellPresenterValidationError,
            ValueError,
            TypeError,
        ):
            raise FunctionToolInitialWebDecisionRejected(_UNAVAILABLE) from None
        self._presented = True
        self._initial_proof_digest = tool_value_digest(proof.schema_id, proof.to_payload())
        return self._consume_decision(receipt)

    def _consume_decision(self, receipt, *, expected_authority=None):
        if not receipt.applied or receipt.challenge.state is not _ChallengeState.APPROVED:
            return _not_approved(receipt.challenge)
        transition = claim_live_computer_challenge_owner_transition(**self._identity)
        try:
            self._require_ready()
            return self._runtime_scope._run_while_active(
                lambda: self._consume(receipt.challenge, expected_authority=expected_authority)
            )
        finally:
            transition.release()

    def _consume(self, approved, *, expected_authority=None):
        if expected_authority is None:
            current = self._read_current()
            if current != approved:
                return _not_approved(current)
        else:
            # Implicit approval has just acknowledged this exact record. It is
            # an expectation, not current authority: the Run writer freshly
            # accesses it, applies expiry, and compares it before consumption.
            current = approved
            self._token.validate_snapshot(current)
        prepared = self._prepared
        if expected_authority is None:
            sealed = capture_function_tool_initial_authority(prepared)
        else:
            if (
                expected_authority is not self._prepared_authority
                or expected_authority.function_tool_consent is not prepared
            ):
                raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
            # Implicit approval just checked these original expected records.
            # Consumption still compares them to fresh canonical records and
            # revalidates the complete live consent in its own write transaction.
            sealed = expected_authority
        initiator = (
            prepared.remote.initiator
            if prepared.remote is not None
            else AgentRunInitiator.for_local_operator(
                command_origin=prepared.prepare_result.plan.payload["command_origin"]
            )
        )
        authority = sequential_agent_run_authority_scope(
            initiator=initiator,
            binding=prepared.binding,
            plan_commitment=prepared.prepare_result.plan_commitment,
        )
        if authority != prepared.authority:
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
        authority = prepared.authority
        seed = _delegation_scope_seed_for_consumed_challenge(
            challenge=current,
            binding=prepared.binding,
            consumed_at=_now(),
            lifetime_seconds=prepared.computer.policy.payload["delegation_lifetime_seconds"],
        )
        self._consumption_attempted = True
        initialized = _consume_approved_challenge_and_initialize_sequential_agent_session(
            app_home=prepared.profile.home,
            initiator=initiator,
            binding=prepared.binding,
            authority_scope=authority,
            delegation_scope_seed=seed,
            computer_policy=prepared.computer.policy,
            computer_limits=prepared.computer.limits,
            approved_challenge=current,
            prepare_result=prepared.prepare_result,
            sealed_worker_settings=prepared.profile.worker_settings,
            sealed_authority=sealed,
        )
        if initialized.state != "initialized":
            if initialized.state == "invalidated":
                return _not_approved(initialized.invalidated_challenge)
            return FunctionToolInitialStartResult(
                _State.OUTCOME_UNKNOWN
                if initialized.state == "outcome_unknown"
                else _State.UNAVAILABLE
            )
        # Everything after initialization is post-commit, even a failed read or
        # loss of local custody. No exception here can authorize another Run.
        consumed = initialized.consumed_challenge
        if (
            consumed is None
            or consumed.state is not _ChallengeState.CONSUMED
            or initialized.custody is None
        ):
            raise FunctionToolInitialOwnerOutcomeUnknown(_UNKNOWN)
        token = self._token.claim_consumed(consumed)
        memory = None
        if prepared.memory_owner is not None:
            memory = prepared.memory_owner.transfer_after_readback(
                consumed_claim=token,
                session_custody=initialized.custody,
            )
        try:
            custody = _transfer_function_tool_initial_launch(
                prepared=prepared,
                token=token,
                session=initialized.custody,
                authority=authority,
                runtime_scope=self._runtime_scope,
                memory=memory,
                initial_proof_digest=self._initial_proof_digest,
            )
        except BaseException:
            if memory is not None:
                memory.revoke_before_runtime_transfer()
            raise
        try:
            result = FunctionToolInitialStartResult(_State.INITIALIZED, consumed, custody)
            release_live_computer_challenge_owner(**self._identity)
        except BaseException:
            custody.close()
            raise
        with self._lock:
            self._state = "transferred"
            self._prepared = self._token = self._runtime_scope = None
            self._prepared_authority = None
        return result

    def _read_current(self):
        current = access_durable_sequential_run_challenge(
            app_home=self._key["app_home"],
            **self._storage,
            challenge_id=self._challenge.challenge_id,
            now=_now(),
        )
        if current is None:
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
        self._token.validate_snapshot(current)
        return current

    def _require_ready(self):
        with self._lock:
            if current_thread() is not self._thread or self._state != "ready":
                raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
            self._runtime_scope.ensure_active()

    def _revoke_for_live_challenge_registry(self):
        with self._lock:
            if self._state in {"revoked", "transferred"}:
                return
            self._state = "revoking"
        try:
            if self._prepared.memory_owner is not None:
                self._prepared.memory_owner.revoke()
            self._prepared.computer._revoke_initial_challenge_preparation()
            self._runtime_scope.revoke()
        except Exception:
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE) from None
        with self._lock:
            self._state = "revoked"
            self._prepared = self._token = self._runtime_scope = None
            self._prepared_authority = None

    def close(self):
        with self._lock:
            if self._state == "transferred":
                return
        try:
            revoke_live_computer_challenge_owner(**self._identity)
        finally:
            self._revoke_for_live_challenge_registry()

    def __repr__(self):
        return "<private function-tool initial owner>"

    def __copy__(self):
        raise TypeError(_UNAVAILABLE)

    def __deepcopy__(self, memo):
        raise TypeError(_UNAVAILABLE)

    def __reduce_ex__(self, protocol):
        raise TypeError(_UNAVAILABLE)


@contextmanager
def function_tool_initial_preparation_transition(prepared):
    """Keep automatic initial admission within one existing resource transition.

    Release this window before a human decision wait or any worker execution.
    The durable challenge still uses the same tuple, states and exact CAS.
    """
    if type(prepared) is not PreparedFunctionToolInitialConsent:
        raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
    with live_computer_challenge_transition(
        app_home=prepared.profile.home,
        authority_scope=prepared.prepare_result.plan.payload["authority_scope"],
        physical_resource_lock_id=prepared.computer.physical_resource_lock_id,
    ):
        yield


def prepare_function_tool_cli_initial_run(prepared):
    """Adopt the exact preparation; no reconstruction from a serialized plan."""
    return _prepare_initial_run(prepared, command_origin="local.cli")


def prepare_function_tool_web_initial_run(prepared):
    """Retain the actual Web roles for the existing signed initial ceremony."""
    return _prepare_initial_run(prepared, command_origin="local.http")


def prepare_function_tool_remote_initial_run(prepared):
    return _prepare_initial_run(prepared, command_origin="remote.channel")


def _prepare_initial_run(prepared, *, command_origin):
    owner = None
    try:
        if (
            type(prepared) is not PreparedFunctionToolInitialConsent
            or prepared.prepare_result.plan.payload["command_origin"] != command_origin
        ):
            raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE)
        owner = FunctionToolInitialRunOwner(guard=_GUARD, prepared=prepared)
        owner._prepare()
        return owner
    except (
        SequentialRunInitialChallengePersistenceOutcomeUnknownError,
        FunctionToolInitialOwnerOutcomeUnknown,
    ):
        if owner is not None:
            owner.close()
        raise FunctionToolInitialOwnerOutcomeUnknown(_UNKNOWN) from None
    except Exception as error:
        if owner is not None:
            owner.close()
            if owner._preparation_written:
                raise FunctionToolInitialOwnerOutcomeUnknown(_UNKNOWN) from None
            if (
                command_origin == "local.http"
                and type(error) is SequentialRunInitialChallengeStorageBusy
            ):
                raise
        raise FunctionToolInitialOwnerUnavailable(_UNAVAILABLE) from None
    except BaseException:
        if owner is not None:
            owner.close()
        raise


def _not_approved(challenge):
    if challenge is None:
        return FunctionToolInitialStartResult(_State.UNAVAILABLE)
    state = {
        _ChallengeState.EXPIRED: _State.EXPIRED,
        _ChallengeState.INVALIDATED: _State.DENIED,
    }.get(challenge.state, _State.ALREADY_DECIDED)
    return FunctionToolInitialStartResult(state, challenge)


def _now():
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
