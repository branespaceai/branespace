"""Fixed metadata custody against real selected stores; API login is upstream."""

import os
import time
import unittest
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    get_private_conversation_in_transaction,
)
from branespace.app.services.governance.identity.managed import registry_for_session
from branespace.data_layer.common.agent_custody.managed import inspection
from branespace.data_layer.common.agent_custody.managed.namespace import ManagedNamespaceAcquisition
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.governance.managed_identity import (
    ExternalIdentityKey,
    ManagedIdentityDenied,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.governance.managed_access import ManagedEndpointError
from branespace.kernel.ports.governance.managed_identity import (
    ManagedConversationInspectionRequest,
    ManagedHumanSelectors,
)
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.runs.lifecycle import test_managed_turn_admission as fixture


class ManagedMetadataInspectionContract:
    setUp = fixture.ManagedTurnAdmissionContract.setUp

    def request(self, kind="get", *, key=None):
        with self.provider.session() as session:
            history = session.history.current()
        now = int(time.time())
        return ManagedConversationInspectionRequest(
            history,
            self.handle.stamp,
            ManagedHumanSelectors(key or self.key, now - 1, now + 300),
            kind,
            self.conversation if kind == "get" else None,
        )

    def inspect(self, request):
        return self.provider.inspect_managed_conversations(request, namespace=self.handle)

    def test_managed_entry_retains_generic_queue_writer_and_uncertain_cleanup(self):
        from branespace.kernel.domain.agents.sessions.managed_input_content import (
            ManagedInputCommand,
        )
        from branespace.kernel.domain.agents.sessions.managed_pending_inputs import (
            ManagedPendingInputCapture,
        )
        from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInput
        from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
        from branespace.kernel.domain.substrate.objects import ObjectId
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError

        request = self.request()
        command = ManagedInputCommand(
            self.preset.preset_id, self.preset.revision, ("Queued fixture",)
        )
        record = PendingInput(
            str(uuid4()),
            self.conversation,
            "queue",
            1,
            "pending",
            1,
            ObjectId.from_bytes(canonical_json_bytes(command.payload())).value,
            "b" * 64,
        )
        capture = ManagedPendingInputCapture(
            record.input_id,
            self.conversation,
            self.authority,
            self.node.node_id,
            self.node.enrollment_event_id,
        )
        with self.provider.managed_conversation_entry(request, namespace=self.handle) as (
            session,
            scope,
            facts,
        ):
            self.assertIsNone(session.transactions._storage_phase)
            self.assertEqual(facts.records[0].conversation_id, self.conversation)
            fact = session.pending_inputs.create(record, capture, command=command, scope=scope)
            self.assertEqual(
                session.pending_inputs.get(self.conversation, record.input_id, scope=scope), fact
            )
        with self.provider.session() as session, session.transactions.transaction() as scope:
            self.assertEqual(
                session.pending_inputs.get(self.conversation, record.input_id, scope=scope), fact
            )

        original = type(self.provider).session

        @contextmanager
        def unconfirmed(provider, **values):
            with original(provider, **values) as session:
                yield session
            session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with (
            patch.object(type(self.provider), "session", unconfirmed),
            self.assertRaises(TransactionOutcomeUnknownError),
            self.provider.managed_conversation_entry(request, namespace=self.handle) as (
                session,
                scope,
                _,
            ),
        ):
            changed = session.pending_inputs.update(
                record.advance(state="held"), previous=fact, scope=scope
            )
        with self.provider.session() as session, session.transactions.transaction() as scope:
            self.assertEqual(
                session.pending_inputs.get(self.conversation, record.input_id, scope=scope), changed
            )

        admission = type(self.handle)._fixed_admission

        @contextmanager
        def fail_namespace_release(handle, session, acquisition):
            with admission(handle, session, acquisition):
                yield
            raise RuntimeError("synthetic namespace release failure")

        writes = []
        with (
            patch.object(type(self.handle), "_fixed_admission", fail_namespace_release),
            self.assertRaises(TransactionOutcomeUnknownError),
            self.provider.managed_conversation_entry(request, namespace=self.handle) as (
                session,
                scope,
                _,
            ),
        ):
            removed = session.pending_inputs.update(
                changed.record.advance(state="removed"),
                previous=changed,
                scope=scope,
            )
            writes.append(removed)
        self.assertEqual(writes, [removed])
        with self.provider.session() as session, session.transactions.transaction() as scope:
            self.assertEqual(
                session.pending_inputs.get(self.conversation, record.input_id, scope=scope), removed
            )
            history = tuple(
                event
                for event in session.events.list_events()
                if event.payload.get("input_id") == record.input_id
                and event.payload.get("state") == "removed"
            )
        self.assertEqual(len(history), 1)

        @contextmanager
        def fail_release_during_abort(handle, session, acquisition):
            try:
                with admission(handle, session, acquisition):
                    yield
            finally:
                raise RuntimeError("synthetic failed release after abort")

        primary = ValueError("synthetic application body refusal")
        with (
            patch.object(type(self.handle), "_fixed_admission", fail_release_during_abort),
            self.assertRaises(ValueError) as refused,
            self.provider.managed_conversation_entry(request, namespace=self.handle),
        ):
            raise primary
        self.assertIs(refused.exception, primary)

    def test_managed_entry_preserves_acquisition_witness_and_postwait_authority(self):
        from branespace.data_layer.common.agent_custody.managed import entry

        request = self.request()
        original = entry.inspect_metadata

        def mutate(components, session, value, membership):
            records = original(components, session, value, membership)
            session.events.append(
                event_type="synthetic.managed.unowned",
                source="synthetic.test",
                actor_id="synthetic.operator",
                payload={"schema_version": 1},
            )
            return records

        with (
            patch.object(entry, "inspect_metadata", mutate),
            self.assertRaises(TransactionScopeError),
            self.provider.managed_conversation_entry(request, namespace=self.handle),
        ):
            self.fail("Acquisition mutation reached the application.")
        self.assertEqual(self.inspect(request).membership.revision, 1)

        validate = type(self.handle)._fixed_validate_transaction

        def expire_after_writer(handle, session, scope, acquisition):
            validate(handle, session, scope, acquisition)
            expiry.return_value = request.human.expires_at

        with (
            patch.object(
                inspection.time, "time", return_value=request.human.issued_at + 1
            ) as expiry,
            patch.object(type(self.handle), "_fixed_validate_transaction", expire_after_writer),
            self.assertRaises(ManagedEndpointError) as denied,
            self.provider.managed_conversation_entry(request, namespace=self.handle),
        ):
            self.fail("Expired proof reached the application.")
        self.assertEqual(denied.exception.code, "authentication_required")

        observe, reads = ManagedNamespaceAcquisition.observe, []

        def foreign(acquisition, handle, session):
            stamp, phase = observe(acquisition, handle, session)
            reads.append(stamp)
            return (
                (replace(stamp, generation=stamp.generation + 1), phase)
                if len(reads) == 2
                else (stamp, phase)
            )

        with (
            patch.object(ManagedNamespaceAcquisition, "observe", foreign),
            self.assertRaises(NamespaceAdmissionError),
            self.provider.managed_conversation_entry(request, namespace=self.handle),
        ):
            self.fail("Changed namespace reached the application.")
        self.assertEqual(len(reads), 2)

    def test_fixed_metadata_preserves_membership_private_graph_and_cleanup(self):
        request = self.request()
        with self.provider.session() as session, session.transactions.transaction() as scope:
            expected = get_private_conversation_in_transaction(
                session=session,
                transaction_scope=scope,
                principal_scope=self.authority.principal_scope,
                conversation_id=self.conversation,
            )
        result = self.inspect(request)
        self.assertEqual(result.records, (expected,))
        captured_provider = replace(self.provider, expected_history=request.expected_history)
        self.assertEqual(
            captured_provider.inspect_managed_conversations(
                replace(request, expected_history=None), namespace=self.handle
            ).records,
            (expected,),
        )
        # Omitted history can only select the provider's original pin. A later
        # restored namespace ID cannot cause adoption, even before native entry.
        later = replace(
            request,
            expected_history=None,
            namespace=replace(request.namespace, history_id=str(uuid4())),
        )
        with (
            patch.object(
                type(self.provider), "phase_session", side_effect=AssertionError("new lease")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            captured_provider.inspect_managed_conversations(later, namespace=self.handle)
        self.assertEqual(
            self.inspect(replace(request, kind="list", conversation_id=None)).records, (expected,)
        )
        self.assertEqual(
            self.inspect(replace(request, kind="profile", conversation_id=None)).records, ()
        )
        foreign = ExternalIdentityKey(self.key.context_id, self.key.issuer, "another-human")
        with self.provider.session() as session, session.transactions.transaction() as scope:
            registry_for_session(session).provision(
                foreign, actor_id="local.node.operator", scope=scope
            )
        self.assertEqual(
            self.inspect(replace(request, human=replace(request.human, key=foreign))).records, ()
        )
        with self.provider.session() as session, session.transactions.transaction() as scope:
            registry_for_session(session).set_state(
                self.key,
                state="revoked",
                expected_revision=1,
                actor_id="local.node.operator",
                scope=scope,
            )
        with self.assertRaises(ManagedIdentityDenied):
            self.inspect(request)
        with self.provider.session() as session, session.transactions.transaction() as scope:
            registry_for_session(session).set_state(
                self.key,
                state="active",
                expected_revision=2,
                actor_id="local.node.operator",
                scope=scope,
            )
        self.assertEqual(self.inspect(request).records, (expected,))

        native = type(self.provider)
        original = native.phase_session

        @contextmanager
        def fail_cleanup(provider, **values):
            with original(provider, **values) as owner:
                yield owner
            raise RuntimeError("synthetic metadata cleanup failure")

        with (
            patch.object(native, "phase_session", fail_cleanup),
            self.assertRaisesRegex(RuntimeError, "metadata cleanup"),
        ):
            self.inspect(request)
        self.assertEqual(self.inspect(request).records, (expected,))

        @contextmanager
        def unconfirmed_cleanup(provider, **values):
            with original(provider, **values) as owner:
                yield owner
            owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with (
            patch.object(native, "phase_session", unconfirmed_cleanup),
            self.assertRaises(TransactionScopeError),
        ):
            self.inspect(request)
        self.assertEqual(self.inspect(request).records, (expected,))

        # A forged mutable metadata row is not silently accepted by the joined
        # acquisition. The original event remains unchanged and contradicts it.
        with self.provider.session() as session, session.transactions.transaction():
            session.conversations.update_session_metadata(
                conversation_id=self.conversation,
                expected_revision=expected.session_revision,
                title_override="forged projection",
                archived=False,
                event_id=expected.source_event_id,
                event_sequence=expected.metadata_event_sequence,
                timestamp=expected.updated_at,
            )
        with self.assertRaises(AgentSessionTurnValidationError):
            self.inspect(request)

    def test_fixed_metadata_rechecks_namespace_and_expiry_after_writer_entry(self):
        request = self.request()
        original = ManagedNamespaceAcquisition.observe
        seen = []

        def change_after_writer(acquisition, handle, session):
            stamp, phase = original(acquisition, handle, session)
            seen.append(
                session._connection.in_transaction
                if hasattr(session._connection, "in_transaction")
                else session.transactions._scope is not None
            )
            if len(seen) == 2:
                return replace(stamp, generation=stamp.generation + 1), phase
            return stamp, phase

        with (
            patch.object(ManagedNamespaceAcquisition, "observe", change_after_writer),
            self.assertRaises(NamespaceAdmissionError),
        ):
            self.inspect(request)
        self.assertEqual(len(seen), 2)
        self.assertTrue(seen[-1])
        self.assertEqual(len(self.inspect(request).records), 1)

        validate = type(self.handle)._fixed_validate_transaction
        entered = []

        def expire_after_writer(handle, session, scope, acquisition):
            validate(handle, session, scope, acquisition)
            entered.append(scope)
            expiry.return_value = request.human.expires_at

        with (
            patch.object(
                inspection.time, "time", return_value=request.human.issued_at + 1
            ) as expiry,
            patch.object(type(self.handle), "_fixed_validate_transaction", expire_after_writer),
            self.assertRaises(ManagedEndpointError) as denied,
        ):
            self.inspect(request)
        self.assertEqual(denied.exception.code, "authentication_required")
        self.assertEqual(len(entered), 1)
        self.assertEqual(
            getattr(entered[0], "_outcome", getattr(entered[0], "outcome", None)), "rolled_back"
        )
        self.assertEqual(len(self.inspect(request).records), 1)


class SQLiteManagedMetadataInspectionTests(ManagedMetadataInspectionContract, unittest.TestCase):
    def prepare_storage(self):
        from branespace.app.runtime.storage.selection import (
            initialize_selected_core,
            select_core_storage,
        )
        from branespace.data_layer.sqlite.database.manager import database_path
        from branespace.data_layer.sqlite.runtime.namespace import SQLiteManagedNamespace

        initialize_selected_core(self.home)
        selected = self.enterContext(select_core_storage(self.home))
        self.provider = selected.conversation_storage()
        self.namespace = SQLiteManagedNamespace(
            database_path(self.home),
            expected_store_id=selected.binding.identity.store_id,
        )
        self.namespace.provision()

    def test_missing_original_identity_rejects_before_acquisition(self):
        request = replace(self.request(), expected_history=None)
        provider = replace(
            self.provider, expected_identity=None, expected_revision=None, expected_history=None
        )
        with (
            patch.object(type(provider), "phase_session", side_effect=AssertionError("new lease")),
            self.assertRaises(CoreStorageUnavailable),
        ):
            provider.inspect_managed_conversations(request, namespace=self.handle)

    def test_foreign_history_scalar_rejects_before_native_acquisition(self):
        request = self.request()
        history = replace(request.expected_history)
        identity = replace(history.identity)
        callbacks = []

        class ForeignDigest(str):
            def __eq__(self, other):
                callbacks.append(True)
                return super().__eq__(other)

        object.__setattr__(identity, "bootstrap_digest", ForeignDigest(identity.bootstrap_digest))
        object.__setattr__(history, "identity", identity)
        object.__setattr__(request, "expected_history", history)
        with (
            patch.object(
                type(self.provider), "phase_session", side_effect=AssertionError("new lease")
            ),
            self.assertRaises(CoreStorageUnavailable),
        ):
            self.inspect(request)
        self.assertEqual(callbacks, [])


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL not supplied"
)
class PostgreSQLManagedMetadataInspectionTests(
    ManagedMetadataInspectionContract, unittest.TestCase
):
    prepare_storage = fixture.PostgreSQLManagedTurnAdmissionTests.prepare_storage
