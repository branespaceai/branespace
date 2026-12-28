"""Real local custody/vault preparation; downstream execution is a bounded fixture.

The canonical local node proof is synthetic here. Separate native TLS tests
qualify the remote enrollment and registered Engine/model path.
"""

import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.agents.runs.managed import local_send
from branespace.app.services.agents.runs.managed.custody import (
    LocalOriginAttempt,
    LocalOriginCustodyUnavailable,
    _session,
)
from branespace.app.services.agents.runs.managed.wire import encode_facts
from branespace.app.services.governance.identity.storage import origin_storage_scope
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialCustodyUnknown,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.runs.managed_execution import (
    ManagedAgentRunOrigin,
    OriginCustodyError,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.substrate.branes import test_local_node_bindings as nodes
from tests.integration.substrate.restore.native import fixture as selected_fixture
from tests.support.agents.runs.bindings import prepared_binding


class LocalManagedSendTests(unittest.TestCase):
    def setUp(self):
        self.fixture = nodes.LocalNodeBindingTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.binding = self.fixture.activate(self.fixture.prepare())
        self.operation_id = nodes.identifier()
        self.arguments = dict(
            home=self.fixture.home,
            context=self.fixture.context,
            node_binding=self.binding,
            operation_id=self.operation_id,
            idempotency_key=self.operation_id,
            command_origin="local.http",
            conversation_id=nodes.identifier(),
            preset_id="preset_" + "1" * 32,
            preset_revision="rev_" + "2" * 32,
            text_blocks=("private send goal",),
            mounted_runtime=None,
            plugin_source_roots=(),
            vault=self.fixture.vault,
        )
        self.delivered = []

    def downstream(self, **values):
        values["guard"]()
        self.delivered.append(values)
        return {"state": "prepared"}, values["custody"].record

    def send(self, **changes):
        with patch.object(local_send, "_invoke_new_custodied_turn", side_effect=self.downstream):
            return local_send.send_managed_turn(**(self.arguments | changes))

    def stored(self):
        with _session(self.fixture.home) as (principal, store, _registry, _scope):
            return store.find_operation(self.operation_id, local_principal_id=principal)

    def test_contextual_selectors_and_consent_bind_custody_before_vault_effects(self):
        from dataclasses import asdict

        from branespace.kernel.domain.agents.sessions.session_turns import (
            AgentSessionTurnAttachment,
            AgentSessionTurnValidationError,
        )

        item = AgentSessionTurnAttachment(
            1, nodes.identifier(), nodes.identifier(), "a" * 64, "selected.txt", "text/plain", 12
        )
        with self.assertRaises(AgentSessionTurnValidationError):
            self.send(attachments=(item,))
        self.assertIsNone(self.stored())
        _, record = self.send(
            attachments=(item,),
            attachment_egress_confirmed=True,
            attachment_recipient_digest="sha256:" + "b" * 64,
        )
        request = self.delivered[0]["request"]
        self.assertEqual(request["attachments"], [asdict(item)])
        self.assertIs(request["attachment_egress_confirmed"], True)
        self.assertEqual(record.preparation.request_digest, local_send._request_digest(request))
        changed = {**request, "attachments": [asdict(replace(item, size_bytes=13))]}
        self.assertNotEqual(record.preparation.request_digest, local_send._request_digest(changed))

    def test_preparation_is_committed_before_evidence_vault_write(self):
        original = self.fixture.backend.store_secret
        observed = []

        def store(reference, value):
            record = self.stored()
            observed.append(record)
            self.assertFalse(record.vault_confirmed)
            self.assertIsNone(record.assignment)
            self.assertEqual(record.preparation.evidence_credential.secret_ref, reference)
            self.assertEqual(record.preparation.binding.operation_id, self.operation_id)
            self.assertNotEqual(record.preparation.binding.attempt_id, self.operation_id)
            original(reference, value)

        with patch.object(self.fixture.backend, "store_secret", side_effect=store):
            _, record = self.send()
        self.assertEqual(len(observed), 1)
        self.assertTrue(record.vault_confirmed)
        self.assertEqual(record.revision, 2)
        self.assertEqual(record, self.stored())
        self.assertEqual(len(self.delivered), 1)
        payload = json.dumps(record.payload())
        self.assertNotIn("private send goal", payload)
        self.assertNotIn(self.fixture.backend.store_calls[-1][2], payload)

    def test_repeated_operation_even_changed_payload_denies_before_secret_generation(self):
        self.send()
        count = len(self.fixture.backend.store_calls)
        with patch(
            "branespace.app.services.governance.managed_access.node_credentials.secrets.token_urlsafe",
            side_effect=AssertionError("duplicate must not generate a secret"),
        ):
            for changes in ({}, {"text_blocks": ("changed request",)}):
                with self.assertRaises(LocalOriginCustodyUnavailable):
                    self.send(**changes)
        self.assertEqual(len(self.fixture.backend.store_calls), count)
        self.assertEqual(len(self.delivered), 1)

    def test_exact_personal_operation_inspection_survives_context_leave_without_replay(self):
        _, record = self.send()
        with self.fixture.transaction() as tx:
            tx.service.leave(
                self.fixture.context.context_id,
                local_principal_id=self.fixture.principal,
                expected_revision=self.fixture.context.revision,
                actor_id=self.fixture.principal,
                scope=tx.scope,
            )
        inspected = local_send.inspect_managed_operation(
            home=self.fixture.home,
            context_id=self.fixture.context.context_id,
            operation_id=self.operation_id,
        )
        self.assertEqual(inspected, record)
        with self.assertRaises(LocalOriginCustodyUnavailable):
            local_send.inspect_managed_operation(
                home=self.fixture.home,
                context_id=nodes.identifier(),
                operation_id=self.operation_id,
            )
        self.assertEqual(len(self.delivered), 1)

    def test_lost_vault_acknowledgement_preserves_unconfirmed_custody_and_no_dispatch(self):
        original = self.fixture.backend.store_secret
        initial = len(self.fixture.backend.store_calls)

        def lose_ack(reference, value):
            original(reference, value)
            raise RuntimeError("synthetic vault acknowledgement loss")

        with (
            patch.object(self.fixture.backend, "store_secret", side_effect=lose_ack),
            self.assertRaises(NodeCredentialCustodyUnknown),
        ):
            self.send()
        stored = self.stored()
        self.assertFalse(stored.vault_confirmed)
        self.assertFalse(stored.engine_entered)
        self.assertEqual(len(self.delivered), 0)
        self.assertEqual(len(self.fixture.backend.store_calls), initial + 1)
        self.assertFalse(self.fixture.backend.delete_calls)
        with self.assertRaises(LocalOriginCustodyUnavailable):
            self.send()
        self.assertEqual(len(self.fixture.backend.store_calls), initial + 1)

    def test_uncertain_local_preparation_commit_stops_before_vault(self):
        original = LocalOriginAttempt._before_vault
        initial = len(self.fixture.backend.store_calls)

        def lost_local_ack(**values):
            original(**values)
            raise TransactionCommitOutcomeUnknownError(
                "synthetic local commit acknowledgement loss"
            )

        with (
            patch.object(LocalOriginAttempt, "_before_vault", side_effect=lost_local_ack),
            self.assertRaises(TransactionCommitOutcomeUnknownError),
        ):
            self.send()
        self.assertIsNotNone(self.stored())
        self.assertFalse(self.stored().vault_confirmed)
        self.assertEqual(len(self.fixture.backend.store_calls), initial)
        self.assertFalse(self.delivered)
        with self.assertRaises(LocalOriginCustodyUnavailable):
            self.send()
        self.assertEqual(len(self.fixture.backend.store_calls), initial)

    def test_context_change_before_persist_prevents_vault_effect(self):
        original = local_send.prepare_node_credential
        initial = len(self.fixture.backend.store_calls)

        def leave_then_prepare(**values):
            with self.fixture.transaction() as tx:
                tx.service.leave(
                    self.fixture.context.context_id,
                    local_principal_id=self.fixture.principal,
                    expected_revision=self.fixture.context.revision,
                    actor_id=self.fixture.principal,
                    scope=tx.scope,
                )
            return original(**values)

        with (
            patch.object(local_send, "prepare_node_credential", side_effect=leave_then_prepare),
            self.assertRaises(LocalOriginCustodyUnavailable),
        ):
            self.send()
        self.assertIsNone(self.stored())
        self.assertEqual(len(self.fixture.backend.store_calls), initial)
        self.assertFalse(self.delivered)

    def test_changed_local_node_revision_blocks_new_effect_ledger_transition(self):
        provider = self.enterContext(origin_storage_scope(self.fixture.home))
        self.send(storage_provider=provider)
        custody = self.delivered[0]["custody"]
        custody.assign(self.assignment(custody))
        self.assertIsNotNone(self.stored().assignment)
        self.delivered[0]["guard"]()
        with self.fixture.transaction() as tx:
            tx.node_registry.activate(
                self.binding.binding_id,
                local_principal_id=self.fixture.principal,
                expected_revision=self.binding.revision,
                expected_context_revision=self.fixture.context.revision,
                node_id=self.binding.node_id,
                node_revision=2,
                owner=nodes._SyntheticProofOwner(self.binding.manifest, self.binding.node_id, 2),
                actor_id=self.fixture.principal,
                scope=tx.scope,
            )
        with self.assertRaises(LocalOriginCustodyUnavailable):
            custody.change("mark_engine_entered")
        self.assertFalse(self.stored().engine_entered)
        with self.assertRaises(LocalOriginCustodyUnavailable):
            self.delivered[0]["guard"]()

    def test_missing_projection_cannot_hide_operation_before_credential_generation(self):
        self.send()
        with self.fixture.transaction() as tx:
            tx.connection.execute("DELETE FROM origin_attempt_custody")
        with (
            patch.object(local_send, "prepare_node_credential", side_effect=AssertionError),
            self.assertRaises(OriginCustodyError),
        ):
            self.send()

    def test_distinct_key_or_unadmitted_origin_denies_before_any_credential_effect(self):
        initial = len(self.fixture.backend.store_calls)
        for changes in (
            {"idempotency_key": nodes.identifier()},
            {"command_origin": "managed.http"},
        ):
            with self.assertRaises(OriginCustodyError):
                self.send(**changes)
        self.assertEqual(len(self.fixture.backend.store_calls), initial)
        self.assertFalse(self.delivered)
        self.assertIsNone(self.stored())

    def assignment(self, custody):
        binding = custody.record.preparation.binding
        authority = binding.authority_scope
        origin = ManagedAgentRunOrigin(
            authority.store_id,
            authority.history_id,
            1,
            authority.context_id,
            authority.principal_scope.principal_id,
            authority.principal_scope.private_space_id,
            binding.node_id,
            binding.origin_generation,
            binding.operation_id,
            binding.attempt_id,
            nodes.identifier(),
        )
        facts = replace(
            prepared_binding().facts, initiator=AgentRunInitiator.for_managed_origin(origin)
        )
        return {
            "assignment": {
                "facts": encode_facts(facts),
                "job_id": nodes.identifier(),
                "run_id": nodes.identifier(),
                "move_id": nodes.identifier(),
                "accepted_event_id": nodes.identifier(),
                "accepted_event_sequence": 1,
                "retained_authority_id": nodes.identifier(),
                "retained_authority_revision": 1,
            }
        }


class OriginUnknownObservationTests(unittest.TestCase):
    def test_observation_failure_preserves_original_content_free_unknown_and_cancellation(self):
        from types import SimpleNamespace

        from branespace.app.services.agents.runs.managed.custody import _preserve_unknown

        def unavailable(_phase):
            raise RuntimeError("private fixture failure detail")

        for phase in ("submission", "model_start", "evidence", "engine_result"):
            with self.subTest(phase=phase):
                error = TransactionCommitOutcomeUnknownError("synthetic remote ambiguity")
                _preserve_unknown(SimpleNamespace(unknown=unavailable), phase, error)
                self.assertEqual(error.__notes__, ["Origin uncertainty recording is unconfirmed."])

        def cancelled(_phase):
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            _preserve_unknown(SimpleNamespace(unknown=cancelled), "submission", error)


class SelectedLocalSendContract:
    """Actual native custody and vault ordering; execution is covered by TLS proof."""

    def initialize_selected_send(self):
        from branespace.app.services.governance.identity import contexts, local_nodes
        from branespace.bootstrap.adapters.secrets.registry import NamespaceSecretVaultRegistry
        from tests.integration.substrate.branes import test_selected_origin_stores as native
        from tests.support.secrets.recording_vault import RecordingReadWriteVault

        native.OriginStoreContract.initialize_origin(self)
        self.backend = RecordingReadWriteVault()
        self.vault = NamespaceSecretVaultRegistry({"os": self.backend})
        prepared = contexts.prepare_managed_context(
            home=self.home,
            storage_provider=self.storage,
            action="join",
            command_origin="local.cli",
            configuration=self.configuration,
        )
        self.context = contexts.complete_managed_context(
            home=self.home, prepared=prepared, remote_scope=self.remote, command_origin="local.cli"
        )
        binding = local_nodes.prepare_local_node_binding(
            home=self.home,
            storage_provider=self.storage,
            context_id=self.context.context_id,
            expected_context_revision=1,
            command_origin="local.cli",
            vault=self.vault,
        )
        with self.storage.session() as session, session.transaction() as scope:
            node_id = nodes.identifier()
            self.binding = native.nodes(session).activate(
                binding.binding_id,
                local_principal_id=self.local.principal_id,
                expected_revision=binding.revision,
                expected_context_revision=1,
                node_id=node_id,
                node_revision=1,
                owner=nodes._SyntheticProofOwner(binding.manifest, node_id, 1),
                actor_id=self.local.principal_id,
                scope=scope,
            )
        self.delivered = []

    def send_selected(self, operation_id, provider=None):
        provider = self.storage if provider is None else provider

        def downstream(**values):
            values["guard"]()
            self.delivered.append(values)
            return {"state": "prepared"}, values["custody"].record

        with patch.object(local_send, "_invoke_new_custodied_turn", side_effect=downstream):
            return local_send.send_managed_turn(
                home=self.home,
                storage_provider=provider,
                context=self.context,
                node_binding=self.binding,
                operation_id=operation_id,
                idempotency_key=operation_id,
                command_origin="local.http",
                conversation_id=nodes.identifier(),
                preset_id="preset_" + "1" * 32,
                preset_revision="rev_" + "2" * 32,
                text_blocks=("private selected text",),
                mounted_runtime=None,
                plugin_source_roots=(),
                vault=self.vault,
            )

    def inspect_selected(self, operation_id, provider=None):
        return local_send.inspect_managed_operation(
            home=self.home,
            storage_provider=self.storage if provider is None else provider,
            context_id=self.context.context_id,
            operation_id=operation_id,
        )

    def test_uncertain_mutation_stops_vault_and_dispatch_without_replay(self):
        from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
        from tests.integration.substrate.branes.test_selected_origin_commands import FaultProvider

        count = len(self.backend.store_calls)
        for mode in ("commit", "rollback", "close"):
            with self.subTest(mode=mode):
                operation = nodes.identifier()
                selected = FaultProvider(self.storage, mode)
                with self.assertRaises(TransactionOutcomeUnknownError):
                    self.send_selected(operation, selected)
                self.assertEqual(selected.mutations, 1)
                self.assertEqual(len(self.backend.store_calls), count)
                self.assertFalse(self.delivered)
                retained = self.inspect_selected(operation)
                if mode == "rollback":
                    self.assertIsNone(retained)
                else:
                    self.assertIsNotNone(retained)
                    self.assertFalse(retained.vault_confirmed)
                    with self.assertRaises(LocalOriginCustodyUnavailable):
                        self.send_selected(operation)
                self.assertEqual(len(self.backend.store_calls), count)

    def test_read_snapshot_exit_and_close_precede_custody_disclosure(self):
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from tests.integration.substrate.branes.test_selected_origin_commands import FaultProvider

        operation = nodes.identifier()
        _, record = self.send_selected(operation)
        selected = FaultProvider(self.storage, "ordinary")
        self.assertEqual(self.inspect_selected(operation, selected), record)
        self.assertEqual(selected.mutations, 0)
        with self.assertRaises((LocalOriginCustodyUnavailable, ConversationStorageError)):
            self.inspect_selected(operation, FaultProvider(self.storage, "read_close"))
        self.assertEqual(len(self.delivered), 1)

    def test_vault_readback_failure_preserves_exact_reference_and_no_dispatch(self):
        actual = self.backend.store_secret
        operation = nodes.identifier()
        count = len(self.backend.store_calls)

        def lost_ack(reference, value):
            retained = self.inspect_selected(operation)
            self.assertFalse(retained.vault_confirmed)
            self.assertEqual(retained.preparation.evidence_credential.secret_ref, reference)
            actual(reference, value)
            raise RuntimeError("synthetic acknowledgement loss")

        with (
            patch.object(self.backend, "store_secret", side_effect=lost_ack),
            self.assertRaises(NodeCredentialCustodyUnknown),
        ):
            self.send_selected(operation)
        retained = self.inspect_selected(operation)
        self.assertFalse(retained.vault_confirmed)
        self.assertFalse(self.delivered)
        with self.assertRaises(LocalOriginCustodyUnavailable):
            self.send_selected(operation)
        self.assertEqual(len(self.backend.store_calls), count + 1)
        self.assertFalse(self.backend.delete_calls)


class SQLiteSelectedLocalSendTests(SelectedLocalSendContract, unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path

        from branespace.app.runtime.storage.selection import (
            initialize_selected_core,
            select_core_storage,
        )

        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        initialize_selected_core(self.home)
        self.storage = select_core_storage(self.home).conversation_storage()
        self.initialize_selected_send()


class PostgreSQLSelectedLocalSendTests(
    SelectedLocalSendContract, selected_fixture.PostgreSQLRestoreFixture
):
    def setUp(self):
        import tempfile
        from pathlib import Path

        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.storage = self.provider()
        self.initialize_selected_send()
