"""Selected production consent consumption through committed launch custody."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing, contextmanager
from dataclasses import asdict
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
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
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengeCompareAndSetError,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.runs.sequential.admission import test_initial_challenge as fixture
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture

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

    def test_selected_production_consumption_returns_fresh_zero_move_custody(self):
        selected = self.provider

        class OwnedProvider:
            sealed = False

            def session(self, **values):
                if self.sealed:
                    raise AssertionError("Initialization opened an unowned session")
                return selected.session(**values)

            def phase_session(self, **values):
                return selected.phase_session(**values)

        provider = OwnedProvider()
        sealed = self.seal(provider)
        provider.sealed = True
        with patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("reselected"),
        ):
            result = self.consume(sealed)
        self.assertEqual(result.state, "initialized", result.reason)
        claim = result.custody.claim_for_worker_launch()
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.get_job(claim.job.id), claim.job)
            self.assertEqual(session.runtime.get_run(claim.run.id), claim.run)
            self.assertEqual(session.runtime.list_moves_for_run(claim.run.id), ())
            self.assertEqual(
                session.sequential_challenges.get(self.challenge.challenge_id),
                result.consumed_challenge,
            )
        with self.assertRaises(RuntimeError):
            result.custody.claim_for_worker_launch()
        original = persistence.read_durable_sequential_run_challenge(
            app_home=self.consent.app_home, challenge_id=self.challenge.challenge_id
        )
        self.assertEqual(original, self.challenge)

    def test_initialization_confirmation_shares_one_phase_for_lifecycle_and_challenge(self):
        sealed = self.seal()
        lifecycle = initialization._strict_session_initialization_readback
        challenge = initialization._strict_sequential_run_challenge_readback
        phases = []
        owners = []

        def read_lifecycle(**values):
            phases.append(values.get("storage_phase"))
            owners.append(values["storage_phase"].owner)
            return lifecycle(**values)

        def read_challenge(**values):
            phases.append(values.get("storage_phase"))
            return challenge(**values)

        with (
            patch.object(initialization, "_strict_session_initialization_readback", read_lifecycle),
            patch.object(
                initialization, "_strict_sequential_run_challenge_readback", read_challenge
            ),
        ):
            result = self.consume(sealed)
        self.assertEqual(result.state, "initialized", result.reason)
        self.assertEqual(len(phases), 2)
        self.assertIsNotNone(phases[0])
        self.assertIs(phases[0], phases[1])
        self.assertEqual(phases[0].operation, "sequential.initialize_confirmation")
        self.assertIsNone(owners[0]._phase)
        with self.assertRaisesRegex(RuntimeError, "inactive"):
            phases[0].require()

    def assert_no_lifecycle(self, *, state="approved"):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())
            current = session.sequential_challenges.get(self.challenge.challenge_id)
            self.assertEqual(current.state.value, state)

    def test_revoked_grant_invalidates_under_writer_without_lifecycle(self):
        sealed = self.seal()
        with self.provider.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions, events=session.events, transactions=session
            ).revoke(**asdict(self.grant_key), actor_id="owner")
        result = self.consume(sealed)
        self.assertEqual(result.state, "invalidated")
        self.assertIs(result.invalidated_challenge.invalidation_code, Code.AGENT_BINDING_CHANGED)
        self.assert_no_lifecycle(state="invalidated")

    def test_disabled_plugin_invalidates_under_writer_without_lifecycle(self):
        sealed = self.seal()
        with self.provider.session() as session, session.transaction():
            session.lifecycle.update_state(
                plugin_id=self.activations[0].activation.plugin_id,
                state=PluginLifecycleState.DISABLED,
            )
        result = self.consume(sealed)
        self.assertEqual(result.state, "invalidated")
        self.assert_no_lifecycle(state="invalidated")

    def test_settings_replacement_invalidates_under_writer_without_lifecycle(self):
        sealed = self.seal()
        with self.provider.session() as session, session.transaction():
            session.settings.upsert(
                plugin_id=self.settings.payload["plugin_id"],
                plugin_version="0.1.0",
                manifest_digest=self.settings.payload["manifest_digest"],
                revision="settings-2",
                settings={"label": "changed"},
            )
        result = self.consume(sealed)
        self.assertEqual(result.state, "invalidated")
        self.assert_no_lifecycle(state="invalidated")

    def test_expired_consent_creates_no_lifecycle(self):
        result = self.consume(self.seal(), clock=fixture._EXPIRES)
        self.assertEqual(result.state, "unavailable")
        self.assertIsNone(result.custody)
        self.assert_no_lifecycle(state="expired")

    def test_consumption_cas_failure_rolls_back_lifecycle_and_events(self):
        sealed = self.seal()
        with self.provider.session(readonly=True) as session:
            before = session.events.list_events()
            store = type(session.sequential_challenges)
        with patch.object(
            store, "compare_and_set", side_effect=SequentialRunChallengeCompareAndSetError
        ):
            result = self.consume(sealed)
        self.assertEqual(result.state, "unavailable")
        self.assert_no_lifecycle()
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(session.events.list_events(), before)

    def test_readback_failure_retains_consumed_outcome_without_launch_or_retry(self):
        sealed = self.seal()
        with patch.object(
            initialization, "_strict_session_initialization_readback", side_effect=LookupError
        ):
            result = self.consume(sealed)
        self.assertEqual(result.state, "outcome_unknown")
        self.assertIsNone(result.custody)
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(len(session.runtime.list_jobs()), 1)
            self.assertEqual(
                session.sequential_challenges.get(self.challenge.challenge_id).state.value,
                "consumed",
            )
        self.assertEqual(self.consume(sealed).state, "unavailable")
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(len(session.runtime.list_jobs()), 1)

    def test_session_cleanup_uncertainty_retains_consumed_outcome(self):
        selected = self.provider

        class UncertainCleanup:
            @contextmanager
            def phase_session(self, **values):
                with selected.phase_session(**values) as owner:
                    yield owner
                if not values.get("readonly", False):
                    raise LookupError("injected cleanup uncertainty")

            def session(self, *, readonly=False):
                return selected.session(readonly=readonly)

        result = self.consume(self.seal(UncertainCleanup()))
        self.assertEqual(result.state, "outcome_unknown")
        self.assertIsNone(result.custody)
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(
                session.sequential_challenges.get(self.challenge.challenge_id).state.value,
                "consumed",
            )

    def test_provider_cannot_switch_store_after_authority_capture(self):
        selected = [self.provider]

        class SwitchingProvider:
            def phase_session(self, **values):
                return selected[0].phase_session(**values)

            def session(self, *, readonly=False):
                return selected[0].session(readonly=readonly)

        sealed = self.seal(SwitchingProvider())
        other_home = self.home / "foreign"
        initialize_selected_core(other_home)
        selected[0] = self.enterContext(select_core_storage(other_home)).conversation_storage()
        result = self.consume(sealed)
        self.assertEqual(result.state, "unavailable")
        self.assert_no_lifecycle()
        with selected[0].session(readonly=True) as session:
            self.assertEqual(session.runtime.list_jobs(), ())

    def test_provider_cannot_switch_history_during_fresh_readback(self):
        other_home = self.home / "foreign"
        initialize_selected_core(other_home)
        foreign = self.enterContext(select_core_storage(other_home)).conversation_storage()
        selected = self.provider

        class SwitchAfterCommit:
            committed = False

            @contextmanager
            def phase_session(self, **values):
                provider = foreign if self.committed else selected
                with provider.phase_session(**values) as owner:
                    yield owner
                if not values.get("readonly", False):
                    self.committed = True

            def session(self, *, readonly=False):
                provider = foreign if self.committed else selected
                return provider.session(readonly=readonly)

        result = self.consume(self.seal(SwitchAfterCommit()))
        self.assertEqual(result.state, "outcome_unknown")
        self.assertIsNone(result.custody)
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(len(session.runtime.list_jobs()), 1)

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

    def test_launch_custody_rejects_a_foreign_sqlite_worker_lane(self):
        from branespace.app.services.agents.runs.function_tools.execution.persistence import (
            RunStorage,
        )

        result = self.consume(self.seal())
        self.assertEqual(result.state, "initialized")
        claim = result.custody.claim_for_worker_launch()
        foreign = self.enterContext(
            select_core_storage(self.consent.app_home)
        ).conversation_storage()

        class Current:
            def session_is_current_in_current_transaction(self, **kwargs):
                return True

        with foreign.session() as session, self.assertRaisesRegex(TypeError, "storage owner"):
            claim.bind_move_session_predicate(currentness=Current(), storage=session)
        storage = RunStorage(foreign, claim._history)
        self.addCleanup(storage.close)
        with self.assertRaisesRegex(TypeError, "storage owner"):
            claim.bind_move_session_predicate(currentness=Current(), storage=storage)

    def test_correlated_event_query_is_complete_ordered_and_does_not_coerce_json(self):
        with self.provider.session() as session, session.transaction():
            kept = []
            for payload in ({"job_id": 7}, {"job_id": "7"}, {"run_id": "R"}, {"run_id": "r"}):
                event = session.events.append(
                    event_type="fixture.correlation",
                    actor_id=None,
                    source="test.fixture",
                    payload=payload,
                )
                if payload in ({"job_id": "7"}, {"run_id": "R"}):
                    kept.append(event)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.events.list_events_for_job_or_run(job_id="7", run_id="R"), tuple(kept)
            )


class SQLiteSelectedInitializationTests(SelectedInitializationContract, unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        initialize_selected_core(self.home)
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.reopen = lambda: self.enterContext(
            select_core_storage(self.home)
        ).conversation_storage()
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
