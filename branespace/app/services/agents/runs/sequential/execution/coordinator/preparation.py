"""Private one-use execution preparation for the ADR-123 sequential spine.

The shared validator is reachable only through the consumed-live production
seam and one repository-test fixture seam.  Neither is a public execution
entrypoint.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Lock, get_ident
from typing import Any, NoReturn
from uuid import uuid4

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.agent_worker.semantic_protocol import (
    AgentRunSequentialWorkerSemanticInput,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerBootstrapSession,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.resource_profile import (
    SequentialRunComputerResourcePreparation,
    sequential_run_computer_resource_matches_profile,
)
from branespace.app.services.agents.runs.sequential.callbacks.model.contracts import (
    SequentialBoundModelEffectCustody,
)
from branespace.app.services.agents.runs.sequential.callbacks.native.preparation import (
    PreparedSequentialNativeTool,
)
from branespace.app.services.agents.runs.sequential.construction.production.thread_guard import (
    _open_sequential_response_construction_production_lock,
    _open_sequential_response_construction_production_thread_guard,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    _mint_sequential_fixture_computer_currentness_from_prepared_resource,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.currentness import (
    SequentialAgentExecutionCurrentnessCustody,
    capture_sequential_agent_execution_currentness_custody,
)
from branespace.app.services.agents.runs.sequential.memory.execution.callback_adr121 import (
    SequentialADR121MemoryRecallOwner,
)
from branespace.app.services.agents.runs.sequential.memory.execution.observation_adapter import (
    SequentialADR121MemoryObserveOwner,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.currentness import (
    SequentialADR121MemoryPairCurrentness,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    InitializedSequentialAgentSessionClaim,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeOperationScope,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunRequest
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    agent_run_sequential_execution_profile_supports_native_tools,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialComputerPlan,
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible

_PREPARATION_GUARD = object()
_PRODUCTION_COMPOSITION_GUARD = object()
_FIXTURE_COMPOSITION_GUARD = object()
_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_GUARD = object()
_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE = (
    "selected v2 prepared execution handoff is unavailable."
)


@dataclass(frozen=True, slots=True, repr=False)
class _SequentialPreparedExecution:
    app_home: Path
    plugin_source_roots: tuple[Path, ...]
    mounted_runtime: MountedPluginRuntime = field(repr=False)
    runtime_scope: PluginRuntimeOperationScope = field(repr=False)
    session: InitializedSequentialAgentSessionClaim = field(repr=False)
    worker: AgentRunSequentialWorkerBootstrapSession = field(repr=False)
    semantic_input: AgentRunSequentialWorkerSemanticInput = field(repr=False)
    original_input: tuple[str, ...] = field(repr=False)
    model: SequentialBoundModelEffectCustody = field(repr=False)
    image_generation: PreparedSequentialNativeTool | None = field(repr=False)
    web_search: PreparedSequentialNativeTool | None = field(repr=False)
    computer_plan: AgentRunSequentialComputerPlan = field(repr=False)
    computer: SequentialRunComputerResourcePreparation = field(repr=False)
    computer_process_gates: ComputerExecutionProcessGates = field(repr=False)
    currentness: SequentialAgentExecutionCurrentnessCustody = field(repr=False)
    memory_currentness: SequentialADR121MemoryPairCurrentness | None = field(
        default=None,
        repr=False,
    )
    memory_recall_owner: SequentialADR121MemoryRecallOwner | None = field(
        default=None,
        repr=False,
    )
    memory_recall_revalidate: Callable[[], str | None] | None = field(
        default=None,
        repr=False,
    )
    memory_observe_owner: SequentialADR121MemoryObserveOwner | None = field(
        default=None,
        repr=False,
    )


class _SequentialAgentRunExecutionResponseConstructionHandoff:
    """Caller-retained destination for one exact prepared ADR-123 custody."""

    __slots__ = ("_custody", "_lock", "_state", "_thread_guard")
    __hash__ = None

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_GUARD:
            raise TypeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)
        self._thread_guard = _open_sequential_response_construction_production_thread_guard()
        self._lock = _open_sequential_response_construction_production_lock(
            thread_guard=self._thread_guard,
            reentrant=False,
        )
        self._custody = None
        self._state = "new"

    def _bind(self) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            if self._state == "new":
                self._state = "bound"
                return
            if self._state != "bound":
                raise RuntimeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)

    def _deposit_from_constructor(self, custody: _SequentialAgentRunExecutionCustody) -> None:
        if type(custody) is not _SequentialAgentRunExecutionCustody:
            raise TypeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._custody
            if self._state == "bound" and publication is None:
                self._custody = (custody, "deposited")
                return
            if (
                self._state != "bound"
                or type(publication) is not tuple
                or len(publication) != 2
                or publication[0] is not custody
                or publication[1] not in {"deposited", "published", "claimed"}
            ):
                raise RuntimeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)

    def _publish(self) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._custody
            if (
                self._state != "bound"
                or type(publication) is not tuple
                or len(publication) != 2
                or publication[1] not in {"deposited", "published", "claimed"}
            ):
                raise RuntimeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)
            if publication[1] == "deposited":
                self._custody = (publication[0], "published")

    def _recover_publication(self) -> bool:
        try:
            self._require_thread()
            with self._lock:
                self._require_thread()
                publication = self._custody
                if (
                    self._state != "bound"
                    or type(publication) is not tuple
                    or len(publication) != 2
                    or publication[1] not in {"deposited", "published", "claimed"}
                ):
                    return False
            self._publish()
            return True
        except BaseException:
            return False

    def _claim(self) -> _SequentialAgentRunExecutionCustody:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._custody
            if (
                self._state != "bound"
                or type(publication) is not tuple
                or len(publication) != 2
                or publication[1] not in {"published", "claimed"}
                or type(publication[0]) is not _SequentialAgentRunExecutionCustody
            ):
                raise RuntimeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)
            self._custody = (publication[0], "claimed")
            return publication[0]

    def _acknowledge(self, custody: _SequentialAgentRunExecutionCustody) -> None:
        self._require_thread()
        with self._lock:
            self._require_thread()
            publication = self._custody
            if (
                type(publication) is tuple
                and len(publication) == 2
                and publication[1] == "acknowledged"
                and publication[0] is custody._response_construction_handoff_seal
            ):
                return
            if (
                self._state != "bound"
                or type(publication) is not tuple
                or len(publication) != 2
                or publication[1] != "claimed"
                or custody is not publication[0]
            ):
                raise RuntimeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)
            self._custody = (custody._response_construction_handoff_seal, "acknowledged")

    def _require_thread(self) -> None:
        self._thread_guard.require_current()

    def __copy__(self) -> NoReturn:
        raise TypeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<selected v2 prepared execution handoff material=redacted>"


class _SequentialAgentRunExecutionCustody:
    """Thread-affine, nonserializable, one-use execution custody."""

    __slots__ = (
        "_claimed",
        "_lock",
        "_owner_thread_id",
        "_prepared",
        "_response_construction_cleanup_delegate",
        "_response_construction_handoff_seal",
        "_response_construction_thread_guard",
    )

    def __init__(
        self,
        *,
        prepared: _SequentialPreparedExecution,
        _guard: object,
        _response_construction_destination: (
            _SequentialAgentRunExecutionResponseConstructionHandoff | None
        ) = None,
    ) -> None:
        if _guard is not _PREPARATION_GUARD:
            raise TypeError("sequential execution custody must be host-minted.")
        self._prepared = prepared
        self._owner_thread_id = get_ident()
        self._lock = Lock()
        self._claimed = False
        self._response_construction_cleanup_delegate = None
        self._response_construction_handoff_seal = object()
        self._response_construction_thread_guard = (
            _open_sequential_response_construction_production_thread_guard()
        )
        if _response_construction_destination is not None:
            if (
                type(_response_construction_destination)
                is not _SequentialAgentRunExecutionResponseConstructionHandoff
            ):
                raise TypeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)
            _response_construction_destination._deposit_from_constructor(self)

    def _claim_execution(self) -> _SequentialPreparedExecution:
        with self._lock:
            if get_ident() != self._owner_thread_id:
                raise RuntimeError("sequential execution custody belongs to another thread.")
            if self._claimed:
                raise RuntimeError("sequential execution custody was already claimed.")
            self._claimed = True
            return self._prepared

    def __repr__(self) -> str:
        return "<sequential agent execution custody>"

    def __copy__(self) -> NoReturn:
        raise TypeError("sequential execution custody is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("sequential execution custody is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential execution custody is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("sequential execution custody is nonserializable.")


def _mint_sequential_agent_run_execution_from_validated_composition(
    *,
    _guard: object,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    runtime_scope: PluginRuntimeOperationScope,
    initialized_session: InitializedSequentialAgentSessionClaim,
    worker: AgentRunSequentialWorkerBootstrapSession,
    request: AgentRunRequest,
    original_input: tuple[str, ...],
    worker_settings: AgentRunSequentialWorkerSettings,
    computer_plan: AgentRunSequentialComputerPlan,
    worker_recipe: AgentRunSequentialWorkerLaunchRecipe,
    computer: SequentialRunComputerResourcePreparation,
    computer_process_gates: ComputerExecutionProcessGates,
    model: SequentialBoundModelEffectCustody,
    image_generation: PreparedSequentialNativeTool | None = None,
    web_search: PreparedSequentialNativeTool | None = None,
    memory_currentness: SequentialADR121MemoryPairCurrentness | None = None,
    memory_recall_owner: SequentialADR121MemoryRecallOwner | None = None,
    memory_recall_revalidate: Callable[[], str | None] | None = None,
    memory_observe_owner: SequentialADR121MemoryObserveOwner | None = None,
    prebuilt_semantic_input: AgentRunSequentialWorkerSemanticInput | None = None,
    _response_construction_destination: (
        _SequentialAgentRunExecutionResponseConstructionHandoff | None
    ) = None,
) -> _SequentialAgentRunExecutionCustody | None:
    """Validate and mint one exact guarded live or repository-fixture custody."""

    try:
        if _guard not in {
            _PRODUCTION_COMPOSITION_GUARD,
            _FIXTURE_COMPOSITION_GUARD,
        }:
            raise ValueError
        home = resolve_home(app_home)
        roots = _canonical_source_roots(plugin_source_roots)
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or type(runtime_scope) is not PluginRuntimeOperationScope
            or not runtime_scope.active
            or type(initialized_session) is not InitializedSequentialAgentSessionClaim
            or type(worker) is not AgentRunSequentialWorkerBootstrapSession
            or not worker.is_ready
            or type(request) is not AgentRunRequest
            or type(original_input) is not tuple
            or request.text_goals != original_input
            or type(worker_settings) is not AgentRunSequentialWorkerSettings
            or type(computer_plan) is not AgentRunSequentialComputerPlan
            or type(worker_recipe) is not AgentRunSequentialWorkerLaunchRecipe
            or type(computer) is not SequentialRunComputerResourcePreparation
            or type(computer_process_gates) is not ComputerExecutionProcessGates
            or type(model) is not SequentialBoundModelEffectCustody
            or model.app_home.expanduser().resolve() != home
            or _canonical_source_roots(model.plugin_source_roots) != roots
            or not _prepared_native_tool_matches(
                prepared=image_generation,
                binding_payload=initialized_session.binding.payload.get("image_generation_binding"),
            )
            or not _prepared_native_tool_matches(
                prepared=web_search,
                binding_payload=initialized_session.binding.payload.get("web_search_binding"),
            )
        ):
            raise ValueError

        binding = initialized_session.binding
        authority = initialized_session.authority_scope
        delegation = initialized_session.delegation
        bound = binding.payload
        scope = delegation.scope.payload
        settings = worker_settings.payload
        plan = computer_plan.payload
        direct_computer = computer._direct_binding_for_currentness()
        prepared_computer_resource = computer._prepared_resource_for_currentness()
        descriptor = prepared_computer_resource.mounted_resource.descriptor
        model_child = model.child

        if (
            worker.provider_identity
            != (bound["agent_provider_id"], bound["agent_provider_plugin_id"])
            or worker.worker_generation_id == ""
            or worker_recipe.provider_id != bound["agent_provider_id"]
            or worker_recipe.provider_plugin_id != bound["agent_provider_plugin_id"]
            or worker_recipe.activated_manifest_digest != bound["agent_manifest_digest"]
            or worker_recipe.runtime_artifact_revision != bound["agent_runtime_artifact_revision"]
            or settings["plugin_id"] != bound["agent_provider_plugin_id"]
            or settings["manifest_digest"] != bound["agent_manifest_digest"]
            or settings["revision"] != bound["agent_settings_revision"]
            or plan["safe_resource_descriptor"] != descriptor.payload
            or plan["allowance_total"] != scope["allowance_total"]
            or plan["delegation_expires_at"] != scope["expires_at"]
            or len(plan["approved_predicates"]) != scope["predicate_count"]
            or computer.binding != bound["computer_binding"]
            or computer.policy.digest != scope["policy_digest"]
            or computer.limits.digest != scope["limits_digest"]
            or computer.policy.payload["predicate_count"] != scope["predicate_count"]
            or computer.policy.payload["computer_allowance"] != scope["allowance_total"]
            or computer.policy.payload["computer_allowance"] != plan["allowance_total"]
            or not sequential_run_computer_resource_matches_profile(
                computer,
                binding=bound["computer_binding"],
                policy=computer.policy,
                limits=computer.limits,
            )
            or direct_computer.host_generation_id != bound["host_generation_id"]
            or model_child.caller_activation.plugin_id != bound["agent_provider_plugin_id"]
            or model_child.provider.provider_id != bound["model_provider_id"]
            or model_child.provider.provider_plugin_id != bound["model_provider_plugin_id"]
            or model_child.provider_activation.manifest_digest != bound["model_manifest_digest"]
            or model_child.provider_activation.runtime_artifact_revision
            != bound["model_runtime_artifact_revision"]
            or model_child.provider_contract.steward_plugin_id
            != bound["model_runtime_sidecar_steward_plugin_id"]
            or model_child.provider_contract.contract_id
            != bound["model_runtime_sidecar_contract_id"]
            or model_child.provider_contract.contract_digest
            != bound["model_runtime_sidecar_contract_digest"]
            or model_child.authority_scope.schema_id != bound["model_authority_scope_schema_id"]
            or model_child.authority_scope.digest != bound["model_authority_scope_digest"]
            or model_child.authority_scope.payload["model"]["model_id"] != bound["model_id"]
            or authority.payload["binding_digest"] != binding.digest
        ):
            raise ValueError

        memory_mode = bound["memory_mode"]
        if memory_mode == "disabled":
            if any(
                value is not None
                for value in (
                    memory_currentness,
                    memory_recall_owner,
                    memory_recall_revalidate,
                    memory_observe_owner,
                )
            ):
                raise ValueError
        elif (
            memory_mode != "bound"
            or type(memory_currentness) is not SequentialADR121MemoryPairCurrentness
            or type(memory_recall_owner) is not SequentialADR121MemoryRecallOwner
            or not callable(memory_recall_revalidate)
            or memory_recall_owner.revalidate is not memory_recall_revalidate
            or type(memory_observe_owner) is not SequentialADR121MemoryObserveOwner
        ):
            raise ValueError
        else:
            assert memory_currentness is not None
            assert memory_recall_owner is not None
            assert memory_observe_owner is not None
            memory_currentness._require_exact_bound_owners(
                recall_owner=memory_recall_owner,
                observe_owner=memory_observe_owner,
            )

        fixture_computer_currentness = (
            _mint_sequential_fixture_computer_currentness_from_prepared_resource(
                app_home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted_runtime,
                prepared_resource=prepared_computer_resource,
                run_resource=computer,
                binding=binding,
                authority_scope=authority,
            )
        )
        currentness = capture_sequential_agent_execution_currentness_custody(
            app_home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            runtime_scope=runtime_scope,
            mounted_host_generation_id=direct_computer.host_generation_id,
            session=initialized_session,
            worker_recipe=worker_recipe,
            worker_generation_id=worker.worker_generation_id,
            model_child=model_child,
            image_generation=image_generation,
            web_search=web_search,
            memory_currentness=memory_currentness,
            fixture_computer_currentness=fixture_computer_currentness,
        )
        provider_context = {
            "schema_id": "agent.run.sequential.provider_context.v1",
            "schema_version": 1,
            "execution_profile": binding.payload["execution_profile"],
            "binding_digest": binding.digest,
            "memory_mode": memory_mode,
            "plugin_settings": to_json_compatible(worker_settings.payload),
            "computer_plan": to_json_compatible(computer_plan.payload),
        }
        if agent_run_sequential_execution_profile_supports_native_tools(
            binding.payload["execution_profile"]
        ):
            provider_context.update(
                {
                    "image_generation_available": (
                        binding.payload["image_generation_binding"] is not None
                    ),
                    "web_search_available": binding.payload["web_search_binding"] is not None,
                }
            )
        worker_request = _worker_strategy_request(request)
        if _guard is _PRODUCTION_COMPOSITION_GUARD:
            if (
                type(prebuilt_semantic_input) is not AgentRunSequentialWorkerSemanticInput
                or prebuilt_semantic_input.request != worker_request
                or prebuilt_semantic_input.provider_context != provider_context
                or prebuilt_semantic_input.run_id != initialized_session.run.id
            ):
                raise ValueError
            semantic_input = prebuilt_semantic_input
        else:
            if _guard is not _FIXTURE_COMPOSITION_GUARD or prebuilt_semantic_input is not None:
                raise ValueError
            semantic_input = AgentRunSequentialWorkerSemanticInput(
                request=worker_request,
                provider_context=provider_context,
                run_id=initialized_session.run.id,
                session_id=str(uuid4()),
            )
        if _response_construction_destination is not None:
            if _guard is not _PRODUCTION_COMPOSITION_GUARD:
                raise ValueError
            _response_construction_destination._bind()
        custody = _SequentialAgentRunExecutionCustody(
            prepared=_SequentialPreparedExecution(
                app_home=home,
                plugin_source_roots=roots,
                mounted_runtime=mounted_runtime,
                runtime_scope=runtime_scope,
                session=initialized_session,
                worker=worker,
                semantic_input=semantic_input,
                original_input=original_input,
                model=model,
                image_generation=image_generation,
                web_search=web_search,
                computer_plan=computer_plan,
                computer=computer,
                computer_process_gates=computer_process_gates,
                currentness=currentness,
                memory_currentness=memory_currentness,
                memory_recall_owner=memory_recall_owner,
                memory_recall_revalidate=memory_recall_revalidate,
                memory_observe_owner=memory_observe_owner,
            ),
            _guard=_PREPARATION_GUARD,
            _response_construction_destination=_response_construction_destination,
        )
        if _response_construction_destination is not None:
            _response_construction_destination._publish()
            return None
        return custody
    except BaseException as error:
        if (
            _response_construction_destination is not None
            and _response_construction_destination._recover_publication()
        ):
            return None
        if _response_construction_destination is None and not isinstance(error, Exception):
            raise
        raise RuntimeError("sequential execution preparation is unavailable.") from None


def _worker_strategy_request(request: AgentRunRequest) -> object:
    """Keep artifact bytes in host custody while exposing the exact user goal."""

    if type(request) is not AgentRunRequest:
        raise TypeError("sequential agent request is unavailable.")
    return AgentRunRequest.from_sequential_payload(
        {key: value for key, value in request.payload.items() if key != "attachments"}
    ).payload


def _prepare_consumed_live_sequential_agent_run_execution(
    *,
    prebuilt_semantic_input: AgentRunSequentialWorkerSemanticInput,
    **values: Any,
) -> _SequentialAgentRunExecutionCustody:
    """Mint only from the consumed-live production launch bridge."""

    custody = _mint_sequential_agent_run_execution_from_validated_composition(
        _guard=_PRODUCTION_COMPOSITION_GUARD,
        prebuilt_semantic_input=prebuilt_semantic_input,
        **values,
    )
    if type(custody) is not _SequentialAgentRunExecutionCustody:
        raise RuntimeError("sequential execution preparation is unavailable.") from None
    return custody


def _prepared_native_tool_matches(
    *,
    prepared: PreparedSequentialNativeTool | None,
    binding_payload: object,
) -> bool:
    if binding_payload is None:
        return prepared is None
    return (
        type(prepared) is PreparedSequentialNativeTool
        and prepared.binding.payload == binding_payload
        and prepared.binding.payload["authority_scope_schema_id"]
        == prepared.authority_scope.schema_id
        and prepared.binding.payload["authority_scope_digest"] == prepared.authority_scope.digest
    )


def _open_sequential_agent_run_execution_response_construction_handoff() -> (
    _SequentialAgentRunExecutionResponseConstructionHandoff
):
    return _SequentialAgentRunExecutionResponseConstructionHandoff(
        _guard=_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_GUARD,
    )


def _prepare_consumed_live_sequential_agent_run_execution_into_response_construction_handoff(
    *,
    destination: _SequentialAgentRunExecutionResponseConstructionHandoff,
    prebuilt_semantic_input: AgentRunSequentialWorkerSemanticInput,
    **values: Any,
) -> None:
    """Publish selected-v2 execution custody into a pre-retained destination."""

    if type(destination) is not _SequentialAgentRunExecutionResponseConstructionHandoff:
        raise TypeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE)
    custody = _mint_sequential_agent_run_execution_from_validated_composition(
        _guard=_PRODUCTION_COMPOSITION_GUARD,
        prebuilt_semantic_input=prebuilt_semantic_input,
        _response_construction_destination=destination,
        **values,
    )
    if custody is not None:
        raise RuntimeError(_RESPONSE_CONSTRUCTION_EXECUTION_HANDOFF_UNAVAILABLE) from None


def _prepare_preconsent_sequential_agent_run_execution_for_repository_test(
    **values: Any,
) -> _SequentialAgentRunExecutionCustody:
    """Mint only for the repository's pre-consent execution fixture adapter."""

    return _mint_sequential_agent_run_execution_from_validated_composition(
        _guard=_FIXTURE_COMPOSITION_GUARD,
        prebuilt_semantic_input=None,
        **values,
    )


def _canonical_source_roots(value: Any) -> tuple[Path, ...]:
    if type(value) is not tuple or any(not isinstance(root, Path) for root in value):
        raise ValueError
    roots = tuple(root.expanduser().resolve() for root in value)
    if len(roots) != len(set(roots)):
        raise ValueError
    return roots


__all__: tuple[str, ...] = ()
