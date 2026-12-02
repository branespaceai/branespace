"""Live saved Profile and selected computer joined to one private consent packet.

Preparation uses existing paired Memory authority when selected. The initial
coordinator must still persist and consume approval, prove authority current,
and transfer the prepared custody before creating a worker or dispatching effects.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from threading import get_ident
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.construction.preparation import (
    PreparedFunctionToolConstruction,
    prepare_function_tool_construction,
)
from branespace.app.services.agents.runs.function_tools.preparation.delegation import (
    prepare_function_tool_delegations,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.bound_preparation import (
    _SequentialBoundMemoryPreparation,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.initial_owner import (
    SequentialBoundMemoryInitialOwner,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.composition import (
    _require_initial_composition,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    SequentialRunInitialChallengeShellReviewChanged,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.preparation import (
    _contextual_artifact_inputs,
)
from branespace.app.services.agents.tools.authority.execution_facts import (
    FunctionToolExecutionFacts,
    admit_function_tool_execution_facts,
    function_tool_profile_binding_payload,
)
from branespace.app.services.agents.tools.preparation.profile import (
    PreparedFunctionToolProfile,
)
from branespace.app.services.agents.tools.preparation.storage import profile_read_session
from branespace.app.services.computer_executions.approvals.shell_selection import (
    ConversationComputerPlan,
    ShellReviewRequired,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunInitiator,
    AgentRunRequest,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SEQUENTIAL_RUN_ACTOR_ID,
    SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
    SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
    SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS,
    SEQUENTIAL_RUN_COMMAND_NAME,
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunPrepareResult,
    build_sequential_run_prepare_result,
    generate_sequential_run_presenter_nonce,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicySnapshot,
    agent_run_policy_snapshot_from_value,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    computer_delegation_deadline,
)
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_WARNING_ID,
    function_tool_initial_schemas,
    function_tool_request_schema_id,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    function_tool_profile_accepts_artifacts,
)

_UNAVAILABLE = "function_tool_initial_consent_unavailable"

if TYPE_CHECKING:
    from branespace.app.services.agents.sessions.context.operation_workspace import (
        AgentSessionOperationWorkspace,
    )


class FunctionToolInitialConsentUnavailable(RuntimeError):
    """A content-free refusal, never an approval or a Run outcome."""


@dataclass(frozen=True, slots=True, repr=False)
class PreparedFunctionToolInitialConsent:
    profile: PreparedFunctionToolProfile = field(repr=False)
    computer: SequentialRunComputerResourcePreparation = field(repr=False)
    binding: SequentialAgentRunBinding = field(repr=False)
    prepare_result: SequentialRunPrepareResult = field(repr=False)
    computer_plan: AgentRunSequentialComputerPlan = field(repr=False)
    owner_thread: int
    operation_workspace: AgentSessionOperationWorkspace | None = field(default=None, repr=False)
    memory: _SequentialBoundMemoryPreparation | None = field(default=None, repr=False)
    memory_owner: SequentialBoundMemoryInitialOwner | None = field(default=None, repr=False)
    authority: SequentialAgentRunAuthorityScope | None = field(default=None, repr=False)
    artifact_inputs: tuple[Mapping[str, Any], ...] = field(default=(), repr=False)
    construction: PreparedFunctionToolConstruction | None = field(default=None, repr=False)
    execution_facts: FunctionToolExecutionFacts | None = field(default=None, repr=False)
    remote: object | None = field(default=None, repr=False)
    conversation_source: object | None = field(default=None, repr=False, compare=False)
    reviewed_conversation_shell: ConversationComputerPlan | None = field(
        default=None, repr=False, compare=False
    )

    @property
    def model_policy(self) -> AgentRunPolicySnapshot:
        return agent_run_policy_snapshot_from_value(
            self.prepare_result.plan.payload["agent_run_policy"]
        )

    def require_current(
        self,
        *,
        now: datetime | None = None,
        _storage_session=None,
        _transaction_scope=None,
        _readiness=None,
        _require_remote_credentials=False,
    ) -> None:
        try:
            if (
                _transaction_scope is not None or _require_remote_credentials
            ) and _storage_session is None:
                raise ValueError
            if _storage_session is None:
                from .initial_observation import require_consent_in_owned_read

                if require_consent_in_owned_read(self, now=now):
                    return
            shell = self.reviewed_conversation_shell
            if shell is not None and shell.review is not None:
                if _storage_session is None:
                    with profile_read_session(
                        self.profile.home, self.profile.agent.generation
                    ) as session:
                        shell.require_current(
                            session, prepared_plan=self.prepare_result.plan.payload
                        )
                else:
                    shell.require_current(
                        _storage_session,
                        prepared_plan=self.prepare_result.plan.payload,
                    )
            from .initial_observation import bind_initial_prompt_observations

            with bind_initial_prompt_observations(
                self.profile, self.conversation_source, _storage_session
            ):
                issued = _instant(now)
                plan = self.prepare_result.plan.payload
                agent_run_policy_snapshot_from_value(plan["agent_run_policy"])
                if self.construction is not None:
                    self.construction.require_current()
                    if self.construction.display != plan.get("response_construction"):
                        raise ValueError
                elif "response_construction" in plan:
                    raise ValueError
                if self.owner_thread != get_ident() or not (
                    plan["issued_at"] <= _timestamp(issued) < plan["challenge_expires_at"]
                ):
                    raise ValueError
                self.profile.require_binding_current(
                    self.binding,
                    computer=self.computer,
                    memory=self.memory,
                    **({} if _storage_session is None else {"storage_session": _storage_session}),
                    **(
                        {}
                        if _transaction_scope is None
                        else {"transaction_scope": _transaction_scope}
                    ),
                    **({} if _readiness is None else {"_readiness": _readiness}),
                    **(
                        {"_require_remote_credentials": True} if _require_remote_credentials else {}
                    ),
                )
                if self.execution_facts is not None and (
                    type(self.execution_facts) is not FunctionToolExecutionFacts
                    or canonical_json_bytes(self.binding.payload)
                    != self.execution_facts.binding_bytes
                ):
                    raise ValueError
                if (
                    self.profile.record.preset_id != plan["saved_profile_id"]
                    or self.profile.record.revision != plan["saved_profile_revision"]
                    or self.computer._challenge_token_for_currentness()
                    != self.prepare_result.challenge_packet.challenge_token.to_transport_value()
                ):
                    raise ValueError
                if self.computer_plan != _computer_plan(self.prepare_result):
                    raise ValueError
                delegations = prepare_function_tool_delegations(
                    self.profile,
                    self.prepare_result.challenge_packet.prepare_request.payload.get(
                        "function_tool_delegations", ()
                    ),
                )
                if delegations != plan.get("function_tool_delegations", ()):
                    raise ValueError
                if _contextual_artifact_inputs(
                    self.artifact_inputs
                ) != self.artifact_inputs or not (
                    function_tool_profile_accepts_artifacts(
                        self.binding.payload["execution_profile"], bool(self.artifact_inputs)
                    )
                ):
                    raise ValueError
                if self.binding.payload["memory_mode"] == "bound":
                    if type(self.memory_owner) is not SequentialBoundMemoryInitialOwner:
                        raise ValueError
                    self.memory_owner._exact_plans_for_consumption_fence(
                        prepare_result=self.prepare_result,
                        binding=self.binding,
                        authority_scope=self.authority,
                    )
                elif self.memory is not None or self.memory_owner is not None:
                    raise ValueError
                presenter = self.computer._web_presenter_context_for_operation_approval()
                remote = self.computer._remote_presenter_context_for_operation_approval()
                if remote is not self.remote or (remote is not None and presenter is not None):
                    raise ValueError
                if remote is not None:
                    remote.require_current()
                    if plan.get("remote_channel") != remote.context:
                        raise ValueError
                if plan["presenter_session_id"] != (
                    remote.session.presenter_session_id
                    if remote is not None
                    else None
                    if presenter is None
                    else presenter.session.presenter_session_id
                ):
                    raise ValueError
                _require_initial_composition(
                    authority_scope=f"app_home:{self.profile.home}",
                    prepare_result=self.prepare_result,
                    binding=self.binding,
                    computer_policy=self.computer.policy,
                    computer_limits=self.computer.limits,
                    expected_command_origin="remote.channel"
                    if remote is not None
                    else "local.cli"
                    if presenter is None
                    else "local.http",
                )
        except ShellReviewRequired:
            raise SequentialRunInitialChallengeShellReviewChanged from None
        except SequentialRunInitialChallengeShellReviewChanged:
            raise
        except Exception:
            raise FunctionToolInitialConsentUnavailable(_UNAVAILABLE) from None


def _require_current_in_writer(consent, *, storage, scope, provider, now):
    """Fresh consent validation stays in its existing serialized writer."""
    from .initial_observation import _consumption_provider

    transactions = storage.transactions
    if (
        scope is None
        or not callable(getattr(transactions, "phase_checkpoint", None))
        or not callable(getattr(transactions, "require_phase_unchanged", None))
        or _consumption_provider(consent) is not provider
    ):
        consent.require_current(now=now)
        return
    storage.require_participant_lifetime(scope)
    checkpoint = transactions.phase_checkpoint(scope)
    consent.require_current(now=now, _storage_session=storage, _transaction_scope=scope)
    if storage.transactions is not transactions or _consumption_provider(consent) is not provider:
        raise FunctionToolInitialConsentUnavailable(_UNAVAILABLE)
    storage.require_participant_lifetime(scope)
    transactions.require_phase_unchanged(scope, checkpoint)


def prepare_function_tool_initial_consent(**inputs) -> PreparedFunctionToolInitialConsent:
    """Prepare controlling-terminal consent; never substitute a Web presenter."""
    return _prepare_initial_consent(require_web_presenter=False, **inputs)


def prepare_function_tool_web_initial_consent(**inputs) -> PreparedFunctionToolInitialConsent:
    """Prepare Web consent from the actual host-owned computer presenter custody."""
    return _prepare_initial_consent(require_web_presenter=True, **inputs)


def prepare_function_tool_remote_initial_consent(**inputs):
    return _prepare_initial_consent(
        require_web_presenter=False, require_remote_presenter=True, **inputs
    )


def _prepare_initial_consent(**inputs):
    """One callback-free host preparation owns its policy and binding reads."""
    from .initial_observation import owned_initial_observation

    try:
        with owned_initial_observation(inputs) as (session, readiness, scope):
            return _prepare_initial_consent_in_storage(
                **inputs,
                _storage_session=session,
                _transaction_scope=scope,
                **({} if readiness is None else {"_readiness": readiness}),
            )
    except Exception:
        raise FunctionToolInitialConsentUnavailable(_UNAVAILABLE) from None


def _prepare_initial_consent_in_storage(
    *,
    require_web_presenter: bool,
    profile: PreparedFunctionToolProfile,
    computer: SequentialRunComputerResourcePreparation,
    request: Mapping[str, Any],
    computer_cwd: str,
    computer_predicates: Sequence[Mapping[str, Any]],
    now: datetime | None = None,
    operation_workspace: AgentSessionOperationWorkspace | None = None,
    memory: _SequentialBoundMemoryPreparation | None = None,
    artifact_inputs: tuple[Mapping[str, Any], ...] = (),
    function_tool_delegations=(),
    response_construction=None,
    require_remote_presenter=False,
    _storage_session=None,
    _transaction_scope=None,
    _readiness=None,
    _expected_unbound_turn=None,
    _conversation_source=None,
) -> PreparedFunctionToolInitialConsent:
    """The entrypoint selects a surface; actual computer custody must agree."""
    memory_owner = None
    try:
        if (
            type(profile) is not PreparedFunctionToolProfile
            or type(computer) is not SequentialRunComputerResourcePreparation
        ):
            raise ValueError
        presenter = computer._web_presenter_context_for_operation_approval()
        remote = computer._remote_presenter_context_for_operation_approval()
        if (
            (presenter is not None) != require_web_presenter
            or (remote is not None) != require_remote_presenter
            or require_remote_presenter
            and require_web_presenter
        ):
            raise ValueError
        if remote is not None:
            remote.require_current()
            if function_tool_delegations or response_construction is not None:
                raise ValueError
        origin = (
            "remote.channel"
            if remote is not None
            else "local.http"
            if require_web_presenter
            else "local.cli"
        )
        issued = _instant(now)
        if _storage_session is None:
            from .initial_observation import prepare_policy_binding

            model_policy, binding = prepare_policy_binding(
                profile,
                computer,
                memory,
                expected_turn=_expected_unbound_turn,
                conversation_source=_conversation_source,
            )
        else:
            model_policy = _storage_session.agent_run_policy.inspect()
            # The closed owner constructs detached candidates, then validates
            # their complete current authority once before releasing the result.
            binding = SequentialAgentRunBinding(
                function_tool_profile_binding_payload(
                    profile,
                    computer,
                    profile._binding_fields(computer, memory),
                )
            )
        value, policy = binding.payload, computer.policy.payload
        artifact_inputs = _contextual_artifact_inputs(artifact_inputs)
        if not function_tool_profile_accepts_artifacts(
            value["execution_profile"], bool(artifact_inputs)
        ):
            raise ValueError
        model = profile.agent.model.authority_scope.payload
        delegations = prepare_function_tool_delegations(profile, function_tool_delegations)
        construction = prepare_function_tool_construction(
            profile=profile,
            selection=response_construction,
            command_origin=origin,
        )
        schemas = function_tool_initial_schemas(
            delegated=bool(delegations),
            constructed=construction is not None,
            remote=remote is not None,
        )
        descriptor = computer._prepared_resource_for_currentness().mounted_resource.descriptor
        selected = {
            "saved_profile_id": profile.record.preset_id,
            "saved_profile_revision": profile.record.revision,
            "function_tool_binding_set_digest": value["function_tool_binding_set_digest"],
            **({} if remote is None else {"remote_channel": remote.context}),
        }
        prepare = SequentialRunPrepareRequest(
            {
                "schema_id": schemas["prepare_request"],
                "schema_version": 1,
                **selected,
                **{
                    key: value[key]
                    for key in (
                        "agent_provider_id",
                        "model_provider_id",
                        "model_id",
                        "memory_mode",
                        "memory_recall_provider_id",
                        "memory_observe_provider_id",
                        "memory_scope_id",
                    )
                },
                **{
                    f"{prefix}_{key}": getattr(profile.record.document, f"{prefix}_{key}")
                    for prefix in ("image_generation", "web_search")
                    for key in ("provider_id", "provider_plugin_id", "model_id")
                },
                "presenter_session_id": (
                    remote.session.presenter_session_id
                    if remote is not None
                    else None
                    if presenter is None
                    else presenter.session.presenter_session_id
                ),
                "resource_reference": value["computer_binding"]["resource_reference"],
                "computer_cwd": computer_cwd,
                "computer_predicates": computer_predicates,
                "computer_allowance": policy["computer_allowance"],
                "delegation_lifetime_seconds": policy["delegation_lifetime_seconds"],
                "request": request,
                **({"function_tool_delegations": function_tool_delegations} if delegations else {}),
                **(
                    {"response_construction": construction.selection.payload}
                    if construction is not None
                    else {}
                ),
            }
        )
        packet = new_sequential_run_challenge_packet(
            challenge_id=str(uuid4()),
            safe_computer_resource_descriptor=descriptor,
            prepare_request=prepare,
            challenge_token=SequentialRunChallengeToken.from_transport_value(
                computer._challenge_token_for_currentness()
            ),
        )
        plan = SequentialRunDisplayedPlan(
            {
                "schema_id": schemas["plan"],
                "schema_version": 1,
                **selected,
                **{
                    key: value[key]
                    for key in (
                        "execution_profile",
                        "host_generation_id",
                        "agent_provider_id",
                        "agent_provider_plugin_id",
                        "agent_runtime_artifact_revision",
                        "model_provider_id",
                        "model_provider_plugin_id",
                        "model_id",
                        "memory_mode",
                        "memory_plugin_id",
                        "memory_recall_provider_id",
                        "memory_observe_provider_id",
                        "memory_scope_id",
                        "function_tool_bindings",
                        "computer_output_flow_id",
                    )
                },
                **{
                    key: prepare.payload[key]
                    for key in (
                        "resource_reference",
                        "computer_cwd",
                        "computer_predicates",
                        "computer_allowance",
                        "delegation_lifetime_seconds",
                        "presenter_session_id",
                        "request",
                    )
                },
                **{key: policy[key] for key in ("presenter_id", "approval_method", "warning_id")},
                **{
                    key: value["computer_binding"][key]
                    for key in ("resource_descriptor_digest", "principal_class")
                },
                "challenge_id": packet.challenge_id,
                "invocation_id": str(uuid4()),
                "command_name": SEQUENTIAL_RUN_COMMAND_NAME,
                "command_origin": origin,
                "actor_id": SEQUENTIAL_RUN_ACTOR_ID if remote is None else remote.route.actor_id,
                "authority_scope": f"app_home:{profile.home}",
                "presenter_nonce": generate_sequential_run_presenter_nonce(),
                "agent_worker_trust_class": SEQUENTIAL_RUN_AGENT_WORKER_TRUST_CLASS,
                "agent_worker_containment": SEQUENTIAL_RUN_AGENT_WORKER_CONTAINMENT,
                "model_provider_class": model["provider"]["provider_class"],
                "model_data_egress_class": model["data_egress"]["class"],
                "concurrency": 1,
                "agent_binding_digest": binding.digest,
                "computer_binding_digest": binding.computer_binding_digest,
                "policy_digest": computer.policy.digest,
                "limits_digest": computer.limits.digest,
                "issued_at": _timestamp(issued),
                "challenge_expires_at": _timestamp(
                    issued + timedelta(seconds=SEQUENTIAL_RUN_CHALLENGE_LIFETIME_SECONDS)
                ),
                "request_schema_id": function_tool_request_schema_id(value["execution_profile"]),
                "function_tool_warning_id": FUNCTION_TOOL_WARNING_ID,
                "agent_run_policy": model_policy.value(),
                **(
                    {"response_construction": construction.display}
                    if construction is not None
                    else {}
                ),
                **(
                    {
                        "function_tool_delegations": delegations,
                        "function_tool_delegation_deadline": _timestamp(
                            computer_delegation_deadline(
                                issued, policy["delegation_lifetime_seconds"]
                            )
                        ),
                    }
                    if delegations
                    else {}
                ),
            }
        )
        prepare_result = build_sequential_run_prepare_result(packet, plan)
        origin = plan.payload["command_origin"]
        authority = sequential_agent_run_authority_scope(
            initiator=AgentRunInitiator.for_local_operator(command_origin=origin)
            if remote is None
            else remote.initiator,
            binding=binding,
            plan_commitment=prepare_result.plan_commitment,
        )
        if memory is not None:
            memory_owner = memory.finalize_initial_owner(
                app_home=profile.home,
                source_roots=profile.source_roots,
                mounted_runtime=profile.mounted_runtime,
                binding=binding,
                authority_scope=authority,
                prepare_result=prepare_result,
                request=AgentRunRequest.from_sequential_payload(request),
                command_origin=origin,
                remote=remote,
                expected_turn=_expected_unbound_turn,
            )
        result = PreparedFunctionToolInitialConsent(
            profile,
            computer,
            binding,
            prepare_result,
            _computer_plan(prepare_result),
            get_ident(),
            operation_workspace,
            memory,
            memory_owner,
            authority,
            artifact_inputs,
            construction,
            execution_facts=admit_function_tool_execution_facts(
                binding, memory_evidence=None if memory is None else memory.disclosure_evidence()
            ),
            remote=remote,
            conversation_source=_conversation_source,
        )
        if _expected_unbound_turn is None:
            result.require_current(
                now=issued,
                **({} if _storage_session is None else {"_storage_session": _storage_session}),
                **({} if _readiness is None else {"_readiness": _readiness}),
            )
        else:
            from .initial_observation import require_consent_for_turn

            require_consent_for_turn(
                result,
                expected=_expected_unbound_turn,
                now=issued,
                storage_session=_storage_session,
                transaction_scope=_transaction_scope,
            )
        return result
    except Exception:
        if memory_owner is not None:
            memory_owner.revoke()
        raise FunctionToolInitialConsentUnavailable(_UNAVAILABLE) from None


def _instant(value: datetime | None) -> datetime:
    value = datetime.now(UTC) if value is None else value
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise ValueError
    return value.astimezone(UTC).replace(microsecond=0)


def _timestamp(value: datetime) -> str:
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def _computer_plan(prepare_result: SequentialRunPrepareResult) -> AgentRunSequentialComputerPlan:
    plan = prepare_result.plan.payload
    issued = datetime.fromisoformat(plan["issued_at"])
    return AgentRunSequentialComputerPlan(
        {
            "schema_id": "agent.run.sequential.computer_plan.v1",
            "schema_version": 1,
            "role_alias": "computer",
            "safe_resource_descriptor": prepare_result.challenge_packet.safe_computer_resource_descriptor.payload,
            "approved_cwd": plan["computer_cwd"],
            "approved_predicates": plan["computer_predicates"],
            "allowance_total": plan["computer_allowance"],
            "delegation_expires_at": _timestamp(
                computer_delegation_deadline(issued, plan["delegation_lifetime_seconds"])
            ),
            "principal_class": plan["principal_class"],
            "computer_output_flow_id": plan["computer_output_flow_id"],
            "mediated_callbacks_only": True,
            "agent_worker_containment": "none",
        }
    )


# Code identities only; no captured permission or currentness outcome.
_INITIAL_PREPARATION_DISPATCH = tuple(
    (name, value)
    for name, value in PreparedFunctionToolInitialConsent.__dict__.items()
    if name not in ("__dict__", "__weakref__")
)

_INITIAL_READERS = tuple(
    (name, globals()[name])
    for name in (
        "prepare_function_tool_delegations",
        "prepare_function_tool_construction",
        "_contextual_artifact_inputs",
        "function_tool_profile_binding_payload",
        "admit_function_tool_execution_facts",
        "_require_initial_composition",
        "build_sequential_run_prepare_result",
        "generate_sequential_run_presenter_nonce",
        "new_sequential_run_challenge_packet",
        "function_tool_initial_schemas",
        "function_tool_request_schema_id",
        "function_tool_profile_accepts_artifacts",
        "sequential_agent_run_authority_scope",
        "_instant",
        "_timestamp",
        "_computer_plan",
    )
)
