"""Production owner-thread composition for selected-v2 HTTP challenges."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock, get_ident
from typing import NoReturn

from branespace.app.services.agents.runs.sequential.construction.initial.challenge import (
    _open_approved_sequential_response_construction_initial_challenge,
    _open_prepared_local_http_sequential_response_construction_run,
)
from branespace.app.services.agents.runs.sequential.construction.initial.challenge_contracts import (
    ApprovedSequentialRunResponseConstructionInitialChallenge,
    PreparedLocalHttpSequentialResponseConstructionRun,
    SequentialRunResponseConstructionInitialChallengePreparationState,
)
from branespace.app.services.agents.runs.sequential.construction.local_http.production import (
    ProductionSequentialHttpResponseConstructionExecutor,
    _open_production_sequential_http_response_construction_executor,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.attempt import (
    _SequentialResponseConstructionPreparationAttemptOwner,
)
from branespace.app.services.agents.runs.sequential.http.challenge.contracts import (
    HTTP_OWNER_UNAVAILABLE,
    SequentialHttpChallengeAbandonReason,
    SequentialHttpChallengeOwnershipDisposition,
    SequentialHttpChallengeOwnerUnavailableError,
    SequentialHttpInitialApprovalOutcome,
    SequentialHttpResponseConstructionChallengePreparationResult,
    SequentialHttpResponseConstructionInitialApprovalCommand,
    SequentialHttpResponseConstructionStartCommand,
    revalidate_response_construction_prepare_request,
    revalidate_response_construction_prepare_result,
)
from branespace.app.services.agents.runs.sequential.http.challenge.live_control import (
    SequentialHttpLiveControlPublication,
)
from branespace.app.services.agents.runs.sequential.http.commands.metadata import (
    SequentialHttpDurableMetadataClassifier,
)
from branespace.app.services.agents.runs.sequential.http.owner.authority_scope import (
    authority_scope_resolves_to_home,
    constant_time_text_equal,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _local_http_surface,
    _SequentialPreparationSurface,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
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
from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AgentRunSequentialResponseConstructionSelection,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionPrepareRequest,
    SequentialRunResponseConstructionPrepareResult,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_http_idempotency import (
    SequentialHttpConstructionStartIdempotencyInput,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResult,
)

from .ceremony import (
    _apply_verified_web_local_http_response_construction_decision,
    _classify_local_http_response_construction_decision,
    _preflight_local_http_response_construction_start,
    _prepare_and_register_local_http_response_construction_challenge,
)
from .release_custody import (
    _SequentialHttpResponseConstructionStartReleaseCustody,
)
from .transport_destination import (
    _SequentialHttpResponseConstructionLaneProducer,
)

_OWNER_GUARD = object()
_FACTORY_UNAVAILABLE = "production selected-v2 HTTP owner factory is unavailable."


class ProductionSequentialHttpResponseConstructionChallengeOwnerFactory:
    """Thread-safe non-retaining factory for one selected-v2 challenge lane."""

    __slots__ = (
        "_app_home",
        "_computer_process_gates",
        "_create_lock",
        "_metadata_classifier",
        "_model_input_capture",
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
        computer_process_gates: ComputerExecutionProcessGates,
        metadata_classifier: SequentialHttpDurableMetadataClassifier,
        presenter_registry: InMemoryWebShellPresenterRegistry | None,
        shell_origin: str | None,
        model_input_capture=None,
    ) -> None:
        app_home = resolve_home(home)
        source_roots = _canonical_source_roots(plugin_source_roots)
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or not authority_scope_resolves_to_home(
                verified_authority_scope,
                app_home=app_home,
            )
            or type(computer_process_gates) is not ComputerExecutionProcessGates
            or not all(
                callable(getattr(metadata_classifier, name, None))
                for name in ("classify_start", "classify_cancellation")
            )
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
            raise TypeError(_FACTORY_UNAVAILABLE) from None
        self._app_home = app_home
        self._source_roots = source_roots
        self._mounted_runtime = mounted_runtime
        self._verified_authority_scope = verified_authority_scope
        self._computer_process_gates = computer_process_gates
        self._metadata_classifier = metadata_classifier
        self._model_input_capture = model_input_capture
        self._presenter_registry = presenter_registry
        self._shell_origin = shell_origin
        self._create_lock = Lock()

    def create_owner(self) -> ProductionSequentialHttpResponseConstructionChallengeOwner:
        """Preopen every caller-retained custody on the dedicated lane thread."""

        scope: PluginRuntimeOperationScope | None = None
        executor: ProductionSequentialHttpResponseConstructionExecutor | None = None
        with self._create_lock:
            try:
                scope = self._mounted_runtime.open_operation_scope()
                if type(scope) is not PluginRuntimeOperationScope or not scope.active:
                    raise RuntimeError
                source = _open_prepared_local_http_sequential_response_construction_run()
                destination = _open_approved_sequential_response_construction_initial_challenge()
                attempt = _SequentialResponseConstructionPreparationAttemptOwner()
                executor = _open_production_sequential_http_response_construction_executor(
                    app_home=self._app_home,
                    verified_authority_scope=self._verified_authority_scope,
                    computer_process_gates=self._computer_process_gates,
                    metadata_classifier=self._metadata_classifier,
                    model_input_capture=self._model_input_capture,
                )
                return ProductionSequentialHttpResponseConstructionChallengeOwner(
                    _guard=_OWNER_GUARD,
                    app_home=self._app_home,
                    source_roots=self._source_roots,
                    mounted_runtime=self._mounted_runtime,
                    runtime_scope=scope,
                    verified_authority_scope=self._verified_authority_scope,
                    presenter_registry=self._presenter_registry,
                    shell_origin=self._shell_origin,
                    source=source,
                    approved_destination=destination,
                    preparation_attempt=attempt,
                    executor=executor,
                    vault=default_secret_vault_registry(),
                )
            except BaseException:
                if executor is not None:
                    with suppress(BaseException):
                        executor.close()
                if scope is not None:
                    with suppress(BaseException):
                        scope.revoke()
                raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return (
            "<ProductionSequentialHttpResponseConstructionChallengeOwnerFactory material=redacted>"
        )


class ProductionSequentialHttpResponseConstructionChallengeOwner:
    """One thread-affine owner from selected-v2 preparation through settlement."""

    __slots__ = (
        "_app_home",
        "_approved_destination",
        "_closed",
        "_executor",
        "_mounted_runtime",
        "_owner_thread_id",
        "_preparation_attempt",
        "_prepare_called",
        "_prepare_result",
        "_presenter_registry",
        "_runtime_scope",
        "_shell_origin",
        "_source",
        "_source_roots",
        "_start_called",
        "_start_input",
        "_surface",
        "_vault",
        "_verified_authority_scope",
    )
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        app_home: Path,
        source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        runtime_scope: PluginRuntimeOperationScope,
        verified_authority_scope: str,
        presenter_registry: InMemoryWebShellPresenterRegistry | None,
        shell_origin: str | None,
        source: PreparedLocalHttpSequentialResponseConstructionRun,
        approved_destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
        preparation_attempt: _SequentialResponseConstructionPreparationAttemptOwner,
        executor: ProductionSequentialHttpResponseConstructionExecutor,
        vault: object,
    ) -> None:
        if (
            _guard is not _OWNER_GUARD
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(runtime_scope) is not PluginRuntimeOperationScope
            or not runtime_scope.active
            or type(source) is not PreparedLocalHttpSequentialResponseConstructionRun
            or type(approved_destination)
            is not ApprovedSequentialRunResponseConstructionInitialChallenge
            or type(preparation_attempt)
            is not _SequentialResponseConstructionPreparationAttemptOwner
            or type(executor) is not ProductionSequentialHttpResponseConstructionExecutor
        ):
            raise TypeError(_FACTORY_UNAVAILABLE) from None
        self._app_home = app_home
        self._source_roots = source_roots
        self._mounted_runtime = mounted_runtime
        self._runtime_scope = runtime_scope
        self._verified_authority_scope = verified_authority_scope
        self._presenter_registry = presenter_registry
        self._shell_origin = shell_origin
        self._source = source
        self._approved_destination = approved_destination
        self._preparation_attempt = preparation_attempt
        self._executor = executor
        self._vault = vault
        self._owner_thread_id = get_ident()
        self._prepare_called = False
        self._prepare_result = None
        self._surface = None
        self._start_input = None
        self._start_called = False
        self._closed = False

    def prepare_response_construction(
        self,
        request: SequentialRunResponseConstructionPrepareRequest,
    ) -> SequentialHttpResponseConstructionChallengePreparationResult:
        """Prepare once and retain the exact source instead of returning custody."""

        self._require_open_owner()
        if self._prepare_called:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        self._prepare_called = True
        try:
            exact_request = revalidate_response_construction_prepare_request(request)
            payload = exact_request.payload
            presenter_session_id = payload["presenter_session_id"]
            surface = _local_http_surface(
                verified_authority_scope=self._verified_authority_scope,
                shell_origin=(self._shell_origin if presenter_session_id is not None else None),
                presenter_registry=(
                    self._presenter_registry if presenter_session_id is not None else None
                ),
                presenter_session_id=presenter_session_id,
                computer_predicates=payload["computer_predicates"],
            )
            self._surface = surface
            memory_selectors = _memory_selectors(payload)
            state = _prepare_and_register_local_http_response_construction_challenge(
                source=self._source,
                attempt=self._preparation_attempt,
                surface=surface,
                selection=AgentRunSequentialResponseConstructionSelection(
                    payload["response_construction_selection"]
                ),
                home=self._app_home,
                plugin_source_roots=self._source_roots,
                mounted_runtime=self._mounted_runtime,
                runtime_scope=self._runtime_scope,
                vault=self._vault,
                agent_provider_id=payload["agent_provider_id"],
                model_provider_id=payload["model_provider_id"],
                model_id=payload["model_id"],
                memory_selectors=memory_selectors,
                resource_reference=payload["resource_reference"],
                computer_cwd=payload["computer_cwd"],
                computer_predicates=payload["computer_predicates"],
                computer_allowance=payload["computer_allowance"],
                delegation_lifetime_seconds=payload["delegation_lifetime_seconds"],
                request_payload=payload["request"],
            )
            if type(state) is not (
                SequentialRunResponseConstructionInitialChallengePreparationState
            ):
                raise TypeError
            if state is (
                SequentialRunResponseConstructionInitialChallengePreparationState.PREPARED
            ):
                prepare_result = revalidate_response_construction_prepare_result(
                    self._source._prepare_result
                )
                self._prepare_result = prepare_result
                self._preparation_attempt = None
            elif state is not (
                SequentialRunResponseConstructionInitialChallengePreparationState.CLEANUP_REQUIRED
            ):
                self._preparation_attempt = None
                prepare_result = None
            else:
                prepare_result = None
            return SequentialHttpResponseConstructionChallengePreparationResult(
                state=state,
                prepare_result=prepare_result,
            )
        except BaseException:
            request = None  # type: ignore[assignment]
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None

    def decide_response_construction_initial_approval(
        self,
        command: SequentialHttpResponseConstructionInitialApprovalCommand,
    ) -> SequentialHttpInitialApprovalOutcome:
        self._require_open_owner()
        try:
            prepare_result, surface = self._require_prepared(command.challenge_packet.challenge_id)
            if type(command) is not SequentialHttpResponseConstructionInitialApprovalCommand:
                raise TypeError
            result, retained = _apply_verified_web_local_http_response_construction_decision(
                source=self._source,
                destination=self._approved_destination,
                surface=surface,
                host_generation_id=(self._mounted_runtime.computer_resources.host_generation_id),
                challenge_packet=command.challenge_packet,
                decision=command.decision,
                presenter_proof=command.presenter_proof,
                now=_current_utc_timestamp(),
            )
            exact = _exact_decision(result, prepare_result=prepare_result)
            return SequentialHttpInitialApprovalOutcome(
                result=exact,
                ownership_disposition=(
                    SequentialHttpChallengeOwnershipDisposition.RETAIN_PREPARED
                    if retained
                    else SequentialHttpChallengeOwnershipDisposition.ABANDON
                ),
            )
        except BaseException:
            command = None  # type: ignore[assignment]
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None

    def classify_response_construction_initial_approval(
        self,
    ) -> SequentialHttpInitialApprovalOutcome:
        self._require_open_owner()
        try:
            prepare_result, _surface = self._require_prepared()
            result, retained = _classify_local_http_response_construction_decision(
                source=self._source,
                destination=self._approved_destination,
                challenge_packet=prepare_result.challenge_packet,
                now=_current_utc_timestamp(),
            )
            exact = _exact_decision(result, prepare_result=prepare_result)
            return SequentialHttpInitialApprovalOutcome(
                result=exact,
                ownership_disposition=(
                    SequentialHttpChallengeOwnershipDisposition.RETAIN_PREPARED
                    if retained
                    else SequentialHttpChallengeOwnershipDisposition.ABANDON
                ),
            )
        except BaseException:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None

    def preflight_response_construction_start(
        self,
        command: SequentialHttpResponseConstructionStartCommand,
        *,
        verified_authority_scope: str,
    ) -> SequentialHttpConstructionStartIdempotencyInput:
        self._require_open_owner()
        try:
            if type(command) is not SequentialHttpResponseConstructionStartCommand:
                raise TypeError
            prepare_result, _surface = self._require_prepared(command.challenge_packet.challenge_id)
            if not constant_time_text_equal(
                verified_authority_scope,
                self._verified_authority_scope,
            ):
                raise ValueError
            value = _preflight_local_http_response_construction_start(
                source=self._source,
                destination=self._approved_destination,
                challenge_packet=command.challenge_packet,
                verified_authority_scope=verified_authority_scope,
                now=_current_utc_timestamp(),
            )
            exact = SequentialHttpConstructionStartIdempotencyInput(value.payload)
            plan = prepare_result.plan.payload
            if (
                exact != value
                or exact.challenge_id != plan["challenge_id"]
                or exact.invocation_id != plan["invocation_id"]
                or exact.plan_commitment != prepare_result.plan_commitment
            ):
                raise ValueError
            self._start_input = exact
            return exact
        except BaseException:
            command = verified_authority_scope = None  # type: ignore[assignment]
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None

    def start_response_construction(
        self,
        command: SequentialHttpResponseConstructionStartCommand,
        *,
        command_input: SequentialHttpConstructionStartIdempotencyInput,
        release_custody: _SequentialHttpResponseConstructionStartReleaseCustody,
        live_control: SequentialHttpLiveControlPublication,
        response_producer: _SequentialHttpResponseConstructionLaneProducer,
    ) -> None:
        self._require_open_owner()
        try:
            prepare_result, _surface = self._require_prepared(command.challenge_packet.challenge_id)
            exact = SequentialHttpConstructionStartIdempotencyInput(command_input.payload)
            if (
                type(command) is not SequentialHttpResponseConstructionStartCommand
                or type(command_input) is not SequentialHttpConstructionStartIdempotencyInput
                or exact != command_input
                or self._start_input != exact
                or command.challenge_packet != prepare_result.challenge_packet
                or type(release_custody)
                is not _SequentialHttpResponseConstructionStartReleaseCustody
                or type(live_control) is not SequentialHttpLiveControlPublication
                or type(response_producer) is not _SequentialHttpResponseConstructionLaneProducer
                or not response_producer._admits_command_input(exact)
                or self._start_called
            ):
                raise ValueError
            self._start_called = True
            self._executor.start(
                approved=self._approved_destination,
                command_input=exact,
                release_custody=release_custody,
                live_control=live_control,
                response_producer=response_producer,
            )
        except BaseException:
            command = command_input = release_custody = None  # type: ignore[assignment]
            live_control = response_producer = None  # type: ignore[assignment]
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None

    def abandon(self, reason: SequentialHttpChallengeAbandonReason) -> None:
        if type(reason) is not SequentialHttpChallengeAbandonReason:
            raise TypeError(HTTP_OWNER_UNAVAILABLE) from None
        self._settle(abandon=True)

    def close(self) -> None:
        self._settle(abandon=False)

    def _require_prepared(
        self,
        challenge_id: str | None = None,
    ) -> tuple[SequentialRunResponseConstructionPrepareResult, _SequentialPreparationSurface]:
        prepare_result = self._prepare_result
        surface = self._surface
        if (
            type(prepare_result) is not SequentialRunResponseConstructionPrepareResult
            or type(surface) is not _SequentialPreparationSurface
            or (
                challenge_id is not None
                and prepare_result.challenge_packet.challenge_id != challenge_id
            )
        ):
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)
        return prepare_result, surface

    def _settle(self, *, abandon: bool) -> None:
        self._require_owner_thread()
        if self._closed:
            return
        try:
            if abandon:
                self._executor.abandon()
            else:
                self._executor.close()
            attempt = self._preparation_attempt
            if attempt is not None:
                _settle_preparation_attempt(attempt)
                self._preparation_attempt = None
            source = self._source
            destination = self._approved_destination
            if source is not None or destination is not None:
                _settle_prepared_source(source, destination=destination)
            self._prepare_result = None
            self._source = None
            self._approved_destination = None
            self._start_input = None
            self._surface = None
            self._runtime_scope.revoke()
            if self._runtime_scope.active:
                raise RuntimeError
            self._closed = True
        except BaseException:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE) from None

    def _require_open_owner(self) -> None:
        self._require_owner_thread()
        if self._closed or not self._runtime_scope.active:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)

    def _require_owner_thread(self) -> None:
        if get_ident() != self._owner_thread_id:
            raise SequentialHttpChallengeOwnerUnavailableError(HTTP_OWNER_UNAVAILABLE)

    def __copy__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE) from None

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE) from None

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(HTTP_OWNER_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<ProductionSequentialHttpResponseConstructionChallengeOwner material=redacted>"


def _canonical_source_roots(value: Iterable[Path]) -> tuple[Path, ...]:
    if isinstance(value, str | bytes | Path):
        raise TypeError(_FACTORY_UNAVAILABLE) from None
    try:
        roots = tuple(Path(root).expanduser().resolve() for root in value)
    except BaseException:
        raise TypeError(_FACTORY_UNAVAILABLE) from None
    if len(roots) != len(set(roots)):
        raise ValueError(_FACTORY_UNAVAILABLE) from None
    return roots


def _memory_selectors(payload: object) -> tuple[object, object, object] | None:
    if not isinstance(payload, dict) and not hasattr(payload, "__getitem__"):
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    mode = payload["memory_mode"]  # type: ignore[index]
    if mode == "disabled":
        if any(
            payload[name] is not None  # type: ignore[index]
            for name in (
                "memory_recall_provider_id",
                "memory_observe_provider_id",
                "memory_scope_id",
            )
        ):
            raise ValueError(HTTP_OWNER_UNAVAILABLE)
        return None
    if mode != "bound":
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    selectors = (
        payload["memory_recall_provider_id"],  # type: ignore[index]
        payload["memory_observe_provider_id"],  # type: ignore[index]
        payload["memory_scope_id"],  # type: ignore[index]
    )
    if any(type(value) is not str or not value for value in selectors):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return selectors


def _exact_decision(
    value: object,
    *,
    prepare_result: SequentialRunResponseConstructionPrepareResult,
) -> SequentialRunApprovalDecisionResult:
    if type(value) is not SequentialRunApprovalDecisionResult:
        raise TypeError(HTTP_OWNER_UNAVAILABLE)
    exact = SequentialRunApprovalDecisionResult(value.payload)
    if (
        exact != value
        or exact.payload["challenge_id"] != prepare_result.challenge_packet.challenge_id
    ):
        raise ValueError(HTTP_OWNER_UNAVAILABLE)
    return exact


def _approval_pair_terminal(
    source: PreparedLocalHttpSequentialResponseConstructionRun,
    *,
    destination: ApprovedSequentialRunResponseConstructionInitialChallenge,
) -> bool:
    try:
        with source._lock, destination._lock:
            return (source._state, destination._state) in {
                ("acknowledged", "acknowledged"),
                ("abandoned", "abandoned"),
            }
    except BaseException:
        return False


def _settle_prepared_source(
    source: object,
    *,
    destination: object,
) -> None:
    if (
        type(source) is not PreparedLocalHttpSequentialResponseConstructionRun
        or type(destination) is not ApprovedSequentialRunResponseConstructionInitialChallenge
    ):
        if source is None and destination is None:
            return
        raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
    if _approval_pair_terminal(source, destination=destination):
        return
    with source._lock:
        state = source._state
        registration = source._registration_source
    if state == "prepared_deposited":
        if registration is None:
            raise RuntimeError(HTTP_OWNER_UNAVAILABLE)
        with registration._lock:
            transferred = registration._state == "transferred"
        if not transferred:
            return
        source._publish_registered_preparation(registration=registration)
        state = "ready"
    if state in {"ready", "verifying_approval", "approved_published"}:
        source._complete_approval_abandon(destination)
        return
    if state in {"new", "registration_bound", "preparation_claiming"}:
        return
    if not _approval_pair_terminal(source, destination=destination):
        raise RuntimeError(HTTP_OWNER_UNAVAILABLE)


def _settle_preparation_attempt(
    attempt: _SequentialResponseConstructionPreparationAttemptOwner,
) -> None:
    with attempt._lock:
        state = attempt._state
    if state in {"new", "acknowledged", "cleaned"}:
        return
    attempt.settle_cleanup()


def _current_utc_timestamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


__all__ = (
    "ProductionSequentialHttpResponseConstructionChallengeOwner",
    "ProductionSequentialHttpResponseConstructionChallengeOwnerFactory",
)
