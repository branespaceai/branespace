"""Retained completed content uses current access and original history facts."""

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.managed.operation import read_managed_operation
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.projections.private_history import (
    read_private_history_in_transaction,
)
from branespace.app.services.governance.identity.managed import registry_for_session
from tests.integration.conversations.test_private_history import PrivateHistoryContract
from tests.integration.substrate.restore.native import fixture


class PostgreSQLRestoredPrivateHistoryTests(unittest.TestCase):
    setUp = PrivateHistoryContract.setUp
    accept = PrivateHistoryContract.accept
    known_result = PrivateHistoryContract.known_result
    finish = PrivateHistoryContract.finish
    finish_in = PrivateHistoryContract.finish_in
    get = PrivateHistoryContract.get

    def prepare_storage(self):
        self.native = fixture.PostgreSQLRestoreFixture()
        self.native.addCleanup = self.addCleanup
        self.native.setUp()
        self.old_history = self.native.enroll()
        self.provider = self.native.provider(self.old_history)
        self.namespace = self.native.bound_namespace(self.old_history)

    def restore_history(self):
        self.assertEqual(self.get().status_code, 200)
        self.handle.close()
        departed = self.namespace.drain()
        transition = self.native.transition(self.old_history, departed)
        with (
            self.namespace.restoration(
                expected_history=self.old_history, departed=departed
            ) as lease,
            lease.transaction() as (_session, scope),
        ):
            self.current = lease.publish_history(transition, scope=scope)
        self.provider = self.native.provider(self.current)
        with self.provider.session() as session, session.transaction() as scope:
            registry = registry_for_session(session)
            membership = session.managed_identities.get_binding(self.key)
            for state in ("revoked", "active"):
                membership = registry.set_state(
                    self.key,
                    state=state,
                    expected_revision=membership.revision,
                    actor_id="local.node.operator",
                    scope=scope,
                )
            self.principal = membership.principal_scope

    def read(self, session, scope, **overrides):
        return read_private_history_in_transaction(
            **(
                dict(
                    session=session,
                    transaction_scope=scope,
                    principal_scope=self.principal,
                    conversation_id=self.conversation,
                    store_id=self.current.identity.store_id,
                    history_id=self.current.history_id,
                )
                | overrides
            )
        )

    def test_current_owner_reads_retained_completed_content_without_renewing_old_work(self):
        self.restore_history()
        with self.provider.session() as session, session.transaction() as scope:
            before = tuple(session.events.list_events())
            operation = read_managed_operation(
                session, scope, job_id=self.accepted.lifecycle.job_id
            )
            self.assertEqual(operation.origin.history_id, self.old_history.history_id)
            history = self.read(session, scope)
            self.assertEqual(len(history.turns), 1)
            self.assertEqual(history.turns[0].turn_id, operation.turn.turn_id)
            self.assertEqual(history.turns[0].output_text_blocks, ("Private completed output",))
            self.assertEqual(session.turns.active_for_conversation(self.conversation), None)
            self.assertEqual(tuple(session.events.list_events()), before)

    def test_old_or_foreign_request_history_is_rejected_before_object_access(self):
        self.restore_history()
        with patch.object(
            MessageContentReader,
            "inspect_metadata",
            side_effect=AssertionError("unadmitted object read"),
        ):
            for target in (
                {"history_id": self.old_history.history_id},
                {"history_id": str(uuid4())},
                {"store_id": str(uuid4())},
            ):
                with (
                    self.subTest(target=target),
                    self.provider.session() as session,
                    session.transaction() as scope,
                    self.assertRaises(AgentSessionUnavailable),
                ):
                    self.read(session, scope, **target)
