"""Closed context facts preserve private ownership and fresh callback authority."""

import os
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.models.context.sources import ConversationContextOwner
from branespace.kernel.ports.governance.authority_storage import RuntimeAuthorityRequest
from branespace.kernel.ports.models.currentness import ContextCurrentnessRequest
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.storage.test_currentness import SelectedWorkerFixture
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    CurrentnessFactsContract,
    _NativeFactsFixture,
)
from tests.integration.models.context_storage.history import ContextHistoryReadContract
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.models.context_publication import (
    assert_model_disclosure_reads_scoped_grants_context_and_admission_together,
)


class ContextFactsContract(ContextHistoryReadContract, SelectedWorkerFixture):
    retaining_facts_provider = CurrentnessFactsContract.retaining_facts_provider

    def test_model_context_rejects_profile_fact_from_another_phase(self):
        from .test_preparation import model_context_rejects_profile_fact_from_another_phase

        model_context_rejects_profile_fact_from_another_phase(self)

    def test_model_context_keeps_family_filter(self):
        from .test_preparation import model_context_keeps_family_filter

        model_context_keeps_family_filter(self)

    def context_request(self, model_request=None):
        original = (
            model_request
            if model_request is not None
            else CurrentnessFactsContract.request_facts(self)
        )
        owner = ConversationContextOwner(
            self.retaining_facts_provider(),
            original.expected_principal,
            original.expected_turn,
            original.expected_turn.claimed_generation_id,
            profile_record=original.expected_profile,
        )
        request = ContextCurrentnessRequest(
            str(uuid4()),
            RuntimeAuthorityRequest(
                original.history,
                (original.runtime_cursor,),
                (),
                original.grants,
                include_identity=True,
            ),
            owner.principal,
            owner.conversation_id,
            owner.currentness_selector(),
        )
        return owner, request

    def test_model_disclosure_reads_scoped_grants_context_and_admission_together(self):
        assert_model_disclosure_reads_scoped_grants_context_and_admission_together(
            self, root=Path(__file__).resolve().parents[4]
        )

    def test_projection_only_change_and_failed_cleanup_cannot_reuse_context(self):
        from branespace.data_layer.common.agent_custody.context_currentness import read
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError
        from tests.integration.substrate.restore.contracts.test_ownership_observations import (
            OwnershipObservationContract,
        )

        owner, request = self.context_request()
        provider = owner.storage_provider
        provider.context_currentness_facts(request)
        with (
            patch.object(
                read,
                "retained_currentness_acquisition",
                side_effect=TransactionScopeError("cleanup failed"),
            ),
            self.assertRaisesRegex(TransactionScopeError, "cleanup failed"),
        ):
            provider.context_currentness_facts(request)
        with patch.object(read, "_owner_facts", wraps=read._owner_facts) as cold:
            provider.context_currentness_facts(request)
        self.assertEqual(cold.call_count, 1)
        with self.reopen().session() as writer, writer.transaction():
            before = writer.events.head_sequence()
            OwnershipObservationContract.delete_projection(self, writer, request.conversation_id)
            self.assertEqual(writer.events.head_sequence(), before)
        with self.assertRaises(ValueError):
            owner.require_closed_facts(provider.context_currentness_facts(request))


class SQLiteContextFactsTests(ContextFactsContract, unittest.TestCase):
    dialect = "sqlite"

    def setUp(self):
        self.setup_worker(test_profile.SQLiteProfileTests.setUp)

    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLContextFactsTests(ContextFactsContract, unittest.TestCase):
    dialect = "postgresql"

    def setUp(self):
        self.setup_worker(test_profile.PostgreSQLProfileTests.setUp)

    reopen = test_profile.PostgreSQLProfileTests.reopen


class MySQLContextFactsTests(_NativeFactsFixture, ContextFactsContract, MySQLRestoreFixture):
    dialect = "mysql"
    fixture_type = MySQLRestoreFixture


class OracleContextFactsTests(_NativeFactsFixture, ContextFactsContract, OracleRestoreFixture):
    dialect = "oracle"
    fixture_type = OracleRestoreFixture


class SQLServerContextFactsTests(
    _NativeFactsFixture, ContextFactsContract, SQLServerRestoreFixture
):
    dialect = "sqlserver"
    fixture_type = SQLServerRestoreFixture


def _setup_case(case, add_cleanup):
    add_cleanup(case.doCleanups)
    case.setUp()
    add_cleanup(case.tearDown)

    def close_sessions():
        # Intake creates the service later, during request preparation or launch.
        if (sessions := getattr(case, "sessions", None)) is not None:
            sessions.close()

    add_cleanup(close_sessions)


def _revoke_grant(provider, selector):
    with provider.session() as writer:
        ScopedPermissionGrantService(
            grants=writer.scoped_permissions,
            events=writer.events,
            transactions=writer.transactions,
        ).revoke(**asdict(selector), actor_id="fixture")


class ClosedContextApplicationTests(unittest.TestCase):
    def _launch_case(self):
        from tests.integration.agents.function_tools.storage.test_launch import SQLiteLaunchTests

        case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
        _setup_case(case, self.addCleanup)
        return case

    def test_compaction_revoke_after_outer_callback_denies_before_model_effect(self):
        case = self._launch_case()
        calls = []
        acquire = type(case.provider).function_tool_currentness_facts

        def revoke_before_acquisition(provider, request):
            if request.context is not None:
                calls.append(request.context)
            if request.context is not None and len(calls) == 2:
                selector = next(
                    value
                    for value in request.context.authority.scoped_grants
                    if value.capability_name == "context.compact"
                )
                _revoke_grant(provider, selector)
            return acquire(provider, request)

        with patch.object(
            type(case.provider), "function_tool_currentness_facts", revoke_before_acquisition
        ):
            result = case.launch()
        self.assertNotEqual(result.state, "succeeded")
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(case.source.requests(), [])

    def test_compaction_revoked_by_last_host_callback_blocks_model_entry(self):
        self._assert_revoked_before_model_entry("context.compact")

    def test_model_revoked_by_last_host_callback_blocks_model_entry(self):
        self._assert_revoked_before_model_entry("model.infer")

    def _assert_revoked_before_model_entry(self, capability):
        from branespace.app.services.agents.tools.execution import model

        case = self._launch_case()
        selectors, revoked = [], []
        acquire = type(case.provider).function_tool_currentness_facts
        capture = model.capture_model_input

        def observed(provider, request):
            if request.context is not None:
                grants = (*request.grants, *request.context.authority.scoped_grants)
                selectors.append(
                    next(value for value in grants if value.capability_name == capability)
                )
            return acquire(provider, request)

        def revoke_before_entry(*args, **kwargs):
            capture(*args, **kwargs)
            _revoke_grant(case.provider, selectors[-1])
            revoked.append(True)

        with (
            patch.object(type(case.provider), "function_tool_currentness_facts", observed),
            patch.object(model, "capture_model_input", revoke_before_entry),
        ):
            result = case.launch()
        self.assertNotEqual(result.state, "succeeded")
        self.assertEqual(revoked, [True])
        self.assertEqual(case.source.requests(), [])

    def test_actual_routing_context_keeps_exact_grants_and_selected_profile(self):
        from tests.integration.agents.routing.runtime_fixture import (
            ROUTER_AVAILABLE,
            RuntimeFixture,
        )

        if not ROUTER_AVAILABLE:
            self.skipTest("first-party routing source required")
        fixture = RuntimeFixture()
        owner = getattr(fixture.storage_provider, "connection_owner", None)
        if owner is not None:
            self.addCleanup(owner.close)
        self.addCleanup(fixture.close)
        fixture.create_profile()
        observations = []
        acquire = type(fixture.storage_provider).context_currentness_facts

        def observed(provider, request):
            observations.append(request)
            return acquire(provider, request)

        with patch.object(type(fixture.storage_provider), "context_currentness_facts", observed):
            result = fixture.invoke()
            self.assertEqual(
                (result.state, result.target_alias), ("selected", "act"), result.reason_code
            )
            self.assertGreater(len(observations), 1)
            self.assertEqual(len(fixture.model_calls()), 1)
            fixture.revoke("classifier_model")
            result = fixture.invoke()
            self.assertNotEqual(result.state, "selected")
            self.assertIsNone(result.target_alias)
            self.assertEqual(len(fixture.model_calls()), 1)
