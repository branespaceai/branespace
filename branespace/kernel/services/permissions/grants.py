from __future__ import annotations

from branespace.kernel.domain.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    PermissionGrant,
    PermissionGrantRecord,
    RiskClass,
    require_non_empty,
)
from branespace.kernel.ports.events import EventAppender
from branespace.kernel.ports.permissions import PermissionGrantStore
from branespace.kernel.ports.transactions import TransactionManager


class PermissionGrantService:
    def __init__(
        self,
        *,
        grants: PermissionGrantStore,
        events: EventAppender,
        transactions: TransactionManager,
    ) -> None:
        self._grants = grants
        self._events = events
        self._transactions = transactions

    def grant(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass | str,
        actor_id: str | None,
    ) -> PermissionGrantRecord:
        grant = PermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )
        if actor_id is not None:
            require_non_empty("actor_id", actor_id)

        with self._transactions.transaction():
            existing = self._grants.get(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
            )
            if existing is not None:
                return existing

            record = self._grants.grant(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                granted_by=actor_id,
            )
            self._events.append(
                event_type=PERMISSION_GRANTED_EVENT_TYPE,
                actor_id=actor_id,
                source=PERMISSION_EVENT_SOURCE,
                payload={
                    "caller_plugin_id": record.caller_plugin_id,
                    "capability_name": record.capability_name,
                    "risk_class": record.risk_class.value,
                },
            )
            return record
