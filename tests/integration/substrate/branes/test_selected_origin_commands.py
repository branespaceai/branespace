"""Selected origin app custody: real SQL and vault operations, bounded fault seams."""

import asyncio
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.governance.identity.contexts import (
    LocalManagedContextError,
    LocalManagedContextOutcomeUnknown,
    complete_managed_context,
    inspect_managed_contexts,
    leave_managed_context,
    prepare_managed_context,
    read_active_context,
    read_owned_context,
)
from branespace.app.services.governance.identity.local_nodes import (
    LocalNodeBindingOutcomeUnknown,
    inspect_local_node_binding,
    prepare_local_node_binding,
    prove_local_node_binding,
)
from branespace.app.services.governance.managed_access.node_credentials import NodeCredentialError
from branespace.bootstrap.adapters.secrets.registry import NamespaceSecretVaultRegistry
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.managed_identity import LocalNodeBindingError
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from tests.integration.substrate.branes import test_selected_origin_stores as native
from tests.integration.substrate.restore.native import fixture
from tests.support.secrets.recording_vault import RecordingReadWriteVault


class FaultProvider:
    """Actual session and transaction, one exact deliberately lost acknowledgement."""

    def __init__(self, provider, mode):
        self.provider, self.mode = provider, mode
        self.mutations = 0

    @contextmanager
    def session(self, *, readonly=False):
        with self.provider.session(readonly=readonly) as session:
            original = session.transaction

            @contextmanager
            def transaction():
                self.mutations += 1
                if self.mode == "rollback":
                    try:
                        with original() as scope:
                            yield scope
                            raise ValueError("synthetic rollback")
                    except ValueError:
                        raise TransactionRollbackOutcomeUnknownError(
                            "sensitive fixture detail"
                        ) from None
                else:
                    with original() as scope:
                        yield scope
                    if self.mode == "commit":
                        raise TransactionCommitOutcomeUnknownError("sensitive fixture detail")

            with patch.object(session, "transaction", transaction):
                yield session
        if self.mode == "close" and not readonly or self.mode == "read_close" and readonly:
            raise ConversationStorageError("sensitive fixture detail")


class OriginCommandContract:
    initialize_origin = native.OriginStoreContract.initialize_origin

    def setup_commands(self):
        self.initialize_origin()
        self.backend = RecordingReadWriteVault()
        self.vault = NamespaceSecretVaultRegistry({"os": self.backend})
        self.common = {"home": self.home, "command_origin": "local.cli"}
        if isinstance(self, fixture.PostgreSQLRestoreFixture):
            self.common["storage_provider"] = self.storage

    def join(self, provider=None):
        common = self.common if provider is None else {**self.common, "storage_provider": provider}
        prepared = prepare_managed_context(
            **common, action="join", configuration=self.configuration
        )
        self.addCleanup(prepared.close)
        return complete_managed_context(
            home=self.home, command_origin="local.cli", prepared=prepared, remote_scope=self.remote
        )

    def node_options(self, context, provider=None):
        options = {**self.common, "context_id": context.context_id}
        if provider is not None:
            options["storage_provider"] = provider
        return options

    def test_default_or_explicit_selection_reopens_and_preserves_exact_rejoin(self):
        joined = self.join()
        self.assertEqual(self.join(), joined)
        self.assertEqual(inspect_managed_contexts(**self.common), (joined,))
        with self.assertRaises(LocalManagedContextError):
            leave_managed_context(**self.common, context_id=joined.context_id, expected_revision=2)
        left = leave_managed_context(
            **self.common, context_id=joined.context_id, expected_revision=1
        )
        reopened = replace(self.storage)
        captured = prepare_managed_context(
            **{**self.common, "storage_provider": reopened},
            action="rejoin",
            context_id=joined.context_id,
            expected_revision=left.revision,
        )
        rejoined = complete_managed_context(
            home=self.home, command_origin="local.cli", prepared=captured, remote_scope=self.remote
        )
        self.assertEqual((rejoined.context_id, rejoined.revision), (joined.context_id, 3))
        self.assertEqual(
            read_owned_context(
                home=self.home, context_id=joined.context_id, storage_provider=replace(self.storage)
            ),
            rejoined,
        )
        with self.assertRaises(LocalManagedContextError):
            read_active_context(
                home=self.home,
                context_id=joined.context_id,
                expected_revision=joined.revision,
                expected_configuration_digest=joined.configuration.digest,
                expected_remote_scope=joined.remote_scope,
                storage_provider=reopened,
            )
        if isinstance(self, fixture.PostgreSQLRestoreFixture):
            self.assertFalse(database_path(self.home).exists())

    def test_prepared_join_retains_provider_and_rejects_changed_history_or_home(self):
        prepared = prepare_managed_context(
            **self.common, action="join", configuration=self.configuration
        )
        self.addCleanup(prepared.close)
        with patch(
            "branespace.app.services.governance.identity.storage.select_core_storage",
            side_effect=AssertionError("Prepared provider must remain selected"),
        ):
            joined = complete_managed_context(
                home=self.home,
                prepared=prepared,
                remote_scope=self.remote,
                command_origin="local.cli",
            )
        self.assertEqual(joined.local_principal_id, self.local.principal_id)
        foreign = self.home / "other"
        initialize_selected_core(foreign)
        selected = select_core_storage(foreign)
        self.addCleanup(selected.close)
        other = selected.conversation_storage()
        for changed in (replace(prepared, _storage_provider=other), prepared):
            with (
                self.subTest(foreign_provider=changed is not prepared),
                self.assertRaises(LocalManagedContextError),
            ):
                complete_managed_context(
                    home=self.home if changed is not prepared else foreign,
                    prepared=changed,
                    remote_scope=self.remote,
                    command_origin="local.cli",
                )

    def test_unknown_context_commit_rollback_or_close_never_replays(self):
        for mode in ("commit", "rollback", "close"):
            with self.subTest(mode=mode):
                self.configuration = native.context_configuration()
                provider = FaultProvider(self.storage, mode)
                with self.assertRaises(LocalManagedContextOutcomeUnknown) as caught:
                    self.join(provider)
                self.assertNotIn("sensitive fixture detail", str(caught.exception))
                self.assertEqual(provider.mutations, 1)
                values = inspect_managed_contexts(
                    **{**self.common, "storage_provider": self.storage}
                )
                found = [value for value in values if value.configuration == self.configuration]
                self.assertEqual(len(found), 0 if mode == "rollback" else 1)

    def test_node_preparation_commits_before_vault_and_reopens_exact_reference(self):
        context = self.join()
        original = self.backend.store_secret
        seen = []

        def persist(reference, value):
            retained = inspect_local_node_binding(
                **self.node_options(context, replace(self.storage))
            )
            self.assertEqual((retained.revision, retained.vault_confirmed), (1, False))
            seen.append(retained.secret_ref)
            return original(reference, value)

        with patch.object(self.backend, "store_secret", side_effect=persist):
            binding = prepare_local_node_binding(
                **self.node_options(context), expected_context_revision=1, vault=self.vault
            )
        self.assertEqual(seen, [binding.secret_ref])
        self.assertTrue(binding.vault_confirmed)
        self.assertEqual(
            inspect_local_node_binding(**self.node_options(context, replace(self.storage))), binding
        )
        with (
            patch.object(self.backend, "store_secret") as effect,
            self.assertRaises(LocalNodeBindingError),
        ):
            prepare_local_node_binding(
                **self.node_options(context), expected_context_revision=1, vault=self.vault
            )
        effect.assert_not_called()

    def test_unknown_node_preparation_stops_before_vault_without_regeneration(self):
        context = self.join()
        for mode in ("rollback", "commit"):
            provider = FaultProvider(self.storage, mode)
            with (
                self.subTest(mode=mode),
                patch.object(self.backend, "store_secret") as effect,
                self.assertRaises(LocalNodeBindingOutcomeUnknown),
            ):
                prepare_local_node_binding(
                    **self.node_options(context, provider),
                    expected_context_revision=1,
                    vault=self.vault,
                )
            effect.assert_not_called()
            self.assertEqual(provider.mutations, 1)
        retained = inspect_local_node_binding(**self.node_options(context))
        self.assertFalse(retained.vault_confirmed)
        with self.assertRaises(LocalNodeBindingError):
            prepare_local_node_binding(
                **self.node_options(context), expected_context_revision=1, vault=self.vault
            )

    def test_lost_vault_ack_preserves_reference_and_confirmation_precedes_network(self):
        context = self.join()
        original = self.backend.store_secret

        def lose_ack(reference, value):
            original(reference, value)
            raise RuntimeError("synthetic lost vault acknowledgement")

        with (
            patch.object(self.backend, "store_secret", side_effect=lose_ack),
            self.assertRaises(LocalNodeBindingOutcomeUnknown),
        ):
            prepare_local_node_binding(
                **self.node_options(context), expected_context_revision=1, vault=self.vault
            )
        retained = inspect_local_node_binding(**self.node_options(context))

        async def offline(**_arguments):
            current = inspect_local_node_binding(
                **self.node_options(context, replace(self.storage))
            )
            self.assertTrue(current.vault_confirmed)
            self.assertEqual(current.secret_ref, retained.secret_ref)
            raise NodeCredentialError("synthetic offline")

        with (
            patch(
                "branespace.app.services.governance.identity.local_nodes.verify_node_enrollment",
                offline,
            ),
            self.assertRaises(NodeCredentialError),
        ):
            asyncio.run(
                prove_local_node_binding(
                    **self.node_options(context),
                    expected_revision=1,
                    node_id=str(uuid4()),
                    node_revision=1,
                    vault=self.vault,
                )
            )
        self.assertEqual(inspect_local_node_binding(**self.node_options(context)).revision, 2)

    def test_read_close_failure_releases_no_context_or_node_metadata(self):
        context = self.join()
        provider = FaultProvider(self.storage, "read_close")
        with self.assertRaises(LocalManagedContextError):
            inspect_managed_contexts(**{**self.common, "storage_provider": provider})
        with self.assertRaises(LocalNodeBindingError):
            inspect_local_node_binding(**self.node_options(context, provider))


class SQLiteOriginCommandTests(OriginCommandContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        initialize_selected_core(self.home)
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.storage = selected.conversation_storage()
        self.setup_commands()


class PostgreSQLOriginCommandTests(OriginCommandContract, fixture.PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.storage = self.provider()
        self.setup_commands()
