"""Memory authority through selected native storage and real plugin contracts."""

import os
import unittest
from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.memory.operation_authority import authority_checks, invocation_events
from branespace.app.services.memory.operation_authority import authority_commands as owner
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.memory.operations import operation_plans as fixtures
from tests.support.plugins.catalog import CORE_PLUGIN_SOURCE_ROOT


class MemoryAuthorityStorageContract:
    activate = runtime_fixture.RuntimeStorageContract.activate

    def prepare(self):
        root = self.home / "memory-sources"
        fixtures._write_caller(root)
        calls = tuple(fixtures._write_provider(root, provider_number=n) for n in (1, 2))
        self.roots = (CORE_PLUGIN_SOURCE_ROOT, root)
        for plugin in (
            fixtures.PROVIDER_ONE_PLUGIN_ID,
            fixtures.PROVIDER_TWO_PLUGIN_ID,
            fixtures.CALLER_PLUGIN_ID,
        ):
            self.assertTrue(self.activate(plugin, self.roots).activated)
        runtime = load_plugin_runtime_providers(
            home=self.home, plugin_source_roots=self.roots, storage_provider=self.provider
        )
        self.fixture = fixtures._Fixture(self.home, root, runtime, calls)
        self.addCleanup(lambda: self.assertEqual(fixtures._total_calls(self.fixture), 0))

    def arguments(self, role, *, provider=None):
        return dict(
            home=self.home,
            storage_provider=self.provider if provider is None else provider,
            caller_plugin_id=fixtures.CALLER_PLUGIN_ID,
            selection=getattr(fixtures, "_" + role + "_selection")(
                self.fixture, provider_number=1, ordinal=0, required=True
            ),
            command_origin="local.cli",
            plugin_source_roots=self.roots,
        )

    def current(self, result):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            record = session.scoped_permissions.get(
                caller_plugin_id=result.caller_plugin_id,
                capability_name=result.capability_name,
                risk_class=RiskClass.HIGH,
                authority_scope_schema_id=result.authority_scope_schema_id,
                authority_scope_digest=result.authority_scope_digest,
            )
            return record, session.events.list_events()

    def events(self):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events()

    def test_grant_revoke_reopen_and_idempotence_preserve_exact_scopes(self):
        self.prepare()
        granted = []
        for role in ("observe", "recall"):
            grant = getattr(owner, "grant_memory_" + role + "_authority")
            revoke = getattr(owner, "revoke_memory_" + role + "_authority")
            args = self.arguments(role)
            first = grant(**args)
            granted.append(first)
            self.assertEqual(self.current(first)[0].status.value, "active")
            before = self.events()
            self.assertTrue(grant(**args).already_granted)
            self.assertEqual(self.events(), before)
            self.assertTrue(revoke(**{**args, "storage_provider": self.reopen()}).grant_found)
            self.assertEqual(self.current(first)[0].status.value, "revoked")
            before = self.events()
            self.assertTrue(revoke(**args).already_revoked)
            self.assertEqual(self.events(), before)
            self.assertTrue(grant(**args).reactivated)
        owner.revoke_memory_observe_authority(**self.arguments("observe"))
        self.assertEqual(self.current(granted[0])[0].status.value, "revoked")
        self.assertEqual(self.current(granted[1])[0].status.value, "active")

    def test_lost_commit_acknowledgement_keeps_durable_authority(self):
        self.prepare()
        selected = self.provider

        class LostAcknowledgement:
            def __getattr__(self, name):
                return getattr(selected, name)

            @contextmanager
            def session(self, **kwargs):
                with selected.session(**kwargs) as session:
                    yield session
                if not kwargs.get("readonly", False):
                    raise ConversationStorageError("synthetic-private-close-failure")

        for role in ("observe", "recall"):
            grant = getattr(owner, "grant_memory_" + role + "_authority")
            revoke = getattr(owner, "revoke_memory_" + role + "_authority")
            args = self.arguments(role, provider=LostAcknowledgement())
            with self.assertRaisesRegex(
                owner.MemoryOperationAuthorityCommandError, "grant outcome is unknown"
            ):
                grant(**args)
            first = grant(**self.arguments(role))
            self.assertTrue(first.already_granted)
            with self.assertRaisesRegex(
                owner.MemoryOperationAuthorityCommandError, "revoke outcome is unknown"
            ):
                revoke(**args)
            self.assertEqual(self.current(first)[0].status.value, "revoked")

    def test_stale_runtime_cannot_grant_or_revoke(self):
        self.prepare()
        for role in ("observe", "recall"):
            grant = getattr(owner, "grant_memory_" + role + "_authority")
            revoke = getattr(owner, "revoke_memory_" + role + "_authority")
            args = self.arguments(role)
            original = grant(**args)
            derive_name = "_derive_" + role + "_authority"
            derive = getattr(owner, derive_name)

            def changed(derive=derive, **values):
                derived = derive(**values)
                disable_plugin(
                    home=self.home,
                    plugin_id=fixtures.CALLER_PLUGIN_ID,
                    command_origin="local.cli",
                    storage_provider=self.provider,
                )
                return derived

            with (
                patch.object(owner, derive_name, changed),
                self.assertRaises(owner.MemoryOperationAuthorityCommandError),
            ):
                revoke(**args)
            self.assertEqual(self.current(original)[0].status.value, "active")
            self.activate(fixtures.CALLER_PLUGIN_ID, self.roots)
            revoke(**args)
            with (
                patch.object(owner, derive_name, changed),
                self.assertRaises(owner.MemoryOperationAuthorityCommandError),
            ):
                grant(**args)
            self.assertEqual(self.current(original)[0].status.value, "revoked")
            self.activate(fixtures.CALLER_PLUGIN_ID, self.roots)

    def test_foreign_provider_and_history_are_rejected_before_mutation(self):
        self.prepare()
        for role in ("observe", "recall"):
            derive_name = "_derive_" + role + "_authority"
            derive = getattr(owner, derive_name)
            for changed in ("provider", "history"):

                def substitute(derive=derive, changed=changed, **values):
                    derived = derive(**values)
                    publication = derived.runtime._publication_metadata
                    if changed == "provider":
                        publication = replace(publication, storage_provider=object())
                    else:
                        history_id = str(uuid4())
                        history = publication.history
                        publication = replace(
                            publication,
                            history=replace(
                                history,
                                history_id=history_id,
                                identity=replace(history.identity, history_id=history_id),
                            ),
                        )
                    return replace(
                        derived, runtime=replace(derived.runtime, _publication_metadata=publication)
                    )

                for operation in ("grant", "revoke"):
                    before = self.events()
                    with (
                        self.subTest(role=role, changed=changed, operation=operation),
                        patch.object(owner, derive_name, substitute),
                        self.assertRaises(owner.MemoryOperationAuthorityCommandError),
                    ):
                        getattr(owner, operation + "_memory_" + role + "_authority")(
                            **self.arguments(role)
                        )
                    self.assertEqual(self.events(), before)

    def test_lane_grant_and_audit_reads_keep_history_without_global_invalidation(self):
        self.prepare()
        args = self.arguments("observe")
        owner.grant_memory_observe_authority(**args)
        derived = owner._derive_observe_authority(
            **{key: value for key, value in args.items() if key != "command_origin"},
            failure_reason="fixture authority unavailable",
        )

        def inspect(runtime):
            return authority_checks._inspect_current_memory_observe_authority(
                app_home=self.home, runtime_snapshot=runtime, participant=derived.prepared
            )

        disable_plugin(
            home=self.home,
            plugin_id=fixtures.PROVIDER_TWO_PLUGIN_ID,
            command_origin="local.cli",
            storage_provider=self.provider,
        )
        self.assertEqual(inspect(derived.runtime).value, "ready")
        self.assertEqual(
            invocation_events._capture_event_storage(derived.app_home, derived.runtime)[1],
            derived.runtime._publication_metadata.history,
        )
        publication = derived.runtime._publication_metadata
        history_id = str(uuid4())
        foreign_history = replace(
            publication.history,
            history_id=history_id,
            identity=replace(publication.history.identity, history_id=history_id),
        )
        before = self.events()
        for change in (
            {"home": self.home / "foreign"},
            {"history": foreign_history},
            {"history": None},
        ):
            with self.subTest(change=tuple(change)):
                foreign = replace(
                    derived.runtime,
                    _publication_metadata=replace(publication, **change),
                )
                self.assertEqual(inspect(foreign).value, "unavailable")
                if change.get("history", foreign_history) is None or "home" in change:
                    with self.assertRaises(RuntimeError):
                        invocation_events._capture_event_storage(derived.app_home, foreign)
                with self.assertRaises(RuntimeError):
                    invocation_events._record_memory_operation_intent(
                        app_home=derived.app_home,
                        operation_id=str(uuid4()),
                        parent_operation_id=str(uuid4()),
                        participant=derived.prepared,
                        runtime_snapshot=foreign,
                    )
                self.assertEqual(self.events(), before)
        owner.revoke_memory_observe_authority(**args)
        self.assertEqual(inspect(derived.runtime).value, "denied")


class SQLiteMemoryAuthorityStorageTests(MemoryAuthorityStorageContract, unittest.TestCase):
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp
    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLMemoryAuthorityStorageTests(MemoryAuthorityStorageContract, unittest.TestCase):
    reopen = native.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.addCleanup(self.drop_namespace)

    def drop_namespace(self):
        from psycopg import sql

        from branespace.data_layer.postgresql.database.connection import open_connection

        with open_connection(self.destination) as connection:
            connection.execute(
                sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(self.destination.namespace))
            )
