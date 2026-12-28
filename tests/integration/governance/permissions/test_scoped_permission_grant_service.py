from __future__ import annotations

import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantRequest,
    ScopedPermissionGrantService,
)
from tests.support.substrate.event_appender import RecordingEventAppender

SCOPE = {"schema_version": 1}


class FakeEventAppender(RecordingEventAppender):
    created_at = "2026-07-03T00:00:00.000Z"


def _grant_key(digest: str, *, caller_plugin_id: str = "core.chat"):
    return {
        "caller_plugin_id": caller_plugin_id,
        "capability_name": "model.infer",
        "risk_class": RiskClass.HIGH,
        "authority_scope_schema_id": "model.infer.authority_scope.v1",
        "authority_scope_digest": digest,
    }


def _service():
    store = FakeScopedPermissionGrantStore()
    events = FakeEventAppender()
    transactions = FakeTransactionManager()
    service = ScopedPermissionGrantService(grants=store, events=events, transactions=transactions)
    return service, store, events, transactions


class ScopedPermissionGrantRecordDomainTests(unittest.TestCase):
    def test_scoped_record_rejects_digest_that_does_not_match_scope(self) -> None:
        with self.assertRaises(ScopedPermissionValidationError):
            ScopedPermissionGrantRecord(
                **_grant_key("sha256:" + "a" * 64),
                authority_scope=SCOPE,
                granted_by="grant-user",
                granted_at="2026-07-03T00:00:00.000Z",
            )

    def test_revoked_scoped_record_to_grant_fails(self) -> None:
        record = ScopedPermissionGrantRecord(
            **_grant_key(scoped_authority_scope_digest(SCOPE)),
            authority_scope=SCOPE,
            granted_by="grant-user",
            granted_at="2026-07-03T00:00:00.000Z",
            status=ScopedPermissionGrantStatus.REVOKED,
            revoked_by="revoke-user",
            revoked_at="2026-07-03T00:00:01.000Z",
        )

        with self.assertRaises(ScopedPermissionValidationError):
            record.to_grant()


class ScopedPermissionGrantServiceTests(unittest.TestCase):
    def check_prior_status(self, canonical):
        service, store, events, transactions = _service()
        grant = ScopedPermissionGrant(
            "core.agent",
            "model.infer",
            RiskClass.HIGH,
            "model.infer.authority_scope.v1",
            scoped_authority_scope_digest(SCOPE),
        )
        request = ScopedPermissionGrantRequest(grant, SCOPE)
        get = store.get
        with (
            patch.object(store, "get", wraps=get) as projected,
            patch.object(
                store,
                "get_current_with_event_revision",
                create=True,
                side_effect=lambda **key: (get(**key), None),
            ) as verified,
            transactions.transaction() as scope,
        ):

            def apply():
                return service.grant_with_prior_status_in_current_transaction(
                    scope=scope,
                    request=request,
                    actor_id=None,
                    verify_event_revision=canonical,
                )

            record, prior = apply()
            self.assertIsNone(prior)
            self.assertEqual(apply(), (record, ScopedPermissionGrantStatus.ACTIVE))
            store.revoke(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                authority_scope_schema_id=grant.authority_scope_schema_id,
                authority_scope_digest=grant.authority_scope_digest,
                revoked_by=None,
            )
            reactivated, prior = apply()
            self.assertIs(reactivated.status, ScopedPermissionGrantStatus.ACTIVE)
            self.assertIs(prior, ScopedPermissionGrantStatus.REVOKED)
            self.assertEqual(
                (verified.call_count, projected.call_count), (3, 0) if canonical else (0, 3)
            )
            self.assertEqual(len(events.appended), 2)

    def test_repeated_grant_validates_scope_against_digest_before_idempotent_return(
        self,
    ) -> None:
        service, _, events, transactions = _service()
        scope = {"schema_version": 1}
        digest = scoped_authority_scope_digest(scope)
        key = _grant_key(digest)
        service.grant(**key, authority_scope=scope, actor_id="user")

        with self.assertRaises(ScopedPermissionValidationError):
            service.grant(**key, authority_scope={"schema_version": 2}, actor_id="user")

        self.assertEqual(
            transactions.calls,
            ["begin", "commit"],
        )
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            [SCOPED_PERMISSION_GRANTED_EVENT_TYPE],
        )


class FakeScopedPermissionGrantStore:
    def __init__(self) -> None:
        self.records: dict[tuple[str, str, RiskClass, str, str], ScopedPermissionGrantRecord] = {}
        self.clock = (
            "2026-07-03T00:00:00.000Z",
            "2026-07-03T00:00:01.000Z",
            "2026-07-03T00:00:02.000Z",
        )
        self.clock_index = 0

    def grant(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope: Mapping[str, Any],
        authority_scope_digest: str,
        granted_by: str | None,
    ) -> ScopedPermissionGrantRecord:
        record = ScopedPermissionGrantRecord(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            authority_scope_schema_id=authority_scope_schema_id,
            authority_scope=authority_scope,
            authority_scope_digest=authority_scope_digest,
            granted_by=granted_by,
            granted_at=self.next_timestamp(),
            status=ScopedPermissionGrantStatus.ACTIVE,
            revoked_by=None,
            revoked_at=None,
        )
        self.records[
            (
                caller_plugin_id,
                capability_name,
                risk_class,
                authority_scope_schema_id,
                authority_scope_digest,
            )
        ] = record
        return record

    def revoke(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope_digest: str,
        revoked_by: str | None,
    ) -> ScopedPermissionGrantRecord:
        key = (
            caller_plugin_id,
            capability_name,
            risk_class,
            authority_scope_schema_id,
            authority_scope_digest,
        )
        existing = self.records[key]
        record = ScopedPermissionGrantRecord(
            caller_plugin_id=existing.caller_plugin_id,
            capability_name=existing.capability_name,
            risk_class=existing.risk_class,
            authority_scope_schema_id=existing.authority_scope_schema_id,
            authority_scope=existing.authority_scope,
            authority_scope_digest=existing.authority_scope_digest,
            granted_by=existing.granted_by,
            granted_at=existing.granted_at,
            status=ScopedPermissionGrantStatus.REVOKED,
            revoked_by=revoked_by,
            revoked_at=self.next_timestamp(),
        )
        self.records[key] = record
        return record

    def get(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
        risk_class: RiskClass,
        authority_scope_schema_id: str,
        authority_scope_digest: str,
    ) -> ScopedPermissionGrantRecord | None:
        return self.records.get(
            (
                caller_plugin_id,
                capability_name,
                risk_class,
                authority_scope_schema_id,
                authority_scope_digest,
            )
        )

    def next_timestamp(self) -> str:
        value = self.clock[self.clock_index]
        self.clock_index += 1
        return value


class FakeTransactionManager:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.active_scope: TransactionScope | None = None

    @contextmanager
    def transaction(self) -> Iterator[TransactionScope]:
        self.calls.append("begin")
        scope = TransactionScope()
        self.active_scope = scope
        try:
            yield scope
        except Exception:
            self.calls.append("rollback")
            raise
        else:
            self.calls.append("commit")
        finally:
            self.active_scope = None

    def require_active(self, scope: TransactionScope | None) -> None:
        if scope is None or scope is not self.active_scope:
            raise TransactionScopeError("transaction scope is not active")
