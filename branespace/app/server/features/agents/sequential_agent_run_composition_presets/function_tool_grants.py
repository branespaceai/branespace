"""Project the thread-owned grant-review service through fixed HTTP operations."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict

from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityCatalogExpired,
    FunctionToolAuthorityConflict,
    FunctionToolAuthorityOutcomeUnknown,
    FunctionToolAuthorityToolsChanged,
    FunctionToolAuthorityUnavailable,
)
from branespace.app.services.agents.sequential_presets.function_tool_grant_reviews import (
    FunctionToolGrantReviews,
)
from branespace.surfaces.http.features.agents.sequential_presets.contracts import (
    SequentialAgentRunCompositionPresetEndpointCatalogExpired,
    SequentialAgentRunCompositionPresetEndpointConflict,
    SequentialAgentRunCompositionPresetEndpointOutcomeUnknown,
    SequentialAgentRunCompositionPresetEndpointToolsChanged,
    SequentialAgentRunCompositionPresetEndpointUnavailable,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_contracts import (
    FunctionToolGrantKeyProjection,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_grant_contracts import (
    FunctionToolAccessStatusProjection,
    FunctionToolGrantMutationProjection,
    FunctionToolGrantRequirementProjection,
    FunctionToolGrantReviewProjection,
)


class AppFunctionToolGrantReviews:
    def __init__(self, **configuration):
        self._service = FunctionToolGrantReviews(**configuration)

    @property
    def permission_owner(self):
        """The transport-neutral owner used by other application composition."""
        return self._service

    def inspect_status(self, **query):
        """Internal read-only composition, without retaining an actionable review."""
        return self._service.inspect_status(**query)

    def inspect_access_status(self, **query):
        with _errors():
            result = self._service.inspect_status(**query)
            inspection = result.inspection
            if not inspection.requirements:
                raise FunctionToolAuthorityUnavailable("function_tool_grant_unavailable")
            return FunctionToolAccessStatusProjection(
                preset_id=inspection.preset_id,
                preset_revision=inspection.preset_revision,
                presenter_session_id=query["presenter_session_id"],
                computer_allowance=result.computer_allowance,
                delegation_lifetime_seconds=result.delegation_lifetime_seconds,
                pending_permissions=sum(
                    row.grant_status != "active" for row in inspection.requirements
                ),
            )

    def inspect_grant_requirements(self, **query):
        with _errors():
            result = self._service.inspect(**query)
            inspection = result.inspection
            return FunctionToolGrantReviewProjection(
                **{
                    key: value
                    for key, value in asdict(inspection).items()
                    if key not in {"requirements", "compaction_configuration_revision"}
                },
                requirements=tuple(
                    FunctionToolGrantRequirementProjection(
                        **{key: value for key, value in asdict(item).items() if key != "grant"},
                        grant=FunctionToolGrantKeyProjection(
                            **(asdict(item.grant) | {"risk_class": item.grant.risk_class.value}),
                        ),
                    )
                    for item in inspection.requirements
                ),
                presenter_session_id=query["presenter_session_id"],
                **{key: value for key, value in asdict(result).items() if key != "inspection"},
            )

    def authorize_grant_requirements(self, **command):
        with _errors():
            return _mutation_projection(self._service.authorize_all(**command))

    def revoke_grant_requirement(self, **command):
        with _errors():
            return _mutation_projection(self._service.revoke(**command))

    def close(self):
        self._service.close()


def _mutation_projection(result):
    return FunctionToolGrantMutationProjection(
        preset_id=result.preset_id,
        preset_revision=result.preset_revision,
        operation=result.operation,
        duplicate=result.duplicate,
    )


@contextmanager
def _errors():
    try:
        yield
    except FunctionToolAuthorityOutcomeUnknown:
        raise SequentialAgentRunCompositionPresetEndpointOutcomeUnknown(
            "function_tool_grant_outcome_unknown"
        ) from None
    except FunctionToolAuthorityToolsChanged:
        raise SequentialAgentRunCompositionPresetEndpointToolsChanged(
            "profile_tools_changed"
        ) from None
    except FunctionToolAuthorityCatalogExpired:
        raise SequentialAgentRunCompositionPresetEndpointCatalogExpired(
            "profile_catalog_expired"
        ) from None
    except FunctionToolAuthorityConflict:
        raise SequentialAgentRunCompositionPresetEndpointConflict(
            "function_tool_grant_conflict"
        ) from None
    except FunctionToolAuthorityUnavailable:
        raise SequentialAgentRunCompositionPresetEndpointUnavailable(
            "function_tool_grant_unavailable"
        ) from None
