"""Production owner-thread composition for ADR-123 HTTP challenges.

Each owner retains one mounted-runtime operation scope and, after successful
preparation, the exact non-reconstructible local HTTP challenge custody.  The
dedicated lane is the sole index of an owner; this module neither registers
owners nor starts a worker by itself.  A consumed-run executor is the narrow
handoff into the separately composed live HTTP execution wrapper.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from threading import Lock, get_ident
from typing import Any, NoReturn, Protocol

from branespace.app.services.agents.runs.sequential.execution.foreground.activity import (
    _require_sequential_agent_activity_sink,
    _SequentialAgentActivitySink,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SequentialHttpChallengeAbandonReason,
    SequentialHttpChallengeOwnershipDisposition,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpChallengePreparationResult,
    SequentialHttpChallengeStartDisposition,
    SequentialHttpChallengeStartError,
    SequentialHttpInitialApprovalCommand,
    SequentialHttpInitialApprovalOutcome,
    SequentialHttpStartCommand,
    canonical_uuid,
    revalidate_command_result,
    revalidate_prepare_request,
)
from branespace.app.services.agents.runs.sequential.http.challenge.live_control import (
    SequentialHttpLiveControlPublication,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeResult,
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.currentness import (
    SequentialRunConsumedLiveCustody,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.results import (
    LocalHttpSequentialRunPreparationResult,
    PreparedLocalHttpSequentialRun,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeOperationScope,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
)
from branespace.bootstrap.adapters.secrets.registry import (
    default_secret_vault_registry,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential.admission.sequential_command_results import (
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResult,
    AgentRunSequentialCommandResultState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    SequentialRunSupervisedChallenge,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResult,
    SequentialRunApprovalDecisionResultState,
    SequentialRunPrepareRequest,
    SequentialRunPrepareResult,
)

from .authority_scope import (
    authority_scope_resolves_to_home,
    constant_time_text_equal,
)
from .initial_challenge import (
    abandon_prepared_local_http_sequential_run,
    apply_verified_web_local_http_sequential_run_decision,
    classify_local_http_sequential_run_initial_approval,
    consume_approved_local_http_sequential_run,
    preflight_local_http_sequential_run_start,
)
from .preparation import (
    _prepare_conversation_local_http_sequential_run,
    prepare_memory_bound_local_http_sequential_run,
    prepare_memory_disabled_local_http_sequential_run,
)

_OWNER_GUARD = object()
_OWNER_FACTORY_UNAVAILABLE = "production sequential HTTP owner factory is unavailable."


class _InitialRequestRoute(StrEnum):
    GENERIC = "generic"
    CONVERSATION = "conversation"


_LIVE_EXECUTION_STATES = frozenset(
    {
        AgentRunSequentialCommandResultState.SUCCEEDED,
        AgentRunSequentialCommandResultState.FAILED,
        AgentRunSequentialCommandResultState.CANCELLED,
        AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
    }
)


class SequentialHttpConsumedRunExecutor(Protocol):
    """Bounded bridge from one consumed lifecycle into live HTTP execution.

    The implementation must publish exact live control before waiting on its
    worker and must return only after the Run and mandatory observation lane
    have reached the durable state represented by its result.  It may neither
    replace the supplied custody nor remount a provider generation.
    """

    def execute_consumed_run(
        self,
        *,
        identity: SequentialHttpConsumedRunIdentity,
        live_custody: SequentialRunConsumedLiveCustody,
        live_control: SequentialHttpLiveControlPublication,
        activity_sink: _SequentialAgentActivitySink | None = None,
    ) -> AgentRunSequentialCommandResult: ...


@dataclass(frozen=True, slots=True, repr=False)
class SequentialHttpConsumedRunIdentity:
    """Exact content-free identity supplied beside opaque consumed custody."""

    challenge_id: str
    invocation_id: str
    job_id: str
    run_id: str
    delegation_id: str
    memory_mode: str

    def __post_init__(self) -> None:
        for field_name in (
            "challenge_id",
            "invocation_id",
            "job_id",
            "run_id",
            "delegation_id",
        ):
            canonical_uuid(field_name, getattr(self, field_name))
        if self.memory_mode not in {"disabled", "bound"}:
            raise ValueError(HTTP_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<SequentialHttpConsumedRunIdentity content-free>"


class ProductionSequentialHttpChallengeOwnerFactory:
    """Thread-safe, non-retaining factory for dedicated owner-lane backends."""

    __slots__ = (
        "_app_home",
        "_create_lock",
        "_executor",
        "_mounted_runtime",
        "_presenter_registry",
        "_shell_origin",
        "_source_roots",
        "_verified_authority_scope",
    )

    def __init__(
        self,
        *,
        home: Path | None,
        plugin_source_roots: Iterable[Path],
        mounted_runtime: MountedPluginRuntime,
        verified_authority_scope: str,
        consumed_run_executor: SequentialHttpConsumedRunExecutor,
        presenter_registry: InMemoryWebShellPresenterRegistry | None,
        shell_origin: str | None,
    ) -> None:
        app_home = resolve_home(home)
        source_roots = _canonical_source_roots(plugin_source_roots)
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or not authority_scope_resolves_to_home(
                verified_authority_scope,
                app_home=app_home,
            )
            or not callable(getattr(consumed_run_executor, "execute_consumed_run", None))
            or (presenter_registry is None) != (shell_origin is None)
            or (
                presenter_registry is not None
                and (
                    type(presenter_registry) is not InMemoryWebShellPresenterRegistry
                    or type(shell_origin) is not str
                    or not shell_origin
                )
            )
        ):
            raise TypeError(_OWNER_FACTORY_UNAVAILABLE)
        self._app_home = app_home
        self._source_roots = source_roots
        self._mounted_runtime = mounted_runtime
        self._verified_authority_scope = verified_authority_scope
        self._executor = consumed_run_executor
        self._presenter_registry = presenter_registry
        self._shell_origin = shell_origin
        self._create_lock = Lock()

    def create_owner(self) -> ProductionSequentialHttpChallengeOwner:
        """Open one exact owner-thread runtime scope without retaining the owner."""

        scope: PluginRuntimeOperationScope | None = None
        with self._create_lock:
            try:
                scope = self._mounted_runtime.open_operation_scope()
                if type(scope) is not PluginRuntimeOperationScope or not scope.active:
                    raise RuntimeError
                vault = default_secret_vault_registry()
                return ProductionSequentialHttpChallengeOwner(
                    _guard=_OWNER_GUARD,
                    app_home=self._app_home,
                    source_roots=self._source_roots,
                    mounted_runtime=self._mounted_runtime,
                    runtime_scope=scope,
                    verified_authority_scope=self._verified_authority_scope,
                    executor=self._executor,
                    presenter_registry=self._presenter_registry,
                    shell_origin=self._shell_origin,
                    vault=vault,
                )
            except BaseException:
                if scope is not None:
                    scope.revoke()
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<ProductionSequentialHttpChallengeOwnerFactory material=redacted>"


class ProductionSequentialHttpChallengeOwner:
    """One thread-affine production backend for one HTTP challenge lane."""

    __slots__ = (
        "_app_home",
        "_closed",
        "_consumed",
        "_executor",
        "_mounted_runtime",
        "_owner_thread_id",
        "_prepare_called",
        "_prepared",
        "_presenter_registry",
        "_runtime_scope",
        "_shell_origin",
        "_source_roots",
        "_vault",
        "_verified_authority_scope",
    )

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime_scope: PluginRuntimeOperationScope,
        verified_authority_scope: str,
        executor: SequentialHttpConsumedRunExecutor,
        presenter_registry: InMemoryWebShellPresenterRegistry | None,
        shell_origin: str | None,
        vault: object,
    ) -> None:
        if (
            _guard is not _OWNER_GUARD
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(runtime_scope) is not PluginRuntimeOperationScope
            or not runtime_scope.active
            or not callable(getattr(executor, "execute_consumed_run", None))
        ):
            raise TypeError(_OWNER_FACTORY_UNAVAILABLE)
        self._app_home = app_home
        self._source_roots = source_roots
        self._mounted_runtime = mounted_runtime
        self._runtime_scope = runtime_scope
        self._verified_authority_scope = verified_authority_scope
        self._executor = executor
        self._presenter_registry = presenter_registry
        self._shell_origin = shell_origin
        self._vault = vault
        self._owner_thread_id = get_ident()
        self._prepare_called = False
        self._prepared: PreparedLocalHttpSequentialRun | None = None
        self._consumed = False
        self._closed = False

    def prepare(
        self,
        request: SequentialRunPrepareRequest,
    ) -> SequentialHttpChallengePreparationResult:
        """Prepare exactly once and retain only the process-local live custody."""

        return self._prepare_initial(request, route=_InitialRequestRoute.GENERIC)

    def prepare_conversation(
        self,
        request: SequentialRunPrepareRequest,
        *,
        artifact_inputs: tuple[Mapping[str, Any], ...] = (),
    ) -> SequentialHttpChallengePreparationResult:
        """Prepare exactly once through the session-owned conversation route."""

        return self._prepare_initial(
            request,
            route=_InitialRequestRoute.CONVERSATION,
            artifact_inputs=artifact_inputs,
        )

    def _prepare_initial(
        self,
        request: SequentialRunPrepareRequest,
        *,
        route: _InitialRequestRoute,
        artifact_inputs: tuple[Mapping[str, Any], ...] = (),
    ) -> SequentialHttpChallengePreparationResult:

        self._require_open_owner()
        if type(route) is not _InitialRequestRoute:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        if type(artifact_inputs) is not tuple or (
            route is not _InitialRequestRoute.CONVERSATION and artifact_inputs
        ):
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        exact_request = revalidate_prepare_request(request)
        if self._prepare_called:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        self._prepare_called = True
        payload = exact_request.payload
        presenter_session_id = payload["presenter_session_id"]
        arguments = {
            "home": self._app_home,
            "plugin_source_roots": self._source_roots,
            "mounted_runtime": self._mounted_runtime,
            "runtime_scope": self._runtime_scope,
            "vault": self._vault,
            "verified_authority_scope": self._verified_authority_scope,
            "shell_origin": self._shell_origin if presenter_session_id is not None else None,
            "presenter_registry": (
                self._presenter_registry if presenter_session_id is not None else None
            ),
            "presenter_session_id": presenter_session_id,
            "agent_provider_id": payload["agent_provider_id"],
            "model_provider_id": payload["model_provider_id"],
            "model_id": payload["model_id"],
            "resource_reference": payload["resource_reference"],
            "computer_cwd": payload["computer_cwd"],
            "computer_predicates": payload["computer_predicates"],
            "computer_allowance": payload["computer_allowance"],
            "delegation_lifetime_seconds": payload["delegation_lifetime_seconds"],
            "request_payload": payload["request"],
        }
        memory_selectors = (
            None
            if payload["memory_mode"] == "disabled"
            else (
                payload["memory_recall_provider_id"],
                payload["memory_observe_provider_id"],
                payload["memory_scope_id"],
            )
        )
        if route is _InitialRequestRoute.CONVERSATION:
            if (
                presenter_session_id is None
                or type(self._shell_origin) is not str
                or type(self._presenter_registry) is not InMemoryWebShellPresenterRegistry
            ):
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            raw = _prepare_conversation_local_http_sequential_run(
                **arguments,
                contextual_artifact_inputs=artifact_inputs,
                memory_selectors=memory_selectors,
                native_tool_selectors=(
                    (
                        _optional_native_tool_selection(payload, "image_generation"),
                        _optional_native_tool_selection(payload, "web_search"),
                    )
                    if payload["schema_id"] == SEQUENTIAL_RUN_PREPARE_REQUEST_V2_SCHEMA_ID
                    else None
                ),
            )
        elif payload["memory_mode"] == "disabled":
            raw = prepare_memory_disabled_local_http_sequential_run(**arguments)
        elif payload["memory_mode"] == "bound":
            raw = prepare_memory_bound_local_http_sequential_run(
                **arguments,
                memory_recall_provider_id=payload["memory_recall_provider_id"],
                memory_observe_provider_id=payload["memory_observe_provider_id"],
                memory_scope_id=payload["memory_scope_id"],
            )
        else:  # pragma: no cover - exact domain DTO grammar
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        if type(raw) is not LocalHttpSequentialRunPreparationResult:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        raw.__post_init__()
        if raw.state is SequentialRunInitialChallengePreparationState.PREPARED:
            prepared = raw.prepared
            if type(prepared) is not PreparedLocalHttpSequentialRun:
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
            prepare_result = prepared.prepare_result
            self._prepared = prepared
        else:
            prepare_result = None
        return SequentialHttpChallengePreparationResult(
            state=raw.state,
            reason=raw.reason,
            prepare_result=prepare_result,
        )

    def decide_initial_approval(
        self,
        command: SequentialHttpInitialApprovalCommand,
    ) -> SequentialHttpInitialApprovalOutcome:
        if type(command) is not SequentialHttpInitialApprovalCommand:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        prepared = self._require_prepared(command.challenge_packet.challenge_id)
        result = apply_verified_web_local_http_sequential_run_decision(
            prepared=prepared,
            challenge_packet=command.challenge_packet,
            decision=command.decision,
            presenter_proof=command.presenter_proof,
        )
        exact = _revalidate_initial_decision(result, prepared=prepared)
        disposition = _initial_decision_disposition(exact)
        if exact.state is SequentialRunApprovalDecisionResultState.ALREADY_DECIDED:
            classified = _revalidate_initial_decision(
                classify_local_http_sequential_run_initial_approval(
                    prepared=prepared,
                    challenge_packet=command.challenge_packet,
                ),
                prepared=prepared,
            )
            if classified.state is SequentialRunApprovalDecisionResultState.APPROVED:
                disposition = SequentialHttpChallengeOwnershipDisposition.RETAIN_PREPARED
        return SequentialHttpInitialApprovalOutcome(
            result=exact,
            ownership_disposition=disposition,
        )

    def classify_initial_approval(self) -> SequentialHttpInitialApprovalOutcome:
        prepared = self._require_prepared()
        result = _revalidate_initial_decision(
            classify_local_http_sequential_run_initial_approval(
                prepared=prepared,
                challenge_packet=prepared.prepare_result.challenge_packet,
            ),
            prepared=prepared,
        )
        return SequentialHttpInitialApprovalOutcome(
            result=result,
            ownership_disposition=_initial_decision_disposition(result),
        )

    def preflight_start(
        self,
        command: SequentialHttpStartCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpStartIdempotencyInput:
        if type(command) is not SequentialHttpStartCommand:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        prepared = self._require_prepared(command.challenge_packet.challenge_id)
        value = preflight_local_http_sequential_run_start(
            prepared=prepared,
            challenge_packet=command.challenge_packet,
            verified_authority_scope=verified_authority_scope,
        )
        if type(value) is not SequentialHttpStartIdempotencyInput:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        exact = SequentialHttpStartIdempotencyInput(value.payload)
        plan = prepared.prepare_result.plan.payload
        if (
            exact != value
            or exact.challenge_id != plan["challenge_id"]
            or exact.invocation_id != plan["invocation_id"]
            or not constant_time_text_equal(
                exact.authority_scope,
                self._verified_authority_scope,
            )
        ):
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        return exact

    def start(
        self,
        command: SequentialHttpStartCommand,
        *,
        live_control: SequentialHttpLiveControlPublication,
        activity_sink: _SequentialAgentActivitySink | None = None,
    ) -> AgentRunSequentialCommandResult:
        """Consume once, then cross only the exact consumed-run executor seam."""

        if (
            type(command) is not SequentialHttpStartCommand
            or type(live_control) is not SequentialHttpLiveControlPublication
        ):
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        try:
            exact_activity_sink = _require_sequential_agent_activity_sink(activity_sink)
        except TypeError:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None
        prepared = self._require_prepared(command.challenge_packet.challenge_id)
        prepare_result = prepared.prepare_result
        initialized = consume_approved_local_http_sequential_run(
            prepared=prepared,
            challenge_packet=command.challenge_packet,
        )
        # The returned prepared owner is now consumed/starting or otherwise no
        # longer claimable.  It must never be presented or consumed again.
        self._prepared = None
        if type(initialized) is not SequentialRunInitialChallengeResult:
            raise SequentialHttpChallengeStartError(
                SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN
            )
        initialized.__post_init__()
        if initialized.state is not SequentialRunInitialChallengeState.INITIALIZED:
            disposition = (
                SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN
                if initialized.state is SequentialRunInitialChallengeState.OUTCOME_UNKNOWN
                else SequentialHttpChallengeStartDisposition.CLASSIFY_DURABLE_STATE
            )
            raise SequentialHttpChallengeStartError(disposition)
        challenge = initialized.challenge
        live_custody = initialized.live_custody
        identity = _consumed_identity(challenge, prepare_result=prepare_result)
        if type(live_custody) is not SequentialRunConsumedLiveCustody:
            raise SequentialHttpChallengeStartError(
                SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN
            )
        self._consumed = True
        executor_arguments: dict[str, Any] = {
            "identity": identity,
            "live_custody": live_custody,
            "live_control": live_control,
        }
        if exact_activity_sink is not None:
            executor_arguments["activity_sink"] = exact_activity_sink
        raw = self._executor.execute_consumed_run(**executor_arguments)
        return _revalidate_live_execution_result(
            raw,
            challenge=challenge,
            prepare_result=prepare_result,
        )

    def abandon(self, reason: SequentialHttpChallengeAbandonReason) -> None:
        if type(reason) is not SequentialHttpChallengeAbandonReason:
            raise TypeError(HTTP_OWNER_UNAVAILABLE)
        self._require_owner_thread()
        self._settle_unconsumed_and_scope()

    def close(self) -> None:
        self._require_owner_thread()
        self._settle_unconsumed_and_scope()

    def _require_prepared(
        self,
        challenge_id: str | None = None,
    ) -> PreparedLocalHttpSequentialRun:
        self._require_open_owner()
        prepared = self._prepared
        if type(prepared) is not PreparedLocalHttpSequentialRun:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        if (
            challenge_id is not None
            and prepared.prepare_result.challenge_packet.challenge_id != challenge_id
        ):
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        return prepared

    def _require_open_owner(self) -> None:
        self._require_owner_thread()
        if self._closed or not self._runtime_scope.active:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)

    def _require_owner_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)

    def _settle_unconsumed_and_scope(self) -> None:
        if self._closed:
            return
        first_error: BaseException | None = None
        prepared = self._prepared
        if prepared is not None and not self._consumed:
            try:
                abandon_prepared_local_http_sequential_run(prepared=prepared)
            except BaseException as exc:
                first_error = exc
            else:
                self._prepared = None
        try:
            self._runtime_scope.revoke()
        except BaseException as exc:
            if first_error is None:
                first_error = exc
        if self._prepared is None and not self._runtime_scope.active:
            self._closed = True
        if first_error is not None:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None

    def __copy__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<ProductionSequentialHttpChallengeOwner material=redacted>"


def _optional_native_tool_selection(
    payload: Mapping[str, Any],
    prefix: str,
) -> tuple[str, str, str] | None:
    values = (
        payload[f"{prefix}_provider_id"],
        payload[f"{prefix}_provider_plugin_id"],
        payload[f"{prefix}_model_id"],
    )
    if all(value is None for value in values):
        return None
    if not all(type(value) is str for value in values):
        raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
    return values


def _canonical_source_roots(value: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(value, str | bytes | Path):
        raise TypeError(_OWNER_FACTORY_UNAVAILABLE)
    try:
        roots = tuple(Path(root).expanduser().resolve() for root in value)
    except Exception:
        raise TypeError(_OWNER_FACTORY_UNAVAILABLE) from None
    if len(roots) != len(set(roots)):
        raise ValueError(_OWNER_FACTORY_UNAVAILABLE)
    return roots


def _revalidate_initial_decision(
    value: object,
    *,
    prepared: PreparedLocalHttpSequentialRun,
) -> SequentialRunApprovalDecisionResult:
    if type(value) is not SequentialRunApprovalDecisionResult:
        raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
    exact = SequentialRunApprovalDecisionResult(value.payload)
    if (
        exact != value
        or exact.payload["challenge_id"] != prepared.prepare_result.challenge_packet.challenge_id
    ):
        raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
    return exact


def _initial_decision_disposition(
    result: SequentialRunApprovalDecisionResult,
) -> SequentialHttpChallengeOwnershipDisposition:
    if result.state is SequentialRunApprovalDecisionResultState.APPROVED:
        return SequentialHttpChallengeOwnershipDisposition.RETAIN_PREPARED
    return SequentialHttpChallengeOwnershipDisposition.ABANDON


def _consumed_identity(
    challenge: object,
    *,
    prepare_result: SequentialRunPrepareResult,
) -> SequentialHttpConsumedRunIdentity:
    if (
        type(challenge) is not SequentialRunSupervisedChallenge
        or challenge.state is not SequentialRunSupervisedChallengeState.CONSUMED
        or challenge.challenge_id != prepare_result.plan.payload["challenge_id"]
        or challenge.payload["invocation_id"] != prepare_result.plan.payload["invocation_id"]
        or any(
            type(challenge.payload[field_name]) is not str
            for field_name in ("job_id", "run_id", "delegation_id")
        )
    ):
        raise SequentialHttpChallengeStartError(
            SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN
        )
    return SequentialHttpConsumedRunIdentity(
        challenge_id=challenge.challenge_id,
        invocation_id=challenge.payload["invocation_id"],
        job_id=challenge.payload["job_id"],
        run_id=challenge.payload["run_id"],
        delegation_id=challenge.payload["delegation_id"],
        memory_mode=prepare_result.plan.payload["memory_mode"],
    )


def _revalidate_live_execution_result(
    value: object,
    *,
    challenge: SequentialRunSupervisedChallenge,
    prepare_result: SequentialRunPrepareResult,
) -> AgentRunSequentialCommandResult:
    try:
        exact = revalidate_command_result(
            value,
            namespace=AgentRunSequentialCommandNamespace.START,
        )
        expected = {
            "challenge_id": challenge.challenge_id,
            "invocation_id": prepare_result.plan.payload["invocation_id"],
            "job_id": challenge.payload["job_id"],
            "run_id": challenge.payload["run_id"],
            "delegation_id": challenge.payload["delegation_id"],
        }
        if (
            exact.state not in _LIVE_EXECUTION_STATES
            or not exact.lifecycle_present
            or any(
                getattr(exact, field_name) != field_value
                for field_name, field_value in expected.items()
            )
        ):
            raise ValueError
        return exact
    except Exception:
        raise SequentialHttpChallengeStartError(
            SequentialHttpChallengeStartDisposition.OUTCOME_UNKNOWN
        ) from None


__all__ = (
    "ProductionSequentialHttpChallengeOwner",
    "ProductionSequentialHttpChallengeOwnerFactory",
    "SequentialHttpConsumedRunIdentity",
    "SequentialHttpConsumedRunExecutor",
)
