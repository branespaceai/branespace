"""Canonical storage history, receipt identity and admission checks for native stores."""

from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.domain.substrate.storage import (
    CORE_STORE_EVENT_SOURCE,
    CoreHistoryAdmission,
    CoreHistoryTransition,
    CoreStorageUnavailable,
    CoreStoreIdentity,
)


def _parse(event, kind):
    try:
        values = dict(event.payload)
        values["identity"] = CoreStoreIdentity(**values["identity"])
        result = (
            CoreHistoryTransition.from_payload(event.payload)
            if kind is CoreHistoryTransition
            else kind(**values)
        )
        if (
            event.source != CORE_STORE_EVENT_SOURCE
            or event.actor_id != "local.node.operator"
            or result.to_payload() != event.payload
        ):
            raise ValueError
        return result
    except ValueError, TypeError, KeyError:
        raise CoreStorageUnavailable("Core history contradicts canonical provenance.") from None


def _participants(identity, receipt_id):
    return (
        RelationParticipant("store", RelationTargetType.BRANE, identity.store_id, 1),
        RelationParticipant("receipt", RelationTargetType.BRANE, receipt_id, 2),
    )


def _require_history_admission(current, expected_history):
    if expected_history is None:
        if current.anchor_id is not None:
            raise CoreStorageUnavailable("Enrolled storage requires exact history admission.")
    elif type(expected_history) is not CoreHistoryAdmission or current != expected_history:
        raise CoreStorageUnavailable("Core history differs from its admitted history.")
