"""Compose the trusted local facade for explicit response construction selection."""

from branespace.app.services.agents.construction.response_selection import (
    ResponseConstructionSelectionConflict,
    ResponseConstructionSelectionOutcomeUnknown,
    ResponseConstructionSelectionRejected,
    ResponseConstructionSelectionUnavailable,
    inspect_response_construction_selection,
    replace_response_construction_selection,
)
from branespace.surfaces.http.features.agents.response_construction_selection.contracts import (
    ResponseConstructionSelectionEndpointConflict,
    ResponseConstructionSelectionEndpointOutcomeUnknown,
    ResponseConstructionSelectionEndpointRejected,
    ResponseConstructionSelectionEndpointUnavailable,
    ResponseConstructionSelectionProjection,
)


class AppResponseConstructionSelectionEndpoint:
    def __init__(self, *, app_home):
        self._home = app_home

    def inspect(self):
        return self._call(inspect_response_construction_selection)

    def replace(self, *, expected_revision, operator_provider_ids):
        return self._call(
            replace_response_construction_selection,
            mutation=True,
            expected_revision=expected_revision,
            operator_provider_ids=operator_provider_ids,
            command_origin="local.http",
        )

    def _call(self, operation, *, mutation=False, **arguments):
        try:
            result = operation(home=self._home, **arguments)
        except ResponseConstructionSelectionConflict:
            raise ResponseConstructionSelectionEndpointConflict from None
        except ResponseConstructionSelectionRejected:
            raise ResponseConstructionSelectionEndpointRejected from None
        except ResponseConstructionSelectionOutcomeUnknown:
            raise ResponseConstructionSelectionEndpointOutcomeUnknown from None
        except ResponseConstructionSelectionUnavailable:
            raise ResponseConstructionSelectionEndpointUnavailable from None
        try:
            return ResponseConstructionSelectionProjection(
                result.revision, result.selection.operator_provider_ids
            )
        except AttributeError, TypeError, ValueError:
            if mutation:
                raise ResponseConstructionSelectionEndpointOutcomeUnknown from None
            raise ResponseConstructionSelectionEndpointUnavailable from None
