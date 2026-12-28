"""Actual activated OpenAI connection and model-authority commands on both engines."""

import os
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.governance.connections.lifecycle import (
    commands,
    onboarding,
    queries,
)
from branespace.app.services.models.inference import authority_commands
from branespace.kernel.domain.substrate.events import EventValidationError
from branespace.kernel.domain.substrate.secrets import SECRET_DELETED_EVENT_TYPE
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
)
from tests.integration.substrate.persistence import test_runtime_storage as runtime
from tests.support.connections.fixtures import RecordingSecretVault
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT, PLUGIN_SOURCE_ROOTS

PLUGIN = "ai.branespace.provider.openai"
TYPE = PLUGIN + ".connection.account"
CALLER = "ai.branespace.core.local_model_caller"
MODEL_PROVIDER = PLUGIN + ".default"
SECRET = "synthetic-selected-connection-fixture"


class ConnectionAuthorityContract:
    activate = runtime.RuntimeStorageContract.activate

    def prepare_agent_authority(self):
        from branespace.app.services.agents.runs.core import authority_commands as owner
        from tests.support.plugins import lifecycle as fixture

        root = self.home / "agent-authority-fixtures"
        fixture.write_fixture_plugins(root, behavior="success")
        for plugin_id in (
            fixture.MODEL_PLUGIN_ID,
            fixture.AGENT_PLUGIN_ID,
            fixture.CALLER_PLUGIN_ID,
        ):
            self.assertTrue(self.activate(plugin_id, (root,)).activated)
        args = dict(
            home=self.home,
            caller_plugin_id=fixture.CALLER_PLUGIN_ID,
            agent_provider_id=fixture.AGENT_PROVIDER_ID,
            model_provider_id=fixture.MODEL_PROVIDER_ID,
            model_id=fixture.MODEL_ID,
            command_origin="local.cli",
            plugin_source_roots=(root,),
            storage_provider=self.provider,
        )
        return owner, "agent_run", args

    def prepare_embedding_authority(self):
        from branespace.app.services.models.embedding import authority_commands as owner
        from tests.support.models import embedding_provider as fixture

        root = self.home / "embedding-authority-fixtures"
        calls = root / "provider-calls.log"
        fixture._copy_contract_steward(root)
        fixture._write_provider_plugin(root, provider_call_log_path=calls, behavior="valid")
        fixture._write_caller_plugin(root)
        for plugin_id in (fixture.FIXTURE_PROVIDER_PLUGIN_ID, fixture.FIXTURE_CALLER_PLUGIN_ID):
            self.assertTrue(self.activate(plugin_id, (root,)).activated)
        args = dict(
            home=self.home,
            caller_plugin_id=fixture.FIXTURE_CALLER_PLUGIN_ID,
            provider_id=fixture.FIXTURE_PROVIDER_ID,
            model_id=fixture.FIXTURE_MODEL_ID,
            command_origin="local.cli",
            plugin_source_roots=(root,),
            storage_provider=self.provider,
        )
        self.addCleanup(lambda: self.assertFalse(calls.exists()))
        return owner, "model_embedding", args

    def test_stale_authority_runtime_cannot_grant_or_revoke(self):
        for prepare in (self.prepare_agent_authority, self.prepare_embedding_authority):
            owner, kind, args = prepare()
            grant = getattr(owner, "grant_" + kind + "_authority")
            revoke = getattr(owner, "revoke_" + kind + "_authority")
            derive_name = "derive_" + kind + "_authority"
            derive = getattr(owner, derive_name)
            first = grant(**args)

            def change_after_derive(derive=derive, args=args, **values):
                derived = derive(**values)
                disable_plugin(
                    home=self.home,
                    plugin_id=args["caller_plugin_id"],
                    command_origin="local.cli",
                    storage_provider=self.provider,
                )
                return derived

            with (
                patch.object(owner, derive_name, change_after_derive),
                self.assertRaises(RuntimeError),
            ):
                revoke(**args)
            self.assertEqual(self.current_authority(first)[0].status.value, "active")
            # Reactivation creates a new runtime publication, then invalidate a grant attempt too.
            self.activate(args["caller_plugin_id"], args["plugin_source_roots"])
            self.assertTrue(revoke(**args).grant_found)
            with (
                patch.object(owner, derive_name, change_after_derive),
                self.assertRaises(RuntimeError),
            ):
                grant(**args)
            self.assertEqual(self.current_authority(first)[0].status.value, "revoked")

    def current_authority(self, result):
        from branespace.kernel.domain.governance.permissions import RiskClass

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.scoped_permissions.get_current_with_event_revision(
                caller_plugin_id=result.caller_plugin_id,
                capability_name=result.capability_name,
                risk_class=RiskClass(result.risk_class),
                authority_scope_schema_id=result.authority_scope_schema_id,
                authority_scope_digest=result.authority_scope_digest,
            )

    def prepare(self):
        engine_root = os.environ.get("BRANESPACE_TEST_ENGINE_ROOT")
        self.roots = (
            PLUGIN_SOURCE_ROOTS
            if engine_root is None
            else (CORE_PLUGIN_SOURCE_ROOT, Path(engine_root))
        )
        self.caller = CALLER if engine_root is None else "ai.branespace.core.agentic_engine"
        self.activate(PLUGIN, self.roots)
        self.activate(self.caller, self.roots)

    def connection_args(self):
        return dict(
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id=TYPE,
            display_name="Selected OpenAI",
            settings={},
            secret_refs={"api_key": "env:OPENAI_API_KEY"},
            command_origin="local.cli",
            storage_provider=self.provider,
        )

    def authority_args(self):
        return dict(
            home=self.home,
            caller_plugin_id=self.caller,
            provider_id=MODEL_PROVIDER,
            model_id="gpt-fixture",
            command_origin="local.cli",
            plugin_source_roots=self.roots,
            storage_provider=self.provider,
        )

    def onboard_args(self, vault, provider=None):
        args = self.connection_args()
        args.pop("secret_refs")
        return dict(
            **{**args, "storage_provider": self.provider if provider is None else provider},
            secret_values={"api_key": SECRET},
            explicit_secret_refs={},
            set_default=True,
            vault=vault,
        )

    def uncertain_provider(self, *, commit=True):
        selected = self.provider

        class Uncertain:
            @contextmanager
            def session(self, *, readonly=False):
                with selected.session(readonly=readonly) as session:
                    if readonly:
                        yield session
                    else:
                        original = session.transactions.transaction

                        @contextmanager
                        def lose_acknowledgement(**options):
                            try:
                                with original(**options) as scope:
                                    yield scope
                                    if not commit:
                                        raise RuntimeError("injected rollback")
                            except RuntimeError:
                                raise TransactionRollbackOutcomeUnknownError(
                                    "injected rollback acknowledgement loss"
                                ) from None
                            raise TransactionCommitOutcomeUnknownError(
                                "injected acknowledgement loss"
                            )

                        with patch.object(
                            session.transactions, "transaction", lose_acknowledgement
                        ):
                            yield session

        return Uncertain()

    def test_each_connection_mutator_preserves_committed_outcome_unknown(self):
        self.prepare()
        args = {**self.connection_args(), "storage_provider": self.uncertain_provider()}
        with self.assertRaises(commands.ConnectionCommandOutcomeUnknown):
            commands.create_connection(**args)
        created = queries.list_connections(home=self.home, storage_provider=self.provider)
        self.assertEqual(len(created.connections), 1)
        connection_id = created.connections[0].connection_id
        args.pop("connection_type_id")
        with self.assertRaises(commands.ConnectionCommandOutcomeUnknown):
            commands.update_connection(
                **{**args, "display_name": "Unknown updated"}, connection_id=connection_id
            )
        inspected = queries.get_connection(
            home=self.home, connection_id=connection_id, storage_provider=self.provider
        )
        self.assertEqual(inspected.connection.display_name, "Unknown updated")
        common = dict(
            home=self.home,
            connection_id=connection_id,
            command_origin="local.cli",
            storage_provider=self.uncertain_provider(),
        )
        with self.assertRaises(commands.ConnectionCommandOutcomeUnknown):
            commands.set_global_default_connection(**common, connection_type_id=TYPE)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.connections.get_global_default(TYPE).connection_id, connection_id
            )
        with self.assertRaises(commands.ConnectionCommandOutcomeUnknown):
            commands.disable_connection(**common)
        self.assertEqual(
            queries.get_connection(
                home=self.home, connection_id=connection_id, storage_provider=self.provider
            ).connection.status,
            "disabled",
        )

    def delete_args(self, connection_id, vault, provider=None):
        return dict(
            home=self.home,
            connection_id=connection_id,
            command_origin="local.cli",
            vault=vault,
            storage_provider=self.provider if provider is None else provider,
        )

    def read_deleted_connection(self, connection_id):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.connections.get(connection_id), session.events.list_events()

    def test_delete_owned_secret_is_durable_and_retries_without_duplicate_metadata(self):
        self.prepare()
        vault = RecordingSecretVault()
        created = onboarding.onboard_connection(**self.onboard_args(vault))
        first = commands.delete_connection(**self.delete_args(created.connection_id, vault))
        record, events = self.read_deleted_connection(created.connection_id)
        self.assertEqual(first.status, "deleted")
        self.assertEqual(record.status.value, "deleted")
        self.assertEqual(sum(e.event_type == SECRET_DELETED_EVENT_TYPE for e in events), 1)
        self.assertNotIn(SECRET, repr(events))
        second = commands.delete_connection(**self.delete_args(created.connection_id, vault))
        self.assertTrue(second.already_deleted)
        self.assertEqual(self.read_deleted_connection(created.connection_id), (record, events))
        self.assertEqual([c[0] for c in vault.calls], ["store", "delete", "delete"])

    def deletion_fault_provider(self, *, lose_commit=False):
        selected = self.provider
        touched = [False]

        class Faulted:
            @contextmanager
            def session(inner, **kwargs):
                with selected.session(**kwargs) as session:
                    append = session.events.append
                    transaction = session.transaction

                    def record(**values):
                        if values["event_type"] == SECRET_DELETED_EVENT_TYPE:
                            if not lose_commit:
                                raise EventValidationError("synthetic-private-metadata-failure")
                            touched[0] = True
                        return append(**values)

                    @contextmanager
                    def commit():
                        with transaction() as scope:
                            yield scope
                        if touched[0]:
                            touched[0] = False
                            raise TransactionCommitOutcomeUnknownError("synthetic_ack_lost")

                    with (
                        patch.object(session.events, "append", record),
                        patch.object(session, "transaction", commit),
                    ):
                        yield session

        return Faulted()

    def test_delete_metadata_failure_rolls_back_before_vault_cleanup(self):
        self.prepare()
        vault = RecordingSecretVault()
        created = onboarding.onboard_connection(**self.onboard_args(vault))
        before = self.read_deleted_connection(created.connection_id)
        with self.assertRaises(commands.ConnectionCommandError) as caught:
            commands.delete_connection(
                **self.delete_args(created.connection_id, vault, self.deletion_fault_provider())
            )
        self.assertNotIn("synthetic-private", str(caught.exception))
        self.assertEqual(self.read_deleted_connection(created.connection_id), before)
        self.assertEqual([c[0] for c in vault.calls], ["store"])

    def test_stale_runtime_cannot_publish_model_grant(self):
        self.prepare()
        derive = authority_commands.derive_model_inference_authority

        def change_after_load(**kwargs):
            result = derive(**kwargs)
            disable_plugin(
                home=self.home,
                plugin_id=PLUGIN,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            return result

        with (
            patch.object(authority_commands, "derive_model_inference_authority", change_after_load),
            self.assertRaises(authority_commands.ModelInferenceAuthorityCommandError),
        ):
            authority_commands.grant_model_inference_authority(**self.authority_args())
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertFalse(
                any(event.source == "kernel.permissions" for event in session.events.list_events())
            )


class SQLiteConnectionAuthorityTests(ConnectionAuthorityContract, unittest.TestCase):
    setUp = runtime.SQLiteRuntimeStorageTests.setUp
    reopen = runtime.SQLiteRuntimeStorageTests.reopen

    def test_embedding_authority_cli_composes_storage_and_persists_grant_and_revoke(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        from branespace.app.cli.main import main
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.governance.scoped_permissions import (
            ScopedPermissionGrantStatus,
        )

        _, _, args = self.prepare_embedding_authority()
        for operation, status in (("grant", "active"), ("revoke", "revoked")):
            output, error = io.StringIO(), io.StringIO()
            with redirect_stdout(output), redirect_stderr(error):
                result = main(
                    [
                        "model-embedding",
                        "authority",
                        operation,
                        "--home",
                        str(self.home),
                        "--caller-plugin-id",
                        args["caller_plugin_id"],
                        "--provider-id",
                        args["provider_id"],
                        "--model-id",
                        args["model_id"],
                        "--plugin-source-root",
                        str(args["plugin_source_roots"][0]),
                    ]
                )
            self.assertEqual(result, 0, error.getvalue())
            self.assertIn(f"Model embedding authority {operation}: {status}", output.getvalue())
            with self.provider.session(readonly=True) as session, session.read_snapshot():
                records = session.scoped_permissions.list_current_grants(
                    caller_plugin_id=args["caller_plugin_id"],
                    capability_name="model.embed",
                    risk_class=RiskClass.HIGH,
                    status=ScopedPermissionGrantStatus(status),
                    limit=10,
                )
            self.assertEqual(len(records), 1)

    def test_cli_preserves_unknown_authority_outcome_without_internal_details(self):
        import io
        from contextlib import redirect_stderr, redirect_stdout

        from branespace.app.cli.main import main

        for prepare, leaf, error_name in (
            (self.prepare_agent_authority, "agent-runs", "AgentRunAuthorityOutcomeUnknown"),
            (
                self.prepare_embedding_authority,
                "model-embedding",
                "ModelEmbeddingAuthorityOutcomeUnknown",
            ),
        ):
            owner, kind, args = prepare()
            for operation in ("grant", "revoke"):
                argv = [
                    leaf,
                    "authority",
                    operation,
                    "--home",
                    str(self.home),
                    "--plugin-source-root",
                    str(args["plugin_source_roots"][0]),
                ]
                for key in (
                    "caller_plugin_id",
                    "provider_id",
                    "agent_provider_id",
                    "model_provider_id",
                    "model_id",
                ):
                    if key in args:
                        argv.extend(("--" + key.replace("_", "-"), args[key]))
                output, error = io.StringIO(), io.StringIO()
                with (
                    patch(
                        "branespace.app.cli.main." + operation + "_" + kind + "_authority",
                        side_effect=getattr(owner, error_name)("PRIVATE_OUTCOME_DETAIL"),
                    ),
                    redirect_stdout(output),
                    redirect_stderr(error),
                ):
                    result = main(argv)
                self.assertEqual(result, 1)
                self.assertIn("outcome is unknown", error.getvalue())
                self.assertNotIn("PRIVATE_OUTCOME_DETAIL", error.getvalue())
                self.assertEqual(output.getvalue(), "")


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLConnectionAuthorityTests(ConnectionAuthorityContract, unittest.TestCase):
    setUp = runtime.PostgreSQLRuntimeStorageTests.setUp
    reopen = runtime.PostgreSQLRuntimeStorageTests.reopen
