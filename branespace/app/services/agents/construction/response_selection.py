"""Compose explicit response-construction selection with canonical Setting custody."""

from branespace.kernel.domain.agents.construction.response_construction_selection import (
    ResponseConstructionSelectionRevisionConflict,
    response_construction_selection_from_value,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.kernel.services.commands import CommandPolicy

_COMMAND = "kernel.response_construction.selection.replace"
_POLICY = CommandPolicy(descriptors=(CommandDescriptor(_COMMAND, ("local.http",)),))


class ResponseConstructionSelectionUnavailable(RuntimeError):
    pass


class ResponseConstructionSelectionRejected(ResponseConstructionSelectionUnavailable):
    pass


class ResponseConstructionSelectionConflict(ResponseConstructionSelectionUnavailable):
    pass


class ResponseConstructionSelectionOutcomeUnknown(ResponseConstructionSelectionUnavailable):
    pass


def inspect_response_construction_selection(*, storage_provider: ConversationStorageProvider):
    if storage_provider is None:
        raise TypeError("Response-construction inspection requires selected storage.")
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            result = session.response_construction_selection.inspect()
        return result
    except Exception:
        raise ResponseConstructionSelectionUnavailable(
            "response_construction_selection_unavailable"
        ) from None


def replace_response_construction_selection(
    *,
    storage_provider: ConversationStorageProvider,
    expected_revision,
    operator_provider_ids,
    command_origin,
):
    if storage_provider is None:
        raise TypeError("Response-construction replacement requires selected storage.")
    try:
        _POLICY.require_allowed(CommandRequest(_COMMAND, command_origin))
        owned = response_construction_selection_from_value(
            {"operator_provider_ids": operator_provider_ids}
        )
        if expected_revision is not None and (
            type(expected_revision) is not int or not 1 <= expected_revision <= 2**53 - 1
        ):
            raise ValueError
    except Exception:
        raise ResponseConstructionSelectionRejected(
            "response_construction_selection_invalid"
        ) from None
    committed = False
    try:
        with storage_provider.session() as session:
            with session.transaction() as scope:
                result = session.response_construction_selection.replace_selection(
                    expected_revision=expected_revision,
                    selection=owned,
                    scope=scope,
                )
            committed = True
        return result
    except Exception as error:
        if committed or isinstance(error, TransactionOutcomeUnknownError):
            raise ResponseConstructionSelectionOutcomeUnknown(
                "response_construction_selection_outcome_unknown"
            ) from None
        if isinstance(error, ResponseConstructionSelectionRevisionConflict):
            raise ResponseConstructionSelectionConflict(
                "response_construction_selection_revision_conflict"
            ) from None
        raise ResponseConstructionSelectionUnavailable(
            "response_construction_selection_unavailable"
        ) from None
