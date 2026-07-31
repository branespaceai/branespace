from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.governance.permissions import (
    RiskClass,
    require_non_empty,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_EVENT_SOURCE,
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.ports.events import EventAppender
from branespace.kernel.ports.permissions import ScopedPermissionGrantStore
from branespace.kernel.ports.transactions import TransactionManager


@dataclass(frozen=True)
class ScopedPermissionRevokeResult:
    record: ScopedPermissionGrantRecord | None
    grant_found: bool
    already_revoked: bool


class ScopedPermissionGrantService:
    def __init__(
        self,
        *,
        grants: ScopedPermissionGrantStore,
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
        authority_scope_schema_id: str,
        authority_scope: Mapping[str, Any],
        authority_scope_digest: str,
        actor_id: str | None,
    ) -> ScopedPermissionGrantRecord:
        grant = ScopedPermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            authority_scope_schema_id=authority_scope_schema_id,
            authority_scope_digest=authority_scope_digest,
        )
        if actor_id is not None:
            require_non_empty("actor_id", actor_id)
        requested_record = ScopedPermissionGrantRecord(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            authority_scope_schema_id=grant.authority_scope_schema_id,
            authority_scope=authority_scope,
            authority_scope_digest=grant.authority_scope_digest,
            granted_by=actor_id,
            granted_at="1970-01-01T00:00:00.000Z",
        )

        with self._transactions.transaction():
            existing = self._grants.get(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
            )
            if existing is not None and existing.status is ScopedPermissionGrantStatus.ACTIVE:
                return existing

            record = self._grants.grant(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope=requested_record.authority_scope,
                authority_scope_digest=grant.authority_scope_digest,
                granted_by=actor_id,
            )
            self._events.append(
                event_type=SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                actor_id=actor_id,
                source=SCOPED_PERMISSION_EVENT_SOURCE,
                payload=_event_payload(record),
            )
            return record

    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass | str,
        authority_scope_schema_id: str,
        authority_scope_digest: str,
        actor_id: str | None,
    ) -> ScopedPermissionRevokeResult:
        grant = ScopedPermissionGrant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            authority_scope_schema_id=authority_scope_schema_id,
            authority_scope_digest=authority_scope_digest,
        )
        if actor_id is not None:
            require_non_empty("actor_id", actor_id)

        with self._transactions.transaction():
            existing = self._grants.get(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
            )
            if existing is None:
                return ScopedPermissionRevokeResult(
                    record=None,
                    grant_found=False,
                    already_revoked=True,
                )
            if existing.status is ScopedPermissionGrantStatus.REVOKED:
                return ScopedPermissionRevokeResult(
                    record=existing,
                    grant_found=True,
                    already_revoked=True,
                )

            record = self._grants.revoke(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
                revoked_by=actor_id,
            )
            self._events.append(
                event_type=SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
                actor_id=actor_id,
                source=SCOPED_PERMISSION_EVENT_SOURCE,
                payload=_event_payload(record),
            )
            return ScopedPermissionRevokeResult(
                record=record,
                grant_found=True,
                already_revoked=False,
            )


def _event_payload(record: ScopedPermissionGrantRecord) -> Mapping[str, Any]:
    return {
        "caller_plugin_id": record.caller_plugin_id,
        "capability_name": record.capability_name,
        "risk_class": record.risk_class.value,
        "authority_scope_schema_id": record.authority_scope_schema_id,
        "authority_scope": record.authority_scope,
        "authority_scope_digest": record.authority_scope_digest,
    }
