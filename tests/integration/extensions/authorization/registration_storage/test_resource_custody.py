"""Selected disconnect reads canonical resource custody, never elapsed-time guesses."""

import os
import time
import unittest
from dataclasses import asdict
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.tools.remote.operations import (
    CATALOG_EVENT_SOURCE,
    CATALOG_EVENTS,
    CatalogOperationRecord,
    catalog_dispatch_fact,
    catalog_rejected_fact,
    catalog_reservation_fact,
    replay_catalog_event,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.direct_invocations import (
    direct_resource_dispatch,
    direct_resource_trace,
)
from tests.contract.authorization.ceremonies.test_direct_resource_invocations import records
from tests.contract.tools.agent.test_binding_authority import DIGEST
from tests.contract.tools.remote.test_catalog_operations import record_payload
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_disconnect import (
    DisconnectContract,
)


class ResourceCustodyContract(CallbackRecoveryFixture):
    # Reuse the actual selected registration/browser/code-exchange fixture, not
    # its tests. Resource facts below are synthetic canonical history; this does
    # not qualify native provider execution or bypass its live admission gate.
    ready = DisconnectContract.ready
    disconnect = DisconnectContract.disconnect

    def resource(self, binding_digest):
        self.base, reservation, dispatch = records()
        identity = str(uuid4())
        self.base = dict(self.base, invocation_id=identity)
        self.reservation = dict(
            reservation,
            invocation_id=identity,
            deadline_epoch_ms=time.time_ns() // 1_000_000 + 30_000,
            authority_scope=dict(
                reservation["authority_scope"], authorization_binding_digest=binding_digest
            ),
        )
        self.dispatch = direct_resource_dispatch(
            self.reservation, dispatch["protected_resource_dispatch"]
        )

    def append(self, *, dispatch=None, settlement=None, source=None):
        with self.reopen().session() as session, session.transaction():
            return session.events.append(
                event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                source=source or CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                actor_id=self.base["caller_plugin_id"],
                payload=direct_resource_trace(
                    self.base,
                    reservation=self.reservation,
                    dispatch=dispatch,
                    settlement=settlement,
                ),
            )

    def catalog(self, binding_digest, *, rejection=None):
        """Rebuild imported, internally consistent history through public store ports.

        No catalog network execution or fresh OAuth dispatch is authorized here.
        """
        with self.reopen().session() as session, session.transaction() as scope:
            connection, revision = session.connections.get_active_with_event_revision(
                self.connection.connection_id
            )
            value = record_payload("oauth_bearer")
            value.update(
                operation_id=str(uuid4()),
                connection_id=connection.connection_id,
                connection_revision=revision,
                authority_scope=dict(
                    value["authority_scope"],
                    authorization_binding_digest=binding_digest,
                    connection_binding_digest=connection_binding_digest(connection),
                ),
            )
            key = asdict(CatalogOperationRecord(value).grant)
            ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session,
            ).grant_in_current_transaction(
                scope=scope,
                **key,
                authority_scope=value["authority_scope"],
                actor_id="local.node.operator",
            )
            _, value["grant_event_revision"] = (
                session.scoped_permissions.get_current_with_event_revision(**key)
            )
            record = CatalogOperationRecord(value)
            fact = catalog_reservation_fact(record)
            current = replay_catalog_event(None, CATALOG_EVENTS[0], fact)
            facts = [(CATALOG_EVENTS[0], fact)]
            fact = catalog_dispatch_fact(current, dispatched_at_epoch_ms=1_000_001)
            current = replay_catalog_event(current, CATALOG_EVENTS[1], fact)
            facts.append((CATALOG_EVENTS[1], fact))
            if rejection is not None:
                fact = catalog_rejected_fact(current, diagnostic_code=rejection)
                current = replay_catalog_event(current, CATALOG_EVENTS[3], fact)
                facts.append((CATALOG_EVENTS[3], fact))
            for event_type, fact in facts:
                session.events.append(
                    event_type=event_type,
                    source=CATALOG_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload=fact,
                )
            self.assertEqual(
                session.catalog_operations.rebuild(
                    scope=scope, operation_id=record.payload["operation_id"]
                ),
                current,
            )
            return current

    def tool(self, binding_digest):
        """Canonical fixture facts and projections; no live OAuth tool admission."""
        from tests.integration.agents.function_tools.storage.test_journal import (
            SelectedJournalFixture,
        )

        SelectedJournalFixture.arrange_runtime(self)
        with self.reopen().session() as session:
            return ResourceCustodyContract._tool_record(self, binding_digest, session)

    def _tool_record(self, binding_digest, session):
        """Use already committed parents and the fixture's current storage owner."""
        from branespace.kernel.domain.extensions.runtime import MoveState
        from branespace.kernel.domain.substrate.branes import (
            RelationParticipant,
            RelationTargetType,
        )
        from branespace.kernel.domain.tools.agent.authority.approvals import (
            TOOL_APPROVAL_EVENT_SOURCE,
            TOOL_APPROVAL_EVENT_TYPE,
            ToolOperationApproval,
            tool_approval_transition_fact,
        )
        from branespace.kernel.domain.tools.agent.execution.operations import (
            TOOL_INVOCATION_DISPATCH_EVENT,
            TOOL_INVOCATION_EVENT_SOURCE,
            TOOL_INVOCATION_MOVE_TYPE,
            TOOL_INVOCATION_RELATION_TYPE,
            TOOL_INVOCATION_RESERVATION_SCHEMA_ID,
            TOOL_INVOCATION_RESERVED_EVENT,
            ToolInvocationReservation,
            tool_invocation_dispatch_fact,
            tool_invocation_move_metadata,
        )
        from branespace.kernel.services.extensions.runtime.service import RuntimeService
        from tests.contract.tools.agent.test_binding_authority import remote_binding_payload
        from tests.contract.tools.agent.test_invocation_records import reservation_payload
        from tests.contract.tools.agent.test_run_approvals import NOW

        binding = dict(
            remote_binding_payload("oauth_bearer"), authorization_binding_digest=binding_digest
        )
        raw = reservation_payload(
            remote=True, authentication="oauth_bearer", binding_payload=binding
        )
        prepared = ToolOperationApproval(
            dict(raw["approved_record"])
            | self.parents
            | {
                "approval_id": str(uuid4()),
                "challenge_id": str(uuid4()),
                "proposal_id": str(uuid4()),
                "state": "prepared",
                "revision": 1,
                "presenter_decision_proof_digest": None,
            }
        )
        approved = prepared.transition(
            "approved", expected_revision=1, now=NOW, presenter_decision_proof_digest=DIGEST
        )
        consumed = approved.transition("consumed", expected_revision=2, now=NOW)
        runtime = RuntimeService(
            runtime=session.runtime, events=session.events, transactions=session
        )
        identity = str(uuid4())
        with session.transaction() as scope:
            previous = None
            for record in (prepared, approved):
                session.events.append(
                    event_type=TOOL_APPROVAL_EVENT_TYPE,
                    source=TOOL_APPROVAL_EVENT_SOURCE,
                    actor_id=record.actor_id,
                    payload=tool_approval_transition_fact(
                        previous,
                        record,
                        transitioned_at=record.payload["issued_at"] if previous is None else NOW,
                    ),
                )
                previous = record
            session.tool_approvals.rebuild_projection(
                scope=scope, approval_id=prepared.payload["approval_id"]
            )
            move = runtime.create_move_in_current_transaction(
                scope=scope,
                run_id=self.parents["run_id"],
                move_type=TOOL_INVOCATION_MOVE_TYPE,
                payload=tool_invocation_move_metadata(invocation_id=identity, approval=approved),
                actor_id=approved.actor_id,
            )
            runtime.transition_move_in_current_transaction(
                scope=scope, move_id=move.id, state=MoveState.RUNNING, actor_id=approved.actor_id
            )
            reservation = ToolInvocationReservation(
                raw
                | {
                    "invocation_id": identity,
                    "move_id": move.id,
                    "approved_record": approved.payload,
                }
            )
            event = session.events.append(
                event_type=TOOL_INVOCATION_RESERVED_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=approved.actor_id,
                payload=reservation.reserved_fact(),
            )
            session.branes.create_brane(
                brane_id=identity,
                brane_type=TOOL_INVOCATION_RESERVATION_SCHEMA_ID,
                source_event_id=event.id,
            )
            session.relations.create_relation(
                relation_id=identity,
                relation_type=TOOL_INVOCATION_RELATION_TYPE,
                source_event_id=event.id,
                participants=tuple(
                    RelationParticipant(role, kind, target, position)
                    for position, (role, kind, target) in enumerate(
                        (
                            ("invocation", RelationTargetType.BRANE, identity),
                            ("tool_move", RelationTargetType.MOVE, move.id),
                            (
                                "source_model_move",
                                RelationTargetType.MOVE,
                                self.parents["source_model_move_id"],
                            ),
                            ("run", RelationTargetType.RUN, self.parents["run_id"]),
                            (
                                "operation_approval",
                                RelationTargetType.BRANE,
                                approved.payload["approval_id"],
                            ),
                            ("reservation_event", RelationTargetType.EVENT, event.id),
                        ),
                        1,
                    )
                ),
            )
            session.events.append(
                event_type=TOOL_APPROVAL_EVENT_TYPE,
                source=TOOL_APPROVAL_EVENT_SOURCE,
                actor_id=consumed.actor_id,
                payload=tool_approval_transition_fact(approved, consumed, transitioned_at=NOW),
            )
            session.tool_approvals.rebuild_projection(
                scope=scope, approval_id=prepared.payload["approval_id"]
            )
            fact = tool_invocation_dispatch_fact(
                reservation,
                dispatched_at=NOW,
            )
            session.events.append(
                event_type=TOOL_INVOCATION_DISPATCH_EVENT,
                source=TOOL_INVOCATION_EVENT_SOURCE,
                actor_id=approved.actor_id,
                payload=fact,
            )
        with session.read_snapshot():
            current = session.tool_invocations.get(identity)
            self.assertEqual(current.reservation, reservation)
            self.assertEqual(current.dispatch, fact)
            return current

    def tool_receipt(self, current, *, rejection=False, source=None, actor="local.node.operator"):
        from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
            TOOL_CUSTODY_CLOSED_EVENT,
            tool_custody_closure_receipt,
        )
        from branespace.kernel.domain.tools.remote.recipient_acceptance import (
            RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
            RECIPIENT_ACCEPTANCE_EVENTS,
        )
        from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.resource_use import (
            recipient_rejection_receipt,
        )

        payload = (
            recipient_rejection_receipt(current)
            if rejection
            else tool_custody_closure_receipt(current, closure_method="provider_call_ended")
        )
        with self.reopen().session() as session, session.transaction():
            return session.events.append(
                event_type=RECIPIENT_ACCEPTANCE_EVENTS[1]
                if rejection
                else TOOL_CUSTODY_CLOSED_EVENT,
                source=source or RECIPIENT_ACCEPTANCE_EVENT_SOURCE,
                actor_id=actor,
                payload=payload,
            )

    def test_tool_dispatch_keeps_custody_until_exact_host_closure(self):
        with self.ready() as (before, vault):
            current = self.tool(before.pointer["binding_digest"])
            self.assert_pending(vault, dict(vault.values))
            self.tool_receipt(current)
            self.assertEqual(self.disconnect().lifecycle.state, "disconnected")
            self.assertEqual(vault.values, {})
            with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                self.assertIsNone(
                    reader.tool_invocations.get(
                        current.reservation.payload["invocation_id"]
                    ).settlement
                )

    def idle(self, binding_digest, *, replacement=False):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.custody_guard(
                session._connection, session.transactions, binding_digest, replacement=replacement
            )

    def test_reflected_tool_requires_explicit_replacement_without_settling_outcome(self):
        with self.ready() as (before, vault):
            current = self.tool(before.pointer["binding_digest"])
            self.tool_receipt(current, rejection=True)
            self.tool_receipt(current)
            with self.assertRaises(OAuthResourceUseUnavailable):
                self.idle(before.pointer["binding_digest"])
            self.idle(before.pointer["binding_digest"], replacement=True)
            self.assertEqual(self.disconnect().lifecycle.state, "disconnected")
            self.assertEqual(vault.values, {})
            with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
                self.assertIsNone(
                    reader.tool_invocations.get(
                        current.reservation.payload["invocation_id"]
                    ).settlement
                )

    def corrupt_resource_fact(self, append, **values):
        # Ordinary append now rejects invalid custody atomically. Deliberately
        # bypass only the derived writer to retain the adversarial stored-
        # history case: the current reader must reject the unmatched frontier.
        with self.assertRaises(OAuthResourceUseUnavailable):
            append(**values)
        with self.reopen().session(readonly=True) as session:
            module = import_module(type(session.events).__module__)
        with patch.object(module, "project_resource_event", return_value=None):
            append(**values)

    def test_duplicate_host_closure_preserves_custody(self):
        with self.ready() as (before, vault):
            current = self.tool(before.pointer["binding_digest"])
            self.tool_receipt(current)
            self.corrupt_resource_fact(self.tool_receipt, current=current)
            self.assert_pending(vault, dict(vault.values))

    def test_untrusted_host_closure_preserves_custody(self):
        with self.ready() as (before, vault):
            current = self.tool(before.pointer["binding_digest"])
            self.corrupt_resource_fact(
                self.tool_receipt, current=current, source="untrusted.fixture"
            )
            self.assert_pending(vault, dict(vault.values))

    def test_completed_direct_history_allows_disconnect_and_custody_deletion(self):
        with self.ready() as (before, vault):
            self.resource(before.pointer["binding_digest"])
            self.append()
            self.append(dispatch=self.dispatch)
            self.append(
                dispatch=self.dispatch,
                settlement={
                    "state": "succeeded",
                    "diagnostic_code": None,
                    "response_admission_digest": DIGEST,
                },
            )
            completed = self.disconnect()
            self.assertEqual(completed.lifecycle.state, "disconnected")
            self.assertFalse(completed.disconnect_requested)
            self.assertEqual(vault.values, {})

    def assert_pending(self, vault, expected_values):
        pending = self.disconnect()
        self.assertTrue(pending.disconnect_requested)
        self.assertEqual(pending.lifecycle.state, "ready")
        self.assertIsNotNone(pending.pointer)
        self.assertIsNone(pending.disconnects[-1].retirement)
        self.assertEqual(vault.values, expected_values)
        return pending

    def test_active_direct_work_blocks_cleanup_until_its_known_settlement(self):
        with self.ready() as (before, vault):
            self.resource(before.pointer["binding_digest"])
            self.append()
            self.append(dispatch=self.dispatch)
            pending = self.assert_pending(vault, dict(vault.values))
            self.append(
                dispatch=self.dispatch,
                settlement={
                    "state": "succeeded",
                    "diagnostic_code": None,
                    "response_admission_digest": DIGEST,
                },
            )
            completed = self.disconnect()
            self.assertEqual(completed.lifecycle.state, "disconnected")
            self.assertEqual(completed.disconnects[-1].request, pending.disconnects[-1].request)
            self.assertEqual(vault.values, {})

    def test_unknown_direct_outcome_stays_held_after_deadline_and_reopen(self):
        with self.ready() as (before, vault):
            self.resource(before.pointer["binding_digest"])
            self.append()
            self.append(dispatch=self.dispatch)
            self.append(
                dispatch=self.dispatch,
                settlement={
                    "state": "outcome_unknown",
                    "diagnostic_code": None,
                    "response_admission_digest": None,
                },
            )
            expected = dict(vault.values)
            pending = self.assert_pending(vault, expected)
            with patch(
                "time.time_ns",
                return_value=(self.reservation["deadline_epoch_ms"] + 600_000) * 1_000_000,
            ):
                self.assertEqual(self.assert_pending(vault, expected), pending)

    def test_reservation_without_dispatch_has_no_released_credential_custody(self):
        with self.ready() as (before, vault):
            self.resource(before.pointer["binding_digest"])
            self.append()
            self.assertEqual(self.disconnect().lifecycle.state, "disconnected")
            self.assertEqual(vault.values, {})

    def test_foreign_binding_custody_does_not_block_this_authorization(self):
        with self.ready() as (before, vault):
            self.assertNotEqual(before.pointer["binding_digest"], DIGEST)
            self.resource(DIGEST)
            self.append()
            self.append(dispatch=self.dispatch)
            self.assertEqual(self.disconnect().lifecycle.state, "disconnected")
            self.assertEqual(vault.values, {})

    def test_direct_dispatch_without_reservation_cannot_be_mistaken_for_idle(self):
        with self.ready() as (before, vault):
            self.resource(before.pointer["binding_digest"])
            self.corrupt_resource_fact(self.append, dispatch=self.dispatch)
            self.assert_pending(vault, dict(vault.values))

    def test_duplicate_direct_terminal_prefix_preserves_custody(self):
        with self.ready() as (before, vault):
            self.resource(before.pointer["binding_digest"])
            self.append()
            self.append(dispatch=self.dispatch)
            terminal = {
                "state": "succeeded",
                "diagnostic_code": None,
                "response_admission_digest": DIGEST,
            }
            self.append(dispatch=self.dispatch, settlement=terminal)
            self.corrupt_resource_fact(self.append, dispatch=self.dispatch, settlement=terminal)
            self.assert_pending(vault, dict(vault.values))

    def test_ended_catalog_custody_allows_disconnect(self):
        with self.ready() as (before, vault):
            self.catalog(before.pointer["binding_digest"], rejection="provider_unavailable")
            self.assertEqual(self.disconnect().lifecycle.state, "disconnected")
            self.assertEqual(vault.values, {})

    def test_dispatched_catalog_keeps_custody(self):
        with self.ready() as (before, vault):
            self.catalog(before.pointer["binding_digest"])
            self.assert_pending(vault, dict(vault.values))

    def test_reflected_catalog_requires_explicit_replacement(self):
        with self.ready() as (before, vault):
            self.catalog(
                before.pointer["binding_digest"], rejection="credential_reflection_blocked"
            )
            with self.assertRaises(OAuthResourceUseUnavailable):
                self.idle(before.pointer["binding_digest"])
            self.idle(before.pointer["binding_digest"], replacement=True)
            self.assertEqual(self.disconnect().lifecycle.state, "disconnected")
            self.assertEqual(vault.values, {})


class SQLiteResourceCustodyTests(ResourceCustodyContract, unittest.TestCase):
    from branespace.data_layer.sqlite.governance.authorizations.resource_use import (
        require_no_active_resource_uses,
    )

    custody_guard = staticmethod(require_no_active_resource_uses)

    setUp = SelectionFixture.sqlite_setup
    reopen = storage.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLResourceCustodyTests(ResourceCustodyContract, unittest.TestCase):
    from branespace.data_layer.postgresql.tools.authorization_resources import (
        require_resources_idle,
    )

    custody_guard = staticmethod(require_resources_idle)

    setUp = SelectionFixture.postgres_setup
    reopen = storage.PostgreSQLConversationStorageTests.reopen

    def test_historical_oauth_tool_does_not_bypass_new_admission_checks(self):
        from branespace.kernel.ports.tools.approvals import ToolApprovalPersistenceError
        from branespace.kernel.ports.tools.invocations import ToolInvocationPersistenceError

        with self.ready() as (before, _):
            current = self.tool(before.pointer["binding_digest"])
            with self.reopen().session() as session, session.transaction() as scope:
                history = session.events.list_events()
                with self.assertRaisesRegex(
                    ToolApprovalPersistenceError, "approval_initial_state_invalid"
                ):
                    session.tool_approvals.create_prepared(
                        scope=scope, approval=current.reservation.approval
                    )
                with self.assertRaisesRegex(
                    ToolInvocationPersistenceError, "tool_invocation_persistence_unavailable"
                ):
                    session.tool_invocations.create_reserved(
                        scope=scope, reservation=current.reservation
                    )
                self.assertEqual(session.events.list_events(), history)
                self.assertEqual(
                    session.tool_invocations.get(current.reservation.payload["invocation_id"]),
                    current,
                )
