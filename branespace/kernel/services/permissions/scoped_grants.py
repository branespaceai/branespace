from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, cast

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
    ScopedPermissionValidationError,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.governance.permissions import (
    ScopedPermissionGrantCurrentReader,
    ScopedPermissionGrantReadError,
    ScopedPermissionGrantStore,
)
from branespace.kernel.ports.substrate.events import EventAppender
from branespace.kernel.ports.substrate.transactions import (
    ScopedTransactionManager,
    TransactionScope,
)


def effective_scoped_grant(
    history: CoreHistoryAdmission,
    record: ScopedPermissionGrantRecord | None,
    revision: int | None,
) -> ScopedPermissionGrantRecord | None:
    """Project validated evidence from one admitted history for an authority check.

    Restore retains earlier grants as audit facts. Only a later granting event
    can authorize use. Review, grant and revoke still use the raw occurrence.
    """
    if type(history) is not CoreHistoryAdmission:
        raise ScopedPermissionGrantReadError("Scoped grant history is unavailable.")
    if record is None and revision is None:
        return None
    if (
        type(record) is not ScopedPermissionGrantRecord
        or type(revision) is not int
        or not 0 < revision < 2**63
    ):
        raise ScopedPermissionGrantReadError("Scoped grant occurrence is unavailable.")
    if (
        record.status is ScopedPermissionGrantStatus.ACTIVE
        and history.transition_sequence is not None
        and revision <= history.transition_sequence
    ):
        return None
    return record


@dataclass(frozen=True)
class ScopedPermissionRevokeResult:
    record: ScopedPermissionGrantRecord | None
    grant_found: bool
    already_revoked: bool


@dataclass(frozen=True)
class ScopedPermissionGrantRequest:
    grant: ScopedPermissionGrant
    authority_scope: Mapping[str, Any]

    def __post_init__(self) -> None:
        if not isinstance(self.grant, ScopedPermissionGrant):
            raise TypeError("grant must be a ScopedPermissionGrant.")
        validated = ScopedPermissionGrantRecord(
            caller_plugin_id=self.grant.caller_plugin_id,
            capability_name=self.grant.capability_name,
            risk_class=self.grant.risk_class,
            authority_scope_schema_id=self.grant.authority_scope_schema_id,
            authority_scope=self.authority_scope,
            authority_scope_digest=self.grant.authority_scope_digest,
            granted_by=None,
            granted_at="1970-01-01T00:00:00.000Z",
        )
        object.__setattr__(self, "authority_scope", validated.authority_scope)

    def already_active(self, record: ScopedPermissionGrantRecord | None) -> bool:
        if record is None or record.status is not ScopedPermissionGrantStatus.ACTIVE:
            return False
        if record.authority_scope != self.authority_scope:
            raise ScopedPermissionValidationError(
                "active scoped permission authority scope does not match the request."
            )
        return True


class ScopedPermissionGrantService:
    def __init__(
        self,
        *,
        grants: ScopedPermissionGrantStore,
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
        authority_scope_schema_id: str,
        authority_scope: Mapping[str, Any],
        authority_scope_digest: str,
        actor_id: str | None,
    ) -> ScopedPermissionGrantRecord:
        request = ScopedPermissionGrantRequest(
            grant=ScopedPermissionGrant(
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                risk_class=risk_class,
                authority_scope_schema_id=authority_scope_schema_id,
                authority_scope_digest=authority_scope_digest,
            ),
            authority_scope=authority_scope,
        )
        return self.grant_many(requests=(request,), actor_id=actor_id)[0]

    def grant_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass | str,
        authority_scope_schema_id: str,
        authority_scope: Mapping[str, Any],
        authority_scope_digest: str,
        actor_id: str | None,
    ) -> ScopedPermissionGrantRecord:
        request = ScopedPermissionGrantRequest(
            grant=ScopedPermissionGrant(
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                risk_class=risk_class,
                authority_scope_schema_id=authority_scope_schema_id,
                authority_scope_digest=authority_scope_digest,
            ),
            authority_scope=authority_scope,
        )
        return self.grant_many_in_current_transaction(
            scope=scope,
            requests=(request,),
            actor_id=actor_id,
        )[0]

    def grant_many(
        self,
        *,
        requests: Sequence[ScopedPermissionGrantRequest],
        actor_id: str | None,
    ) -> tuple[ScopedPermissionGrantRecord, ...]:
        """Atomically activate one closed set of exact scoped grants."""

        if not isinstance(requests, Sequence) or not requests:
            raise ScopedPermissionValidationError("grant requests must not be empty.")
        normalized = _validated_grant_requests(requests=requests, actor_id=actor_id)
        with self._transactions.transaction() as scope:
            return self._grant_many_validated_in_current_transaction(
                scope=scope,
                requests=normalized,
                actor_id=actor_id,
            )

    def grant_many_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        requests: Sequence[ScopedPermissionGrantRequest],
        actor_id: str | None,
    ) -> tuple[ScopedPermissionGrantRecord, ...]:
        normalized = _validated_grant_requests(requests=requests, actor_id=actor_id)
        return self._grant_many_validated_in_current_transaction(
            scope=scope,
            requests=normalized,
            actor_id=actor_id,
        )

    def _grant_many_validated_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        requests: tuple[ScopedPermissionGrantRequest, ...],
        actor_id: str | None,
    ) -> tuple[ScopedPermissionGrantRecord, ...]:
        self._transactions.require_active(scope)
        return tuple(
            self._grant_in_current_transaction(request=request, actor_id=actor_id)
            for request in requests
        )

    def _grant_in_current_transaction(
        self,
        *,
        request: ScopedPermissionGrantRequest,
        actor_id: str | None,
    ) -> ScopedPermissionGrantRecord:
        existing = self._grants.get(**asdict(request.grant))
        return self._apply_grant(request, actor_id, existing)

    def grant_with_prior_status_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        request: ScopedPermissionGrantRequest,
        actor_id: str | None,
        verify_event_revision: bool,
    ) -> tuple[ScopedPermissionGrantRecord, ScopedPermissionGrantStatus | None]:
        """Return the prior status from the same lookup that decides the grant."""
        _validated_grant_requests(requests=(request,), actor_id=actor_id)
        self._transactions.require_active(scope)
        selectors = asdict(request.grant)
        if verify_event_revision:
            reader = cast(ScopedPermissionGrantCurrentReader, self._grants)
            existing, _ = reader.get_current_with_event_revision(**selectors)
        else:
            existing = self._grants.get(**selectors)
        # A substituted reader may have invalidated the caller's transaction.
        self._transactions.require_active(scope)
        prior = None if existing is None else existing.status
        return self._apply_grant(request, actor_id, existing), prior

    def _apply_grant(
        self,
        request: ScopedPermissionGrantRequest,
        actor_id: str | None,
        existing: ScopedPermissionGrantRecord | None,
    ) -> ScopedPermissionGrantRecord:
        grant = request.grant
        if request.already_active(existing):
            return existing

        record = self._grants.grant(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            authority_scope_schema_id=grant.authority_scope_schema_id,
            authority_scope=request.authority_scope,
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

        with self._transactions.transaction() as scope:
            return self._revoke_validated_in_current_transaction(
                scope=scope,
                grant=grant,
                actor_id=actor_id,
            )

    def revoke_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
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
        return self._revoke_validated_in_current_transaction(
            scope=scope,
            grant=grant,
            actor_id=actor_id,
        )

    def _revoke_validated_in_current_transaction(
        self,
        *,
        scope: TransactionScope,
        grant: ScopedPermissionGrant,
        actor_id: str | None,
    ) -> ScopedPermissionRevokeResult:
        self._transactions.require_active(scope)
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


def _validated_grant_requests(
    *,
    requests: Sequence[ScopedPermissionGrantRequest],
    actor_id: str | None,
) -> tuple[ScopedPermissionGrantRequest, ...]:
    if not isinstance(requests, Sequence) or not requests:
        raise ScopedPermissionValidationError("grant requests must not be empty.")
    normalized = tuple(requests)
    if not all(isinstance(request, ScopedPermissionGrantRequest) for request in normalized):
        raise ScopedPermissionValidationError("grant requests are invalid.")
    identities = tuple(
        (
            request.grant.caller_plugin_id,
            request.grant.capability_name,
            request.grant.risk_class,
            request.grant.authority_scope_schema_id,
            request.grant.authority_scope_digest,
        )
        for request in normalized
    )
    if len(set(identities)) != len(identities):
        raise ScopedPermissionValidationError("grant requests contain duplicates.")
    if actor_id is not None:
        require_non_empty("actor_id", actor_id)
    return normalized


def _event_payload(record: ScopedPermissionGrantRecord) -> Mapping[str, Any]:
    return {
        "caller_plugin_id": record.caller_plugin_id,
        "capability_name": record.capability_name,
        "risk_class": record.risk_class.value,
        "authority_scope_schema_id": record.authority_scope_schema_id,
        "authority_scope": record.authority_scope,
        "authority_scope_digest": record.authority_scope_digest,
    }
