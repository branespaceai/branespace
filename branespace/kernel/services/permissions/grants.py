from __future__ import annotations

from dataclasses import dataclass

from branespace.kernel.domain.governance.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    PERMISSION_REVOKED_EVENT_TYPE,
    PermissionGrant,
    PermissionGrantRecord,
    PermissionGrantStatus,
    RiskClass,
    require_non_empty,
)
from branespace.kernel.ports.governance.permissions import PermissionGrantStore
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


@dataclass(frozen=True)
class PermissionRevokeResult:
    record: PermissionGrantRecord | None
    grant_found: bool
    already_revoked: bool


class PermissionGrantService:
    def __init__(
        self,
        *,
        grants: PermissionGrantStore,
        events: EventAppender,
        transactions: ScopedTransactionManager,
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
            return self._grant_current(grant, actor_id)

    def grant_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass | str,
        actor_id: str | None,
    ) -> PermissionGrantRecord:
        grant = PermissionGrant(caller_plugin_id, capability_name, risk_class)
        if actor_id is not None:
            require_non_empty("actor_id", actor_id)
        self._transactions.require_active(scope)
        return self._grant_current(grant, actor_id)

    def _grant_current(self, grant, actor_id):
        existing = self._grants.get(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
        )
        if existing is not None and existing.status is PermissionGrantStatus.ACTIVE:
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

    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass | str,
        actor_id: str | None,
    ) -> PermissionRevokeResult:
        grant = PermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
        )
        if actor_id is not None:
            require_non_empty("actor_id", actor_id)

        with self._transactions.transaction():
            return self._revoke_current(grant, actor_id)

    def revoke_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass | str,
        actor_id: str | None,
    ) -> PermissionRevokeResult:
        grant = PermissionGrant(caller_plugin_id, capability_name, risk_class)
        if actor_id is not None:
            require_non_empty("actor_id", actor_id)
        self._transactions.require_active(scope)
        return self._revoke_current(grant, actor_id)

    def _revoke_current(self, grant, actor_id):
        existing = self._grants.get(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
        )
        if existing is None:
            return PermissionRevokeResult(
                record=None,
                grant_found=False,
                already_revoked=True,
            )
        if existing.status is PermissionGrantStatus.REVOKED:
            return PermissionRevokeResult(
                record=existing,
                grant_found=True,
                already_revoked=True,
            )

        record = self._grants.revoke(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            revoked_by=actor_id,
        )
        self._events.append(
            event_type=PERMISSION_REVOKED_EVENT_TYPE,
            actor_id=actor_id,
            source=PERMISSION_EVENT_SOURCE,
            payload={
                "caller_plugin_id": record.caller_plugin_id,
                "capability_name": record.capability_name,
                "risk_class": record.risk_class.value,
            },
        )
        return PermissionRevokeResult(
            record=record,
            grant_found=True,
            already_revoked=False,
        )
