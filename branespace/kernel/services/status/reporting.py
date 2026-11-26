"""Canonical acceptance of lost historical coverage, never failure resolution.

This small shared rule belongs with operational status: independent operation
owners may lose reporting, while none can accept loss on the operator's behalf.
It uses existing events/branes; there is no new execution or recovery ledger.
"""

from uuid import NAMESPACE_URL, uuid5

from branespace.kernel.domain.substrate.operational_failures import (
    REPORTING_ACKNOWLEDGED,
    REPORTING_BRANE_TYPE,
    REPORTING_SOURCE,
    OperationalStatusUnavailable,
    reporting_gap_id,
)
from branespace.kernel.domain.substrate.storage import storage_payload_digest
from branespace.kernel.ports.substrate.events import EventReadWindow


def history_digest(history):
    return storage_payload_digest(history.to_payload())


class ReportingCoverageService:
    def __init__(self, *, events, branes, transactions, history, principal_id):
        self.events, self.branes, self.transactions = events, branes, transactions
        self.history = history_digest(history)
        self.principal_id = principal_id

    def _payload(self, gap_id):
        reporting_gap_id(gap_id)
        return {
            "schema_version": 1,
            "gap_id": gap_id,
            "history_digest": self.history,
            "operation_id": str(
                uuid5(NAMESPACE_URL, f"{REPORTING_SOURCE}:{self.history}:{gap_id}")
            ),
            "historical_loss_accepted": True,
        }

    def acknowledged(self, gap_id):
        payload = self._payload(gap_id)
        (events,) = self.events.read_event_windows(
            (
                EventReadWindow(
                    event_types=(REPORTING_ACKNOWLEDGED,),
                    limit=2,
                    operation_id=payload["operation_id"],
                ),
            )
        )
        brane = self.branes.get_brane(payload["operation_id"])
        if not events and brane is None:
            return None
        if len(events) != 1:
            raise OperationalStatusUnavailable("reporting acknowledgement history is inconsistent")
        event = events[0]
        if (
            event.source != REPORTING_SOURCE
            or event.event_type != REPORTING_ACKNOWLEDGED
            or event.actor_id != self.principal_id
            or event.payload != payload
            or brane is None
            or brane.brane_type != REPORTING_BRANE_TYPE
            or brane.source_event_id != event.id
        ):
            raise OperationalStatusUnavailable("reporting acknowledgement evidence is inconsistent")
        return event

    def acknowledge(self, gap_id, *, scope):
        self.transactions.require_active(scope)
        previous = self.acknowledged(gap_id)
        if previous is not None:
            return previous
        payload = self._payload(gap_id)
        event = self.events.append(
            event_type=REPORTING_ACKNOWLEDGED,
            source=REPORTING_SOURCE,
            actor_id=self.principal_id,
            payload=payload,
        )
        self.branes.create_brane(
            brane_id=payload["operation_id"],
            brane_type=REPORTING_BRANE_TYPE,
            source_event_id=event.id,
        )
        return event
