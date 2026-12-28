"""Actual single-Move Run and strict-child ownership on every selected adapter."""

import os
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.core import commands, model_child, terminalization
from branespace.app.services.agents.runs.core.authority_commands import grant_agent_run_authority
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.models.inference import (
    grant_model_inference_authority,
    invoke_prepared_model_inference_provider,
    prepare_model_inference_provider_invocation,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.common.transactions.phase import DeferredStorageSession
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.runs.invocation import strict_model_child_fixture as leaf
from tests.integration.agents.runs.lifecycle.test_terminalization import (
    read_counter,
    write_counting_fixture_plugins,
)
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.plugins import lifecycle as run_fixture


class SelectedModelChildContract:
    def activate_plugins(self, source, *plugin_ids):
        for plugin in plugin_ids:
            values = dict(
                home=self.home,
                plugin_id=plugin,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            install_plugin(plugin_source_roots=(source,), **values)
            enable_plugin(**values)
            result = activate_plugin(plugin_source_roots=(source,), **values)
            self.assertTrue(result.activated, result.failure_code)

    def arrange_model(self):
        self.home = ensure_home(self.home)
        self.root, self.call_log = self.home / "plugins", self.home / "model-calls.log"
        leaf.write_leaf_model_provider(self.root, call_log_path=self.call_log, mode="success")
        leaf.write_agent_model_caller(self.root)
        self.activate_plugins(
            self.root, leaf.MODEL_PROVIDER_PLUGIN_ID, leaf.AGENT_PROVIDER_PLUGIN_ID
        )
        self.change_grant()

    def change_grant(self, *, revoke=False):
        authority = leaf.model_authority_scope()
        with self.provider.session() as session:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            values = dict(
                caller_plugin_id=leaf.AGENT_PROVIDER_PLUGIN_ID,
                capability_name="model.infer",
                risk_class="high",
                authority_scope_schema_id=authority.schema_id,
                authority_scope_digest=authority.digest,
                actor_id="test-user",
            )
            if revoke:
                service.revoke(**values)
            else:
                service.grant(**values, authority_scope=authority.payload)

    def prepare(self):
        prepared = prepare_model_inference_provider_invocation(
            home=self.home,
            caller_plugin_id=leaf.AGENT_PROVIDER_PLUGIN_ID,
            command_origin="local.cli",
            payload=leaf.model_request("owned model fixture"),
            provider_id=leaf.MODEL_PROVIDER_ID,
            plugin_source_roots=(self.root,),
            storage_provider=self.provider,
        )
        self.assertEqual(prepared.preparation.preparation_state, "ready")
        self.assertIs(prepared._storage_provider, self.provider)
        return prepared

    def public_arguments(self, prepared):
        return dict(
            home=self.home,
            caller_plugin_id=leaf.AGENT_PROVIDER_PLUGIN_ID,
            command_origin="local.cli",
            payload=leaf.model_request("owned model fixture"),
            provider_id=leaf.MODEL_PROVIDER_ID,
            plugin_source_roots=(self.root,),
            storage_provider=self.provider,
            runtime_loading_result=prepared.runtime_loading_result,
        )

    def test_public_model_revocation_after_preparation_blocks_dispatch(self):
        self.arrange_model()
        prepared = self.prepare()
        self.change_grant(revoke=True)
        result = invoke_prepared_model_inference_provider(prepared)
        self.assertEqual(result.invocation_state, "admission_denied")
        self.assertEqual(self.calls(), 0)
        self.assertEqual(self.events(prepared), ())

    def events(self, prepared):
        with (
            self.provider.phase_session(readonly=True) as owner,
            owner.admitted_read() as (session, _),
        ):
            events = session.events.list_events_by_type(event_types=leaf.STRICT_CHILD_EVENT_TYPES)
        invocation = prepared.request_envelope.invocation_id
        return tuple(
            event
            for event in events
            if invocation
            in (
                event.payload.get("invocation_id"),
                event.payload.get("child_model_invocation_id"),
            )
        )

    def calls(self):
        return len(self.call_log.read_text().splitlines()) if self.call_log.exists() else 0

    def test_lost_commit_acknowledgement_never_dispatches_or_replays(self):
        self.arrange_model()
        for stage in ("started", "trace"):
            with self.subTest(stage=stage):
                prepared, before = self.prepare(), self.calls()
                with leaf.strict_stage_failure(
                    stage,
                    TransactionCommitOutcomeUnknownError("controlled lost acknowledgement"),
                    persist_target=True,
                ):
                    attempt = leaf.execute_child(prepared)
                self.assertEqual(attempt.attempt_state, "outcome_unknown")
                self.assertEqual(len(self.events(prepared)), 2 if stage == "started" else 4)
                self.assertEqual(self.calls() - before, int(stage == "trace"))
                self.assertIsNone(attempt.provider_result.response_envelope)

    def test_revocation_committed_after_claim_blocks_dispatch(self):
        self.arrange_model()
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

    def arrange_run(self):
        self.home = ensure_home(self.home)
        source = self.home / "run-plugins"
        self.agent_counter, self.model_counter = (
            self.home / "agent-count",
            self.home / "model-count",
        )
        write_counting_fixture_plugins(
            source,
            behavior="success",
            agent_counter=self.agent_counter,
            model_counter=self.model_counter,
        )
        self.activate_plugins(
            source,
            run_fixture.MODEL_PLUGIN_ID,
            run_fixture.AGENT_PLUGIN_ID,
            run_fixture.CALLER_PLUGIN_ID,
        )
        authority = dict(
            home=self.home,
            plugin_source_roots=(source,),
            command_origin="local.cli",
            storage_provider=self.provider,
            model_id=run_fixture.MODEL_ID,
        )
        grant_model_inference_authority(
            **authority,
            caller_plugin_id=run_fixture.AGENT_PLUGIN_ID,
            provider_id=run_fixture.MODEL_PROVIDER_ID,
        )
        run = dict(
            **authority,
            caller_plugin_id=run_fixture.CALLER_PLUGIN_ID,
            agent_provider_id=run_fixture.AGENT_PROVIDER_ID,
            model_provider_id=run_fixture.MODEL_PROVIDER_ID,
        )
        grant_agent_run_authority(**run)
        return dict(
            **run,
            request_payload={"schema_version": 1, "goal": [{"type": "text", "text": "owned Run"}]},
        )

    def assert_run(self, result, expected_state):
        self.assertEqual(read_counter(self.agent_counter), 1)
        self.assertEqual(read_counter(self.model_counter), 1)
        facts = terminalization.read_agent_run_facts(
            app_home=self.home,
            storage_provider=self.provider,
            job_id=result.job_id,
        )
        self.assertEqual(facts.validation_state, expected_state, facts.errors)
        return facts

    def test_public_run_lost_terminal_commit_acknowledgement_never_replays(self):
        arguments = self.arrange_run()
        original = DeferredStorageSession.admitted_transaction
        validate = terminalization._validate_terminal_receipt
        scopes = []

        def receipt(**kwargs):
            facts = validate(**kwargs)
            scopes.append(kwargs["scope"])
            return facts

        @contextmanager
        def lost(owner, **kwargs):
            with original(owner, **kwargs) as values:
                yield values
            if any(values[1] is scope for scope in scopes):
                raise TransactionCommitOutcomeUnknownError(
                    "controlled lost terminal acknowledgement"
                )

        with (
            patch.object(terminalization, "_validate_terminal_receipt", receipt),
            patch.object(DeferredStorageSession, "admitted_transaction", lost),
        ):
            result = commands.invoke_agent_run(**arguments)
        self.assertEqual(result.invocation_state, "outcome_unknown", result.invocation_reason)
        self.assertIsNone(result.response_envelope)
        self.assertEqual(len(scopes), 1)
        self.assert_run(result, "completed")

    def test_public_run_lost_terminal_cleanup_never_replays(self):
        arguments = self.arrange_run()
        original, scopes = type(self.provider).phase_session, []
        validate = terminalization._validate_terminal_receipt

        def receipt(**kwargs):
            facts = validate(**kwargs)
            scopes.append(kwargs["scope"])
            return facts

        @contextmanager
        def lost(provider, **kwargs):
            before = len(scopes)
            with original(provider, **kwargs) as owner:
                yield owner
            if len(scopes) != before:
                raise RuntimeError("controlled terminal lease cleanup failure")

        with (
            patch.object(terminalization, "_validate_terminal_receipt", receipt),
            patch.object(type(self.provider), "phase_session", lost),
        ):
            result = commands.invoke_agent_run(**arguments)
        self.assertEqual(result.invocation_state, "outcome_unknown", result.invocation_reason)
        self.assertIsNone(result.response_envelope)
        self.assertEqual(len(scopes), 1)
        self.assert_run(result, "completed")


class SQLiteSelectedModelChildTests(SelectedModelChildContract, unittest.TestCase):
    reopen = runtime_fixture.SQLiteRuntimeStorageTests.reopen
    setUp = runtime_fixture.SQLiteRuntimeStorageTests.setUp


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedModelChildTests(SelectedModelChildContract, unittest.TestCase):
    reopen = runtime_fixture.PostgreSQLRuntimeStorageTests.reopen
    setUp = runtime_fixture.PostgreSQLRuntimeStorageTests.setUp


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


class MySQLSelectedModelChildTests(
    SelectedModelChildContract,
    _NativeSelectedModelChildFixture,
    MySQLRestoreFixture,
):
    fixture_type = MySQLRestoreFixture


class OracleSelectedModelChildTests(
    SelectedModelChildContract,
    _NativeSelectedModelChildFixture,
    OracleRestoreFixture,
):
    fixture_type = OracleRestoreFixture


class SQLServerSelectedModelChildTests(
    SelectedModelChildContract,
    _NativeSelectedModelChildFixture,
    SQLServerRestoreFixture,
):
    fixture_type = SQLServerRestoreFixture
