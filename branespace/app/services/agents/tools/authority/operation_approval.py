"""Run-bound tool review in private custody, with durable consent metadata.

The trusted host authors the entire rendering. A Web decision requires the
separate Job/page presenter key and an acknowledged canonical approval CAS.
This Run-thread owner neither dispatches a tool nor turns uncertain persistence into a
failure observation. CLI decisions require the controlling terminal; they never
accept an approval Boolean from the caller. Credential-bearing lanes are separate.
"""

from __future__ import annotations

import hashlib
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import timedelta
from threading import Event, RLock, current_thread
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.http.owner.authority_scope import (
    authority_scope_resolves_to_home,
)
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolRunAdmission,
)
from branespace.app.services.agents.tools.authority.operation_review import render_operation_review
from branespace.app.services.agents.tools.authority.remembered_consent import (
    find_remembered_consent,
    remembered_consent_scopes,
    require_remembered_consent,
)
from branespace.app.services.agents.tools.execution.custody import RunToolCustody
from branespace.app.services.agents.tools.execution.operations import (
    FunctionToolInvocationJournal,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterProofRejectedError,
    WebShellPresenterUnavailableError,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_proof import (
    ToolOperationPresenterProof,
)
from branespace.app.services.governance.remote_channels.presenter import _RemoteRunPresenter
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID,
    TOOL_OPERATION_APPROVAL_SCHEMA_ID,
    TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID,
    ToolOperationApproval,
)
from branespace.kernel.domain.tools.agent.authority.delegation_records import (
    ToolDelegationPublication,
)
from branespace.kernel.domain.tools.agent.authority.scopes import RESULT_DISCLOSURE_CLASS
from branespace.kernel.domain.tools.agent.declarations.bindings import CONNECTION_COMMITMENT_FIELDS
from branespace.kernel.domain.tools.agent.execution.worker_values import (
    TOOL_OBSERVATION_SCHEMA_ID,
    ToolInvocationResult,
    ToolObservation,
)
from branespace.kernel.domain.tools.agent.values.json_values import bounded_json_value
from branespace.kernel.domain.tools.agent.values.primitives import (
    MAX_OPERATION_APPROVAL_SECONDS,
    MAX_RESULT_BYTES,
    AgentToolContractValidationError,
    require_correlation_id,
    tool_timestamp,
)

MAX_TRUSTED_ARGUMENT_RENDERING_BYTES = 393_216
_CLI_GUARD = object()


class FunctionToolOperationApprovalUnavailable(RuntimeError):
    """A fixed, content-free failure without any dispatch or settlement claim."""


class FunctionToolOperationApprovalOutcomeUnknown(RuntimeError):
    """Approval persistence was not acknowledged; inspect its durable identity."""


@dataclass(frozen=True, slots=True, repr=False)
class FunctionToolOperationReview:
    """Private host presentation; never an event, provider input or worker value."""

    approval: ToolOperationApproval
    rendering: str = field(repr=False)
    remember_scopes: tuple[str, ...] = ()


@dataclass(slots=True, repr=False)
class _Pending:
    review: FunctionToolOperationReview
    proposal: object
    tool: object
    arguments: object
    result_limit_bytes: int
    deadline_monotonic: float


@dataclass(frozen=True, slots=True)
class _CliPresenterSession:
    presenter_session_id: str
    expires_at: str


class FunctionToolOperationApprovals:
    def __init__(
        self,
        *,
        admission: FunctionToolRunAdmission,
        journal: FunctionToolInvocationJournal,
        custody: RunToolCustody,
        presenters: InMemoryWebShellPresenterRegistry | None,
        presenter_session_id: str | None,
        read_typed_review=None,
        delegations=None,
        remember_context=None,
        _cli_guard: object | None = None,
        _remote_presenter=None,
    ):
        cli = (
            _cli_guard is _CLI_GUARD
            and presenters is None
            and presenter_session_id is None
            and _remote_presenter is None
        )
        remote = (
            type(_remote_presenter) is _RemoteRunPresenter
            and _cli_guard is None
            and presenters is None
            and presenter_session_id is None
            and remember_context is None
            and not delegations
        )
        if (
            (type(admission) is not FunctionToolRunAdmission)
            or (type(journal) is not FunctionToolInvocationJournal)
            or (type(custody) is not RunToolCustody)
            or (
                not (
                    cli
                    or remote
                    or _cli_guard is None
                    and _remote_presenter is None
                    and type(presenters) is InMemoryWebShellPresenterRegistry
                )
            )
            or (
                (read_typed_review is None)
                != (
                    not any(
                        item.payload["source_class"] == "typed_capability"
                        for item in admission._bindings.bindings
                    )
                )
            )
            or (read_typed_review is not None and not callable(read_typed_review))
            or (admission._requirements is None)
            or (journal._require_current != admission.require_current)
            or (journal._storage is not admission._storage)
            or (journal._history != admission._history)
            or (journal._bindings != admission._bindings)
            or (journal._operation_approvals is not None)
            or (
                (journal._run_id, journal._worker_generation, journal._model_scope)
                != (admission._run_id, admission._worker_generation, admission.model_scope)
            )
        ):
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_binding_invalid")
        custody.require_run_binding(
            run_id=admission._run_id,
            worker_generation=admission._worker_generation,
            bindings=admission._bindings,
            model_scope=admission.model_scope,
        )
        self._admission, self._journal, self._custody = admission, journal, custody
        self._remote = _remote_presenter
        if remote and (
            (self._remote.run_id != admission._run_id)
            or (
                self._remote.route.host_generation
                != admission._binding.payload["host_generation_id"]
            )
            or (admission._remote_presenter not in (None, self._remote))
            or (journal._require_settlement_current != admission.require_settlement_current)
        ):
            raise FunctionToolOperationApprovalUnavailable("tool_remote_run_binding_invalid")
        self._request_consents: dict[str, str] = {}
        self._read_typed_review = read_typed_review
        self._remember_context = None if remember_context is None else dict(remember_context)
        if self._remember_context is not None:
            from branespace.kernel.domain.agents.presets.composition_presets import (
                validate_preset_id,
            )
            from branespace.kernel.domain.governance.identity import PrincipalScope

            if set(self._remember_context) not in (
                {"profile_id", "conversation_id"},
                {"profile_id", "conversation_id", "principal_scope"},
            ) or (
                "principal_scope" in self._remember_context
                and type(self._remember_context["principal_scope"]) is not PrincipalScope
            ):
                raise FunctionToolOperationApprovalUnavailable("tool_consent_context_invalid")
            validate_preset_id(self._remember_context["profile_id"])
            require_correlation_id(self._remember_context["conversation_id"])
        self._presenters = presenters
        self._presenter_id = (
            None if presenter_session_id is None else require_correlation_id(presenter_session_id)
        )
        self._cli_session = (
            _CliPresenterSession(str(uuid4()), journal._limits.payload["deadline"]) if cli else None
        )
        self._cli_lock = RLock()
        self._cli_interruption: Event | None = None
        self._presenter_origin = (
            "remote.channel" if remote else "local.cli" if cli else "local.http"
        )
        if cli:
            self._presenter_id = self._cli_session.presenter_session_id
        if remote:
            self._presenter_id = self._remote.session.presenter_session_id
        self._delegations = {} if delegations is None else dict(delegations)
        expected_delegations = {
            item.digest
            for item in admission._bindings.bindings
            if item.payload["effective_policy"]["operation_approval_class"] == "run_delegated"
        }
        if set(self._delegations) != expected_delegations:
            raise FunctionToolOperationApprovalUnavailable("tool_delegation_inventory_invalid")
        if self._delegations:
            with self._snapshot() as phase:
                for digest, publication in self._delegations.items():
                    if (
                        type(publication) is not ToolDelegationPublication
                        or publication.payload["run_id"] != admission._run_id
                        or publication.payload["agent_binding_digest"] != admission._binding.digest
                        or publication.allowance.payload["saved_profile_tool_binding_digest"]
                        != digest
                        or phase.session.tool_approvals.delegations.get(
                            publication.payload["allowance_id"]
                        )
                        != publication
                    ):
                        raise FunctionToolOperationApprovalUnavailable(
                            "tool_delegation_inventory_invalid"
                        )
        self._thread, self._closed, self._busy = current_thread(), Event(), False
        self._pending: _Pending | None = None
        self._approved = None
        self._last_acknowledged = None
        self._presenter_attached = False
        self._presenter = self._resolve_presenter(preliminary=True)
        if remote:
            admission._remote_presenter = self._remote
        journal._operation_approvals = self

    @classmethod
    def for_controlling_terminal(
        cls,
        *,
        admission,
        journal,
        custody,
        read_typed_review=None,
        delegations=None,
        remember_context=None,
    ):
        """Bind a fresh local presenter identity, without approving a proposal."""
        if cls is not FunctionToolOperationApprovals:
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_binding_invalid")
        return cls(
            admission=admission,
            journal=journal,
            custody=custody,
            presenters=None,
            presenter_session_id=None,
            _cli_guard=_CLI_GUARD,
            read_typed_review=read_typed_review,
            delegations=delegations,
            remember_context=remember_context,
        )

    def prepare(self, *, proposal, tool, arguments, result_limit_bytes=MAX_RESULT_BYTES):
        """Return one acknowledged review, or a proven pre-Move presenter refusal."""
        self._check()
        if (
            self._pending is not None
            or self._approved is not None
            and not self._approved_consumed()
        ):
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_pending")
        self._busy = True
        try:
            arguments = bounded_json_value(arguments)
            binding, commitment, model_move, model_call = self._custody.require_proposal(
                proposal,
                tool=tool,
                arguments=arguments,
            )
            if binding.payload["authentication_class"] not in {
                "none",
                "static_bearer",
                "oauth_bearer",
            } or binding.payload["effective_policy"]["operation_approval_class"] not in {
                "per_operation",
                "run_delegated",
            }:
                raise FunctionToolOperationApprovalUnavailable(
                    "tool_operation_review_lane_unavailable"
                )
            from .operation_review import _PresenterGone, preliminary_review_snapshot, proposal_read

            journal = self._journal
            delegated = self._delegations.get(binding.digest)
            rendering = None
            rendering_in_snapshot = False
            try:
                with proposal_read(self, binding, delegated) as (phase, resolve):
                    ordinal = self._history(
                        binding,
                        model_move,
                        model_call,
                        arguments,
                        result_limit_bytes,
                        **({} if phase is None else {"phase": phase}),
                    )
                    self._approved = None
                    if self._presenter is None or resolve() != self._presenter:
                        raise _PresenterGone
                    started = journal._monotonic_time()
                    now = tool_timestamp(journal._now())
                    with (
                        preliminary_review_snapshot(self, binding, delegated)
                        if phase is None
                        else nullcontext(phase)
                    ) as evidence:
                        if evidence is None:
                            remembered = (
                                None
                                if self._remote is not None
                                else find_remembered_consent(self, binding)
                            )
                        else:
                            remembered = find_remembered_consent(self, binding, phase=evidence)
                            rendering_in_snapshot = True
                            rendering = self._render(binding, arguments, ordinal, phase=evidence)
                            rendering_in_snapshot = False
            except _PresenterGone:
                return self._refuse(proposal, binding, model_call, "presenter_unavailable")
            except RemoteCatalogDiscoveryUnavailable:
                if not rendering_in_snapshot:
                    raise
                self._history(binding, model_move, model_call, arguments, result_limit_bytes)
                return self._refuse(proposal, binding, model_call, "catalog_stale")
            derived = delegated is not None or remembered is not None
            if delegated is not None:
                try:
                    with self._snapshot() as phase:
                        phase.session.tool_approvals.delegations.request_ordinal(
                            delegated, commitment, now=_timestamp(now)
                        )
                except AgentToolContractValidationError:
                    allowance = delegated.allowance.payload
                    reason = (
                        "approval_expired"
                        if _timestamp(now) >= allowance["deadline"]
                        else "authority_denied"
                        if commitment not in allowance["request_commitments"]
                        else "budget_exhausted"
                    )
                    return self._refuse(proposal, binding, model_call, reason)
            try:
                if rendering is None:
                    rendering = self._render(binding, arguments, ordinal)
            except RemoteCatalogDiscoveryUnavailable:
                self._history(binding, model_move, model_call, arguments, result_limit_bytes)
                return self._refuse(proposal, binding, model_call, "catalog_stale")
            remaining = min(
                MAX_OPERATION_APPROVAL_SECONDS,
                int(journal._run_deadline_monotonic - started),
            )
            deadline = min(
                now + timedelta(seconds=remaining),
                tool_timestamp(journal._limits.payload["deadline"]),
                tool_timestamp(self._presenter.expires_at),
            )
            if delegated is not None:
                deadline = min(deadline, tool_timestamp(delegated.allowance.payload["deadline"]))
            if deadline <= now:
                return self._refuse(proposal, binding, model_call, "approval_expired")
            requirement, agent_use, leaf = journal._authority[binding.digest]
            value, model = binding.payload, self._admission.model_scope
            approval = ToolOperationApproval(
                {
                    "schema_id": remembered.operation_schema_id
                    if remembered is not None
                    else TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID
                    if delegated is not None
                    else TOOL_REMOTE_OPERATION_APPROVAL_SCHEMA_ID
                    if self._remote is not None
                    else TOOL_OPERATION_APPROVAL_SCHEMA_ID,
                    **(
                        {"remote_channel": self._remote.context} if self._remote is not None else {}
                    ),
                    "schema_version": 1,
                    "approval_id": str(uuid4()),
                    "challenge_id": str(uuid4()),
                    "nonce": str(uuid4()),
                    "state": "approved" if derived else "prepared",
                    "revision": 2 if derived else 1,
                    "job_id": self._admission._job_id,
                    "run_id": journal._run_id,
                    "worker_generation": journal._worker_generation,
                    "source_model_move_id": model_move,
                    "proposal_id": model_call,
                    "call_ordinal": ordinal,
                    "execution_profile": self._admission._binding.payload["execution_profile"],
                    "saved_profile_tool_binding_set_digest": journal._bindings.digest,
                    "saved_profile_tool_binding_digest": binding.digest,
                    "agent_use_scope_digest": agent_use.digest,
                    "leaf_scope_schema_id": leaf[0],
                    "leaf_scope_digest": leaf[1],
                    "leaf_consumer_requirement_digest": requirement.digest,
                    "provider": {
                        key: value[key]
                        for key in (
                            "provider_id",
                            "provider_plugin_id",
                            "activated_manifest_digest",
                            "runtime_artifact_revision",
                            "capability_name",
                            "contract_steward_plugin_id",
                            "contract_id",
                            "contract_digest",
                        )
                    },
                    "destination_model": {
                        "provider_id": model.payload["provider"]["provider_id"],
                        "provider_plugin_id": model.payload["provider"]["provider_plugin_id"],
                        "model_id": model.payload["model"]["model_id"],
                        "authority_scope_schema_id": model.schema_id,
                        "authority_scope_digest": model.digest,
                    },
                    **{
                        key: value[key]
                        for key in CONNECTION_COMMITMENT_FIELDS
                        | {
                            "source_class",
                            "authentication_class",
                            "endpoint_digest",
                        }
                    },
                    "canonical_request_digest": commitment,
                    "trusted_rendering_digest": _rendering_digest(rendering),
                    "effect_class": value["effective_policy"]["effect_floor"],
                    "data_egress_class": value["effective_policy"]["data_egress_floor"],
                    "result_disclosure_class": RESULT_DISCLOSURE_CLASS,
                    "presenter_origin": self._presenter_origin,
                    "presenter_session_id": self._presenter_id,
                    "presenter_decision_proof_digest": (
                        None
                        if delegated is None
                        else delegated.allowance.payload["presenter_decision_proof_digest"]
                    ),
                    "issued_at": _timestamp(now),
                    "deadline": _timestamp(deadline),
                    **(
                        {
                            "delegation_allowance_id": delegated.payload["allowance_id"],
                            "delegation_allowance_digest": delegated.allowance.digest,
                        }
                        if delegated is not None
                        else {}
                    ),
                    **(
                        {
                            "remembered_approval_id": remembered.payload["consent_id"],
                            "remembered_approval_revision": remembered.payload["revision"],
                            "remembered_approval_digest": remembered.digest,
                        }
                        if remembered is not None
                        else {}
                    ),
                }
            )
            pending = _Pending(
                FunctionToolOperationReview(
                    approval,
                    rendering,
                    remembered_consent_scopes(self, binding),
                ),
                proposal,
                tool,
                arguments,
                result_limit_bytes,
                started + (deadline - now).total_seconds(),
            )
            attempted = False
            try:
                with self._journal._transaction() as phase:
                    scope = phase.scope
                    self._require_pending(pending, phase=phase, scope=scope)
                    attempted = True
                    create = (
                        phase.session.tool_approvals.create_prepared
                        if not derived
                        else phase.session.tool_approvals.create_delegated_approved
                    )
                    if create(scope=scope, approval=approval) != approval:
                        raise ValueError
            except Exception as exc:
                if attempted:
                    self._uncertain()
                if isinstance(exc, FunctionToolAdmissionError) and not self._closed.is_set():
                    self._history(binding, model_move, model_call, arguments, result_limit_bytes)
                    return self._refuse(proposal, binding, model_call, "binding_drifted")
                raise
            self._pending = pending
            self._readback(approval)
            if self._resolve_presenter() != self._presenter:
                return self._terminate("invalidated", "presenter_unavailable")
            if derived:
                self._approved, self._pending = pending, None
                return approval
            from .binding_observation import discard_admission_observations

            discard_admission_observations(self._admission)
            return pending.review
        finally:
            self._busy = False

    def refresh(self):
        """Inspect the live private review, durably expiring or invalidating it."""
        self._check()
        if self._pending is None:
            if self._approved is None or self._approved_consumed():
                return None
            self._pending = self._approved
        self._busy = True
        try:
            result = self._refresh()
            if (
                type(result) is FunctionToolOperationReview
                and result.approval.payload["state"] == "approved"
            ):
                return None
            return result
        finally:
            if self._pending is self._approved:
                self._pending = None
            self._busy = False

    def invalidate_approved_authorization(self, approval, *, diagnostic="authorization_required"):
        """Refuse only an unreserved resource call; OAuth retains its own maintenance facts."""
        self._check()
        if (
            diagnostic not in {"authorization_required", "authorization_reconciliation_required"}
            or self._approved is None
            or self._approved.review.approval != approval
            or self._pending is not None
            or self._journal._seal is not None
            or self._approved_consumed()
        ):
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_unavailable")
        self._pending = self._approved
        self._busy = True
        try:
            return self._terminate("invalidated", diagnostic)
        finally:
            if self._pending is self._approved:
                self._pending = None
            self._busy = False

    def _refresh(self):
        from .operation_observation import refresh_approval

        return refresh_approval(self)

    def decide(self, proof: ToolOperationPresenterProof):
        """Return approved metadata or an acknowledged no-Move refusal."""
        self._check()
        if (
            self._pending is None
            or type(proof) is not ToolOperationPresenterProof
            or self._presenter_origin != "local.http"
        ):
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_unavailable")
        from .operation_decisions import has_web_decision_writer, web_decision_writer
        from .operation_observation import _ApprovalObservationInvalidated

        self._busy = True
        try:
            try:
                if has_web_decision_writer(self, proof):
                    decided = self._presenters._observed_tool_decision(
                        proof=proof,
                        approval=self._pending.review.approval,
                        host_generation_id=self._admission._binding.payload["host_generation_id"],
                        decision_writer=lambda resolve: web_decision_writer(self, proof, resolve),
                    )
                else:
                    current = self._refresh()
                    if type(current) is ToolInvocationResult:
                        return current
                    decided = self._presenters.apply_verified_tool_operation_proof(
                        proof=proof,
                        approval=current.approval,
                        host_generation_id=self._admission._binding.payload["host_generation_id"],
                        approval_cas=lambda expected, replacement, timestamp: self._decide_cas(
                            expected,
                            replacement,
                            timestamp,
                            remember_scope=proof.payload.get("remember_scope", "once"),
                        ),
                    )
            except _ApprovalObservationInvalidated as refused:
                return self._terminate(refused.state, refused.diagnostic)
            except WebShellPresenterProofRejectedError:
                # A malformed proof is not denial. Keep the exact challenge pending.
                raise
            except FunctionToolAdmissionError:
                expiry = self._pending_expiry(self._pending)
                return self._terminate(
                    expiry or "invalidated", "approval_expired" if expiry else "binding_drifted"
                )
            return self._acknowledge_decision(decided)
        finally:
            self._busy = False

    def decide_from_controlling_terminal(self):
        from .operation_decisions import decide_from_controlling_terminal

        return decide_from_controlling_terminal(self)

    def decide_from_remote_channel(self):
        from .operation_decisions import decide_from_remote_channel

        return decide_from_remote_channel(self)

    def _acknowledge_decision(self, decided):
        pending = self._pending
        if decided.payload["state"] == "denied":
            return self._publish_refusal(pending, "approval_denied")
        self._approved = replace(
            pending,
            review=FunctionToolOperationReview(decided, pending.review.rendering),
        )
        self._pending = None
        return decided

    def _decide_cas(
        self,
        expected,
        replacement,
        timestamp,
        *,
        remember_scope="once",
        remote_decision=None,
        cli_decision=None,
    ):
        from .operation_decisions import decide_cas

        return decide_cas(
            self,
            expected,
            replacement,
            timestamp,
            remember_scope=remember_scope,
            remote_decision=remote_decision,
            cli_decision=cli_decision,
        )

    def _terminate(self, state, diagnostic):
        if self._closed.is_set():
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_unavailable")
        pending = self._pending
        expected = pending.review.approval
        replacement = expected.transition(
            state,
            expected_revision=expected.payload["revision"],
            now=self._journal._now(),
        )
        attempted = False
        try:
            with self._journal._transaction() as phase:
                scope = phase.scope
                self._require_history(pending, phase=phase, scope=scope)
                attempted = True
                if (
                    phase.session.tool_approvals.compare_and_set(
                        scope=scope,
                        expected=expected,
                        replacement=replacement,
                        transitioned_at=self._journal._now(),
                    )
                    != replacement
                ):
                    raise ValueError
        except Exception:
            if attempted:
                self._uncertain()
            raise
        self._readback(replacement)
        return self._publish_refusal(pending, diagnostic)

    def _publish_refusal(self, pending, diagnostic):
        binding, _, _, model_call = self._require_history(pending)
        result = self._refuse(pending.proposal, binding, model_call, diagnostic)
        self._pending = self._approved = None
        return result

    def _refuse(self, proposal, binding, model_call, diagnostic):
        observation = ToolObservation(
            {
                "schema_id": TOOL_OBSERVATION_SCHEMA_ID,
                "schema_version": 1,
                "model_call_id": model_call,
                "tool_alias": binding.definition.payload["tool_alias"],
                "settlement": "failed",
                "failure_kind": "user_action_required",
                "effect_certainty": "no_effect",
                "stage": "authorization",
                "recovery": "user_action_required",
                "diagnostic_code": diagnostic,
            }
        )
        transcript = self._custody.reject_before_move(proposal, observation=observation)
        return ToolInvocationResult(observation, None, transcript)

    def _pending_expiry(self, pending):
        if self._journal._now() >= pending.review.approval.payload["deadline"]:
            return "expired"
        if self._journal._monotonic_time() >= pending.deadline_monotonic:
            return "invalidated"
        return None

    def _require_pending(self, pending, *, phase, scope):
        from .pending_facts import pending_review_inputs

        with pending_review_inputs(self, pending, phase, scope) as sources:
            self._check_pending_sources(pending, phase=phase, scope=scope, sources=sources)

    def _check_pending_sources(self, pending, *, phase, scope, sources):
        binding, _, _, _ = self._require_history(pending, phase=phase, scope=scope)
        self._admission.require_current(
            scope,
            pending.review.approval,
            phase=phase,
            **({} if sources is None else {"_pending_sources": sources}),
        )
        require_remembered_consent(self, binding, pending.review.approval, phase=phase)
        try:
            rendering = self._render(
                binding,
                pending.arguments,
                pending.review.approval.payload["call_ordinal"],
                phase=phase,
            )
        except RemoteCatalogDiscoveryUnavailable:
            raise FunctionToolAdmissionError("tool_operation_review_stale") from None
        if (
            self._closed.is_set()
            or self._journal._now() >= pending.review.approval.payload["deadline"]
            or self._journal._monotonic_time() >= pending.deadline_monotonic
            or rendering != pending.review.rendering
            or _rendering_digest(pending.review.rendering)
            != pending.review.approval.payload["trusted_rendering_digest"]
        ):
            raise FunctionToolAdmissionError("tool_operation_review_stale")

    def _require_history(self, pending, *, phase=None, scope=None):
        binding, commitment, model_move, model_call = self._custody.require_proposal(
            pending.proposal,
            tool=pending.tool,
            arguments=pending.arguments,
        )
        value = pending.review.approval.payload
        ordinal = self._history(
            binding,
            model_move,
            model_call,
            pending.arguments,
            pending.result_limit_bytes,
            phase=phase,
            scope=scope,
        )
        if (
            value["call_ordinal"],
            value["canonical_request_digest"],
            value["saved_profile_tool_binding_digest"],
            value["source_model_move_id"],
            value["proposal_id"],
        ) != (ordinal, commitment, binding.digest, model_move, model_call):
            raise FunctionToolOperationApprovalUnavailable("tool_operation_proposal_changed")
        return binding, commitment, model_move, model_call

    def _history(
        self,
        binding,
        model_move,
        model_call,
        arguments,
        result_limit_bytes,
        *,
        phase=None,
        scope=None,
    ):
        self._journal._check()
        with self._snapshot(phase=phase, scope=scope) as current:
            return current.session.tool_invocations.available_call_ordinal(
                job_id=self._admission._job_id,
                run_id=self._journal._run_id,
                worker_generation=self._journal._worker_generation,
                source_model_move_id=model_move,
                proposal_id=model_call,
                binding_digest=binding.digest,
                limits=self._journal._limits,
                argument_bytes=len(canonical_json_bytes(arguments)),
                result_limit_bytes=result_limit_bytes,
            )

    @contextmanager
    def _snapshot(self, *, phase=None, scope=None):
        if phase is None and scope is not None:
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_binding_invalid")
        storage = self._journal._storage
        with storage.read("tool_approval_read") if phase is None else nullcontext(phase) as current:
            self._journal._require_storage(current, scope=scope)
            yield current
            self._journal._require_storage(current, scope=scope)

    def _read_approval(self, approval_id, *, phase=None):
        snapshot = self._snapshot
        if (
            phase is None
            and getattr(snapshot, "__self__", None) is self
            and getattr(snapshot, "__func__", None) is _APPROVAL_SNAPSHOT
        ):
            record = self._journal._committed_receipt(approval_id, approval=True)
            if record is not NotImplemented:
                return record
        with self._snapshot(phase=phase) as current:
            return current.session.tool_approvals.get_by_id(approval_id)

    def _resolve_presenter(self, *, for_review=False, preliminary=False):
        if self._remote is not None:
            try:
                return self._remote.require_current()
            except Exception:
                return None
        if self._presenter_origin == "local.cli":
            return (
                self._cli_session
                if current_thread() is self._thread and not self._closed.is_set()
                else None
            )
        if self._presenter_id is None:
            return None
        session = self._presenters.resolve_tool_operation_session(
            job_id=self._admission._job_id,
            presenter_session_id=self._presenter_id,
            for_review=for_review,
            preliminary=preliminary,
        )
        return self._checked_presenter(session)

    def _checked_presenter(self, session):
        if (
            session is None
            or session.host_generation_id != self._admission._binding.payload["host_generation_id"]
            or any(
                not authority_scope_resolves_to_home(
                    session.authority_scope,
                    app_home=remote._catalog._authority._home,
                )
                for remote in self._admission._remote_tools.values()
            )
        ):
            return None
        return session

    def _render(self, binding, arguments, ordinal, *, phase=None):
        text = render_operation_review(self, binding, arguments, ordinal, phase=phase)
        if len(text.encode("utf-8")) > MAX_TRUSTED_ARGUMENT_RENDERING_BYTES:
            raise FunctionToolOperationApprovalUnavailable("tool_operation_rendering_too_large")
        return text

    def _readback(self, expected):
        try:
            current = self._read_approval(expected.payload["approval_id"])
            if current != expected:
                raise ValueError
        except Exception:
            self._uncertain()
        self._last_acknowledged = current

    def _approved_consumed(self):
        expected = self._approved.review.approval
        try:
            current = self._read_approval(expected.payload["approval_id"])
            if current == expected:
                return False
            if current != expected.transition(
                "consumed",
                expected_revision=2,
                now=expected.payload["issued_at"],
            ):
                raise ValueError
        except Exception:
            self._uncertain()
        return True

    def _guard_admission(self, approval, operation):
        """Guard bounded journal work. The gateway runs outside this lock."""
        approved = self._approved
        if (
            self._closed.is_set()
            or current_thread() is not self._thread
            or self._busy
            or approved is None
            or approval != approved.review.approval
            or self._journal._monotonic_time() >= approved.deadline_monotonic
        ):
            raise FunctionToolAdmissionError("tool_operation_presenter_unavailable")

        def admitted():
            if self._closed.is_set() or self._approved is not approved:
                raise FunctionToolAdmissionError("tool_operation_presenter_unavailable")
            return operation()

        if self._remote is not None:
            return self._remote.run_while_current(admitted)
        if self._presenter_origin == "local.cli":
            with self._cli_lock:
                if (
                    self._resolve_presenter() != self._presenter
                    or self._journal._now() >= self._presenter.expires_at
                ):
                    raise FunctionToolAdmissionError("tool_operation_presenter_unavailable")
                return admitted()
        try:
            return self._presenters.run_while_tool_operation_session_active(
                job_id=self._admission._job_id,
                binding=self._presenter,
                operation=admitted,
            )
        except WebShellPresenterUnavailableError:
            raise FunctionToolAdmissionError("tool_operation_presenter_unavailable") from None

    def _uncertain(self):
        self._closed.set()
        raise FunctionToolOperationApprovalOutcomeUnknown(
            "tool_operation_approval_outcome_unknown"
        ) from None

    def _check(self):
        if self._closed.is_set() or self._busy or current_thread() is not self._thread:
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_unavailable")

    def close(self):
        self._closed.set()
        if self._remote is not None:
            self._remote.close()
        if self._presenter_origin == "local.cli":
            with self._cli_lock:
                self._cli_session = None
                if self._cli_interruption is not None:
                    self._cli_interruption.set()
        # A request thread may revoke authority immediately, but the Run thread
        # alone clears state that its in-flight admission still references.
        if current_thread() is self._thread:
            self._request_consents.clear()
            self._pending = self._approved = None
        if self._presenters is not None and self._presenter_id is not None:
            self._presenters.retire_tool_operation_session(
                job_id=self._admission._job_id,
                presenter_session_id=self._presenter_id,
            )

    def __repr__(self):
        return "<private tool operation approvals>"

    def __copy__(self):
        raise TypeError("tool_operation_approvals_are_identity_only")

    def __deepcopy__(self, memo):
        raise TypeError("tool_operation_approvals_are_identity_only")

    def __reduce_ex__(self, protocol):
        raise TypeError("tool_operation_approvals_are_nonserializable")


def _rendering_digest(rendering):
    return "sha256:" + hashlib.sha256(rendering.encode("utf-8")).hexdigest()


def _timestamp(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


_PENDING_FACTS_DISPATCH = tuple(
    (name, value)
    for name, value in vars(FunctionToolOperationApprovals).items()
    if callable(value) or isinstance(value, (property, staticmethod, classmethod))
)
_APPROVAL_SNAPSHOT = FunctionToolOperationApprovals._snapshot
