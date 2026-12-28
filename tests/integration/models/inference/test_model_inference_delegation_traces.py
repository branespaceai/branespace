from __future__ import annotations

import os
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.governance.capabilities.invocation_traces import (
    list_capability_invocation_traces,
)
from branespace.app.services.models.inference import (
    invoke_model_inference_with_trace,
    read_model_invocation_terminal_event_after,
)
from branespace.app.services.models.inference.invocation_event_queries import (
    inspect_model_invocation_delegated_model_inference_links,
)
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.relations.store import read_relations_for_target
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.branes import (
    RelationTargetType,
)
from tests.integration.substrate.local_access import test_cli_conversation_inspection as cli_fixture
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.integration.substrate.runtime.test_managed_storage_bootstrap import (
    PostgreSQLSelectedCliFixture,
)
from tests.support.models.inference_invocations import (
    assert_delegation_relation_participants,
)
from tests.support.models.inference_provider import (
    DOWNSTREAM_MODEL_PROVIDER_ID,
    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
    MODEL_CALLER_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    MODEL_PROVIDER_PLUGIN_ID,
    delegated_model_inputs,
    delegating_model_home,
    grant_model_infer,
    model_request,
    write_model_caller_fixture,
    write_model_provider_fixture,
)
from tests.support.substrate.cli import LocalCliTestCase
from tests.support.substrate.home import sqlite_storage_provider

DELEGATED_MODEL_INFERENCE_RELATION_TYPE = "core.model_invocation.delegated_model_inference"


def _invoke_bound_model(home: Path, source: Path, message: str):
    return invoke_model_inference_with_trace(**delegated_model_inputs(home, source, message))


def _delegation_evidence(home: Path, traced):
    traces = list_capability_invocation_traces(
        storage_provider=sqlite_storage_provider(home), home=home
    ).traces
    parent_request = traced.invocation_result.request_envelope
    assert parent_request is not None
    parent_terminal = read_model_invocation_terminal_event_after(
        storage_provider=sqlite_storage_provider(home),
        invocation_id=parent_request.invocation_id,
        after_sequence=0,
    )
    assert parent_terminal is not None
    relations = read_relations_for_target(
        database_path(home),
        target_type=RelationTargetType.EVENT.value,
        target_id=parent_terminal.event_id,
        limit=10,
    )
    delegations = [
        relation
        for relation in relations
        if relation.relation_type == DELEGATED_MODEL_INFERENCE_RELATION_TYPE
    ]
    return traces[-2], parent_terminal, delegations


class ModelInferenceInvocationTests(unittest.TestCase):
    def test_bound_model_delegation_records_relation_for_denied_child_trace(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home, source, _, downstream_calls = delegating_model_home(
                Path(tmpdir), delegate_to_bound_model=True
            )
            grant_model_infer(app_home)

            traced = _invoke_bound_model(app_home, source, "delegated denied relation")
            child_trace, parent_terminal, delegations = _delegation_evidence(app_home, traced)
            inspected = inspect_model_invocation_delegated_model_inference_links(
                home=app_home,
                storage_provider=sqlite_storage_provider(app_home),
                model_invocation_event_id=parent_terminal.event_id,
            )
            downstream_call_log_exists = downstream_calls.exists()

        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertIsNone(traced.invocation_result.response_envelope)
        self.assertEqual(child_trace.invocation_state, "admission_denied")
        self.assertEqual(child_trace.caller_plugin_id, MODEL_PROVIDER_PLUGIN_ID)
        self.assertEqual(child_trace.selected_provider_id, DOWNSTREAM_MODEL_PROVIDER_ID)
        self.assertFalse(downstream_call_log_exists)
        self.assertEqual(len(delegations), 1)
        self.assertEqual(inspected.relation_count, 1)
        self.assertIsNone(inspected.relations[0].relation_error)
        self.assertIsNone(inspected.relations[0].child_trace_event.invocation_id)
        assert_delegation_relation_participants(
            self,
            delegations[0],
            parent_event_id=parent_terminal.event_id,
            child_trace_event_id=child_trace.event_id,
        )


class SelectedCompositeDelegationContract:
    def configure(self, *, child_grant=True, **primary_options):
        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.app.services.extensions.management.lifecycle import (
            activate_plugin,
            enable_plugin,
            install_plugin,
        )
        from branespace.kernel.domain.governance.permissions import RiskClass
        from branespace.kernel.domain.models.model_inference_authority import (
            ModelInferenceAuthorityScope,
        )
        from branespace.kernel.services.permissions.scoped_grants import (
            ScopedPermissionGrantService,
        )
        from tests.support.models import inference_provider as fixture

        if not hasattr(self, "provider"):
            selected = self.enterContext(select_core_storage(self.home))
            self.provider = selected.conversation_storage()
        self.plugins = self.root / "composite-plugins"
        self.primary_calls = self.root / "primary-calls"
        self.child_calls = self.root / "child-calls"
        write_model_provider_fixture(
            self.plugins,
            call_log_path=self.primary_calls,
            delegate_to_bound_model=True,
            requires_model_infer=True,
            **primary_options,
        )
        write_model_provider_fixture(
            self.plugins,
            plugin_dir_name="downstream_model_provider",
            plugin_id=DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
            provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
            call_log_path=self.child_calls,
        )
        write_model_caller_fixture(self.plugins)
        for plugin_id in (
            MODEL_PROVIDER_PLUGIN_ID,
            DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
            MODEL_CALLER_PLUGIN_ID,
        ):
            for command in (install_plugin, enable_plugin, activate_plugin):
                arguments = dict(
                    home=self.home,
                    plugin_id=plugin_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    storage_provider=self.provider,
                )
                if command is not enable_plugin:
                    arguments["plugin_source_roots"] = (self.plugins,)
                command(**arguments)
        grants = [
            (MODEL_CALLER_PLUGIN_ID, MODEL_PROVIDER_ID, MODEL_PROVIDER_PLUGIN_ID, True),
            (
                MODEL_CALLER_PLUGIN_ID,
                DOWNSTREAM_MODEL_PROVIDER_ID,
                DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                False,
            ),
        ]
        if child_grant:
            grants.append(
                (
                    MODEL_PROVIDER_PLUGIN_ID,
                    DOWNSTREAM_MODEL_PROVIDER_ID,
                    DOWNSTREAM_MODEL_PROVIDER_PLUGIN_ID,
                    False,
                )
            )
        for caller, provider, plugin, composite in grants:
            authority = ModelInferenceAuthorityScope.from_parts(
                provider_id=provider,
                provider_plugin_id=plugin,
                provider_class="composite_model"
                if composite
                else fixture.FIXTURE_MODEL_PROVIDER_CLASS,
                model_id="deterministic.echo",
                data_egress_class="delegated"
                if composite
                else fixture.FIXTURE_MODEL_DATA_EGRESS_CLASS,
                connection_type_id=None if composite else fixture.FIXTURE_MODEL_CONNECTION_TYPE_ID,
            )
            with self.provider.session() as session:
                ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session.transactions,
                ).grant(
                    caller_plugin_id=caller,
                    capability_name="model.infer",
                    risk_class=RiskClass.HIGH,
                    authority_scope_schema_id=authority.schema_id,
                    authority_scope=authority.payload,
                    authority_scope_digest=authority.digest,
                    actor_id="test-user",
                )

    def invoke(self, *, provider=None):
        return invoke_model_inference_with_trace(
            home=self.home,
            storage_provider=self.provider if provider is None else provider,
            caller_plugin_id=MODEL_CALLER_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            payload=model_request("private composite input"),
            provider_id=MODEL_PROVIDER_ID,
            downstream_provider_id=DOWNSTREAM_MODEL_PROVIDER_ID,
            plugin_source_roots=(self.plugins,),
        )

    def evidence(self, traced):
        invocation_id = traced.invocation_result.request_envelope.invocation_id
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            terminal = session.events.list_events_by_type(
                event_types=(
                    "kernel.model.invocation.completed",
                    "kernel.model.invocation.failed",
                    "kernel.model.invocation.response_invalid",
                ),
                invocation_id=invocation_id,
            )
            all_events = session.events.list_events()
            relations = tuple(
                row.relation
                for row in session.relations.read_results_by_types(
                    relation_types=(DELEGATED_MODEL_INFERENCE_RELATION_TYPE,),
                    limit=100,
                )
            )
        return terminal, relations, all_events

    def test_denied_child_has_failed_parent_and_no_child_dispatch(self):
        self.configure(child_grant=False)
        traced = self.invoke()
        self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
        self.assertIsNone(traced.invocation_result.response_envelope)
        terminal, relations, events = self.evidence(traced)
        self.assertEqual(len(terminal), 1)
        self.assertEqual(len(relations), 1)
        child = next(
            e
            for e in events
            if e.event_type == "kernel.capability.invocation.traced"
            and e.actor_id == MODEL_PROVIDER_PLUGIN_ID
        )
        self.assertEqual(child.payload["invocation_state"], "admission_denied")
        self.assertFalse(self.child_calls.exists())
        self.assertEqual(self.primary_calls.read_text(), "called\n")

    def faulted_delegation(self, *, target, fault):
        from branespace.app.services.models.inference import commands, delegation_runtime
        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
        from branespace.kernel.ports.substrate.transactions import (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        )

        self.configure()
        provider = self.provider
        intercepted = []

        active = False
        method = (
            "record_delegation_intent_event"
            if target == "intent"
            else "finalize_composite_model_delegation"
        )
        original_operation = getattr(delegation_runtime, method)

        def operation(**values):
            nonlocal active
            active = True
            try:
                return original_operation(**values)
            finally:
                active = False

        class InterruptedProvider:
            def __getattr__(self, name):
                return getattr(provider, name)

            @contextmanager
            def phase_session(self, **options):
                selected = active and not intercepted
                try:
                    with provider.phase_session(**options) as owner:

                        class Phase:
                            def __getattr__(self, name):
                                return getattr(owner, name)

                            @contextmanager
                            def admitted_transaction(self, **kwargs):
                                try:
                                    with owner.admitted_transaction(**kwargs) as values:
                                        yield values
                                        if selected:
                                            intercepted.append(target)
                                            if fault in (
                                                "rollback",
                                                "rollback_ack",
                                                "rollback_cleanup",
                                            ):
                                                raise ConversationStorageError(
                                                    "private rollback diagnostic"
                                                )
                                except ConversationStorageError:
                                    if selected and fault == "rollback_ack":
                                        raise TransactionRollbackOutcomeUnknownError(
                                            "private rollback diagnostic"
                                        ) from None
                                    raise
                                if selected and fault == "commit_ack":
                                    raise TransactionCommitOutcomeUnknownError(
                                        "private commit diagnostic"
                                    )

                        yield Phase()
                finally:
                    if selected and fault in ("cleanup", "rollback_cleanup"):
                        raise RuntimeError("private cleanup diagnostic")

        boundary = delegation_runtime if target == "intent" else commands
        with patch.object(boundary, method, operation):
            traced = self.invoke(provider=InterruptedProvider())
        self.assertEqual(intercepted, [target])
        self.assertEqual(self.primary_calls.read_text(), "called\n")
        self.assertIsNone(traced.invocation_result.response_envelope)
        self.assertNotIn("private", traced.invocation_result.invocation_reason)
        terminal, relations, events = self.evidence(traced)
        intent = [
            e for e in events if e.event_type == "kernel.model.inference.delegation.intent_recorded"
        ]
        if target == "intent":
            self.assertFalse(self.child_calls.exists())
            self.assertEqual(len(intent), 0 if fault == "rollback" else 1)
            self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
            self.assertEqual(len(terminal), 1)
            self.assertEqual(terminal[0].payload["terminal_state"], "failed")
            self.assertEqual(relations, ())
        else:
            self.assertEqual(self.child_calls.read_text(), "called\n")
            if fault == "rollback":
                self.assertEqual(traced.invocation_result.invocation_state, "provider_failed")
                self.assertEqual(len(terminal), 1)
                self.assertEqual(terminal[0].payload["terminal_state"], "failed")
                self.assertEqual(relations, ())
            else:
                self.assertEqual(traced.invocation_result.invocation_state, "outcome_unknown")
                self.assertEqual(traced.trace_state, "failed")
                self.assertIn("unconfirmed", traced.invocation_result.invocation_reason)
                expected = 0 if fault in ("rollback_ack", "rollback_cleanup") else 1
                self.assertEqual(len(terminal), expected)
                self.assertEqual(len(relations), expected)
                if terminal:
                    self.assertEqual(terminal[0].payload["terminal_state"], "completed")
                parent_id = traced.invocation_result.request_envelope.invocation_id
                self.assertFalse(
                    any(
                        e.event_type == "kernel.capability.invocation.traced"
                        and e.payload.get("invocation_id") == parent_id
                        for e in events
                    )
                )

    def test_intent_rollback_prevents_child_dispatch(self):
        self.faulted_delegation(target="intent", fault="rollback")

    def test_unacknowledged_intent_commit_prevents_child_dispatch(self):
        self.faulted_delegation(target="intent", fault="commit_ack")

    def test_settlement_rollback_records_one_failed_parent(self):
        self.faulted_delegation(target="settlement", fault="rollback")

    def test_unacknowledged_settlement_preserves_unknown_without_second_terminal(self):
        self.faulted_delegation(target="settlement", fault="commit_ack")

    def test_failed_rollback_cleanup_does_not_start_a_replacement_terminal(self):
        self.faulted_delegation(target="settlement", fault="rollback_cleanup")


class SQLiteSelectedCompositeDelegationTests(SelectedCompositeDelegationContract, LocalCliTestCase):
    setUp = cli_fixture.SQLiteSelectedConversationCliTests.setUp


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_TLS_ROOT"), "requires disposable TLS PostgreSQL"
)
class PostgreSQLSelectedCompositeDelegationTests(
    SelectedCompositeDelegationContract,
    PostgreSQLSelectedCliFixture,
    unittest.TestCase,
):
    pass


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLOwnedCompositeTests(SelectedCompositeDelegationContract, unittest.TestCase):
    reopen = runtime_fixture.PostgreSQLRuntimeStorageTests.reopen

    def setUp(self):
        runtime_fixture.PostgreSQLRuntimeStorageTests.setUp(self)
        self.root = self.home


class _NativeCompositeFixture:
    def setUp(self):
        from branespace.bootstrap.home.paths import ensure_home
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        fixture = self.fixture_type()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.home = ensure_home(Path(self.enterContext(tempfile.TemporaryDirectory())))
        self.root = self.home
        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        provider = fixture.provider()
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.provider = replace(provider, expected_history=history)


class MySQLOwnedCompositeTests(
    SelectedCompositeDelegationContract, _NativeCompositeFixture, MySQLRestoreFixture
):
    fixture_type = MySQLRestoreFixture


class OracleOwnedCompositeTests(
    SelectedCompositeDelegationContract, _NativeCompositeFixture, OracleRestoreFixture
):
    fixture_type = OracleRestoreFixture


class SQLServerOwnedCompositeTests(
    SelectedCompositeDelegationContract,
    _NativeCompositeFixture,
    SQLServerRestoreFixture,
):
    fixture_type = SQLServerRestoreFixture


if __name__ == "__main__":
    unittest.main()
