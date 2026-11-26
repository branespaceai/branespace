from __future__ import annotations

import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any
from unittest.mock import patch

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
    ScopedPermissionValidationError,
    scoped_authority_scope_digest,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.substrate.transactions import TransactionScope, TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import (
    ScopedPermissionGrantRequest,
    ScopedPermissionGrantService,
)

SCOPE = {"schema_version": 1}


class ScopedPermissionGrantRecordDomainTests(unittest.TestCase):
    def test_scoped_grant_rejects_invalid_digest(self) -> None:
        with self.assertRaises(ScopedPermissionValidationError):
            ScopedPermissionGrant(
                caller_plugin_id="core.chat",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope_digest="sha256:" + "g" * 64,
            )

    def test_active_scoped_record_rejects_revoke_metadata(self) -> None:
        with self.assertRaises(ScopedPermissionValidationError):
            ScopedPermissionGrantRecord(
                caller_plugin_id="core.chat",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope=SCOPE,
                authority_scope_digest=scoped_authority_scope_digest(SCOPE),
                granted_by="grant-user",
                granted_at="2026-07-03T00:00:00.000Z",
                status=ScopedPermissionGrantStatus.ACTIVE,
                revoked_by="revoke-user",
                revoked_at=None,
            )

    def test_scoped_record_rejects_digest_that_does_not_match_scope(self) -> None:
        with self.assertRaises(ScopedPermissionValidationError):
            ScopedPermissionGrantRecord(
                caller_plugin_id="core.chat",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope=SCOPE,
                authority_scope_digest="sha256:" + "a" * 64,
                granted_by="grant-user",
                granted_at="2026-07-03T00:00:00.000Z",
            )

    def test_revoked_scoped_record_to_grant_fails(self) -> None:
        record = ScopedPermissionGrantRecord(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope=SCOPE,
            authority_scope_digest=scoped_authority_scope_digest(SCOPE),
            granted_by="grant-user",
            granted_at="2026-07-03T00:00:00.000Z",
            status=ScopedPermissionGrantStatus.REVOKED,
            revoked_by="revoke-user",
            revoked_at="2026-07-03T00:00:01.000Z",
        )

        with self.assertRaises(ScopedPermissionValidationError):
            record.to_grant()


class ScopedPermissionGrantServiceTests(unittest.TestCase):
    def test_prior_status_comes_from_the_single_read_used_for_the_write(self):
        for canonical in (True, False):
            with self.subTest(canonical=canonical):
                self.check_prior_status(canonical)

    def check_prior_status(self, canonical):
        store = FakeScopedPermissionGrantStore()
        events, transactions = FakeEventAppender(), FakeTransactionManager()
        service = ScopedPermissionGrantService(
            grants=store, events=events, transactions=transactions
        )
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

    def test_grant_many_ensures_active_leaf_and_history_in_one_transaction(self) -> None:
        store = FakeScopedPermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ScopedPermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )
        leaf_scope = {"schema_version": 1, "kind": "leaf"}
        history_scope = {"schema_version": 1, "kind": "conversation_history"}
        leaf = ScopedPermissionGrantRequest(
            grant=ScopedPermissionGrant(
                caller_plugin_id="core.agent",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope_digest=scoped_authority_scope_digest(leaf_scope),
            ),
            authority_scope=leaf_scope,
        )
        history = ScopedPermissionGrantRequest(
            grant=ScopedPermissionGrant(
                caller_plugin_id="core.agent",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=(
                    "agent.run.conversation_history_egress_authority_scope.v1"
                ),
                authority_scope_digest=scoped_authority_scope_digest(history_scope),
            ),
            authority_scope=history_scope,
        )
        service.grant_many(requests=(leaf,), actor_id="user")

        records = service.grant_many(requests=(leaf, history), actor_id="user")

        self.assertEqual(len(records), 2)
        self.assertTrue(
            all(record.status is ScopedPermissionGrantStatus.ACTIVE for record in records)
        )
        self.assertEqual(transactions.calls, ["begin", "commit", "begin", "commit"])
        self.assertEqual(len(events.appended), 2)
        self.assertEqual(
            [event["payload"]["authority_scope_schema_id"] for event in events.appended],
            [
                "model.infer.authority_scope.v1",
                "agent.run.conversation_history_egress_authority_scope.v1",
            ],
        )

    def test_grant_appends_scoped_event_once(self) -> None:
        store = FakeScopedPermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ScopedPermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )

        scope = {"schema_version": 1}
        digest = scoped_authority_scope_digest(scope)
        first = service.grant(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope=scope,
            authority_scope_digest=digest,
            actor_id="user",
        )
        second = service.grant(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope=scope,
            authority_scope_digest=digest,
            actor_id="user",
        )

        self.assertEqual(first, second)
        self.assertEqual(transactions.calls, ["begin", "commit", "begin", "commit"])
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            [SCOPED_PERMISSION_GRANTED_EVENT_TYPE],
        )
        self.assertEqual(
            events.appended[0]["payload"],
            {
                "caller_plugin_id": "core.chat",
                "capability_name": "model.infer",
                "risk_class": "high",
                "authority_scope_schema_id": "model.infer.authority_scope.v1",
                "authority_scope": scope,
                "authority_scope_digest": digest,
            },
        )

    def test_invalid_grant_is_rejected_before_transaction(self) -> None:
        store = FakeScopedPermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ScopedPermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )
        scope = {"schema_version": 1}

        with self.assertRaises(ScopedPermissionValidationError):
            service.grant(
                caller_plugin_id=" core.chat ",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope=scope,
                authority_scope_digest=scoped_authority_scope_digest(scope),
                actor_id="user",
            )

        self.assertEqual(transactions.calls, [])
        self.assertEqual(events.appended, [])
        self.assertEqual(store.records, {})

    def test_repeated_grant_validates_scope_against_digest_before_idempotent_return(
        self,
    ) -> None:
        store = FakeScopedPermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ScopedPermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )

        scope = {"schema_version": 1}
        digest = scoped_authority_scope_digest(scope)
        service.grant(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope=scope,
            authority_scope_digest=digest,
            actor_id="user",
        )

        with self.assertRaises(ScopedPermissionValidationError):
            service.grant(
                caller_plugin_id="core.chat",
                capability_name="model.infer",
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id="model.infer.authority_scope.v1",
                authority_scope={"schema_version": 2},
                authority_scope_digest=digest,
                actor_id="user",
            )

        self.assertEqual(
            transactions.calls,
            ["begin", "commit"],
        )
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            [SCOPED_PERMISSION_GRANTED_EVENT_TYPE],
        )

    def test_revoke_active_scoped_grant_appends_event_once(self) -> None:
        store = FakeScopedPermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ScopedPermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )
        scope = {"schema_version": 1}
        digest = scoped_authority_scope_digest(scope)

        service.grant(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope=scope,
            authority_scope_digest=digest,
            actor_id="grant-user",
        )
        first = service.revoke(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope_digest=digest,
            actor_id="revoke-user",
        )
        second = service.revoke(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope_digest=digest,
            actor_id="revoke-user",
        )

        self.assertTrue(first.grant_found)
        self.assertFalse(first.already_revoked)
        self.assertTrue(second.already_revoked)
        self.assertEqual(
            transactions.calls,
            ["begin", "commit", "begin", "commit", "begin", "commit"],
        )
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            [SCOPED_PERMISSION_GRANTED_EVENT_TYPE, SCOPED_PERMISSION_REVOKED_EVENT_TYPE],
        )
        self.assertEqual(
            events.appended[-1]["payload"],
            {
                "caller_plugin_id": "core.chat",
                "capability_name": "model.infer",
                "risk_class": "high",
                "authority_scope_schema_id": "model.infer.authority_scope.v1",
                "authority_scope": scope,
                "authority_scope_digest": digest,
            },
        )

    def test_revoke_missing_scoped_grant_is_idempotent_noop(self) -> None:
        store = FakeScopedPermissionGrantStore()
        events = FakeEventAppender()
        transactions = FakeTransactionManager()
        service = ScopedPermissionGrantService(
            grants=store,
            events=events,
            transactions=transactions,
        )
        scope = {"schema_version": 1}

        result = service.revoke(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope_digest=scoped_authority_scope_digest(scope),
            actor_id="revoke-user",
        )

        self.assertFalse(result.grant_found)
        self.assertTrue(result.already_revoked)
        self.assertIsNone(result.record)
        self.assertEqual(transactions.calls, ["begin", "commit"])
        self.assertEqual(events.appended, [])
        self.assertEqual(store.records, {})

    def test_grant_reactivates_revoked_scoped_grant_and_appends_new_grant_event(
        self,
    ) -> None:
        store = FakeScopedPermissionGrantStore()
        events = FakeEventAppender()
        service = ScopedPermissionGrantService(
            grants=store,
            events=events,
            transactions=FakeTransactionManager(),
        )
        scope = {"schema_version": 1}
        digest = scoped_authority_scope_digest(scope)

        original = service.grant(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope=scope,
            authority_scope_digest=digest,
            actor_id="grant-user",
        )
        service.revoke(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope_digest=digest,
            actor_id="revoke-user",
        )
        reactivated = service.grant(
            caller_plugin_id="core.chat",
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope=scope,
            authority_scope_digest=digest,
            actor_id="grant-user-2",
        )

        self.assertEqual(original.granted_at, "2026-07-03T00:00:00.000Z")
        self.assertIs(reactivated.status, ScopedPermissionGrantStatus.ACTIVE)
        self.assertEqual(reactivated.granted_by, "grant-user-2")
        self.assertEqual(reactivated.granted_at, "2026-07-03T00:00:02.000Z")
        self.assertIsNone(reactivated.revoked_by)
        self.assertIsNone(reactivated.revoked_at)
        self.assertEqual(
            [event["event_type"] for event in events.appended],
            [
                SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
                SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
                SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
            ],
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


class FakeEventAppender:
    def __init__(self) -> None:
        self.appended: list[dict[str, Any]] = []

    def append(
        self,
        *,
        event_type: str,
        actor_id: str | None,
        source: str,
        payload: Mapping[str, Any],
    ) -> Event:
        self.appended.append(
            {
                "event_type": event_type,
                "actor_id": actor_id,
                "source": source,
                "payload": dict(payload),
            }
        )
        return Event(
            sequence=len(self.appended),
            id=f"event-{len(self.appended)}",
            event_type=event_type,
            actor_id=actor_id,
            source=source,
            payload=dict(payload),
            created_at="2026-07-03T00:00:00.000Z",
        )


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
