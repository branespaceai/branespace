"""Run-bound MCP review in private custody, with durable consent metadata.

The trusted host authors the entire rendering. A Web decision requires the
separate Job/page presenter key and an acknowledged canonical approval CAS.
This Run-thread owner neither dispatches a tool nor turns uncertain persistence into a
failure observation. CLI decisions require the controlling terminal; they never
accept an approval Boolean from the caller. Credential-bearing lanes are separate.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field, replace
from datetime import timedelta
from threading import Event, RLock, Timer, current_thread
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.http.owner.authority_scope import (
    authority_scope_resolves_to_home,
)
from branespace.app.services.agents.tools.authority.admission import (
    FunctionToolAdmissionError,
    FunctionToolRunAdmission,
)
from branespace.app.services.agents.tools.authority.remembered_consent import (
    find_remembered_consent,
    publish_remembered_consent,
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
from branespace.data_layer.sqlite.agents.delegations.tool_operation_approvals import (
    SQLiteToolOperationApprovalStore,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.approvals import (
    TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID,
    TOOL_OPERATION_APPROVAL_SCHEMA_ID,
    TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID,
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
    ):
        cli = _cli_guard is _CLI_GUARD and presenters is None and presenter_session_id is None
        if (
            type(admission) is not FunctionToolRunAdmission
            or type(journal) is not FunctionToolInvocationJournal
            or type(custody) is not RunToolCustody
            or not (
                cli or _cli_guard is None and type(presenters) is InMemoryWebShellPresenterRegistry
            )
            or (read_typed_review is None)
            != (
                not any(
                    item.payload["source_class"] == "typed_capability"
                    for item in admission._bindings.bindings
                )
            )
            or read_typed_review is not None
            and not callable(read_typed_review)
            or admission._requirements is None
            or journal._require_current != admission.require_current
            or journal._transactions is not admission._transactions
            or journal._store._connection is not admission._connection
            or journal._bindings != admission._bindings
            or journal._operation_approvals is not None
            or (journal._run_id, journal._worker_generation, journal._model_scope)
            != (admission._run_id, admission._worker_generation, admission.model_scope)
        ):
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_binding_invalid")
        custody.require_run_binding(
            run_id=admission._run_id,
            worker_generation=admission._worker_generation,
            bindings=admission._bindings,
            model_scope=admission.model_scope,
        )
        self._admission, self._journal, self._custody = admission, journal, custody
        self._read_typed_review = read_typed_review
        self._remember_context = None if remember_context is None else dict(remember_context)
        if self._remember_context is not None:
            from branespace.kernel.domain.agents.presets.composition_presets import (
                validate_preset_id,
            )

            if set(self._remember_context) != {"profile_id", "conversation_id"}:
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
        self._presenter_origin = "local.cli" if cli else "local.http"
        if cli:
            self._presenter_id = self._cli_session.presenter_session_id
        self._store = SQLiteToolOperationApprovalStore(
            admission._connection,
            transactions=admission._transactions,
        )
        self._delegations = {} if delegations is None else dict(delegations)
        expected_delegations = {
            item.digest
            for item in admission._bindings.bindings
            if item.payload["effective_policy"]["operation_approval_class"] == "run_delegated"
        }
        if set(self._delegations) != expected_delegations:
            raise FunctionToolOperationApprovalUnavailable("tool_delegation_inventory_invalid")
        for digest, publication in self._delegations.items():
            if (
                type(publication) is not ToolDelegationPublication
                or publication.payload["run_id"] != admission._run_id
                or publication.payload["agent_binding_digest"] != admission._binding.digest
                or publication.allowance.payload["saved_profile_tool_binding_digest"] != digest
                or self._store._delegations.get(publication.payload["allowance_id"]) != publication
            ):
                raise FunctionToolOperationApprovalUnavailable("tool_delegation_inventory_invalid")
        self._thread, self._closed, self._busy = current_thread(), Event(), False
        self._pending: _Pending | None = None
        self._approved = None
        self._last_acknowledged = None
        self._presenter_attached = False
        self._presenter = self._resolve_presenter()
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
            ordinal = self._history(binding, model_move, model_call, arguments, result_limit_bytes)
            self._approved = None
            if self._presenter is None or self._resolve_presenter() != self._presenter:
                return self._refuse(proposal, binding, model_call, "presenter_unavailable")
            journal = self._journal
            started = journal._monotonic_time()
            now = tool_timestamp(journal._now())
            delegated = self._delegations.get(binding.digest)
            remembered = find_remembered_consent(self, binding)
            derived = delegated is not None or remembered is not None
            if delegated is not None:
                try:
                    self._store._delegations.request_ordinal(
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
            remote = self._admission._remote_tools.get(binding.digest)
            try:
                observation = None if remote is None else remote._binding_observation()
                rendering = self._render(binding, arguments, ordinal)
            except RemoteCatalogDiscoveryUnavailable:
                self._history(binding, model_move, model_call, arguments, result_limit_bytes)
                return self._refuse(proposal, binding, model_call, "catalog_stale")
            remaining = min(
                MAX_OPERATION_APPROVAL_SECONDS,
                int(journal._run_deadline_monotonic - started),
                MAX_OPERATION_APPROVAL_SECONDS
                if observation is None
                else int((observation.cutoff_ns - time.monotonic_ns()) / 1_000_000_000),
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
                    "schema_id": TOOL_REMEMBERED_OPERATION_APPROVAL_SCHEMA_ID
                    if remembered is not None
                    else TOOL_DELEGATED_OPERATION_APPROVAL_SCHEMA_ID
                    if delegated is not None
                    else TOOL_OPERATION_APPROVAL_SCHEMA_ID,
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
                    ("conversation", "profile")
                    if remote is not None and self._remember_context is not None
                    else (),
                ),
                proposal,
                tool,
                arguments,
                result_limit_bytes,
                started + (deadline - now).total_seconds(),
            )
            attempted = False
            try:
                with self._admission._transactions.transaction() as scope:
                    self._require_pending(pending, scope=scope)
                    attempted = True
                    create = (
                        self._store.create_prepared
                        if not derived
                        else self._store.create_delegated_approved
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
        pending = self._pending
        approval = pending.review.approval
        self._readback(approval)
        if self._resolve_presenter() != self._presenter:
            return self._terminate("invalidated", "presenter_unavailable")
        now = self._journal._now()
        if now >= approval.payload["deadline"]:
            return self._terminate("expired", "approval_expired")
        if self._journal._monotonic_time() >= pending.deadline_monotonic:
            return self._terminate("invalidated", "approval_expired")
        try:
            with self._admission._transactions.transaction() as scope:
                self._require_pending(pending, scope=scope)
        except FunctionToolAdmissionError:
            return self._terminate("invalidated", "binding_drifted")
        return pending.review

    def decide(self, proof: ToolOperationPresenterProof):
        """Return approved metadata or an acknowledged no-Move refusal."""
        self._check()
        if (
            self._pending is None
            or type(proof) is not ToolOperationPresenterProof
            or self._presenter_origin != "local.http"
        ):
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_unavailable")
        self._busy = True
        try:
            current = self._refresh()
            if type(current) is ToolInvocationResult:
                return current
            try:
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
            except WebShellPresenterProofRejectedError:
                # A malformed proof is not denial. Keep the exact challenge pending.
                raise
            except FunctionToolAdmissionError:
                return self._terminate("invalidated", "binding_drifted")
            return self._acknowledge_decision(decided)
        finally:
            self._busy = False

    def decide_from_controlling_terminal(self):
        """Read exact human consent locally, then recheck and CAS this proposal."""
        from branespace.app.runtime.computer.execution_terminal import (
            ComputerExecutionControllingTerminalInputError,
            ComputerExecutionControllingTerminalInterruptedError,
            ComputerExecutionControllingTerminalUnavailableError,
        )
        from branespace.app.services.agents.runs.function_tools.execution.cli_presenter import (
            _confirm_exact_cli_review,
        )

        self._check()
        if self._pending is None or self._presenter_origin != "local.cli":
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_unavailable")
        self._busy = True
        try:
            current = self._refresh()
            if type(current) is ToolInvocationResult:
                return current
            with self._cli_lock:
                if self._closed.is_set():
                    raise FunctionToolOperationApprovalUnavailable(
                        "tool_operation_review_unavailable"
                    )
                interrupted = self._cli_interruption = Event()
            expiry = Timer(
                max(0.0, self._pending.deadline_monotonic - self._journal._monotonic_time()),
                interrupted.set,
            )
            expiry.daemon = True
            expiry.start()
            try:
                approved = _confirm_exact_cli_review(current, interruption_event=interrupted)
            except (
                ComputerExecutionControllingTerminalInputError,
                ComputerExecutionControllingTerminalInterruptedError,
                ComputerExecutionControllingTerminalUnavailableError,
            ):
                current = self._refresh()
                if type(current) is ToolInvocationResult:
                    return current
                return self._terminate("invalidated", "presenter_unavailable")
            finally:
                expiry.cancel()
                with self._cli_lock:
                    self._cli_interruption = None
            if type(approved) is not bool and approved not in (
                "once",
                "conversation",
                "profile",
                "deny",
            ):
                return self._terminate("invalidated", "presenter_unavailable")
            current = self._refresh()
            if type(current) is ToolInvocationResult:
                return current
            now = self._journal._now()
            replacement = current.approval.transition(
                "denied" if approved is False or approved == "deny" else "approved",
                expected_revision=current.approval.payload["revision"],
                now=now,
            )
            try:
                decided = self._decide_cas(
                    current.approval,
                    replacement,
                    now,
                    remember_scope=approved if approved in ("conversation", "profile") else "once",
                )
            except FunctionToolAdmissionError:
                return self._terminate("invalidated", "binding_drifted")
            return self._acknowledge_decision(decided)
        finally:
            self._busy = False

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

    def _decide_cas(self, expected, replacement, timestamp, *, remember_scope="once"):
        # The presenter verified this exact request. No presenter call or
        # dispatch is allowed inside the following transaction.
        pending = self._pending
        if pending is None or expected != pending.review.approval:
            raise FunctionToolOperationApprovalUnavailable("tool_operation_review_changed")
        attempted = False
        try:
            with self._admission._transactions.transaction() as scope:
                self._require_pending(pending, scope=scope)
                attempted = True
                result = self._store.compare_and_set(
                    scope=scope,
                    expected=expected,
                    replacement=replacement,
                    transitioned_at=timestamp,
                )
                if result != replacement:
                    raise ValueError
                remembered = publish_remembered_consent(
                    self,
                    pending,
                    replacement,
                    choice=remember_scope,
                    scope=scope,
                    timestamp=timestamp,
                )
        except Exception:
            if attempted:
                self._uncertain()
            raise
        self._readback(replacement)
        if (
            remembered is not None
            and self._store._remembered.get(remembered.payload["consent_id"]) != remembered
        ):
            self._uncertain()
        return replacement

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
            with self._admission._transactions.transaction() as scope:
                self._require_history(pending)
                attempted = True
                if (
                    self._store.compare_and_set(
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

    def _require_pending(self, pending, *, scope):
        binding, _, _, _ = self._require_history(pending)
        self._admission.require_current(scope, pending.review.approval)
        require_remembered_consent(self, binding, pending.review.approval)
        try:
            rendering = self._render(
                binding, pending.arguments, pending.review.approval.payload["call_ordinal"]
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

    def _require_history(self, pending):
        binding, commitment, model_move, model_call = self._custody.require_proposal(
            pending.proposal,
            tool=pending.tool,
            arguments=pending.arguments,
        )
        value = pending.review.approval.payload
        ordinal = self._history(
            binding, model_move, model_call, pending.arguments, pending.result_limit_bytes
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

    def _history(self, binding, model_move, model_call, arguments, result_limit_bytes):
        self._journal._check()
        return self._journal._store.available_call_ordinal(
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

    def _resolve_presenter(self):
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
        )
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

    def _render(self, binding, arguments, ordinal):
        remote = self._admission._remote_tools.get(binding.digest)
        if remote is None:
            endpoint, arguments = self._read_typed_review(binding, arguments)
        else:
            observation = remote._binding_observation()
            endpoint = observation.selection.endpoint_projection.payload["endpoint"]
        model = self._admission.model_scope.payload
        # Only host-authored labels; remote identifiers and every argument are
        # quoted literal JSON, including controls, bidi marks and markup.
        text = "\n".join(
            (
                "Approve one external tool call"
                if remote is not None
                else "Approve one typed read",
                "Job: " + self._admission._job_id,
                "Run: " + self._journal._run_id,
                "Call: " + str(ordinal),
                "Tool: "
                + _quoted(
                    binding.payload["remote_tool_id"]
                    if remote is not None
                    else binding.payload["capability_name"]
                ),
                "Source: " + _quoted(binding.payload["source_id"]),
                *(
                    (
                        "Profile: " + _quoted(self._remember_context["profile_id"]),
                        "Conversation: " + _quoted(self._remember_context["conversation_id"]),
                        "Allow once approves only this request. Allow for this conversation or "
                        "Remember for this Profile also permits future arguments to this exact "
                        "MCP tool and connection until revoked.",
                        "Remembered consent requires fresh approval when the tool, connection, "
                        "authorization, provider, policy or model recipient changes.",
                    )
                    if remote is not None and self._remember_context is not None
                    else ()
                ),
                "Destination: " + _quoted(endpoint),
                "Client provider: " + _quoted(binding.payload["provider_plugin_id"]),
                *(
                    (
                        "This exact recipient receives the connection's bearer credential. "
                        "It must be trusted not to reflect or disclose that credential.",
                        "Fixed response scans do not guarantee credential confidentiality. "
                        "Returned content may contain prompt injection.",
                    )
                    if binding.payload["authentication_class"] in {"static_bearer", "oauth_bearer"}
                    else ()
                ),
                "This MCP tool has unclassified external effects. Approval permits this exact request."
                if remote is not None
                else "This typed tool is read-only. Approval permits this exact request.",
                "Data egress: " + _quoted(binding.payload["effective_policy"]["data_egress_floor"]),
                "All arguments below will be sent to the displayed destination.",
                "Returned tool data may be disclosed to model "
                + _quoted(model["model"]["model_id"])
                + " through "
                + _quoted(model["provider"]["provider_plugin_id"])
                + ".",
                "Treat returned tool data as untrusted content.",
                "Arguments (complete JSON):",
                _quoted(arguments),
            )
        )
        if len(text.encode("utf-8")) > MAX_TRUSTED_ARGUMENT_RENDERING_BYTES:
            raise FunctionToolOperationApprovalUnavailable("tool_operation_rendering_too_large")
        return text

    def _readback(self, expected):
        try:
            current = self._store.get_by_id(expected.payload["approval_id"])
            if current != expected:
                raise ValueError
        except Exception:
            self._uncertain()
        self._last_acknowledged = current

    def _approved_consumed(self):
        expected = self._approved.review.approval
        try:
            current = self._store.get_by_id(expected.payload["approval_id"])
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
        if self._presenter_origin == "local.cli":
            with self._cli_lock:
                self._cli_session = None
                if self._cli_interruption is not None:
                    self._cli_interruption.set()
        # A request thread may revoke authority immediately, but the Run thread
        # alone clears state that its in-flight admission still references.
        if current_thread() is self._thread:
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


def _quoted(value):
    return (
        json.dumps(
            json.loads(canonical_json_bytes(value)),
            ensure_ascii=True,
            sort_keys=True,
            separators=(",", ":"),
        )
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )


def _rendering_digest(rendering):
    return "sha256:" + hashlib.sha256(rendering.encode("utf-8")).hexdigest()


def _timestamp(value):
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")
