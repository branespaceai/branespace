"""Unmodified first-party Memory installation, activation and selected-store use."""

import asyncio
import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.identity.local import initialize_local_identity_in_session
from branespace.app.services.memory.management.service import MemoryManagerService
from branespace.app.services.memory.operation_authority.authority_commands import (
    grant_memory_observe_authority,
    grant_memory_recall_authority,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryObservePrebindingSelection,
    _MemoryRecallPrebindingSelection,
)
from branespace.app.services.memory.operation_contracts.dtos import (
    MemoryDownstreamFlowProfile,
    MemoryLimitsProfile,
    MemoryPolicyProfile,
    MemoryRecipientProfile,
    MemoryScopeProfile,
)
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
)
from branespace.app.services.memory.operation_coordination.active_generation.participant_materialization import (
    _materialize_memory_observe_participant,
    _materialize_memory_recall_participant,
)
from branespace.app.services.memory.operation_invocations.observe_execution import (
    _invoke_memory_observe_participant,
)
from branespace.app.services.memory.operation_invocations.recall_execution import (
    _invoke_memory_recall_participant,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import plugin_database_path
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.memory.memory_management import (
    MemoryItemForgetRequest,
    MemoryItemsQueryRequest,
)
from branespace.kernel.ports.memory.corpus import MemoryCorpusOwner
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.support.memory.operations import operation_plan_dependencies as dependencies
from tests.support.memory.providers.installed import PLUGIN_ID, PROPOSITION, build_fixture, source
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class InstalledMemoryContract:
    def initialize_plugin(self):
        with self.provider.session() as session, session.transaction() as scope:
            initialize_local_identity_in_session(session, scope=scope)
        build_fixture(self)
        self.owner = MemoryCorpusOwner(PLUGIN_ID, "fixture.memory.scope.r" + uuid4().hex)
        self.private = plugin_database_path(self.home, plugin_id=PLUGIN_ID)
        self.assertFalse(self.private.exists(), "Activation created a second database")

    def materialize(self, kind):
        values = dict(
            provider_id=PLUGIN_ID + "." + kind,
            participant_ordinal=0,
            participant_required=True,
            memory_scope=MemoryScopeProfile(self.owner.memory_scope_id),
            recipient=MemoryRecipientProfile("fixture.memory.recipient.agent.v1"),
            downstream_flow=MemoryDownstreamFlowProfile("fixture.memory.flow.agent_model.v1"),
            policy=MemoryPolicyProfile("agent.memory_policy.persistence_admitted.v1"),
            limits=MemoryLimitsProfile("agent.memory_limits.bounded.v1"),
            dependency_id="fixture.memory.installed." + kind,
        )
        if kind == "observe":
            # This existing test helper derives a retention binding from the
            # admitted runtime. Only its fixture owner constant is substituted.
            with patch.object(dependencies, "PROVIDER_ONE_PLUGIN_ID", PLUGIN_ID):
                values["retention_inference"] = dependencies._retention_dependency_from_runtime(
                    self.mounted.loading_result
                )
            selection = _MemoryObservePrebindingSelection(**values)
            materialize = _materialize_memory_observe_participant
        else:
            selection = _MemoryRecallPrebindingSelection(**values)
            materialize = _materialize_memory_recall_participant
        return materialize(
            home=self.home,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            mounted_runtime=self.mounted,
            caller_plugin_id=source.CALLER_PLUGIN_ID,
            selection=selection,
            operation_nonce=str(uuid4()),
        )

    def grant(self, participant, kind):
        grant = (
            grant_memory_observe_authority if kind == "observe" else grant_memory_recall_authority
        )
        grant(
            storage_provider=self.provider,
            home=self.home,
            caller_plugin_id=source.CALLER_PLUGIN_ID,
            selection=participant.participant.selection,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
        )

    def invoke(self, participant, kind):
        arguments = dict(
            app_home=self.home,
            plugin_source_roots=self.mounted.runtime_inspection.source_roots,
            mounted_runtime=self.mounted,
            participant=participant,
            operation_id=participant.operation_nonce,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=None,
            revalidate_outer_flow=lambda: None,
        )
        if kind == "observe":
            envelope = _seal_memory_observe_envelope(
                text_inputs=("Synthetic observation",), causal_exclusion_id=str(uuid4())
            )
            return _invoke_memory_observe_participant(**arguments, envelope=envelope), envelope
        return _invoke_memory_recall_participant(
            **arguments, text_inputs=("Synthetic query",), parent_operation_id=str(uuid4())
        )

    def assert_no_sidecar(self):
        self.assertFalse(self.private.exists())
        self.assertEqual(list(self.private.parent.parent.rglob("*.sqlite3")), [])

    def test_installed_plugin_retains_recalls_and_forgets_after_remount(self):
        self.initialize_plugin()
        participant = self.materialize("observe")
        self.grant(participant, "observe")
        result, envelope = self.invoke(participant, "observe")
        self.assertEqual(result.invocation_state, "succeeded", result)
        self.assertEqual(result.response.payload["disposition"], "retained")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            receipt = session.memory_corpus.read_receipt(
                owner=self.owner, observation_id=envelope.observation_id
            )
            self.assertEqual([item.proposition for item in receipt.items], [PROPOSITION])
        self.assert_no_sidecar()
        asyncio.run(self.mounted.stop())
        self.mounted = load_and_mount_plugin_runtime(
            storage_provider=self.provider, home=self.home, plugin_source_roots=(self.source_root,)
        )
        recall = self.materialize("recall")
        self.grant(recall, "recall")
        result = self.invoke(recall, "recall")
        self.assertEqual(result.invocation_state, "succeeded", result)
        self.assertEqual([item["text"] for item in result.response.payload["items"]], [PROPOSITION])
        manager = MemoryManagerService(
            app_home=self.home,
            plugin_source_roots=(self.source_root,),
            mounted_runtime=self.mounted,
            provider_plugin_id=PLUGIN_ID,
        )
        query = MemoryItemsQueryRequest.from_payload({"schema_version": 1, "limit": 25})
        items = manager.query(query).payload["items"]
        self.assertEqual([item["text"] for item in items], [PROPOSITION])
        item = receipt.items[0]
        request = MemoryItemForgetRequest.from_payload(
            {
                "schema_version": 1,
                "action_id": str(uuid4()),
                "memory_id": item.memory_id,
                "memory_scope_id": self.owner.memory_scope_id,
                "expected_revision": item.revision,
            }
        )
        self.assertEqual(manager.forget(request).payload["outcome"], "forgotten")
        self.assertEqual(manager.forget(request).payload["outcome"], "forgotten")
        self.assertEqual(manager.query(query).payload["items"], [])
        recalled = self.invoke(self.materialize("recall"), "recall")
        self.assertEqual(recalled.invocation_state, "succeeded", recalled)
        self.assertEqual(recalled.response.payload["items"], [])
        self.assert_no_sidecar()

    def test_installed_plugin_requires_memory_authority_before_retaining(self):
        self.initialize_plugin()
        participant = self.materialize("observe")
        result, envelope = self.invoke(participant, "observe")
        self.assertEqual(result.invocation_state, "authority_denied")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(
                session.memory_corpus.read_receipt(
                    owner=self.owner, observation_id=envelope.observation_id
                )
            )
        self.assert_no_sidecar()


class SelectedActualPluginTests(InstalledMemoryContract, SQLiteVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "PostgreSQL fixture not configured"
)
class PostgreSQLInstalledMemoryTests(
    InstalledMemoryContract, PostgreSQLVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE or ORACLE_REQUIRED, "Oracle fixture not configured")
class OracleInstalledMemoryTests(InstalledMemoryContract, OracleVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE or MYSQL_REQUIRED, "MySQL fixture not configured")
class MySQLInstalledMemoryTests(InstalledMemoryContract, MySQLVectorFixture, unittest.TestCase):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE or SQLSERVER_REQUIRED, "SQL Server fixture not configured")
class SQLServerInstalledMemoryTests(
    InstalledMemoryContract, SQLServerVectorFixture, unittest.TestCase
):
    pass
