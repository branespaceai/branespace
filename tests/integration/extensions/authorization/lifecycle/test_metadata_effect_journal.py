"""Activated metadata route, canonical one-use dispatch, and restart fault evidence.

Source/issuer/presenter admission is an explicit trusted fixture participant;
these tests do not claim that the Connect presenter/coordinator is implemented.
"""

from __future__ import annotations

import json
import sqlite3
import unittest
from contextlib import closing, contextmanager
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.oauth import metadata_http
from branespace.app.services.governance.authorizations.ceremony import (
    metadata_admission as admission_module,
)
from branespace.app.services.governance.authorizations.ceremony.metadata_admission import (
    OAuthMetadataEffectAdmission,
)
from branespace.app.services.governance.authorizations.custody.metadata import OAuthMetadataCustody
from branespace.data_layer.common.authorization_journal.ceremony.commands.metadata_effects import (
    AuthorizationMetadataEffectStore,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.governance.authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.connections.oauth._discovery.issuer_candidates import (
    OAuthAuthorizationServerCandidates,
    metadata_document_result_digest,
)
from branespace.kernel.services.connections.oauth._discovery.metadata_effects import (
    OAuthMetadataEffect,
    metadata_operation_seal,
    metadata_source_digest,
)
from branespace.kernel.services.connections.oauth._journals.effect_events import (
    EFFECT_DISPATCHED_EVENT,
    EFFECT_RESERVED_EVENT,
    effect_event,
    trace_record,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAuthMetadataDiscoveryApproval,
)
from tests.contract.authorization.ceremonies.test_ceremony_records import DIGEST, EPOCH, uid
from tests.contract.authorization.ceremonies.test_issuer_candidates import (
    ISSUER,
    candidate_review,
    resource_document,
)
from tests.contract.authorization.ceremonies.test_metadata_effect_records import SOURCES
from tests.integration.extensions.authorization.discovery import (
    test_metadata_provider as provider_fixture,
)
from tests.support.extensions.mcp_gateway import public_dns
from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket
from tests.unit.connections.test_oauth_metadata_http import response as http_response

from . import test_ceremony_journal as ceremony_fixture


class MetadataEffectJournalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ceremony_fixture.CeremonyJournalTests.setUpClass.__func__(cls)
        provider_fixture.OAuthMetadataProviderTests.setUpClass.__func__(cls)

    make_store = ceremony_fixture.CeremonyJournalTests.make_store
    prepare = ceremony_fixture.CeremonyJournalTests.prepare
    decide = ceremony_fixture.CeremonyJournalTests.decide
    consume = ceremony_fixture.CeremonyJournalTests.consume
    cancel = ceremony_fixture.CeremonyJournalTests.cancel
    count = ceremony_fixture.CeremonyJournalTests.count

    def setUp(self):
        ceremony_fixture.CeremonyJournalTests.setUp(self)
        value = to_json_compatible(self.approval.payload)
        value["parents"] |= {
            r + "_candidate_digest": metadata_source_digest(r, u) for r, u in SOURCES.items()
        }
        value["parents"]["network_policy_digest"] = metadata_http.PUBLIC_METADATA_POLICY_DIGEST
        self.approval = OAuthMetadataDiscoveryApproval(candidate_review(value))
        self.prepare()
        current = self.consume(self.decide().approvals[0])
        self.op, self.review, self.lease = (
            current.operations[0],
            current.approvals[0],
            current.lease,
        )
        self.effect_calls, self.validated = [], {}
        self.effect_failure = None
        self.candidates = None
        self.resource_document = resource_document()
        self.admission = OAuthMetadataEffectAdmission(
            self.runtime, require_parents_current=self.require_effect
        )
        self.effects = AuthorizationMetadataEffectStore(
            self.store,
            require_effect_current=self.admission.require_current,
            require_result=self.require_result,
        )

    def require_effect(self, invocation, operation, approval, lease, scope):
        self.transactions.require_active_for_connection(scope, connection=self.database)
        self.assertEqual((operation, approval, lease), (self.op, self.review, self.lease))
        self.effect_calls.append(invocation.digest)
        if self.effect_failure is not None:
            self.effect_failure()

    def require_result(self, invocation, trace, scope):
        self.transactions.require_active_for_connection(scope, connection=self.database)
        if self.validated.get(invocation.digest) != trace["private_result_commitment_digest"]:
            raise ValueError("synthetic_result_not_validated")

    def invocation(self, role="protected_resource"):
        return self.admission.prepare(
            operation=self.op,
            approval=self.review,
            metadata_role=role,
            source_uri=SOURCES[role],
            candidates=self.candidates if role == "authorization_server" else None,
        )

    def reserve(self, invocation=None):
        invocation = invocation or self.invocation()
        with self.transactions.transaction() as scope:
            return self.effects.reserve(
                scope=scope,
                invocation=invocation,
                candidates=self.candidates
                if invocation.payload["authority_scope"]["metadata_role"] == "authorization_server"
                else None,
            )

    def dispatch(self, reserved):
        with self.transactions.transaction() as scope:
            return self.effects.dispatch(scope=scope, expected=reserved)

    def finish(self, current, *, success=True):
        result = DIGEST if success else None
        if (
            success
            and current.record.payload["authority_scope"]["metadata_role"] == "protected_resource"
        ):
            result = metadata_document_result_digest(
                current.record.request.digest, self.resource_document
            )
        if success:
            self.validated[current.record.digest] = result
        trace = trace_record(
            current,
            result_commitment_digest=result,
            diagnostic_code=None if success else "metadata_provider_failed",
        )
        with self.transactions.transaction() as scope:
            finished = self.effects.trace(scope=scope, expected=current, trace=trace)
        if (
            success
            and current.record.payload["authority_scope"]["metadata_role"] == "protected_resource"
        ):
            self.candidates = OAuthAuthorizationServerCandidates.from_parents(
                operation=self.op,
                approval=self.review,
                first_effect=current.record,
                trace=finished.trace,
                document=self.resource_document,
                registered_issuer=ISSUER,
            )
        return finished

    def test_two_read_budget_survives_restart_and_cannot_retry_with_new_uuid_or_nonce(self):
        with self.assertRaises(admission_module.OAuthMetadataEffectAdmissionUnavailable):
            self.reserve(self.invocation("authorization_server"))
        first = self.reserve()
        with self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)):
            self.reserve()
        with self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)):
            self.reserve(first.record)
        dispatched = self.dispatch(first)
        with self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)):
            self.dispatch(first)
        terminal = self.finish(dispatched)
        second = self.reserve(self.invocation("authorization_server"))
        self.finish(self.dispatch(second))
        with closing(connect_existing_database(self.path)) as db:
            reopened = self.make_store(db, SQLiteUnitOfWork(db))
            history = reopened.get_authorization(uid(2))
        self.assertEqual(len(history.effects), 2)
        self.assertEqual(history.effects[0], terminal)
        self.assertEqual(history.effects[1].candidates, self.candidates)
        self.assertTrue(
            all(e.state.stage == "traced" and e.state.dispatched for e in history.effects)
        )
        self.assertEqual(history.operations[0].state.stage, "discovering")
        self.assertEqual(history.lifecycle.state, "authorizing")
        with self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)):
            self.reserve(self.invocation("authorization_server"))

    def test_failed_read_cannot_advance_or_retry_and_cleanup_preserves_its_trace(self):
        first = self.reserve()
        terminal = self.finish(self.dispatch(first), success=False)
        for role in SOURCES:
            with self.assertRaises(
                (
                    AuthorizationCeremonyConflict,
                    AuthorizationCeremonyUnavailable,
                    admission_module.OAuthMetadataEffectAdmissionUnavailable,
                )
            ):
                self.reserve(self.invocation(role))
        cleaned = self.cancel(self.op)
        self.assertEqual(cleaned.effects, (terminal,))
        self.assertIsNone(cleaned.lease.operation_id)
        self.assertEqual(cleaned.operations[0].state.outcome, "no_effect")

    def test_second_reservation_rejects_missing_or_substituted_first_trace_before_live_admission(
        self,
    ):
        self.finish(self.dispatch(self.reserve()))
        invocation = self.invocation("authorization_server")
        before = self.count(), list(self.effect_calls)
        with (
            self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)),
            self.transactions.transaction() as scope,
        ):
            self.effects.reserve(scope=scope, invocation=invocation)
        for field in (
            "metadata_trace_digest",
            "adapter_currentness_digest",
            "metadata_invocation_digest",
        ):
            changed = OAuthAuthorizationServerCandidates(
                to_json_compatible(self.candidates.payload) | {field: "sha256:" + "7" * 64}
            )
            proposed = self.admission.prepare(
                operation=self.op,
                approval=self.review,
                metadata_role="authorization_server",
                source_uri=SOURCES["authorization_server"],
                candidates=changed,
            )
            with (
                self.subTest(field=field),
                self.assertRaises(
                    (AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)
                ),
                self.transactions.transaction() as scope,
            ):
                self.effects.reserve(scope=scope, invocation=proposed, candidates=changed)
        self.assertEqual((self.count(), self.effect_calls), before)
        self.assertEqual(len(self.store.get_authorization(uid(2)).effects), 1)

    def test_replay_rejects_rehashed_candidate_event_whose_trace_parent_was_substituted(self):
        self.finish(self.dispatch(self.reserve()))
        changed = OAuthAuthorizationServerCandidates(
            to_json_compatible(self.candidates.payload)
            | {"metadata_trace_digest": "sha256:" + "7" * 64}
        )
        proposed = self.admission.prepare(
            operation=self.op,
            approval=self.review,
            metadata_role="authorization_server",
            source_uri=SOURCES["authorization_server"],
            candidates=changed,
        )
        kind, payload = effect_event(proposed, candidates=changed)
        with self.transactions.transaction():
            self.events.append(
                event_type=kind,
                source="kernel.connection_authorizations.oauth",
                actor_id="local.node.operator",
                payload=payload,
            )
        with closing(connect_existing_database(self.path)) as db:
            reopened = self.make_store(db, SQLiteUnitOfWork(db))
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                reopened.get_authorization(uid(2))

    def test_explicit_cleanup_interrupts_untraced_read_without_erasing_possible_dispatch(self):
        first = self.reserve()
        self.dispatch(first)
        self.clock.return_value = (EPOCH + 200000) * 1_000_000
        cleaned = self.cancel(self.op, "interrupted_before_exchange")
        trace = cleaned.effects[0].trace
        self.assertEqual(
            (trace["terminal_state"], trace["diagnostic_code"], trace["dispatch_classification"]),
            ("failed", "interrupted", "possibly_dispatched"),
        )
        self.assertIsNone(cleaned.lease.operation_id)
        with self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)):
            self.dispatch(first)

    def test_currentness_deadline_and_result_participants_cannot_be_boolean_shortcuts(self):
        first = self.reserve()
        count = self.count()
        self.effect_failure = lambda: setattr(
            self.clock, "return_value", (EPOCH + 60001) * 1_000_000
        )
        with self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)):
            self.dispatch(first)
        self.assertEqual(self.count(), count)
        self.effect_failure = None
        self.clock.return_value = EPOCH * 1_000_000
        dispatched = self.dispatch(first)
        trace = trace_record(dispatched, result_commitment_digest=DIGEST)
        with (
            self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)),
            self.transactions.transaction() as scope,
        ):
            self.effects.trace(scope=scope, expected=dispatched, trace=trace)
        self.assertEqual(
            self.effects.get(authorization_id=uid(2), effect_id=first.record.payload["effect_id"]),
            dispatched,
        )
        denied = AuthorizationMetadataEffectStore(
            self.store, require_effect_current=lambda *_: True, require_result=lambda *_: None
        )
        with (
            self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)),
            self.transactions.transaction() as scope,
        ):
            denied.trace(scope=scope, expected=dispatched, trace=trace)
        self.finish(dispatched)

    def test_foreign_scope_and_runtime_handler_drift_reject_before_dispatch(self):
        first = self.reserve()
        with closing(connect_existing_database(self.path)) as db:
            other = SQLiteUnitOfWork(db)
            with other.transaction() as scope, self.assertRaises(TransactionScopeError):
                self.effects.dispatch(scope=scope, expected=first)
        handler = self.runtime.provider_handlers[0]
        original = handler.handler
        try:
            object.__setattr__(handler, "handler", lambda *_: {})
            with self.assertRaises(
                (AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)
            ):
                self.dispatch(first)
        finally:
            object.__setattr__(handler, "handler", original)
        self.assertEqual(
            self.effects.get(authorization_id=uid(2), effect_id=first.record.payload["effect_id"]),
            first,
        )

    def test_first_review_and_read_must_match_the_actual_current_network_policy(self):
        value = to_json_compatible(self.review.payload)
        value["parents"]["network_policy_digest"] = DIGEST
        with self.assertRaises(admission_module.OAuthMetadataEffectAdmissionUnavailable):
            self.admission.prepare(
                operation=self.op,
                approval=OAuthMetadataDiscoveryApproval(value),
                metadata_role="protected_resource",
                source_uri=SOURCES["protected_resource"],
            )
        first = self.reserve()
        count, calls = self.count(), list(self.effect_calls)
        with (
            patch.object(admission_module, "PUBLIC_METADATA_POLICY_DIGEST", DIGEST),
            self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)),
        ):
            self.dispatch(first)
        self.assertEqual((self.count(), self.effect_calls), (count, calls))
        self.assertEqual(
            self.effects.get(authorization_id=uid(2), effect_id=first.record.payload["effect_id"]),
            first,
        )

    def test_lost_dispatch_and_trace_acknowledgements_never_reenter_effect(self):
        @contextmanager
        def lose_commit():
            # A connection subclass cannot supply the writer's native mutation witness.
            with closing(connect_existing_database(self.path)) as db:
                tx = SQLiteUnitOfWork(db)
                execute = tx._execute_owned_transaction
                lost = []

                def lose_acknowledgement(statement):
                    result = execute(statement)
                    if statement == "COMMIT":
                        lost.append(statement)
                        raise sqlite3.OperationalError("synthetic_lost_commit_acknowledgement")
                    return result

                admission = OAuthMetadataEffectAdmission(
                    self.runtime,
                    require_parents_current=lambda *args: tx.require_active_for_connection(
                        args[-1], connection=db
                    ),
                )
                effects = AuthorizationMetadataEffectStore(
                    self.make_store(db, tx),
                    require_effect_current=admission.require_current,
                    require_result=lambda *_: None,
                )
                with (
                    patch.object(tx, "_execute_owned_transaction", lose_acknowledgement),
                    self.assertRaises(TransactionCommitOutcomeUnknownError),
                    tx.transaction() as scope,
                ):
                    yield effects, scope
                self.assertEqual(lost, ["COMMIT"])

        first = self.reserve()
        with lose_commit() as (effects, scope):
            effects.dispatch(scope=scope, expected=first)
        dispatched = self.effects.get(
            authorization_id=uid(2), effect_id=first.record.payload["effect_id"]
        )
        self.assertEqual(dispatched.state.stage, "dispatched")
        with self.assertRaises((AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)):
            self.dispatch(first)
        trace = trace_record(dispatched, diagnostic_code="interrupted")
        with lose_commit() as (effects, scope):
            effects.trace(scope=scope, expected=dispatched, trace=trace)
        count, calls = self.count(), list(self.effect_calls)
        with self.transactions.transaction() as scope:
            terminal = self.effects.trace(scope=scope, expected=dispatched, trace=trace)
        self.assertEqual(terminal.trace, trace)
        self.assertEqual(self.count(), count)
        self.assertEqual(self.effect_calls, calls)

    def test_partial_reservation_failure_rolls_back_even_if_outer_writer_catches(self):
        invocation = self.invocation()
        count = self.count()
        with self.transactions.transaction() as scope:
            with (
                patch.object(
                    self.store._graph._relations,
                    "create_relation",
                    side_effect=ValueError("synthetic_graph_failure"),
                ) as fail_relation,
                self.assertRaises(
                    (AuthorizationCeremonyConflict, AuthorizationCeremonyUnavailable)
                ),
            ):
                self.effects.reserve(scope=scope, invocation=invocation)
            fail_relation.assert_called_once()
            self.assertEqual(self.count(), count)
        self.assertEqual(self.store.get_authorization(uid(2)).effects, ())

    def test_effect_graph_rebuild_preserves_identity_and_replay_rejects_injected_duplicate_role(
        self,
    ):
        first = self.reserve()
        with self.transactions.transaction() as scope:
            self.database.execute(
                "DELETE FROM relation_adjacency WHERE anchor_target_id = ? OR peer_target_id = ?",
                (first.record.payload["effect_id"], first.record.payload["effect_id"]),
            )
            with self.assertRaises(AuthorizationCeremonyUnavailable):
                self.store.get_authorization(uid(2))
            repaired = self.store.rebuild(scope=scope, authorization_id=uid(2))
        self.assertEqual(repaired.effects, (first,))
        forged = to_json_compatible(first.record.payload) | {
            "effect_id": str(uuid4()),
            "nonce": "c" * 64,
        }
        forged["operation_seal_digest"] = metadata_operation_seal(forged)
        kind, payload = effect_event(OAuthMetadataEffect(forged))
        self.assertEqual(kind, EFFECT_RESERVED_EVENT)
        with self.transactions.transaction():
            self.events.append(
                event_type=kind,
                source="kernel.connection_authorizations.oauth",
                actor_id="local.node.operator",
                payload=payload,
            )
        with self.assertRaises(AuthorizationCeremonyUnavailable):
            self.store.get_authorization(uid(2))

    def test_activated_handler_and_sealed_http_require_acknowledged_canonical_dispatch(self):
        first = self.reserve()
        invocation, request = first.record, first.record.request
        source = SOURCES["protected_resource"]
        acknowledged = []

        def require_current(*, dispatched=False):
            with self.transactions.transaction() as scope:
                current = self.store.get_authorization(uid(2))
                observed = next(e for e in current.effects if e.record == invocation)
                self.assertIn(
                    observed.state.stage,
                    ("dispatched",) if dispatched else ("reserved", "dispatched"),
                )
                self.admission.require_current(
                    invocation, current.operations[0], current.approvals[0], current.lease, scope
                )

        def authorized(sent, uri):
            self.assertEqual((sent, uri), (request, source))
            self.assertEqual(
                metadata_source_digest("protected_resource", uri),
                invocation.payload["authority_scope"]["source_uri_digest"],
            )
            require_current(dispatched=True)

        def marked(commitment):
            self.assertEqual(commitment, request.digest)
            self.dispatch(first)  # Returns only after the enclosing SQLite commit.
            acknowledged.append(True)

        transport = metadata_http.OAuthMetadataHttpTransport(
            request=request,
            source_uri=source,
            resolver=metadata_http.OAuthPublicDnsResolver(),
            require_authorized_dispatch=authorized,
        )
        custody = OAuthMetadataCustody(
            request=request,
            metadata_role="protected_resource",
            source_uri=source,
            require_current=require_current,
            mark_dispatch=marked,
            read_metadata=transport.get_once,
        )
        self.addCleanup(custody.close)
        body = json.dumps(
            {
                "resource": "https://resource.example/workspace",
                "authorization_servers": ["https://issuer.example/"],
                "ignored_extension": "private_fixture_marker",
            }
        ).encode()
        connection = FakeTlsSocket(http_response(body), chunk_size=11)

        def resolved(*args, **kwargs):
            # Resolution runs in a worker; the host callback already checked the
            # canonical fact without sharing its SQLite connection across threads.
            self.assertEqual(acknowledged, [True])
            return public_dns(*args, **kwargs)

        with (
            patch.object(metadata_http.socket, "getaddrinfo", side_effect=resolved),
            patch.object(transport, "_open_connection", return_value=connection),
        ):
            public = self.read_metadata(request, custody.context)
            document = custody.finish(public)
        self.assertEqual(
            document.payload["public_document"]["resource"], "https://resource.example/workspace"
        )
        self.assertEqual(len(connection.sent), 1)
        self.assertNotIn(b"Authorization:", connection.sent[0])
        self.assertTrue(connection.closed)
        self.assertTrue(custody.dispatch_acknowledged)
        current = self.effects.get(
            authorization_id=uid(2), effect_id=invocation.payload["effect_id"]
        )
        commitment = public["private_result_commitment_digest"]
        self.validated[invocation.digest] = commitment
        with self.transactions.transaction() as scope:
            terminal = self.effects.trace(
                scope=scope,
                expected=current,
                trace=trace_record(current, result_commitment_digest=commitment),
            )
        self.assertEqual(terminal.trace["terminal_state"], "succeeded")
        rows = self.database.execute(
            "SELECT payload_json FROM events WHERE event_type LIKE 'kernel.connection_authorization.oauth.effect.%'"
        ).fetchall()
        serialized = "".join(row[0] for row in rows)
        self.assertNotIn("private_fixture_marker", serialized)
        self.assertNotIn("authorization_servers", serialized)
        self.assertNotIn(source, serialized)
        self.assertEqual(len(rows), 3)
        self.assertEqual(
            self.database.execute(
                "SELECT count(*) FROM events WHERE event_type = ?", (EFFECT_DISPATCHED_EVENT,)
            ).fetchone()[0],
            1,
        )
