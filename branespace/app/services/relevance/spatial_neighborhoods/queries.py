from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Any, Literal, Protocol

from branespace.app.services.extensions.management.lifecycle.queries import (
    activation_statuses_for_home,
    lifecycle_records_for_home,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    current_runtime_loading_result,
)
from branespace.app.services.extensions.runtime.loading.dtos import ActivatedPluginManifestDigest
from branespace.app.services.extensions.runtime.loading.queries import (
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
    inspect_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocations import invoke_capability_provider
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    SpatialSemanticCandidateRecord,
    SpatialSemanticCandidateSnapshot,
    SpatialSemanticCandidateStoreError,
    read_spatial_semantic_candidate_snapshot,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnValidationError,
    validate_uuid,
)
from branespace.kernel.domain.extensions.plugins import PluginLifecycleState
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CANDIDATE_ITEMS,
    MAX_SPATIAL_CANDIDATE_TEXT_BYTES,
    MAX_SPATIAL_CONTENT_OBJECT_BYTES,
    MAX_SPATIAL_FOCUS_ITEMS,
    MAX_SPATIAL_FOCUS_TEXT_BYTES,
    MAX_SPATIAL_FOCUS_TURNS,
    MAX_SPATIAL_NEIGHBORS,
    MAX_SPATIAL_PREVIEW_CHARACTERS,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
    SpatialSemanticNeighborhoodContractValidationError,
    SpatialSemanticNeighborhoodRankRequest,
    SpatialSemanticNeighborhoodRankResponse,
    validate_rank_response_for_request,
)
from branespace.kernel.domain.substrate.message_content import (
    MessageContentValidationError,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectIdValidationError,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)

from .dtos import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_PROJECTION_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_PROJECTION_SCHEMA_VERSION,
    SpatialSemanticNeighborhoodEdge,
    SpatialSemanticNeighborhoodNode,
    SpatialSemanticNeighborhoodProvider,
    SpatialSemanticNeighborhoodQuery,
    SpatialSemanticNeighborhoodResult,
)

_ALLOWED_ORIGINS = frozenset((LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN))
_SPACE_PATTERN = re.compile(r"\s+")
DEFAULT_SPATIAL_PROVIDER_DEADLINE_SECONDS = 2.0

_DeadlineState = Literal["completed", "busy", "failed", "timed_out"]


@dataclass(frozen=True, slots=True)
class SpatialProviderDeadlineResult:
    state: _DeadlineState
    invocation: CapabilityProviderInvocationResult | None = None


class SpatialProviderInvocationLane:
    """Run at most one provider call while bounding how long its caller waits.

    Python cannot safely preempt an arbitrary in-process provider handler.  A
    deadline therefore abandons only the result: the daemon worker may settle
    after the caller has received ``timed_out``.  The single-flight gate keeps
    that honest non-cancellation behavior from creating unbounded workers, and
    a late result is never published by a later query.
    """

    __slots__ = ("_in_flight", "_lock")

    def __init__(self) -> None:
        self._lock = Lock()
        self._in_flight = False

    def invoke(
        self,
        operation: Callable[[], CapabilityProviderInvocationResult],
        *,
        deadline_seconds: float,
    ) -> SpatialProviderDeadlineResult:
        _validate_deadline(deadline_seconds)
        completion = Event()
        outcome: list[SpatialProviderDeadlineResult] = []
        with self._lock:
            if self._in_flight:
                return SpatialProviderDeadlineResult(state="busy")
            self._in_flight = True

        def run() -> None:
            try:
                invocation = operation()
                outcome.append(
                    SpatialProviderDeadlineResult(
                        state="completed",
                        invocation=invocation,
                    )
                )
            except BaseException:
                outcome.append(SpatialProviderDeadlineResult(state="failed"))
            finally:
                with self._lock:
                    self._in_flight = False
                completion.set()

        worker = Thread(
            target=run,
            name="branespace-spatial-provider-invocation",
            daemon=True,
        )
        try:
            worker.start()
        except Exception:
            with self._lock:
                self._in_flight = False
            return SpatialProviderDeadlineResult(state="failed")

        if not completion.wait(deadline_seconds):
            return SpatialProviderDeadlineResult(state="timed_out")
        if len(outcome) != 1:
            return SpatialProviderDeadlineResult(state="failed")
        return outcome[0]


class SpatialSemanticNeighborhoodError(RuntimeError):
    """Base error for the transport-neutral spatial query."""


class SpatialSemanticNeighborhoodNotFound(SpatialSemanticNeighborhoodError):
    pass


class SpatialSemanticNeighborhoodConflict(SpatialSemanticNeighborhoodError):
    pass


class SpatialSemanticNeighborhoodUnavailable(SpatialSemanticNeighborhoodError):
    pass


class _ProviderInvoker(Protocol):
    def __call__(
        self,
        *,
        home: Path | None,
        caller_plugin_id: str,
        capability_name: str,
        command_origin: str,
        payload: Any,
        provider_id: str | None = None,
        plugin_source_roots: Iterable[Path] = (),
        runtime_loading_result: Any | None = None,
    ) -> CapabilityProviderInvocationResult: ...


class _ProviderPreflightInspector(Protocol):
    def __call__(
        self,
        *,
        home: Path | None,
        caller_plugin_id: str,
        capability_name: str,
        command_origin: str,
        provider_id: str | None = None,
        plugin_source_roots: Iterable[Path] = (),
        runtime_loading_result: Any | None = None,
    ) -> CapabilityInvocationPreflightInspectionResult: ...


class _ProviderRuntimeRouteSealer(Protocol):
    def __call__(
        self,
        *,
        runtime_snapshot: PluginRuntimeLoadingResult,
        provider_id: str,
        provider_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        contract_steward_plugin_id: str,
        contract_id: str,
        contract_digest: str,
        require_context: bool,
    ) -> object: ...


class _ProviderRuntimeRouteRevalidator(Protocol):
    def __call__(
        self,
        *,
        runtime_snapshot: PluginRuntimeLoadingResult,
        seal: object,
    ) -> None: ...


class _ProviderDurableLifecycleInspector(Protocol):
    def __call__(
        self,
        *,
        app_home: Path,
        plugin_id: str,
    ) -> ActivatedPluginManifestDigest | None: ...


@dataclass(frozen=True, slots=True)
class _ProviderSelection:
    state: Literal["ready", "denied", "unavailable"]
    provider: SpatialSemanticNeighborhoodProvider | None = None
    runtime_snapshot: PluginRuntimeLoadingResult | None = None
    runtime_route: object | None = None


@dataclass(frozen=True, slots=True)
class _MaterializedItem:
    message_id: str
    session_id: str
    turn_id: str
    role: str
    text: str
    created_at: str
    event_sequence: int
    session_title: str | None
    is_focus: bool

    def provider_payload(self) -> Mapping[str, Any]:
        return {
            "message_id": self.message_id,
            "session_id": self.session_id,
            "text": self.text,
        }


def _inspect_durable_plugin_runtime_identity(
    *,
    app_home: Path,
    plugin_id: str,
) -> ActivatedPluginManifestDigest | None:
    """Read current durable admission without remounting or importing a plugin.

    A running process may retain an immutable handler snapshot after another
    local process disables or replaces the plugin.  That snapshot remains
    executable code, but it no longer has durable lifecycle authority.  Join
    the current lifecycle record and latest activation event to the exact
    loaded artifact identity so a query fails closed immediately on drift.
    """

    lifecycle_records, lifecycle_error = lifecycle_records_for_home(app_home)
    activation_statuses, activation_error = activation_statuses_for_home(app_home)
    if lifecycle_error is not None or activation_error is not None:
        return None
    records = tuple(record for record in lifecycle_records if record.plugin_id == plugin_id)
    if len(records) != 1:
        return None
    record = records[0]
    status = activation_statuses.get(plugin_id)
    if (
        record.state is not PluginLifecycleState.ENABLED
        or status is None
        or not status.activated
        or status.version != record.version
    ):
        return None
    try:
        return ActivatedPluginManifestDigest(
            plugin_id=plugin_id,
            manifest_digest=status.manifest_digest,
            runtime_artifact_revision=status.runtime_artifact_revision,
        )
    except TypeError, ValueError:
        return None


class SpatialSemanticNeighborhoodService:
    """Build a bounded derived cross-session neighborhood through one exact provider."""

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: (PluginRuntimeLoadingResult | MountedPluginRuntime | None) = None,
        provider_invoker: _ProviderInvoker = invoke_capability_provider,
        provider_preflight_inspector: _ProviderPreflightInspector = (
            inspect_capability_invocation_preflight
        ),
        provider_runtime_route_sealer: _ProviderRuntimeRouteSealer = (
            _seal_exact_provider_runtime_route
        ),
        provider_runtime_route_revalidator: _ProviderRuntimeRouteRevalidator = (
            _revalidate_exact_provider_runtime_route
        ),
        provider_durable_lifecycle_inspector: _ProviderDurableLifecycleInspector = (
            _inspect_durable_plugin_runtime_identity
        ),
        provider_invocation_lane: SpatialProviderInvocationLane | None = None,
        provider_deadline_seconds: float = DEFAULT_SPATIAL_PROVIDER_DEADLINE_SECONDS,
    ) -> None:
        self._app_home = resolve_home(app_home)
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_source = runtime_loading_result
        self._provider_invoker = provider_invoker
        self._provider_preflight_inspector = provider_preflight_inspector
        self._provider_runtime_route_sealer = provider_runtime_route_sealer
        self._provider_runtime_route_revalidator = provider_runtime_route_revalidator
        self._provider_durable_lifecycle_inspector = provider_durable_lifecycle_inspector
        self._provider_invocation_lane = provider_invocation_lane or SpatialProviderInvocationLane()
        self._provider_deadline_seconds = provider_deadline_seconds

    def query(
        self,
        query: SpatialSemanticNeighborhoodQuery,
    ) -> SpatialSemanticNeighborhoodResult:
        focus_session_id = _uuid(query.focus_session_id, "focus_session_id")
        focus_turn_id = (
            None if query.focus_turn_id is None else _uuid(query.focus_turn_id, "focus_turn_id")
        )
        if query.command_origin not in _ALLOWED_ORIGINS:
            raise SpatialSemanticNeighborhoodConflict("command_origin is unsupported.")
        if (
            type(query.max_neighbors) is not int
            or not 1 <= query.max_neighbors <= MAX_SPATIAL_NEIGHBORS
        ):
            raise SpatialSemanticNeighborhoodConflict("max_neighbors must be between 1 and 24.")

        snapshot = self._read_snapshot(
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
        )
        if snapshot.focus_archived:
            raise SpatialSemanticNeighborhoodConflict("focus session is archived.")
        if focus_turn_id is not None and not snapshot.focus_records:
            raise SpatialSemanticNeighborhoodNotFound("focus turn was not found or is incomplete.")
        if not snapshot.focus_records:
            selection = self._select_provider(query.command_origin)
            if selection.state != "ready":
                return self._provider_selection_failure(
                    selection=selection,
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    source_watermark=0,
                    truncated=False,
                )
            if not self._canonical_input_is_current(
                snapshot=snapshot,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                focus_items=(),
                focus_truncated=False,
                candidate_items=(),
                candidates_truncated=False,
            ):
                return self._canonical_input_drift_result(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    source_watermark=0,
                    provider=selection.provider,
                )
            if not self._provider_runtime_route_is_current(selection):
                return self._provider_runtime_drift_result(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    source_watermark=0,
                    provider=selection.provider,
                )
            return self._result(
                state="empty",
                reason_code="focus_has_no_completed_turns",
                reason="The focus session has no completed turns yet.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=0,
                truncated=False,
                provider=selection.provider,
            )

        focus_items, focus_truncated = self._materialize_records(
            snapshot.focus_records,
            is_focus=True,
            maximum_items=MAX_SPATIAL_FOCUS_ITEMS,
            maximum_text_bytes=MAX_SPATIAL_FOCUS_TEXT_BYTES,
        )
        if not focus_items:
            return self._result(
                state="unavailable",
                reason_code="focus_content_unavailable",
                reason="Completed focus content is unavailable to the bounded local projection.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                truncated=True,
            )
        candidate_items, candidates_truncated = self._materialize_records(
            snapshot.candidate_records,
            is_focus=False,
            maximum_items=MAX_SPATIAL_CANDIDATE_ITEMS,
            maximum_text_bytes=MAX_SPATIAL_CANDIDATE_TEXT_BYTES,
        )
        truncated = (
            focus_truncated
            or candidates_truncated
            or len(snapshot.focus_records) == MAX_SPATIAL_FOCUS_TURNS
        )
        if not candidate_items:
            selection = self._select_provider(query.command_origin)
            if selection.state != "ready":
                return self._provider_selection_failure(
                    selection=selection,
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    source_watermark=_watermark(snapshot),
                    truncated=truncated,
                    nodes=tuple(_node(item) for item in focus_items),
                )
            if not self._canonical_input_is_current(
                snapshot=snapshot,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                focus_items=focus_items,
                focus_truncated=focus_truncated,
                candidate_items=(),
                candidates_truncated=candidates_truncated,
            ):
                return self._canonical_input_drift_result(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    source_watermark=_watermark(snapshot),
                    provider=selection.provider,
                    nodes=tuple(_node(item) for item in focus_items),
                )
            if not self._provider_runtime_route_is_current(selection):
                return self._provider_runtime_drift_result(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    source_watermark=_watermark(snapshot),
                    provider=selection.provider,
                    nodes=tuple(_node(item) for item in focus_items),
                )
            return self._result(
                state="empty",
                reason_code="no_cross_session_candidates",
                reason="No eligible completed turns exist in another active session.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                truncated=truncated,
                provider=selection.provider,
                nodes=tuple(_node(item) for item in focus_items),
            )

        selection = self._select_provider(query.command_origin)
        if selection.state != "ready":
            return self._provider_selection_failure(
                selection=selection,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                truncated=truncated,
                nodes=tuple(_node(item) for item in focus_items),
            )
        provider = selection.provider
        if provider is None or selection.runtime_snapshot is None:
            return self._provider_selection_failure(
                selection=_ProviderSelection(state="unavailable"),
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                truncated=truncated,
                nodes=tuple(_node(item) for item in focus_items),
            )
        if not self._canonical_input_is_current(
            snapshot=snapshot,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            focus_items=focus_items,
            focus_truncated=focus_truncated,
            candidate_items=candidate_items,
            candidates_truncated=candidates_truncated,
        ):
            return self._canonical_input_drift_result(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                provider=provider,
                nodes=tuple(_node(item) for item in focus_items),
            )
        if not self._provider_runtime_route_is_current(selection):
            return self._provider_runtime_drift_result(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                provider=provider,
                nodes=tuple(_node(item) for item in focus_items),
            )

        request_payload: dict[str, Any] = {
            "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
            "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
            "focus_session_id": focus_session_id,
            "max_neighbors": query.max_neighbors,
            "focus_items": [item.provider_payload() for item in focus_items],
            "candidate_items": [item.provider_payload() for item in candidate_items],
        }
        if focus_turn_id is not None:
            request_payload["focus_turn_id"] = focus_turn_id
        request = SpatialSemanticNeighborhoodRankRequest(request_payload)
        deadline_result = self._provider_invocation_lane.invoke(
            lambda: self._invoke_selected_provider(
                selection=selection,
                command_origin=query.command_origin,
                payload=request.payload,
            ),
            deadline_seconds=self._provider_deadline_seconds,
        )
        if deadline_result.state != "completed":
            if deadline_result.state == "timed_out":
                reason_code = "provider_deadline_exceeded"
                reason = "The local semantic-neighborhood provider exceeded its bounded deadline."
            elif deadline_result.state == "busy":
                reason_code = "provider_invocation_in_flight"
                reason = "A prior local semantic-neighborhood provider attempt is still settling."
            else:
                reason_code = "provider_invocation_unavailable"
                reason = "The local semantic-neighborhood provider could not be invoked."
            return self._result(
                state="unavailable",
                reason_code=reason_code,
                reason=reason,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                truncated=truncated,
                provider=provider,
                nodes=tuple(_node(item) for item in focus_items),
            )
        invocation = deadline_result.invocation
        if type(invocation) is not CapabilityProviderInvocationResult:
            return self._result(
                state="unavailable",
                reason_code="provider_invocation_unavailable",
                reason="The local semantic-neighborhood provider could not be invoked.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                truncated=truncated,
                provider=provider,
                nodes=tuple(_node(item) for item in focus_items),
            )

        if not self._provider_runtime_route_is_current(selection):
            return self._provider_runtime_drift_result(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                provider=provider,
                nodes=tuple(_node(item) for item in focus_items),
            )

        response_envelope = invocation.response_envelope
        claimed_provider_plugin_id = (
            getattr(response_envelope, "provider_plugin_id", None)
            if response_envelope is not None
            else None
        )
        provider_plugin_id = (
            claimed_provider_plugin_id if type(claimed_provider_plugin_id) is str else None
        )
        if invocation.invocation_state != "succeeded" or response_envelope is None:
            denied = invocation.invocation_state in {
                "command_denied",
                "admission_denied",
                "permission_denied",
            }
            return self._result(
                state="denied" if denied else "unavailable",
                reason_code=f"provider_{invocation.invocation_state}",
                reason=(
                    "Core did not admit the exact local semantic-neighborhood provider."
                    if denied
                    else "The exact local semantic-neighborhood provider is unavailable."
                ),
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                truncated=truncated,
                provider=provider,
                nodes=tuple(_node(item) for item in focus_items),
            )
        if provider_plugin_id != provider.provider_plugin_id:
            return self._result(
                state="unavailable",
                reason_code="provider_provenance_invalid",
                reason=("The semantic-neighborhood provider response provenance is unavailable."),
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                truncated=truncated,
                provider=provider,
                nodes=tuple(_node(item) for item in focus_items),
            )
        try:
            response = SpatialSemanticNeighborhoodRankResponse.from_payload(response_envelope.data)
            validate_rank_response_for_request(request, response)
        except SpatialSemanticNeighborhoodContractValidationError:
            return self._result(
                state="unavailable",
                reason_code="provider_response_invalid",
                reason="The semantic-neighborhood provider returned an invalid bounded response.",
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                truncated=truncated,
                provider=provider,
                nodes=tuple(_node(item) for item in focus_items),
            )

        if not self._canonical_input_is_current(
            snapshot=snapshot,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            focus_items=focus_items,
            focus_truncated=focus_truncated,
            candidate_items=candidate_items,
            candidates_truncated=candidates_truncated,
        ):
            return self._canonical_input_drift_result(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                source_watermark=_watermark(snapshot),
                provider=provider,
                nodes=tuple(_node(item) for item in focus_items),
            )

        item_by_id = {item.message_id: item for item in (*focus_items, *candidate_items)}
        ranked = sorted(
            response.neighbors,
            key=lambda neighbor: (
                -neighbor["score_micros"],
                neighbor["target_session_id"],
                neighbor["target_message_id"],
                neighbor["source_message_id"],
            ),
        )[: query.max_neighbors]
        edges = tuple(
            SpatialSemanticNeighborhoodEdge(
                source_brane_id=neighbor["source_message_id"],
                target_brane_id=neighbor["target_message_id"],
                kind="semantic_similarity",
                score=neighbor["score_micros"] / 1_000_000,
                rank=rank,
            )
            for rank, neighbor in enumerate(ranked, start=1)
        )
        node_ids = {
            *(item.message_id for item in focus_items),
            *(edge.target_brane_id for edge in edges),
        }
        nodes = tuple(
            sorted(
                (_node(item) for item in item_by_id.values() if item.message_id in node_ids),
                key=lambda node: node.brane_id,
            )
        )
        return self._result(
            state="ready" if edges else "empty",
            reason_code=None if edges else "no_semantic_neighbors",
            reason=None if edges else "The local provider found no related cross-session messages.",
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            source_watermark=_watermark(snapshot),
            truncated=truncated or len(response.neighbors) == query.max_neighbors,
            provider=provider,
            nodes=nodes,
            edges=edges,
        )

    def _select_provider(self, command_origin: str) -> _ProviderSelection:
        """Admit and seal the exact activated provider artifact without invoking it."""

        try:
            supplied_runtime_snapshot = self._current_runtime_snapshot()
            preflight = self._provider_preflight_inspector(
                home=self._app_home,
                caller_plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
                capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
                command_origin=command_origin,
                provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=supplied_runtime_snapshot,
            )
        except Exception:
            return _ProviderSelection(state="unavailable")
        if type(preflight) is not CapabilityInvocationPreflightInspectionResult:
            return _ProviderSelection(state="unavailable")
        provider_plugin_id = preflight.selected_provider_plugin_id
        provider = (
            SpatialSemanticNeighborhoodProvider(
                provider_id=preflight.selected_provider_id,
                provider_plugin_id=provider_plugin_id,
                capability_name=preflight.selected_capability_name,
            )
            if (
                preflight.selected_provider_id
                == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID
                and provider_plugin_id == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID
                and preflight.selected_capability_name
                == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME
            )
            else None
        )
        if (
            preflight.preflight_state == "ready"
            and preflight.command_allowed is True
            and preflight.caller_plugin_id == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID
            and preflight.capability_name == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME
            and preflight.requested_provider_id
            == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID
            and preflight.permission_allowed is True
            and preflight.selected_risk_class == RiskClass.LOW.value
            and preflight.caller_active is True
            and preflight.caller_declares_capability is True
            and preflight.selected_provider_handler_registered is True
            and preflight.handler_ready is True
            and provider is not None
        ):
            runtime_snapshot = preflight.runtime_loading_result
            if type(runtime_snapshot) is not PluginRuntimeLoadingResult or (
                supplied_runtime_snapshot is not None
                and runtime_snapshot is not supplied_runtime_snapshot
            ):
                return _ProviderSelection(state="unavailable", provider=provider)
            try:
                runtime_route = self._provider_runtime_route_sealer(
                    runtime_snapshot=runtime_snapshot,
                    provider_id=provider.provider_id,
                    provider_plugin_id=provider.provider_plugin_id,
                    capability_name=provider.capability_name,
                    risk_class=RiskClass.LOW,
                    contract_steward_plugin_id=(
                        SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID
                    ),
                    contract_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_ID,
                    contract_digest=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
                    require_context=False,
                )
                self._provider_runtime_route_revalidator(
                    runtime_snapshot=runtime_snapshot,
                    seal=runtime_route,
                )
            except Exception:
                return _ProviderSelection(state="unavailable", provider=provider)
            return _ProviderSelection(
                state="ready",
                provider=provider,
                runtime_snapshot=runtime_snapshot,
                runtime_route=runtime_route,
            )
        if preflight.preflight_state in {"command_denied", "admission_denied"}:
            return _ProviderSelection(state="denied", provider=provider)
        return _ProviderSelection(state="unavailable", provider=provider)

    def _current_runtime_snapshot(self) -> PluginRuntimeLoadingResult | None:
        source = self._runtime_source
        if source is None:
            return None
        return current_runtime_loading_result(source)

    def _invoke_selected_provider(
        self,
        *,
        selection: _ProviderSelection,
        command_origin: str,
        payload: Mapping[str, Any],
    ) -> CapabilityProviderInvocationResult:
        """Revalidate the sealed route immediately before the admitted call."""

        if (
            not self._provider_runtime_route_is_current(selection)
            or selection.runtime_snapshot is None
        ):
            raise SpatialSemanticNeighborhoodUnavailable(
                "exact provider runtime route changed before invocation."
            )
        return self._provider_invoker(
            home=self._app_home,
            caller_plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
            capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
            command_origin=command_origin,
            payload=payload,
            provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
            plugin_source_roots=self._plugin_source_roots,
            runtime_loading_result=selection.runtime_snapshot,
        )

    def _provider_runtime_route_is_current(
        self,
        selection: _ProviderSelection,
    ) -> bool:
        runtime_snapshot = selection.runtime_snapshot
        runtime_route = selection.runtime_route
        if (
            selection.state != "ready"
            or type(runtime_snapshot) is not PluginRuntimeLoadingResult
            or runtime_route is None
        ):
            return False
        try:
            current_runtime_snapshot = self._current_runtime_snapshot()
            if current_runtime_snapshot is not None:
                if current_runtime_snapshot is not runtime_snapshot:
                    return False
                runtime_snapshot = current_runtime_snapshot
            self._provider_runtime_route_revalidator(
                runtime_snapshot=runtime_snapshot,
                seal=runtime_route,
            )
            provider_plugin_id = selection.provider.provider_plugin_id
            if type(provider_plugin_id) is not str:
                return False
            durable_identity = self._provider_durable_lifecycle_inspector(
                app_home=self._app_home,
                plugin_id=provider_plugin_id,
            )
            loaded_identities = tuple(
                identity
                for identity in runtime_snapshot.activated_manifest_digests
                if (
                    type(identity) is ActivatedPluginManifestDigest
                    and identity.plugin_id == provider_plugin_id
                )
            )
            if len(loaded_identities) != 1 or durable_identity != loaded_identities[0]:
                return False
        except Exception:
            return False
        return True

    def _provider_selection_failure(
        self,
        *,
        selection: _ProviderSelection,
        focus_session_id: str,
        focus_turn_id: str | None,
        source_watermark: int,
        truncated: bool,
        nodes: tuple[SpatialSemanticNeighborhoodNode, ...] = (),
    ) -> SpatialSemanticNeighborhoodResult:
        denied = selection.state == "denied"
        return self._result(
            state="denied" if denied else "unavailable",
            reason_code="provider_admission_denied" if denied else "provider_unavailable",
            reason=(
                "Core did not admit the exact local semantic-neighborhood provider."
                if denied
                else "The exact local semantic-neighborhood provider is unavailable."
            ),
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            source_watermark=source_watermark,
            truncated=truncated,
            provider=selection.provider,
            nodes=nodes,
        )

    def _canonical_input_drift_result(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        source_watermark: int,
        provider: SpatialSemanticNeighborhoodProvider | None,
        nodes: tuple[SpatialSemanticNeighborhoodNode, ...] = (),
    ) -> SpatialSemanticNeighborhoodResult:
        return self._result(
            state="unavailable",
            reason_code="canonical_input_drifted",
            reason="Canonical conversation content changed during semantic ranking.",
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            source_watermark=source_watermark,
            truncated=True,
            provider=provider,
            nodes=nodes,
        )

    def _provider_runtime_drift_result(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
        source_watermark: int,
        provider: SpatialSemanticNeighborhoodProvider | None,
        nodes: tuple[SpatialSemanticNeighborhoodNode, ...] = (),
    ) -> SpatialSemanticNeighborhoodResult:
        return self._result(
            state="unavailable",
            reason_code="provider_runtime_drifted",
            reason="The exact semantic-neighborhood provider runtime changed during ranking.",
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            source_watermark=source_watermark,
            truncated=True,
            provider=provider,
            nodes=nodes,
        )

    def _canonical_input_is_current(
        self,
        *,
        snapshot: SpatialSemanticCandidateSnapshot,
        focus_session_id: str,
        focus_turn_id: str | None,
        focus_items: tuple[_MaterializedItem, ...],
        focus_truncated: bool,
        candidate_items: tuple[_MaterializedItem, ...],
        candidates_truncated: bool,
    ) -> bool:
        try:
            current = self._read_snapshot(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
            )
            if current.focus_archived or current != snapshot:
                return False
            current_focus, current_focus_truncated = self._materialize_records(
                current.focus_records,
                is_focus=True,
                maximum_items=MAX_SPATIAL_FOCUS_ITEMS,
                maximum_text_bytes=MAX_SPATIAL_FOCUS_TEXT_BYTES,
            )
            current_candidates, current_candidates_truncated = self._materialize_records(
                current.candidate_records,
                is_focus=False,
                maximum_items=MAX_SPATIAL_CANDIDATE_ITEMS,
                maximum_text_bytes=MAX_SPATIAL_CANDIDATE_TEXT_BYTES,
            )
        except SpatialSemanticNeighborhoodError:
            return False
        return (
            current_focus == focus_items
            and current_focus_truncated is focus_truncated
            and current_candidates == candidate_items
            and current_candidates_truncated is candidates_truncated
        )

    def _read_snapshot(
        self,
        *,
        focus_session_id: str,
        focus_turn_id: str | None,
    ) -> SpatialSemanticCandidateSnapshot:
        try:
            snapshot = read_spatial_semantic_candidate_snapshot(
                app_home=self._app_home,
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
            )
        except (SpatialSemanticCandidateStoreError, AgentSessionTurnValidationError) as exc:
            raise SpatialSemanticNeighborhoodUnavailable(
                "semantic candidate facts could not be read."
            ) from exc
        if snapshot is None:
            raise SpatialSemanticNeighborhoodNotFound("focus session was not found.")
        return snapshot

    def _materialize_records(
        self,
        records: tuple[SpatialSemanticCandidateRecord, ...],
        *,
        is_focus: bool,
        maximum_items: int,
        maximum_text_bytes: int,
    ) -> tuple[tuple[_MaterializedItem, ...], bool]:
        objects = LocalObjectStore(root=self._app_home / "objects")
        items: list[_MaterializedItem] = []
        aggregate = 0
        truncated = False
        for record in records:
            pair: list[_MaterializedItem] = []
            try:
                pair.append(
                    _MaterializedItem(
                        message_id=record.submitted_message_id,
                        session_id=record.session_id,
                        turn_id=record.turn_id,
                        role="user",
                        text=_read_text(objects, record.submitted_content_object_id),
                        created_at=record.submitted_at,
                        event_sequence=record.accepted_event_sequence,
                        session_title=record.session_title,
                        is_focus=is_focus,
                    )
                )
                pair.append(
                    _MaterializedItem(
                        message_id=record.output_message_id,
                        session_id=record.session_id,
                        turn_id=record.turn_id,
                        role="assistant",
                        text=_read_text(objects, record.output_content_object_id),
                        created_at=record.output_at,
                        event_sequence=record.completed_event_sequence,
                        session_title=record.session_title,
                        is_focus=is_focus,
                    )
                )
            except (
                OSError,
                ObjectIdValidationError,
                ObjectNotFoundError,
                ObjectStoreIntegrityError,
                MessageContentValidationError,
                UnicodeError,
                ValueError,
            ):
                truncated = True
                continue
            pair_bytes = sum(len(item.text.encode("utf-8")) for item in pair)
            if (
                len(items) + len(pair) > maximum_items
                or aggregate + pair_bytes > maximum_text_bytes
            ):
                truncated = True
                break
            items.extend(pair)
            aggregate += pair_bytes
        return tuple(items), truncated

    def _result(
        self,
        *,
        state: str,
        reason_code: str | None,
        reason: str | None,
        focus_session_id: str,
        focus_turn_id: str | None,
        source_watermark: int,
        truncated: bool,
        provider: SpatialSemanticNeighborhoodProvider | None = None,
        nodes: tuple[SpatialSemanticNeighborhoodNode, ...] = (),
        edges: tuple[SpatialSemanticNeighborhoodEdge, ...] = (),
    ) -> SpatialSemanticNeighborhoodResult:
        return SpatialSemanticNeighborhoodResult(
            schema_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_PROJECTION_SCHEMA_ID,
            schema_version=SPATIAL_SEMANTIC_NEIGHBORHOOD_PROJECTION_SCHEMA_VERSION,
            state=state,
            reason_code=reason_code,
            reason=reason,
            focus_session_id=focus_session_id,
            focus_turn_id=focus_turn_id,
            source_watermark=source_watermark,
            provider=provider
            or SpatialSemanticNeighborhoodProvider(
                provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
                provider_plugin_id=None,
                capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
            ),
            truncated=truncated,
            nodes=nodes,
            edges=edges,
        )


def _read_text(objects: LocalObjectStore, content_object_id: str) -> str:
    content = objects.get_bounded(
        ObjectId(content_object_id),
        max_bytes=MAX_SPATIAL_CONTENT_OBJECT_BYTES,
    )
    if content is None:
        raise ValueError("message content exceeds the closed object bound.")
    payload = message_content_payload_from_bytes(content)
    return "\n\n".join(block["text"] for block in payload["blocks"])


def _validate_deadline(value: float) -> None:
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or value <= 0
    ):
        raise ValueError("deadline_seconds must be a finite positive number.")


def _node(item: _MaterializedItem) -> SpatialSemanticNeighborhoodNode:
    summary = _preview(item.text)
    return SpatialSemanticNeighborhoodNode(
        brane_id=item.message_id,
        session_id=item.session_id,
        turn_id=item.turn_id,
        role=item.role,
        title=item.session_title or _preview(item.text, maximum=80),
        summary=summary,
        created_at=item.created_at,
        source_event_sequence=item.event_sequence,
        is_focus=item.is_focus,
    )


def _preview(value: str, *, maximum: int = MAX_SPATIAL_PREVIEW_CHARACTERS) -> str:
    normalized = _SPACE_PATTERN.sub(" ", value).strip()
    if len(normalized) <= maximum:
        return normalized
    return normalized[: maximum - 1].rstrip() + "…"


def _watermark(snapshot: SpatialSemanticCandidateSnapshot) -> int:
    return max(
        (
            record.completed_event_sequence
            for record in (*snapshot.focus_records, *snapshot.candidate_records)
        ),
        default=0,
    )


def _uuid(value: str, field_name: str) -> str:
    try:
        return validate_uuid(field_name, value)
    except AgentSessionTurnValidationError as exc:
        raise SpatialSemanticNeighborhoodConflict(f"{field_name} is invalid.") from exc


__all__ = (
    "SpatialSemanticNeighborhoodConflict",
    "SpatialSemanticNeighborhoodError",
    "SpatialSemanticNeighborhoodNotFound",
    "SpatialSemanticNeighborhoodService",
    "SpatialSemanticNeighborhoodUnavailable",
)
