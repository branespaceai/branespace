"""Selected production consent consumption through committed launch custody."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from dataclasses import asdict
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.preparation.initial import persistence
from branespace.app.services.agents.runs.sequential.preparation.session import (
    challenge_initialization as authority,
)
from branespace.app.services.agents.runs.sequential.preparation.session import (
    initialization,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    _delegation_scope_seed_for_consumed_challenge,
)
from branespace.app.services.extensions.runtime import ActivatedPluginManifestDigest
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeInvalidationCode as Code,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_worker_contracts import (
    AgentRunSequentialWorkerSettings,
)
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
    PluginLifecycleState,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    scoped_authority_scope_digest,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.runs.sequential.admission import test_initial_challenge as fixture
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture
from tests.support.substrate.home import initialized_home

CONSUMED_AT = "2026-08-01T12:00:03Z"


class SelectedInitializationContract:
    def arrange(self):
        self.consent = fixture._prepared_fixture(
            self.home / "unselected-consent", resources=self.enterContext(ExitStack())
        )
        self.challenge = self.consent.prepared.challenge
        self.prepare = self.consent.prepared.token_custody.prepare_result
        self.binding = self.consent.binding
        bound = self.binding.payload
        computer = self.binding.computer_binding
        self.activations = tuple(
            authority._SequentialConsumptionActivationExpectation(
                ActivatedPluginManifestDigest(plugin, manifest, runtime), code
            )
            for plugin, manifest, runtime, code in (
                (
                    bound["agent_provider_plugin_id"],
                    bound["agent_manifest_digest"],
                    bound["agent_runtime_artifact_revision"],
                    Code.AGENT_BINDING_CHANGED,
                ),
                (
                    bound["model_provider_plugin_id"],
                    bound["model_manifest_digest"],
                    bound["model_runtime_artifact_revision"],
                    Code.AGENT_BINDING_CHANGED,
                ),
                (
                    computer["provider_plugin_id"],
                    computer["activated_manifest_digest"],
                    computer["runtime_artifact_revision"],
                    Code.COMPUTER_BINDING_CHANGED,
                ),
            )
        )
        self.grant_scope = {"provider_id": bound["model_provider_id"], "model": bound["model_id"]}
        self.grant_key = ScopedPermissionGrant(
            caller_plugin_id=bound["agent_provider_plugin_id"],
            capability_name="model.infer",
            risk_class=RiskClass.HIGH,
            authority_scope_schema_id="model.infer.authority_scope.v1",
            authority_scope_digest=scoped_authority_scope_digest(self.grant_scope),
        )
        self.grants = (
            authority._SequentialConsumptionGrantExpectation(
                self.grant_key, self.grant_scope, Code.AGENT_BINDING_CHANGED
            ),
        )
        with self.provider.session() as session:
            with session.transaction():
                for expectation in self.activations:
                    item = expectation.activation
                    session.lifecycle.install(
                        plugin_id=item.plugin_id,
                        name="Fixture",
                        version="0.1.0",
                        source_root="/fixture",
                        manifest_path=f"/fixture/{item.plugin_id}/plugin.json",
                    )
                    row = session.lifecycle.update_state(
                        plugin_id=item.plugin_id, state=PluginLifecycleState.ENABLED
                    )
                    session.events.append(
                        event_type=PLUGIN_ACTIVATION_SUCCEEDED_EVENT_TYPE,
                        source=PLUGIN_EVENT_SOURCE,
                        actor_id="local.node.operator",
                        payload={
                            "plugin_id": item.plugin_id,
                            "name": row.name,
                            "version": row.version,
                            "manifest_path": row.manifest_path,
                            "manifest_digest": item.manifest_digest,
                            "runtime_artifact_revision": item.runtime_artifact_revision,
                        },
                    )
            ScopedPermissionGrantService(
                grants=session.scoped_permissions, events=session.events, transactions=session
            ).grant(**asdict(self.grant_key), authority_scope=self.grant_scope, actor_id="owner")
        self.settings = AgentRunSequentialWorkerSettings(
            {
                "schema_id": "agent.run.sequential.worker_settings.v1",
                "schema_version": 1,
                "plugin_id": bound["agent_provider_plugin_id"],
                "plugin_version": "0.1.0",
                "manifest_digest": bound["agent_manifest_digest"],
                "revision": None,
                "settings": {},
            }
        )
        with patch.object(persistence, "_transaction_utc_timestamp", return_value=fixture._ISSUED):
            receipt = persistence.prepare_durable_sequential_run_challenge(
                app_home=self.consent.app_home,
                storage_provider=self.provider,
                challenge=self.challenge,
                now=fixture._ISSUED,
            )
        self.assertEqual(receipt.challenge, self.challenge)
        with patch.object(
            persistence, "_transaction_utc_timestamp", return_value=fixture._AFTER_APPROVAL
        ):
            approved = persistence.apply_cli_sequential_run_challenge_decision_with_receipt(
                app_home=self.consent.app_home,
                storage_provider=self.provider,
                expected=self.challenge,
                prepare_result=self.prepare,
                approval_phrase=sequential_run_cli_approval_phrase(self.prepare.plan_commitment),
                transitioned_at=fixture._ISSUED,
            )
        self.assertTrue(approved.applied)
        self.approved = approved.challenge

    def seal(self, provider=None):
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        provider = self.provider if provider is None else provider
        with (
            closing(RunStorage(provider, history)) as owner,
            owner.read("fixture.authority") as phase,
        ):
            return authority._capture_sequential_run_consumption_authority_snapshot(
                app_home=self.consent.app_home,
                storage_provider=provider,
                storage_phase=phase,
                activations=self.activations,
                grants=self.grants,
                binding_digest=self.binding.digest,
                physical_resource_lock_id=self.binding.computer_binding[
                    "physical_resource_lock_id"
                ],
            )

    def consume(self, sealed, *, clock=CONSUMED_AT):
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
        scope = sequential_agent_run_authority_scope(
            initiator=initiator, binding=self.binding, plan_commitment=self.prepare.plan_commitment
        )
        seed = _delegation_scope_seed_for_consumed_challenge(
            challenge=self.approved,
            binding=self.binding,
            consumed_at=CONSUMED_AT,
            lifetime_seconds=self.consent.policy.payload["delegation_lifetime_seconds"],
        )
        with patch.object(initialization, "_transaction_utc_timestamp", return_value=clock):
            return authority._consume_approved_challenge_and_initialize_sequential_agent_session(
                app_home=self.consent.app_home,
                initiator=initiator,
                binding=self.binding,
                authority_scope=scope,
                delegation_scope_seed=seed,
                computer_policy=self.consent.policy,
                computer_limits=self.consent.limits,
                approved_challenge=self.approved,
                prepare_result=self.prepare,
                sealed_worker_settings=self.settings,
                sealed_authority=sealed,
            )

    def assert_no_lifecycle(self, *, state="approved"):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())
            current = session.sequential_challenges.get(self.challenge.challenge_id)
            self.assertEqual(current.state.value, state)

    def test_expired_consent_creates_no_lifecycle(self):
        result = self.consume(self.seal(), clock=fixture._EXPIRES)
        self.assertEqual(result.state, "unavailable")
        self.assertIsNone(result.custody)
        self.assert_no_lifecycle(state="expired")

    def test_competing_consumptions_create_one_lifecycle(self):
        barrier = Barrier(2)

        def compete():
            sealed = self.seal()
            barrier.wait(timeout=5)
            return self.consume(sealed)

        with (
            patch.object(initialization, "_transaction_utc_timestamp", return_value=CONSUMED_AT),
            ThreadPoolExecutor(max_workers=2) as workers,
        ):
            results = tuple(workers.map(lambda _: compete(), range(2)))
        self.assertEqual(sorted(value.state for value in results), ["initialized", "unavailable"])
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(len(session.runtime.list_jobs()), 1)

    def test_captured_authority_cannot_cross_threads(self):
        sealed = self.seal()
        with ThreadPoolExecutor(max_workers=1) as workers:
            result = workers.submit(self.consume, sealed).result(timeout=5)
        self.assertEqual(result.state, "unavailable")
        self.assert_no_lifecycle()


class SQLiteSelectedInitializationTests(SelectedInitializationContract, unittest.TestCase):
    def setUp(self):
        self.home = initialized_home(self.enterContext(tempfile.TemporaryDirectory()))
        self.reopen = lambda: self.enterContext(
            select_core_storage(self.home)
        ).conversation_storage()
        self.provider = self.reopen()
        self.arrange()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedInitializationTests(SelectedInitializationContract, unittest.TestCase):
    reopen = native.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.arrange()


class _NativeInitializationSetup:
    def setUp(self):
        fixture = self.fixture_type()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = fixture.provider()
        self.reopen = fixture.provider
        self.arrange()


class MySQLSelectedInitializationTests(
    SelectedInitializationContract,
    _NativeInitializationSetup,
    MySQLRestoreFixture,
):
    fixture_type = MySQLRestoreFixture


class OracleSelectedInitializationTests(
    SelectedInitializationContract,
    _NativeInitializationSetup,
    OracleRestoreFixture,
):
    fixture_type = OracleRestoreFixture


class SQLServerSelectedInitializationTests(
    SelectedInitializationContract,
    _NativeInitializationSetup,
    SQLServerRestoreFixture,
):
    fixture_type = SQLServerRestoreFixture
