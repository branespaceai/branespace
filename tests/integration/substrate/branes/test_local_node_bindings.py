"""Real personal SQLite and vault custody; remote proof owners are explicit fixtures.

TLS proof and captain enrollment are exercised by the transport owner's tests.
These fixtures cannot establish a live enterprise enrollment qualification.
"""

import io
import json
import tempfile
import unittest
from contextlib import closing, contextmanager, redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.governance.identity.local_nodes import (
    LocalNodeBindingOutcomeUnknown,
    inspect_local_node_binding,
    prepare_local_node_binding,
    prepared_credential,
)
from branespace.app.services.governance.managed_access.node_credentials import (
    NodeCredentialError,
)
from branespace.bootstrap.adapters.secrets.registry import NamespaceSecretVaultRegistry
from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.substrate.identity.local_nodes import SQLiteLocalNodeBindingStore
from branespace.data_layer.sqlite.substrate.identity.store import SQLiteLocalIdentityStore
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.governance.managed_identity import (
    LOCAL_NODE_PREPARED,
    LocalNodeBindingError,
    ManagedContextConfiguration,
    NodeEnrollmentManifest,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.branes.local_nodes import LocalNodeBindingRegistry
from tests.integration.substrate.branes import test_managed_contexts as context_fixtures
from tests.support.secrets.recording_vault import RecordingReadWriteVault


def identifier():
    return str(uuid4())


class _SyntheticProofOwner:
    """Only storage-owner tests use this proof; it performs no authentication."""

    def __init__(self, manifest, node_id, node_revision=1):
        self.manifest, self.node_id, self.node_revision = manifest, node_id, node_revision

    def require_verified(self, binding, *, node_id, node_revision, scope):
        if (binding.manifest, node_id, node_revision) != (
            self.manifest,
            self.node_id,
            self.node_revision,
        ):
            raise LocalNodeBindingError("Synthetic proof does not match.")


class LocalNodeBindingTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        initialize_selected_core(self.home)
        with select_core_storage(self.home) as selected:
            self.path = selected.home / selected.binding.destination
        self.configuration = ManagedContextConfiguration(
            "https://core.example.test",
            identifier(),
            identifier(),
            "Work",
            "https://id.example.test",
            "https://id.example.test/.well-known/openid-configuration",
            "native",
            "http://127.0.0.1:8765/callback",
            "RS256",
            "https://core.example.test/api",
        )
        self.remote = PrincipalScope(identifier(), identifier())
        with self.transaction() as tx:
            self.principal = (
                SQLiteLocalIdentityStore(tx.connection, transactions=tx.transactions)
                .read()
                .principal_id
            )
            self.context = tx.service.join(
                self.principal,
                self.configuration,
                self.remote,
                actor_id=self.principal,
                scope=tx.scope,
            )
        self.backend = RecordingReadWriteVault()
        self.vault = NamespaceSecretVaultRegistry({"os": self.backend})
        self.common = {
            "home": self.home,
            "context_id": self.context.context_id,
            "command_origin": LOCAL_CLI_COMMAND_ORIGIN,
        }

    @contextmanager
    def transaction(self):
        with closing(connect_existing_database(self.path)) as connection:
            tx = context_fixtures.ManagedContextStorageTests.participants(self, connection)
            tx.nodes = SQLiteLocalNodeBindingStore(connection, transactions=tx.transactions)
            tx.node_registry = LocalNodeBindingRegistry(
                nodes=tx.nodes,
                contexts=tx.contexts,
                registry=tx.registry,
                events=tx.events,
                transactions=tx.transactions,
            )
            with tx.transactions.transaction() as scope:
                tx.scope = scope
                yield tx

    def prepare(self):
        return prepare_local_node_binding(
            **self.common, expected_context_revision=1, vault=self.vault
        )

    def inspect(self):
        return inspect_local_node_binding(**self.common)

    def activate(self, binding, *, node_id=None, owner=None, context_revision=1):
        node_id = node_id or identifier()
        owner = owner or _SyntheticProofOwner(binding.manifest, node_id)
        with self.transaction() as tx:
            return tx.node_registry.activate(
                binding.binding_id,
                local_principal_id=self.principal,
                expected_revision=binding.revision,
                expected_context_revision=context_revision,
                node_id=node_id,
                node_revision=1,
                owner=owner,
                actor_id=self.principal,
                scope=tx.scope,
            )

    def test_unknown_preparation_commit_never_touches_vault(self):
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        original = SQLiteUnitOfWork.transaction

        @contextmanager
        def commit_then_lose_ack(transactions, *, defer_unstarted: bool = False):
            with original(transactions, defer_unstarted=defer_unstarted) as scope:
                yield scope
                prepared = transactions._connection.execute(
                    "SELECT 1 FROM events WHERE event_type = ?", (LOCAL_NODE_PREPARED,)
                ).fetchone()
            if prepared:
                raise TransactionCommitOutcomeUnknownError("synthetic lost commit acknowledgement")

        with (
            patch.object(SQLiteUnitOfWork, "transaction", commit_then_lose_ack),
            patch.object(self.backend, "store_secret") as store,
            self.assertRaises(LocalNodeBindingOutcomeUnknown),
        ):
            self.prepare()
        store.assert_not_called()
        record = self.inspect()
        self.assertFalse(record.vault_confirmed)
        self.assertFalse(self.backend.has_secret(record.secret_ref))

    def test_missing_or_stale_projection_does_not_erase_custody(self):
        prepared = self.prepare()
        active = self.activate(prepared)
        with self.transaction() as tx:
            tx.connection.execute(
                "UPDATE local_node_bindings SET revision=?,payload_json=?,source_event_id=? WHERE binding_id=?",
                (
                    prepared.revision,
                    encode_canonical_json(prepared.payload()),
                    prepared.source_event_id,
                    prepared.binding_id,
                ),
            )
        with self.assertRaises(LocalNodeBindingError):
            self.inspect()
        with self.transaction() as tx:
            tx.connection.execute(
                "DELETE FROM local_node_bindings WHERE binding_id=?", (active.binding_id,)
            )
        with self.assertRaises(LocalNodeBindingError):
            self.prepare()

    def test_wrong_proof_or_target_and_stale_revision_make_no_canonical_change(self):
        binding = self.prepare()
        wrong = _SyntheticProofOwner(binding.manifest, identifier())
        with self.assertRaises(LocalNodeBindingError):
            self.activate(binding, owner=wrong)
        with self.assertRaises(LocalNodeBindingError):
            self.activate(replace(binding, revision=1))
        with self.assertRaises(NodeCredentialError):
            prepared_credential(
                replace(
                    binding,
                    manifest=replace(binding.manifest, service_origin="https://other.example.test"),
                )
            )
        self.assertEqual(self.inspect(), binding)

    def test_cli_prepare_outputs_direct_public_manifest_and_inspect_reports_revision(self):
        from branespace.app.cli.main import main

        output, error = io.StringIO(), io.StringIO()
        with (
            patch(
                "branespace.app.services.governance.identity.local_nodes.default_secret_vault_registry",
                return_value=self.vault,
            ),
            redirect_stdout(output),
            redirect_stderr(error),
        ):
            code = main(
                [
                    "managed",
                    "node",
                    "prepare",
                    "--home",
                    str(self.home),
                    "--context",
                    self.context.context_id,
                    "--expected-context-revision",
                    "1",
                ]
            )
        self.assertEqual((code, error.getvalue()), (0, ""))
        self.assertEqual(
            NodeEnrollmentManifest.from_payload(json.loads(output.getvalue())),
            self.inspect().manifest,
        )
        output, error = io.StringIO(), io.StringIO()
        with redirect_stdout(output), redirect_stderr(error):
            code = main(
                [
                    "managed",
                    "node",
                    "inspect",
                    "--home",
                    str(self.home),
                    "--context",
                    self.context.context_id,
                ]
            )
        self.assertEqual((code, error.getvalue()), (0, ""))
        value = json.loads(output.getvalue())
        self.assertEqual(
            (value["revision"], value["state"], value["node_id"]), (2, "prepared", None)
        )
        self.assertNotIn("secret_ref", value)
        self.assertNotIn("vault", value)
