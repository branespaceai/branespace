from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    current_runtime_loading_result,
)
from branespace.app.services.extensions.runtime.loading.dtos import ActivatedPluginManifestDigest
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialProviderInvocationLane,
)
from branespace.app.services.relevance.spatial_neighborhoods.pagination import (
    SpatialSemanticProviderCoordinate,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION,
    SpatialSemanticRecordNeighborhoodRankV2ContractValidationError,
    SpatialSemanticRecordNeighborhoodRankV2Request,
    SpatialSemanticRecordNeighborhoodRankV2Response,
    validate_semantic_record_rank_v2_response_for_request,
)

from .dtos import (
    SpatialSemanticRecordNeighborhoodProvider,
)
from .queries import (
    SpatialSemanticRecordNeighborhoodUnavailable,
)


@dataclass(frozen=True, slots=True)
class _ProviderSelection:
    state: Literal["ready", "denied", "unavailable"]
    provider: SpatialSemanticRecordNeighborhoodProvider | None = None
    runtime_snapshot: PluginRuntimeLoadingResult | None = None
    runtime_route: object | None = None


class SpatialRecordRankProvider:
    """Admit, invoke, and close the exact provider within a query deadline."""

    def __init__(
        self,
        *,
        app_home: Path,
        storage_provider,
        plugin_source_roots: tuple[Path, ...],
        runtime_loading_result: PluginRuntimeLoadingResult | MountedPluginRuntime | None,
        provider_invoker: Callable[..., CapabilityProviderInvocationResult],
        provider_preflight_inspector: Callable[..., Any],
        provider_runtime_route_sealer: Callable[..., object],
        provider_runtime_route_revalidator: Callable[..., None],
        provider_durable_lifecycle_inspector: Callable[..., Any],
        provider_invocation_lane: SpatialProviderInvocationLane,
        provider_deadline_seconds: float,
        clock: Callable[[], float],
    ) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider
        self._plugin_source_roots = plugin_source_roots
        self._runtime_source = runtime_loading_result
        self._provider_invoker = provider_invoker
        self._provider_preflight_inspector = provider_preflight_inspector
        self._provider_runtime_route_sealer = provider_runtime_route_sealer
        self._provider_runtime_route_revalidator = provider_runtime_route_revalidator
        self._provider_durable_lifecycle_inspector = provider_durable_lifecycle_inspector
        self._provider_invocation_lane = provider_invocation_lane
        self._provider_deadline_seconds = provider_deadline_seconds
        self._clock = clock

    def invoke(
        self,
        *,
        selection: _ProviderSelection,
        command_origin: str,
        request: SpatialSemanticRecordNeighborhoodRankV2Request,
        deadline: float,
        defer_rank_source_validation: bool = False,
    ) -> SpatialSemanticRecordNeighborhoodRankV2Response:
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record query exceeded its bounded deadline."
            )
        deadline_result = self._provider_invocation_lane.invoke(
            lambda: self._invoke_selected_provider(
                selection=selection,
                command_origin=command_origin,
                payload=request.payload,
            ),
            deadline_seconds=min(self._provider_deadline_seconds, remaining),
        )
        if deadline_result.state != "completed":
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record provider invocation is unavailable."
            )
        invocation = deadline_result.invocation
        if type(invocation) is not CapabilityProviderInvocationResult:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record provider invocation is unavailable."
            )
        envelope = invocation.response_envelope
        provider = selection.provider
        if (
            provider is None
            or invocation.invocation_state != "succeeded"
            or envelope is None
            or getattr(envelope, "provider_id", None) != provider.provider_id
            or getattr(envelope, "provider_plugin_id", None) != provider.provider_plugin_id
            or getattr(envelope, "capability_name", None) != provider.capability_name
        ):
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record provider response is unavailable."
            )
        try:
            response = SpatialSemanticRecordNeighborhoodRankV2Response.from_payload(envelope.data)
            if not defer_rank_source_validation:
                validate_semantic_record_rank_v2_response_for_request(request, response)
        except SpatialSemanticRecordNeighborhoodRankV2ContractValidationError as exc:
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record provider response is invalid."
            ) from exc
        if not self.is_current(selection):
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "whole-conversation semantic-record provider runtime drifted."
            )
        return response

    def select(self, command_origin: str) -> _ProviderSelection:
        try:
            supplied_runtime_snapshot = self._current_runtime_snapshot()
            preflight = self._provider_preflight_inspector(
                storage_provider=self._storage_provider,
                home=self._app_home,
                caller_plugin_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID),
                capability_name=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME),
                command_origin=command_origin,
                provider_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID),
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=supplied_runtime_snapshot,
            )
        except Exception:
            return _ProviderSelection(state="unavailable")
        if type(preflight) is not CapabilityInvocationPreflightInspectionResult:
            return _ProviderSelection(state="unavailable")
        provider = (
            SpatialSemanticRecordNeighborhoodProvider(
                provider_id=preflight.selected_provider_id,
                provider_plugin_id=preflight.selected_provider_plugin_id,
                capability_name=preflight.selected_capability_name,
            )
            if (
                preflight.selected_provider_id
                == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID
                and preflight.selected_provider_plugin_id
                == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID
                and preflight.selected_capability_name
                == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME
            )
            else None
        )
        if (
            preflight.preflight_state == "ready"
            and preflight.command_allowed is True
            and preflight.caller_plugin_id
            == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID
            and preflight.capability_name
            == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME
            and preflight.requested_provider_id
            == SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID
            and preflight.permission_allowed is True
            and preflight.caller_active is True
            and preflight.caller_declares_capability is True
            and preflight.selected_provider_handler_registered is True
            and preflight.handler_ready is True
            and preflight.selected_risk_class == RiskClass.LOW.value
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
                        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_STEWARD_PLUGIN_ID
                    ),
                    contract_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
                    contract_digest=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST),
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

    def _invoke_selected_provider(
        self,
        *,
        selection: _ProviderSelection,
        command_origin: str,
        payload: Mapping[str, Any],
    ) -> CapabilityProviderInvocationResult:
        if not self.is_current(selection):
            raise SpatialSemanticRecordNeighborhoodUnavailable(
                "exact semantic-record provider route changed."
            )
        return self._provider_invoker(
            storage_provider=self._storage_provider,
            home=self._app_home,
            caller_plugin_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CALLER_PLUGIN_ID),
            capability_name=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME),
            command_origin=command_origin,
            payload=payload,
            provider_id=(SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID),
            plugin_source_roots=self._plugin_source_roots,
            runtime_loading_result=selection.runtime_snapshot,
        )

    def is_current(self, selection: _ProviderSelection) -> bool:
        runtime_snapshot = selection.runtime_snapshot
        provider = selection.provider
        if (
            selection.state != "ready"
            or type(runtime_snapshot) is not PluginRuntimeLoadingResult
            or selection.runtime_route is None
            or provider is None
            or type(provider.provider_plugin_id) is not str
        ):
            return False
        try:
            current = self._current_runtime_snapshot()
            if current is not None:
                if current is not runtime_snapshot:
                    return False
                runtime_snapshot = current
            self._provider_runtime_route_revalidator(
                runtime_snapshot=runtime_snapshot,
                seal=selection.runtime_route,
            )
            durable_identity = self._provider_durable_lifecycle_inspector(
                app_home=self._app_home,
                plugin_id=provider.provider_plugin_id,
            )
            loaded = tuple(
                identity
                for identity in runtime_snapshot.activated_manifest_digests
                if type(identity) is ActivatedPluginManifestDigest
                and identity.plugin_id == provider.provider_plugin_id
            )
            return len(loaded) == 1 and durable_identity == loaded[0]
        except Exception:
            return False

    def _current_runtime_snapshot(self) -> PluginRuntimeLoadingResult | None:
        if self._runtime_source is None:
            return None
        return current_runtime_loading_result(self._runtime_source)

    def close_snapshot(
        self,
        *,
        selection: _ProviderSelection,
        command_origin: str,
        deadline: float,
        snapshot_id: str,
        provider_snapshot_id: str,
        generation: int,
    ) -> None:
        if self._clock() >= deadline or not self.is_current(selection):
            return
        try:
            request = build_rank_request(
                {
                    "schema_id": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID),
                    "schema_version": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_SCHEMA_VERSION),
                    "operation": "close",
                    "snapshot_id": snapshot_id,
                    "provider_snapshot_id": provider_snapshot_id,
                    "snapshot_generation": generation,
                }
            )
            self.invoke(
                selection=selection,
                command_origin=command_origin,
                request=request,
                deadline=deadline,
            )
        except SpatialSemanticRecordNeighborhoodUnavailable:
            return


def _provider_coordinate(selection: _ProviderSelection) -> SpatialSemanticProviderCoordinate:
    provider = selection.provider
    runtime = selection.runtime_snapshot
    if provider is None or type(provider.provider_plugin_id) is not str or runtime is None:
        raise SpatialSemanticRecordNeighborhoodUnavailable(
            "semantic-record provider coordinate is unavailable."
        )
    activations = tuple(
        identity
        for identity in runtime.activated_manifest_digests
        if identity.plugin_id == provider.provider_plugin_id
    )
    if len(activations) != 1 or type(activations[0].runtime_artifact_revision) is not str:
        raise SpatialSemanticRecordNeighborhoodUnavailable(
            "semantic-record provider coordinate is unavailable."
        )
    return SpatialSemanticProviderCoordinate(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        plugin_manifest_digest=activations[0].manifest_digest,
        runtime_artifact_revision=activations[0].runtime_artifact_revision,
        contract_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
        contract_digest=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    )


def build_rank_request(
    payload: Mapping[str, Any],
) -> SpatialSemanticRecordNeighborhoodRankV2Request:
    try:
        return SpatialSemanticRecordNeighborhoodRankV2Request(payload)
    except SpatialSemanticRecordNeighborhoodRankV2ContractValidationError as exc:
        raise SpatialSemanticRecordNeighborhoodUnavailable(
            "whole-conversation semantic-record request is unavailable."
        ) from exc
