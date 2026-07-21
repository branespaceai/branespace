from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock, get_ident
from typing import Any, NoReturn
from uuid import UUID

from branespace.app.services.agent_runs.lifecycle import (
    AgentRunInitializationResult,
    AgentRunLifecycle,
    initialize_memory_aware_agent_run_lifecycle,
)
from branespace.app.services.agent_runs.memory_aware_authority import (
    _AgentRunMemoryAwareAuthorityState,
    _inspect_agent_run_memory_aware_outer_authority,
)
from branespace.app.services.agent_runs.memory_aware_bindings import (
    _OUTER_EXECUTION_OWNER_GUARD,
    _AgentRunMemoryAwareOuterInvocationCustody,
    _AgentRunMemoryAwareOuterPrebinding,
)
from branespace.app.services.agent_runs.memory_aware_context import (
    AgentRunMemoryAwareOperationBindingContext,
    AgentRunMemoryAwareProviderInvocationContext,
    _AgentRunMemoryAwareControllerSnapshot,
    _AgentRunMemoryAwareHostModelAttemptResult,
    _AgentRunMemoryAwareInvocationController,
    _AgentRunMemoryRecallHostResult,
    _AgentRunMemorySelectionEvidence,
)
from branespace.app.services.memory_operations.authority_checks import (
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory_operations.profile_coordination import (
    _PreparedMemoryObserveProfileCoordination,
    _PreparedMemoryRecallProfileCoordination,
)
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agent_runs import AgentRunInitiator, AgentRunRequest
from branespace.kernel.domain.memory_aware_agent_runs import (
    AgentRunMemoryAwareAuthorityScope,
    AgentRunMemoryAwareBinding,
    validate_agent_run_memory_aware_authority_scope_matches_binding,
)

__all__: tuple[str, ...] = ()

_MEMORY_AWARE_EXECUTION_GUARD = object()
_MEMORY_AWARE_EXECUTION_UNAVAILABLE_REASON = "Memory-aware agent execution unavailable."


class _AgentRunMemoryAwareExecutionUnavailable(RuntimeError):
    """Fixed host-only failure for an unavailable exact execution owner."""


@dataclass(frozen=True, slots=True, repr=False)
class _AgentRunMemoryAwareHandlerAttempt:
    provider_return: Any = field(repr=False)
    provider_failed: bool
    snapshot: _AgentRunMemoryAwareControllerSnapshot = field(repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.provider_failed) is not bool
            or type(self.snapshot) is not _AgentRunMemoryAwareControllerSnapshot
        ):
            raise _unavailable()


class _PreparedAgentRunMemoryAwareExecution:
    """Own every exact volatile role required before lifecycle creation."""

    __slots__ = (
        "__app_home",
        "__authority_scope",
        "__binding",
        "__custody",
        "__initiator",
        "__invocation_id",
        "__lifecycle",
        "__lock",
        "__mounted_runtime",
        "__observe",
        "__owner_thread_id",
        "__recall",
        "__source_roots",
        "__state",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        initiator: AgentRunInitiator,
        binding: AgentRunMemoryAwareBinding,
        authority_scope: AgentRunMemoryAwareAuthorityScope,
        custody: _AgentRunMemoryAwareOuterInvocationCustody,
        recall: _PreparedMemoryRecallProfileCoordination,
        observe: _PreparedMemoryObserveProfileCoordination,
    ) -> None:
        if (
            _guard is not _MEMORY_AWARE_EXECUTION_GUARD
            or not isinstance(app_home, Path)
            or type(source_roots) is not tuple
            or not source_roots
            or any(not isinstance(root, Path) for root in source_roots)
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(initiator) is not AgentRunInitiator
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(custody) is not _AgentRunMemoryAwareOuterInvocationCustody
            or type(recall) is not _PreparedMemoryRecallProfileCoordination
            or type(observe) is not _PreparedMemoryObserveProfileCoordination
        ):
            raise _unavailable()
        self.__app_home = app_home
        self.__authority_scope = authority_scope
        self.__binding = binding
        self.__custody = custody
        self.__initiator = initiator
        self.__invocation_id: str | None = None
        self.__lifecycle: AgentRunLifecycle | None = None
        self.__lock = RLock()
        self.__mounted_runtime = mounted_runtime
        self.__observe = observe
        self.__owner_thread_id = get_ident()
        self.__recall = recall
        self.__source_roots = source_roots
        self.__state = "ready"
        custody._bind_execution_owner(
            _guard=_OUTER_EXECUTION_OWNER_GUARD,
            execution_owner=self,
        )

    def _revalidate_before_lifecycle(self) -> None:
        """Recheck every retained role and grant immediately before Job creation."""
        self.__revalidate_for_state("ready")

    def __revalidate_for_state(self, expected_state: str) -> None:
        try:
            with self.__lock:
                if self.__state != expected_state or get_ident() != self.__owner_thread_id:
                    raise _unavailable()
                app_home = self.__app_home
                source_roots = self.__source_roots
                mounted_runtime = self.__mounted_runtime
                initiator = self.__initiator
                binding = self.__binding
                authority_scope = self.__authority_scope
                custody = self.__custody
                recall = self.__recall
                observe = self.__observe
            loading_result = mounted_runtime.loading_result_for_host(
                app_home=app_home,
                source_roots=source_roots,
            )
            if (
                type(loading_result) is not PluginRuntimeLoadingResult
                or loading_result is not mounted_runtime.loading_result
            ):
                raise _unavailable()
            custody._revalidate_currentness()
            recall._revalidate_agent_execution_pair(observe)
            recall._revalidate_agent_execution_join(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                binding=binding,
                authority_scope=authority_scope,
            )
            observe._revalidate_agent_execution_join(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                binding=binding,
                authority_scope=authority_scope,
            )
            if (
                _inspect_agent_run_memory_aware_outer_authority(
                    app_home=app_home,
                    binding=binding,
                    authority_scope=authority_scope,
                    initiator=initiator,
                )
                is not _AgentRunMemoryAwareAuthorityState.READY
                or recall._inspect_current_plan_authority(app_home=app_home)
                is not _MemoryOperationAuthorityInspectionState.READY
                or observe._inspect_current_plan_authority(app_home=app_home)
                is not _MemoryOperationAuthorityInspectionState.READY
            ):
                raise _unavailable()
            custody._revalidate_currentness()
            recall._revalidate_agent_execution_pair(observe)
            recall._revalidate_agent_execution_join(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                binding=binding,
                authority_scope=authority_scope,
            )
            observe._revalidate_agent_execution_join(
                app_home=app_home,
                source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                binding=binding,
                authority_scope=authority_scope,
            )
            with self.__lock:
                if (
                    self.__state != expected_state
                    or self.__custody is not custody
                    or self.__recall is not recall
                    or self.__observe is not observe
                ):
                    raise _unavailable()
        except _AgentRunMemoryAwareExecutionUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise

    def _initialize_lifecycle(
        self,
        *,
        agent_run_invocation_id: str,
    ) -> AgentRunInitializationResult:
        """Consume this owner exactly once to create one Memory-aware lifecycle."""
        try:
            invocation_id = _canonical_uuid(agent_run_invocation_id)
        except BaseException:
            self._revoke()
            raise
        with self.__lock:
            if (
                self.__state != "ready"
                or get_ident() != self.__owner_thread_id
                or self.__invocation_id is not None
                or self.__lifecycle is not None
            ):
                self._revoke()
                raise _unavailable()
            self.__state = "initializing"
            self.__invocation_id = invocation_id
            custody = self.__custody

        def initialize() -> AgentRunInitializationResult:
            self.__revalidate_for_state("initializing")
            return initialize_memory_aware_agent_run_lifecycle(
                app_home=self.__app_home,
                agent_run_invocation_id=invocation_id,
                initiator=self.__initiator,
                binding=self.__binding,
                authority_scope=self.__authority_scope,
            )

        try:
            result = custody._run_while_runtime_active(
                _guard=_OUTER_EXECUTION_OWNER_GUARD,
                execution_owner=self,
                work=initialize,
            )
            if type(result) is not AgentRunInitializationResult:
                raise _unavailable()
            with self.__lock:
                if (
                    self.__state != "initializing"
                    or self.__invocation_id != invocation_id
                    or get_ident() != self.__owner_thread_id
                ):
                    raise _unavailable()
                if result.state == "initialized" and type(result.lifecycle) is AgentRunLifecycle:
                    self.__lifecycle = result.lifecycle
                    self.__state = "lifecycle_initialized"
                    return result
        except _AgentRunMemoryAwareExecutionUnavailable:
            self._revoke()
            raise
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise
        self._revoke()
        return result

    def _invoke_agent_handler(
        self,
        *,
        request: AgentRunRequest,
        host_recall_callback: Callable[[], _AgentRunMemoryRecallHostResult],
        host_model_callback: Callable[
            [dict[str, Any], _AgentRunMemorySelectionEvidence],
            _AgentRunMemoryAwareHostModelAttemptResult,
        ],
    ) -> _AgentRunMemoryAwareHandlerAttempt:
        """Create the only valid provider context and consume the agent handler once."""
        with self.__lock:
            if (
                self.__state != "lifecycle_initialized"
                or get_ident() != self.__owner_thread_id
                or type(request) is not AgentRunRequest
                or not callable(host_recall_callback)
                or not callable(host_model_callback)
                or self.__invocation_id is None
                or type(self.__lifecycle) is not AgentRunLifecycle
            ):
                self._revoke()
                raise _unavailable()
            custody = self.__custody
            binding = self.__binding

        try:
            controller = _AgentRunMemoryAwareInvocationController(
                host_recall_callback=host_recall_callback,
                host_model_callback=host_model_callback,
            )
            context = AgentRunMemoryAwareProviderInvocationContext(
                operation_binding_context=AgentRunMemoryAwareOperationBindingContext(
                    schema_version=1,
                    execution_profile=binding.payload["execution_profile"],
                    binding_digest=binding.digest,
                ),
                controller=controller,
            )
        except Exception:
            self._revoke()
            raise _unavailable() from None
        except BaseException:
            self._revoke()
            raise

        provider_return: Any = None
        provider_failed = False
        primary: BaseException | None = None

        def invoke_agent() -> Any:
            self.__revalidate_for_state("lifecycle_initialized")
            with self.__lock:
                if self.__state != "lifecycle_initialized" or get_ident() != self.__owner_thread_id:
                    raise _unavailable()
                self.__state = "invoking_agent"
            return custody._invoke_agent_handler(
                _guard=_OUTER_EXECUTION_OWNER_GUARD,
                execution_owner=self,
                request=request,
                context=context,
            )

        try:
            provider_return = custody._run_while_runtime_active(
                _guard=_OUTER_EXECUTION_OWNER_GUARD,
                execution_owner=self,
                work=invoke_agent,
            )
        except Exception:
            provider_failed = True
        except BaseException as exc:
            primary = exc

        snapshot: _AgentRunMemoryAwareControllerSnapshot | None
        try:
            snapshot = context._freeze_and_revoke()
        except BaseException as exc:
            if primary is None:
                primary = exc
            snapshot = None
        try:
            context._raise_stored_fatal()
        except BaseException as exc:
            primary = exc
        try:
            custody._release()
        except BaseException as exc:
            if primary is None:
                primary = exc

        with self.__lock:
            if self.__state != "invoking_agent" or get_ident() != self.__owner_thread_id:
                self.__state = "revoked"
                if primary is None:
                    primary = _unavailable()
            else:
                self.__state = "agent_invoked"
        if primary is not None:
            self._revoke()
            raise primary
        if type(snapshot) is not _AgentRunMemoryAwareControllerSnapshot:
            self._revoke()
            raise _unavailable()
        return _AgentRunMemoryAwareHandlerAttempt(
            provider_return=provider_return,
            provider_failed=provider_failed,
            snapshot=snapshot,
        )

    def _revoke(self) -> None:
        with self.__lock:
            if self.__state == "revoked":
                return
            self.__state = "revoked"
            custody = self.__custody
            recall = self.__recall
            observe = self.__observe
        with suppress(BaseException):
            recall._revoke()
        with suppress(BaseException):
            observe._revoke()
        with suppress(BaseException):
            custody._release()

    def __copy__(self) -> NoReturn:
        raise TypeError(_MEMORY_AWARE_EXECUTION_UNAVAILABLE_REASON)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_MEMORY_AWARE_EXECUTION_UNAVAILABLE_REASON)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_MEMORY_AWARE_EXECUTION_UNAVAILABLE_REASON)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_MEMORY_AWARE_EXECUTION_UNAVAILABLE_REASON)

    def __repr__(self) -> str:
        return "<prepared Memory-aware agent execution>"


def _prepare_agent_run_memory_aware_execution(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    initiator: AgentRunInitiator,
    outer_prebinding: _AgentRunMemoryAwareOuterPrebinding,
    binding: AgentRunMemoryAwareBinding,
    authority_scope: AgentRunMemoryAwareAuthorityScope,
    recall: _PreparedMemoryRecallProfileCoordination,
    observe: _PreparedMemoryObserveProfileCoordination,
) -> _PreparedAgentRunMemoryAwareExecution:
    """Join every already-finalized role into one pre-lifecycle owner."""
    custody: _AgentRunMemoryAwareOuterInvocationCustody | None = None
    try:
        if (
            type(plugin_source_roots) is not tuple
            or not plugin_source_roots
            or any(not isinstance(root, Path) for root in plugin_source_roots)
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(initiator) is not AgentRunInitiator
            or type(outer_prebinding) is not _AgentRunMemoryAwareOuterPrebinding
            or type(binding) is not AgentRunMemoryAwareBinding
            or type(authority_scope) is not AgentRunMemoryAwareAuthorityScope
            or type(recall) is not _PreparedMemoryRecallProfileCoordination
            or type(observe) is not _PreparedMemoryObserveProfileCoordination
        ):
            raise _unavailable()
        app_home = resolve_home(home)
        source_roots = tuple(root.resolve() for root in plugin_source_roots)
        if len(source_roots) != len(set(source_roots)) or any(
            not root.is_dir() for root in source_roots
        ):
            raise _unavailable()
        loading_result = mounted_runtime.loading_result_for_host(
            app_home=app_home,
            source_roots=source_roots,
        )
        if (
            type(loading_result) is not PluginRuntimeLoadingResult
            or loading_result is not mounted_runtime.loading_result
        ):
            raise _unavailable()
        validate_agent_run_memory_aware_authority_scope_matches_binding(
            authority_scope,
            binding,
        )
        outer_prebinding._caller_activation_for_exact_mounted_runtime(
            mounted_runtime=mounted_runtime,
            app_home=app_home,
            source_roots=source_roots,
        )
        outer_prebinding._revalidate_outer_binding_roles(binding)
        recall._revalidate_agent_execution_pair(observe)
        recall._revalidate_agent_execution_join(
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            binding=binding,
            authority_scope=authority_scope,
        )
        observe._revalidate_agent_execution_join(
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            binding=binding,
            authority_scope=authority_scope,
        )
        if (
            _inspect_agent_run_memory_aware_outer_authority(
                app_home=app_home,
                binding=binding,
                authority_scope=authority_scope,
                initiator=initiator,
            )
            is not _AgentRunMemoryAwareAuthorityState.READY
            or recall._inspect_current_plan_authority(app_home=app_home)
            is not _MemoryOperationAuthorityInspectionState.READY
            or observe._inspect_current_plan_authority(app_home=app_home)
            is not _MemoryOperationAuthorityInspectionState.READY
        ):
            raise _unavailable()
        custody = outer_prebinding._claim_outer_invocation_custody(
            binding=binding,
            authority_scope=authority_scope,
            initiator=initiator,
        )
        prepared = _PreparedAgentRunMemoryAwareExecution(
            _guard=_MEMORY_AWARE_EXECUTION_GUARD,
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            initiator=initiator,
            binding=binding,
            authority_scope=authority_scope,
            custody=custody,
            recall=recall,
            observe=observe,
        )
        prepared._revalidate_before_lifecycle()
        return prepared
    except _AgentRunMemoryAwareExecutionUnavailable:
        _revoke_failed_preparation(
            custody=custody,
            outer_prebinding=outer_prebinding,
            recall=recall,
            observe=observe,
        )
        raise
    except Exception:
        _revoke_failed_preparation(
            custody=custody,
            outer_prebinding=outer_prebinding,
            recall=recall,
            observe=observe,
        )
        raise _unavailable() from None
    except BaseException:
        _revoke_failed_preparation(
            custody=custody,
            outer_prebinding=outer_prebinding,
            recall=recall,
            observe=observe,
        )
        raise


def _revoke_failed_preparation(
    *,
    custody: object,
    outer_prebinding: object,
    recall: object,
    observe: object,
) -> None:
    if type(recall) is _PreparedMemoryRecallProfileCoordination:
        with suppress(BaseException):
            recall._revoke()
    if type(observe) is _PreparedMemoryObserveProfileCoordination:
        with suppress(BaseException):
            observe._revoke()
    if type(custody) is _AgentRunMemoryAwareOuterInvocationCustody:
        with suppress(BaseException):
            custody._release()
    if type(outer_prebinding) is _AgentRunMemoryAwareOuterPrebinding:
        with suppress(BaseException):
            outer_prebinding._revoke()


def _unavailable() -> _AgentRunMemoryAwareExecutionUnavailable:
    return _AgentRunMemoryAwareExecutionUnavailable(_MEMORY_AWARE_EXECUTION_UNAVAILABLE_REASON)


def _canonical_uuid(value: object) -> str:
    if type(value) is not str:
        raise _unavailable()
    try:
        parsed = UUID(value)
    except TypeError, ValueError, AttributeError:
        raise _unavailable() from None
    if str(parsed) != value:
        raise _unavailable()
    return value
