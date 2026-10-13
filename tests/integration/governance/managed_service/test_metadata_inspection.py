"""Actual private HTTP completion inspection on both native storage adapters."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.kernel.domain.governance.command_idempotency import CommandIdempotencyRecordState
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.governance.managed_access import test_managed_http as base


class MetadataInspectionContract:
    setUp = base.ManagedHttpTests.setUp
    command = base.ManagedHttpTests.command
    mount = base.ManagedHttpTests.mount
    headers = base.ManagedHttpTests.headers
    create = base.ManagedHttpTests.create

    def inspect(self, key, action="create", subject=None, user="alice", headers=None):
        return self.client.post(
            base.PREFIX + f"/conversations/metadata-operations/{key}/inspect",
            headers=self.headers(user) if headers is None else headers,
            json={"action": action, "conversation_id": subject},
        )

    def mutate(self, subject, action, key, **body):
        path = base.PREFIX + "/conversations/" + subject
        return self.client.request(
            "DELETE" if action == "delete" else "POST",
            path if action == "delete" else path + "/" + action,
            headers={**self.headers("alice"), "Idempotency-Key": key},
            json=body,
        )

    def assert_result(self, response, key, action, subject, state):
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {
                "operation_id": key,
                "action": action,
                "conversation_id": subject,
                "state": state,
                "contract": base.MANAGED_CONVERSATION_CONTRACT,
                "store_id": self.handle.stamp.store_id,
                "history_id": self.handle.stamp.history_id,
                "principal_id": self.memberships["alice"].principal_scope.principal_id,
                "private_space_id": self.memberships["alice"].principal_scope.private_space_id,
            },
        )

    def test_lost_commit_ack_create_is_confirmed_without_replay(self):
        key = str(uuid4())
        with self.provider.session() as session:
            transaction_type = type(session.transactions)
        original = transaction_type.transaction

        @contextmanager
        def lose_ack(manager, *args, **kwargs):
            with original(manager, *args, **kwargs) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("Synthetic lost acknowledgement.")

        with patch.object(transaction_type, "transaction", lose_ack):
            response = self.create("alice", key)
        self.assertEqual(response.json(), {"detail": "outcome_unknown"})
        with self.provider.session() as session:
            registry_type = type(session.idempotency)
        with patch.object(registry_type, "reserve", side_effect=AssertionError("No replay")):
            response = self.inspect(key)
            subject = response.json()["conversation_id"]
            self.assert_result(response, key, "create", subject, "confirmed")
            self.assertEqual(self.inspect(key).json(), response.json())
        records = self.client.get(base.PREFIX + "/conversations", headers=self.headers("alice"))
        self.assertEqual(len(records.json()["conversations"]), 1)

    def test_all_actions_and_noop_cross_action_trace_remain_inspectable(self):
        key = str(uuid4())
        subject = self.create("alice", key).json()["conversation"]["conversation_id"]
        self.assert_result(self.inspect(key), key, "create", subject, "confirmed")
        # Restore on the new unarchived record has the creation trace. Restore
        # after rename is another no-op and retains the rename event trace.
        for action in ("restore", "rename", "restore", "archive", "archive", "restore"):
            key = str(uuid4())
            response = self.mutate(
                subject, action, key, **({"title": "Private"} if action == "rename" else {})
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assert_result(
                self.inspect(key, action, subject), key, action, subject, "confirmed"
            )

    def test_every_metadata_mutation_lost_ack_is_inspected_without_another_write(self):
        subject = self.create("alice", str(uuid4())).json()["conversation"]["conversation_id"]
        with self.provider.session() as session:
            transaction_type = type(session.transactions)
        original = transaction_type.transaction

        @contextmanager
        def lose_ack(manager, *args, **kwargs):
            with original(manager, *args, **kwargs) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("Synthetic lost acknowledgement.")

        def facts():
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                return tuple(
                    tuple(tuple(row) for row in session._connection.execute(query).fetchall())
                    for query in (
                        "SELECT * FROM events ORDER BY sequence",
                        "SELECT * FROM command_idempotency ORDER BY idempotency_key",
                    )
                )

        for action in ("rename", "archive", "restore", "restore", "archive", "delete"):
            key = str(uuid4())
            with patch.object(transaction_type, "transaction", lose_ack):
                response = self.mutate(
                    subject, action, key, **({"title": "Private"} if action == "rename" else {})
                )
            self.assertEqual(response.json(), {"detail": "outcome_unknown"})
            before = facts()
            self.assert_result(
                self.inspect(key, action, subject), key, action, subject, "confirmed"
            )
            self.assertEqual(facts(), before)

    def test_deleted_subject_only_allows_exact_delete_receipt(self):
        created, archived, deleted = (str(uuid4()) for _ in range(3))
        subject = self.create("alice", created).json()["conversation"]["conversation_id"]
        self.assertEqual(self.mutate(subject, "archive", archived).status_code, 200)
        self.assertEqual(self.mutate(subject, "delete", deleted).status_code, 200)
        self.assert_result(
            self.inspect(deleted, "delete", subject), deleted, "delete", subject, "confirmed"
        )
        self.assert_result(self.inspect(created), created, "create", None, "unresolved")
        self.assert_result(
            self.inspect(archived, "archive", subject), archived, "archive", subject, "unresolved"
        )
        missing = str(uuid4())
        self.assert_result(
            self.inspect(missing, "delete", subject), missing, "delete", subject, "unresolved"
        )
        self.assertEqual(
            self.inspect(deleted, "delete", subject, "bob").json()["state"], "unresolved"
        )

    def test_principal_action_subject_and_namespace_do_not_cross(self):
        key = str(uuid4())
        subject = self.create("alice", key).json()["conversation"]["conversation_id"]
        self.assertEqual(self.inspect(key, user="bob").json()["conversation_id"], None)
        rename = str(uuid4())
        self.assertEqual(self.mutate(subject, "rename", rename, title="Private").status_code, 200)
        other = self.create("alice", str(uuid4())).json()["conversation"]["conversation_id"]
        self.assert_result(
            self.inspect(rename, "rename", other), rename, "rename", other, "unresolved"
        )
        self.assert_result(
            self.inspect(rename, "archive", subject), rename, "archive", subject, "unresolved"
        )
        with self.provider.session() as session:
            registry_type = type(session.idempotency)
        with patch.object(registry_type, "get", side_effect=AssertionError("Ownership first")):
            self.assertEqual(self.inspect(rename, "rename", subject, "bob").status_code, 200)
        for name in ("Branespace-Store", "Branespace-History"):
            headers = {**self.headers("alice"), name: str(uuid4())}
            self.assertEqual(self.inspect(key, headers=headers).status_code, 409)

    def test_expired_missing_and_corrupt_receipts_never_become_negative_proof(self):
        key = str(uuid4())
        subject = self.create("alice", key).json()["conversation"]["conversation_id"]
        other = self.create("alice", str(uuid4())).json()["conversation"]["conversation_id"]
        with self.provider.session() as session:
            registry_type = type(session.idempotency)
        original = registry_type.get
        for changes, status, state in (
            ({"expires_at": "2000-01-01T00:00:00+00:00"}, 200, "unresolved"),
            ({"state": CommandIdempotencyRecordState.IN_PROGRESS}, 200, "unresolved"),
            ({"state": CommandIdempotencyRecordState.FAILED}, 200, "unresolved"),
            ({"trace_event_id": str(uuid4())}, 503, None),
            ({"invocation_id": other}, 503, None),
        ):

            def altered(registry, *, scope, idempotency_key, changes=changes):
                return replace(
                    original(registry, scope=scope, idempotency_key=idempotency_key), **changes
                )

            with patch.object(registry_type, "get", altered):
                response = self.inspect(key)
            self.assertEqual(response.status_code, status, response.text)
            if state:
                self.assert_result(response, key, "create", None, state)
        missing = str(uuid4())
        self.assert_result(self.inspect(missing), missing, "create", None, "unresolved")
        self.assert_result(self.inspect(key), key, "create", subject, "confirmed")

    def test_corrupt_live_or_deleted_canonical_provenance_never_confirms(self):
        key = str(uuid4())
        subject = self.create("alice", key).json()["conversation"]["conversation_id"]
        self.assertEqual(self.mutate(subject, "archive", str(uuid4())).status_code, 200)
        for deleted in (False, True):
            if deleted:
                key = str(uuid4())
                self.assertEqual(self.mutate(subject, "delete", key).status_code, 200)
            with self.provider.session() as session, session.transaction():
                scope = self.memberships["alice"].principal_scope
                if deleted:
                    event_id = session.deletions.get_owned(subject, scope).deletion_event_id
                else:
                    event_id = session.conversations.get_private_session(
                        subject, scope
                    ).source_event_id
                event_type = type(session.events)
            original = event_type.get_event

            def corrupt(events, identity, original=original, event_id=event_id):
                event = original(events, identity)
                return replace(event, source="corrupt.proof") if identity == event_id else event

            with patch.object(event_type, "get_event", corrupt):
                response = self.inspect(
                    key, "delete" if deleted else "create", subject if deleted else None
                )
            self.assertEqual(response.status_code, 503, response.text)

    def test_historical_noop_trace_requires_valid_payload_and_managed_actor(self):
        subject = self.create("alice", str(uuid4())).json()["conversation"]["conversation_id"]
        key = str(uuid4())
        self.assertEqual(self.mutate(subject, "rename", key, title="First").status_code, 200)
        with self.provider.session() as session, session.read_snapshot():
            event_id = session.conversations.get_private_session(
                subject, self.memberships["alice"].principal_scope
            ).metadata_event_id
            event_type = type(session.events)
        self.assertEqual(
            self.mutate(subject, "rename", str(uuid4()), title="Later").status_code, 200
        )
        original = event_type.get_event
        for field, value in (
            ("actor_id", self.memberships["bob"].principal_scope.principal_id),
            ("schema_version", 2),
            ("previous_revision", True),
            ("previous_revision", 999),
            ("command_origin", "local.http"),
            ("unexpected", True),
            ("title", ""),
        ):

            def corrupt(events, identity, field=field, value=value):
                event = original(events, identity)
                if identity != event_id:
                    return event
                return replace(
                    event,
                    **(
                        {"actor_id": value}
                        if field == "actor_id"
                        else {"payload": {**event.payload, field: value}}
                    ),
                )

            with patch.object(event_type, "get_event", corrupt):
                response = self.inspect(key, "rename", subject)
            self.assertEqual(response.status_code, 503, response.text)
        self.assert_result(
            self.inspect(key, "rename", subject), key, "rename", subject, "confirmed"
        )

    def test_current_authority_and_closed_selectors_precede_disclosure(self):
        key = str(uuid4())
        self.create("alice", key)
        self.command("revoke", "alice", 1)
        self.assertEqual(self.inspect(key).status_code, 403)
        self.command("activate", "alice", 2)
        path = base.PREFIX + f"/conversations/metadata-operations/{key}/inspect"
        for body in (
            {"action": "send", "conversation_id": None},
            {"action": "create", "conversation_id": str(uuid4())},
            {"action": "delete", "conversation_id": None},
            {"action": "create", "conversation_id": None, "principal_id": str(uuid4())},
            {"action": [], "conversation_id": None},
        ):
            response = self.client.post(path, headers=self.headers("alice"), json=body)
            self.assertEqual(response.status_code, 422, response.text)
        self.namespace.drain()
        self.assertEqual(self.inspect(key).status_code, 503)


class SQLiteMetadataInspectionTests(MetadataInspectionContract, unittest.TestCase):
    prepare_storage = base.ManagedHttpTests.prepare_storage


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires disposable PostgreSQL",
)
class PostgreSQLMetadataInspectionTests(MetadataInspectionContract, unittest.TestCase):
    prepare_storage = base.ManagedPostgreSQLHttpTests.prepare_storage
