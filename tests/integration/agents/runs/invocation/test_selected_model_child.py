"""The actual strict child uses the same owned writers on each selected adapter."""

import os
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.core import model_child
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.models.inference import prepare_model_inference_provider_invocation
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.runs.invocation import strict_model_child_fixture as leaf
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class SelectedModelChildContract:
    def arrange(self):
        self.home = ensure_home(self.home)
        self.root, self.call_log = self.home / "plugins", self.home / "model-calls.log"
        leaf.write_leaf_model_provider(self.root, call_log_path=self.call_log, mode="success")
        leaf.write_agent_model_caller(self.root)
        for plugin in (leaf.MODEL_PROVIDER_PLUGIN_ID, leaf.AGENT_PROVIDER_PLUGIN_ID):
            values = dict(home=self.home, plugin_id=plugin, command_origin="local.cli",
                          storage_provider=self.provider)
            install_plugin(plugin_source_roots=(self.root,), **values)
            enable_plugin(**values)
            result = activate_plugin(plugin_source_roots=(self.root,), **values)
            self.assertTrue(result.activated, result.failure_code)
        self.change_grant()

    def change_grant(self, *, revoke=False):
        authority = leaf.model_authority_scope()
        with self.provider.session() as session:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions, events=session.events,
                transactions=session.transactions,
            )
            values = dict(caller_plugin_id=leaf.AGENT_PROVIDER_PLUGIN_ID,
                          capability_name="model.infer", risk_class="high",
                          authority_scope_schema_id=authority.schema_id,
                          authority_scope_digest=authority.digest, actor_id="test-user")
            if revoke:
                service.revoke(**values)
            else:
                service.grant(**values, authority_scope=authority.payload)

    def prepare(self):
        prepared = prepare_model_inference_provider_invocation(
            home=self.home, caller_plugin_id=leaf.AGENT_PROVIDER_PLUGIN_ID,
            command_origin="local.cli", payload=leaf.model_request("owned model fixture"),
            provider_id=leaf.MODEL_PROVIDER_ID, plugin_source_roots=(self.root,),
            storage_provider=self.provider,
        )
        self.assertEqual(prepared.preparation.preparation_state, "ready")
        self.assertIs(prepared._storage_provider, self.provider)
        return prepared

    def events(self, prepared):
        with self.provider.phase_session(readonly=True) as owner, owner.admitted_read() as (session, _):
            events = session.events.list_events_by_type(event_types=leaf.STRICT_CHILD_EVENT_TYPES)
        invocation = prepared.request_envelope.invocation_id
        return tuple(event for event in events if invocation in (
            event.payload.get("invocation_id"), event.payload.get("child_model_invocation_id"),
        ))

    def calls(self):
        return len(self.call_log.read_text().splitlines()) if self.call_log.exists() else 0

    def test_success_uses_one_claim_and_one_settlement(self):
        prepared = self.prepare()
        original = type(self.provider).phase_session
        cuts = []

        @contextmanager
        def counted(provider, **kwargs):
            self.assertIs(provider, self.provider)
            cuts.append(kwargs.get("readonly", False))
            with original(provider, **kwargs) as owner:
                yield owner

        with (
            patch.object(type(self.provider), "phase_session", counted),
            patch.object(type(self.provider), "session", side_effect=AssertionError("unowned acquisition")),
        ):
            attempt = leaf.execute_child(prepared)
        self.assertEqual(attempt.attempt_state, "succeeded")
        self.assertEqual(cuts, [False, True, False])
        self.assertEqual(self.events(prepared), (
            attempt.intent_event, attempt.started_event, attempt.terminal_event, attempt.trace_event,
        ))
        self.assertEqual(self.calls(), 1)

    def test_either_append_failure_rolls_back_its_entire_pair(self):
        for stage in ("intent", "started", "terminal", "trace"):
            with self.subTest(stage=stage):
                prepared, before = self.prepare(), self.calls()
                with leaf.strict_stage_failure(stage, RuntimeError("controlled rollback")):
                    attempt = leaf.execute_child(prepared)
                claimed = stage in {"terminal", "trace"}
                self.assertEqual(attempt.attempt_state, "provenance_invalid" if claimed else "unavailable")
                self.assertEqual(self.events(prepared),
                                 (attempt.intent_event, attempt.started_event) if claimed else ())
                self.assertEqual(self.calls() - before, int(claimed))

    def test_lost_commit_acknowledgement_never_dispatches_or_replays(self):
        for stage in ("started", "trace"):
            with self.subTest(stage=stage):
                prepared, before = self.prepare(), self.calls()
                with leaf.strict_stage_failure(
                    stage, TransactionCommitOutcomeUnknownError("controlled lost acknowledgement"),
                    persist_target=True,
                ):
                    attempt = leaf.execute_child(prepared)
                self.assertEqual(attempt.attempt_state, "outcome_unknown")
                self.assertEqual(len(self.events(prepared)), 2 if stage == "started" else 4)
                self.assertEqual(self.calls() - before, int(stage == "trace"))
                self.assertIsNone(attempt.provider_result.response_envelope)

    def test_revocation_committed_after_claim_blocks_dispatch(self):
        prepared = self.prepare()
        original = model_child.RunStorage.write

        @contextmanager
        def revoke_after_claim(owner, operation):
            with original(owner, operation) as phase:
                yield phase
            if operation == "single_model.claim":
                self.change_grant(revoke=True)

        with patch.object(model_child.RunStorage, "write", revoke_after_claim):
            attempt = leaf.execute_child(prepared)
        self.assertEqual(attempt.attempt_state, "authority_denied")
        self.assertEqual(self.events(prepared), (attempt.intent_event, attempt.started_event))
        self.assertEqual(self.calls(), 0)


class SQLiteSelectedModelChildTests(SelectedModelChildContract, unittest.TestCase):
    reopen = runtime_fixture.SQLiteRuntimeStorageTests.reopen

    def setUp(self):
        runtime_fixture.SQLiteRuntimeStorageTests.setUp(self)
        self.arrange()


@unittest.skipUnless(os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required")
class PostgreSQLSelectedModelChildTests(SelectedModelChildContract, unittest.TestCase):
    reopen = runtime_fixture.PostgreSQLRuntimeStorageTests.reopen

    def setUp(self):
        runtime_fixture.PostgreSQLRuntimeStorageTests.setUp(self)
        self.arrange()


class _NativeSelectedModelChildFixture:
    def setUp(self):
        fixture = self.fixture_type()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        provider = fixture.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.provider = replace(provider, expected_history=history)
        self.arrange()


class MySQLSelectedModelChildTests(
    SelectedModelChildContract, _NativeSelectedModelChildFixture, MySQLRestoreFixture,
):
    fixture_type = MySQLRestoreFixture


class OracleSelectedModelChildTests(
    SelectedModelChildContract, _NativeSelectedModelChildFixture, OracleRestoreFixture,
):
    fixture_type = OracleRestoreFixture


class SQLServerSelectedModelChildTests(
    SelectedModelChildContract, _NativeSelectedModelChildFixture, SQLServerRestoreFixture,
):
    fixture_type = SQLServerRestoreFixture
