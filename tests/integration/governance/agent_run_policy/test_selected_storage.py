"""Both typed execution policies through selected native storage and local HTTP."""

import inspect
import json
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.server.features.governance.agent_run_policy.endpoint import (
    AppAgentRunPolicyEndpoint,
)
from branespace.app.server.features.governance.computer_delegation_policy.endpoint import (
    AppComputerDelegationPolicyEndpoint,
)
from branespace.app.services.governance.agent_run_policy.service import (
    AgentRunPolicyRejected,
    replace_agent_run_policy,
)
from branespace.app.services.governance.computer_delegation_policy.service import (
    ComputerDelegationPolicyOutcomeUnknown,
    ComputerDelegationPolicyUnavailable,
    initialize_computer_delegation_policy,
    inspect_computer_delegation_policy,
)
from branespace.app.services.governance.local_access.http_command_authority import (
    LocalHttpCommandAuthorityVerifier,
)
from branespace.kernel.domain.agents.construction.response_construction_selection import (
    ResponseConstructionSelection,
)
from branespace.kernel.domain.governance.agent_run_policy import (
    AgentRunPolicy,
    AgentRunPolicyDenied,
    AgentRunPolicyRevisionConflict,
)
from branespace.kernel.domain.governance.computer_delegation_policy import (
    ComputerDelegationPolicy,
    ComputerDelegationPolicyDenied,
    ComputerDelegationPolicyRevisionConflict,
)
from branespace.kernel.domain.substrate.settings import SETTING_EVENT_SOURCE, SETTING_EVENT_TYPE
from branespace.kernel.domain.substrate.status import KernelStatus, StatusCheck, StatusState
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.integration.substrate.restore.native import fixture
from tests.support.http.fakes import StaticStatusService
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

CONFIGURATIONS = (
    (
        "agent_run_policy",
        "/api/v1/agent-run-policy",
        AgentRunPolicy(4),
        "agent.run",
        "execution.v1",
    ),
    (
        "computer_delegation_policy",
        "/api/v1/computer-delegation-policy",
        ComputerDelegationPolicy(4, 120),
        "computer.execute",
        "run_delegated.v1",
    ),
)


class CloseFailureProvider:
    def __init__(self, provider):
        self.provider = provider
        self.opens = 0

    @contextmanager
    def session(self, *, readonly=False):
        self.opens += 1
        with self.provider.session(readonly=readonly) as session:
            yield session
        raise OSError("Synthetic private close acknowledgement loss")


class UnavailableFalseyProvider:
    def __bool__(self):
        return False

    def session(self, *, readonly=False):
        raise OSError("Synthetic private selected storage loss")


class SelectedPolicyContract:
    def delete_projection(self, session, scope_id, key=None):
        session._connection.execute(
            f"DELETE FROM settings WHERE scope_id = {self.placeholder}"
            + ("" if key is None else f" AND key = {self.placeholder}"),
            (scope_id,) if key is None else (scope_id, key),
        )

    def insert_legacy_projection(self, session, value):
        session._connection.execute(
            "INSERT INTO settings(scope_type, scope_id, key, value_json) "
            f"VALUES ({', '.join(self.placeholder for _ in range(4))})",
            ("app", "agentic_engine", "run_defaults.v1", json.dumps(value)),
        )

    def client(self, provider=None):
        provider = self.storage if provider is None else provider
        services = HttpServices(
            status_service=StaticStatusService(
                KernelStatus(
                    checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
                )
            ),
            local_http_command_authority_verifier=LocalHttpCommandAuthorityVerifier(
                expected_token=self.token, authority_scope="selected-policy-test"
            ),
            agent_run_policy_endpoint=AppAgentRunPolicyEndpoint(
                app_home=self.home, storage_provider=provider
            ),
            computer_delegation_policy_endpoint=AppComputerDelegationPolicyEndpoint(
                storage_provider=provider
            ),
        )
        return self.enterContext(TestClient(create_asgi_app(services=services)))

    def initialize_policy_case(self):
        self.token = secrets.token_urlsafe(32)
        self.headers = {"Authorization": "Bearer " + self.token}
        self.http = self.client()

    def put(self, path, policy, revision=None, *, client=None):
        return (self.http if client is None else client).put(
            path,
            headers=self.headers,
            json={"expected_revision": revision, "policy": policy.value()},
        )

    def facts(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=(SETTING_EVENT_TYPE,))

    def test_authenticated_http_native_reopen_noop_cas_and_change_back(self):
        for field, path, custom, _, _ in CONFIGURATIONS:
            with self.subTest(field=field):
                self.assertEqual(self.http.get(path).status_code, 401)
                self.assertEqual(
                    self.http.put(path, content="PRIVATE_INVALID_BODY").status_code, 401
                )
                initial = self.http.get(path, headers=self.headers)
                self.assertEqual(initial.status_code, 200, initial.text)
                self.assertIsNone(initial.json()["revision"])
                saved = self.put(path, custom)
                self.assertEqual(saved.status_code, 200, saved.text)
                revision = saved.json()["revision"]
                before = self.facts()
                self.assertEqual(self.put(path, custom, revision).json(), saved.json())
                self.assertEqual(self.facts(), before)
                self.assertEqual(self.put(path, custom).status_code, 409)
                default = type(custom)()
                reverted = self.put(path, default, revision)
                self.assertEqual(reverted.status_code, 200, reverted.text)
                changed_back = self.put(path, custom, reverted.json()["revision"])
                self.assertGreater(changed_back.json()["revision"], revision)
                with self.storage.session(readonly=True) as session, session.read_snapshot():
                    native = getattr(session, field).inspect()
                self.assertEqual(native.policy, custom)
                self.assertEqual(native.revision, changed_back.json()["revision"])
                self.assertEqual(
                    self.client().get(path, headers=self.headers).json(), changed_back.json()
                )

    def test_same_writer_policy_preflight_preserves_captured_limits(self):
        with self.storage.session() as session, session.transaction() as scope:
            captured = session.agent_run_policy.replace_policy(
                expected_revision=None, policy=AgentRunPolicy(4), scope=scope
            )
            computer = session.computer_delegation_policy.replace_policy(
                expected_revision=None, policy=ComputerDelegationPolicy(4, 120), scope=scope
            )
        with self.storage.session() as session, session.transaction() as scope:
            lower = session.agent_run_policy.replace_policy(
                expected_revision=captured.revision, policy=AgentRunPolicy(2), scope=scope
            )
            session.agent_run_policy.inspect().policy.require_permits(model_round_ordinal=2)
            with self.assertRaises(AgentRunPolicyDenied):
                session.agent_run_policy.inspect().policy.require_permits(model_round_ordinal=3)
            session.computer_delegation_policy.replace_policy(
                expected_revision=computer.revision,
                policy=ComputerDelegationPolicy(2, 60),
                scope=scope,
            )
            with self.assertRaises(ComputerDelegationPolicyDenied):
                session.computer_delegation_policy.inspect().policy.require_permits(
                    computer_allowance=4, delegation_lifetime_seconds=120
                )
        with self.storage.session() as session, session.transaction() as scope:
            session.agent_run_policy.replace_policy(
                expected_revision=lower.revision, policy=AgentRunPolicy(8), scope=scope
            )
            with self.assertRaises(AgentRunPolicyDenied):
                captured.policy.require_permits(model_round_ordinal=5)
            self.assertEqual(captured.policy, AgentRunPolicy(4))

    def test_missing_projection_is_unavailable_not_default(self):
        for field, path, custom, scope_id, key in CONFIGURATIONS:
            self.assertEqual(self.put(path, custom).status_code, 200)
            with self.storage.session() as session, session.transaction():
                self.delete_projection(session, scope_id, key)
            with self.subTest(field=field):
                self.assertEqual(self.http.get(path, headers=self.headers).status_code, 503)
                self.assertEqual(self.put(path, custom).status_code, 503)
        before = self.facts()
        with self.assertRaises(ComputerDelegationPolicyUnavailable):
            initialize_computer_delegation_policy(storage_provider=self.storage)
        self.assertEqual(self.facts(), before)

    def test_wrong_source_latest_fact_cannot_be_hidden_by_projection(self):
        for field, path, custom, scope_id, key in CONFIGURATIONS:
            saved = self.put(path, custom).json()
            with self.storage.session() as session, session.transaction():
                session.events.append(
                    event_type=SETTING_EVENT_TYPE,
                    source="invalid.fixture",
                    actor_id="local.node.operator",
                    payload={
                        "scope_type": "capability_policy",
                        "scope_id": scope_id,
                        "key": key,
                        "value": custom.value(),
                    },
                )
            with self.subTest(field=field):
                self.assertEqual(self.http.get(path, headers=self.headers).status_code, 503)
                self.assertEqual(self.put(path, custom, saved["revision"]).status_code, 503)

    def test_canonical_boolean_cannot_masquerade_as_integer_projection(self):
        for field, path, custom, scope_id, key in CONFIGURATIONS:
            numeric = type(custom)(1) if field == "agent_run_policy" else type(custom)(1, 120)
            self.assertEqual(self.put(path, numeric).status_code, 200)
            value = numeric.value()
            value[next(iter(value))] = True
            with self.storage.session() as session, session.transaction():
                session.events.append(
                    event_type=SETTING_EVENT_TYPE,
                    source=SETTING_EVENT_SOURCE,
                    actor_id="local.node.operator",
                    payload={
                        "scope_type": "capability_policy",
                        "scope_id": scope_id,
                        "key": key,
                        "value": value,
                    },
                )
            with self.subTest(field=field):
                self.assertEqual(self.http.get(path, headers=self.headers).status_code, 503)

    def test_selected_snapshot_scope_and_foreign_participants_refuse(self):
        with self.storage.session() as session:
            with self.assertRaises((ValueError, TransactionScopeError)):
                session.computer_delegation_policy.initialize(scope=None)
            for field, _, policy, _, _ in CONFIGURATIONS:
                with self.subTest(field=field), self.assertRaises(ValueError):
                    getattr(session, field).inspect()
                with self.assertRaises((ValueError, TransactionScopeError)):
                    getattr(session, field).replace_policy(expected_revision=None, policy=policy)
        foreign = self.storage
        if getattr(foreign, "connection_owner", None) is not None:
            foreign = replace(foreign, connection_owner=None)
        with (
            self.storage.session() as first,
            first.transaction() as scope,
            foreign.session() as other,
        ):
            self.assertIsNot(first._connection, other._connection)
            first.require_active(scope)
            with self.assertRaises((ValueError, TransactionScopeError)):
                other.computer_delegation_policy.initialize(scope=scope)
            for field, _, policy, _, _ in CONFIGURATIONS:
                with (
                    self.subTest(field=field),
                    self.assertRaises((ValueError, TransactionScopeError)),
                ):
                    getattr(other, field).replace_policy(
                        expected_revision=None, policy=policy, scope=scope
                    )

    def test_concurrent_replacement_has_one_canonical_winner(self):
        for field, path, policy, _, _ in CONFIGURATIONS:
            barrier = Barrier(2)

            def replace_once(barrier=barrier, field=field, policy=policy):
                barrier.wait(timeout=10)
                with self.storage.session() as session, session.transaction() as scope:
                    try:
                        return getattr(session, field).replace_policy(
                            expected_revision=None, policy=policy, scope=scope
                        )
                    except AgentRunPolicyRevisionConflict, ComputerDelegationPolicyRevisionConflict:
                        return None

            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(replace_once) for _ in range(2)]
                values = tuple(f.result(timeout=15) for f in futures)
            with self.subTest(field=field):
                self.assertEqual(sum(value is not None for value in values), 1)
                self.assertEqual(self.http.get(path, headers=self.headers).status_code, 200)
        self.assertEqual(len(self.facts()), 2)

    def test_post_commit_close_failure_is_unknown_and_never_retried(self):
        provider = CloseFailureProvider(self.storage)
        client = self.client(provider)
        for field, path, custom, _, _ in CONFIGURATIONS:
            before = provider.opens
            response = self.put(path, custom, client=client)
            with self.subTest(field=field):
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()["detail"], field + "_outcome_unknown")
                self.assertEqual(provider.opens, before + 1)
                self.assertEqual(
                    self.http.get(path, headers=self.headers).json()["policy"], custom.value()
                )
                self.assertEqual(self.put(path, custom).status_code, 409)
        self.assertEqual(len(self.facts()), 2)

    def test_lost_commit_ack_is_unknown_and_inspectable(self):
        with self.storage.session() as session:
            manager = type(session.transactions)
        actual = manager.transaction

        @contextmanager
        def lost_ack(unit, **options):
            with actual(unit, **options) as scope:
                yield scope
            raise TransactionCommitOutcomeUnknownError("Synthetic committed acknowledgement loss")

        for field, path, custom, _, _ in CONFIGURATIONS:
            with patch.object(manager, "transaction", lost_ack):
                response = self.put(path, custom)
            with self.subTest(field=field):
                self.assertEqual(response.json()["detail"], field + "_outcome_unknown")
                self.assertEqual(
                    self.http.get(path, headers=self.headers).json()["policy"], custom.value()
                )
        self.assertEqual(len(self.facts()), 2)

    def test_falsey_provider_failure_never_falls_back_or_discloses_private_error(self):
        client = self.client(UnavailableFalseyProvider())
        with patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("No fallback"),
        ):
            for _, path, custom, _, _ in CONFIGURATIONS:
                read = client.get(path, headers=self.headers)
                write = self.put(path, custom, client=client)
                self.assertEqual((read.status_code, write.status_code), (503, 503))
                self.assertNotIn("private", read.text + write.text)
        self.assertEqual(self.facts(), ())

    def test_invalid_origin_rejects_before_selected_provider_access(self):
        with self.assertRaises(AgentRunPolicyRejected):
            replace_agent_run_policy(
                home=self.home,
                storage_provider=UnavailableFalseyProvider(),
                expected_revision=None,
                policy=AgentRunPolicy(4).value(),
                command_origin="plugin",
            )

    def test_caller_failure_rolls_back_both_policy_events_and_projections(self):
        before = self.facts()
        with (
            self.assertRaises(RuntimeError),
            self.storage.session() as session,
            session.transaction() as scope,
        ):
            for field, _, policy, _, _ in CONFIGURATIONS:
                getattr(session, field).replace_policy(
                    expected_revision=None, policy=policy, scope=scope
                )
            raise RuntimeError("Synthetic caller failure after both mutations")
        self.assertEqual(self.facts(), before)
        for _, path, _, _, _ in CONFIGURATIONS:
            self.assertIsNone(self.http.get(path, headers=self.headers).json()["revision"])

    def test_read_close_failure_discloses_no_tentative_policy(self):
        client = self.client(CloseFailureProvider(self.storage))
        for _, path, custom, _, _ in CONFIGURATIONS:
            self.assertEqual(self.put(path, custom).status_code, 200)
            response = client.get(path, headers=self.headers)
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("policy", {key for key in response.json() if key != "detail"})

    def seed_legacy(self):
        value = {
            "computer_allowance": 2,
            "delegation_lifetime_seconds": 120,
            "response_operators": [],
        }
        with self.storage.session() as session, session.transaction():
            session.events.append(
                event_type=SETTING_EVENT_TYPE,
                source=SETTING_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload={
                    "scope_type": "app",
                    "scope_id": "agentic_engine",
                    "key": "run_defaults.v1",
                    "value": value,
                },
            )
            self.insert_legacy_projection(session, value)

    def test_inspection_never_replaces_legacy_custody_with_defaults(self):
        self.seed_legacy()
        before = self.facts()
        with self.assertRaises(ComputerDelegationPolicyUnavailable):
            inspect_computer_delegation_policy(storage_provider=self.storage)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.http.get(CONFIGURATIONS[1][1], headers=self.headers).status_code, 503)

    def test_blank_initialization_preserves_canonical_history(self):
        before = self.facts()
        initialize_computer_delegation_policy(storage_provider=self.storage)
        initialize_computer_delegation_policy(storage_provider=self.storage)
        self.assertEqual(self.facts(), before)
        self.assertEqual(self.facts(), ())

    def test_startup_rejects_corrupt_response_selection_without_repair(self):
        with self.storage.session() as session, session.transaction() as scope:
            session.response_construction_selection.replace_selection(
                expected_revision=None,
                selection=ResponseConstructionSelection(("example.saved",)),
                scope=scope,
            )
            self.delete_projection(session, "response_construction")
        before = self.facts()
        with self.assertRaises(ComputerDelegationPolicyUnavailable):
            initialize_computer_delegation_policy(storage_provider=self.storage)
        self.assertEqual(self.facts(), before)

    def test_startup_lost_commit_or_close_acknowledgement_stays_unknown(self):
        before = self.facts()
        provider = CloseFailureProvider(self.storage)
        with self.assertRaises(ComputerDelegationPolicyOutcomeUnknown):
            initialize_computer_delegation_policy(storage_provider=provider)
        self.assertEqual(provider.opens, 1)
        with self.storage.session() as session:
            manager = type(session.transactions)
        actual = manager.transaction
        commits = []

        @contextmanager
        def lost_ack(unit, **options):
            with actual(unit, **options) as scope:
                yield scope
            commits.append(True)
            raise TransactionCommitOutcomeUnknownError("Synthetic startup acknowledgement loss")

        with (
            patch.object(manager, "transaction", lost_ack),
            self.assertRaises(ComputerDelegationPolicyOutcomeUnknown),
        ):
            initialize_computer_delegation_policy(storage_provider=self.storage)
        self.assertEqual(commits, [True])
        self.assertEqual(self.facts(), before)


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleSelectedPolicyTests(SelectedPolicyContract, unittest.TestCase):
    def setUp(self):
        from tests.support.substrate.oracle_identity import initialize_fixture
        from tests.support.substrate.oracle_policy import OraclePolicyFixtureProvider

        self.native = initialize_fixture(self)
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "absent"
        self.storage = OraclePolicyFixtureProvider(self.native)
        self.initialize_policy_case()

    def delete_projection(self, session, scope_id, key=None):
        statement = "DELETE FROM settings WHERE DBMS_LOB.COMPARE(scope_id,:scope_id)=0"
        parameters = {"scope_id": scope_id}
        if key is not None:
            statement += " AND DBMS_LOB.COMPARE(setting_key,:key)=0"
            parameters["key"] = key
        with session._connection.cursor() as cursor:
            cursor.execute(statement, parameters)

    def insert_legacy_projection(self, session, value):
        from branespace.data_layer.oracle.substrate.settings import OracleSettingsStore

        OracleSettingsStore(session._connection, session.transactions).set_value(
            scope_type="app", scope_id="agentic_engine", key="run_defaults.v1", value=value
        )

    def test_ambient_native_transaction_is_not_a_policy_snapshot(self):
        with self.storage.session() as session, session._connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION READ ONLY")
            try:
                with self.assertRaisesRegex(ValueError, "snapshot_required"):
                    session.agent_run_policy.inspect()
            finally:
                session._connection.rollback()
        self.assertFalse(self.home.exists())

    def test_projection_and_latest_fact_keep_one_snapshot_across_replacement(self):
        from branespace.data_layer.oracle.governance.authority import policies

        saved = self.put(CONFIGURATIONS[0][1], AgentRunPolicy(4)).json()
        native_row = policies.row
        with self.storage.session(readonly=True) as reader, reader.read_snapshot():
            intervened = False

            def intervene(connection, statement, parameters=None):
                nonlocal intervened
                if connection is reader._connection and not intervened:
                    intervened = True
                    with self.storage.session() as writer, writer.transaction() as scope:
                        writer.agent_run_policy.replace_policy(
                            expected_revision=saved["revision"],
                            policy=AgentRunPolicy(7),
                            scope=scope,
                        )
                return native_row(connection, statement, parameters)

            with patch.object(policies, "row", side_effect=intervene):
                snapshot = reader.agent_run_policy.inspect()
            self.assertTrue(intervened)
            self.assertEqual(snapshot.policy, AgentRunPolicy(4))
            self.assertEqual(snapshot.revision, saved["revision"])
        self.assertEqual(
            self.http.get(CONFIGURATIONS[0][1], headers=self.headers).json()["policy"],
            AgentRunPolicy(7).value(),
        )

    def test_latest_wrong_actor_is_not_operator_authority(self):
        for _, path, custom, scope_id, key in CONFIGURATIONS:
            self.assertEqual(self.put(path, custom).status_code, 200)
            with self.storage.session() as session, session.transaction():
                session.events.append(
                    event_type=SETTING_EVENT_TYPE,
                    source=SETTING_EVENT_SOURCE,
                    actor_id="plugin.actor",
                    payload={
                        "scope_type": "capability_policy",
                        "scope_id": scope_id,
                        "key": key,
                        "value": custom.value(),
                    },
                )
            self.assertEqual(self.http.get(path, headers=self.headers).status_code, 503)

    def test_exact_typed_coordinates_ignore_nearby_unrelated_events(self):
        field, path, custom, scope_id, key = CONFIGURATIONS[0]
        saved = self.put(path, custom).json()
        coordinate = dict(scope_type="capability_policy", scope_id=scope_id, key=key)
        with self.storage.session() as session, session.transaction():
            for selector in coordinate:
                for value in (coordinate[selector].upper(), [coordinate[selector]], None, True):
                    session.events.append(
                        event_type=SETTING_EVENT_TYPE,
                        source=SETTING_EVENT_SOURCE,
                        actor_id="local.node.operator",
                        payload=coordinate | {selector: value, "value": custom.value()},
                    )
        self.assertEqual(self.http.get(path, headers=self.headers).json(), saved)

    def test_existing_policy_and_selection_port_signatures_match(self):
        from branespace.kernel.ports.governance.agent_run_policy import AgentRunPolicyStore
        from branespace.kernel.ports.governance.computer_delegation_policy import (
            ComputerDelegationPolicyStore,
        )
        from branespace.kernel.ports.substrate.settings import ResponseConstructionSelectionStore

        def shape(method):
            return tuple(
                (name, value.kind, value.default)
                for name, value in inspect.signature(method).parameters.items()
                if name != "self"
            )

        with self.storage.session() as session:
            for port, implementation in (
                (AgentRunPolicyStore, session.agent_run_policy),
                (ComputerDelegationPolicyStore, session.computer_delegation_policy),
                (ResponseConstructionSelectionStore, session.response_construction_selection),
            ):
                for name, method in vars(port).items():
                    if not name.startswith("_") and callable(method):
                        with self.subTest(port=port.__name__, method=name):
                            self.assertEqual(shape(getattr(implementation, name)), shape(method))


class SQLiteSelectedPolicyTests(SelectedPolicyContract, unittest.TestCase):
    placeholder = "?"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        initialize_selected_core(self.home)
        selected = select_core_storage(self.home)
        self.addCleanup(selected.close)
        self.storage = selected.conversation_storage()
        self.initialize_policy_case()

    def test_default_endpoint_retains_selected_provider_after_first_admission(self):
        endpoint = AppAgentRunPolicyEndpoint(app_home=self.home)
        self.addCleanup(endpoint.close)
        target = "branespace.app.server.features.governance.agent_run_policy.endpoint.select_core_storage"
        with patch(target, wraps=select_core_storage) as selection:
            self.assertIsNone(endpoint.inspect().revision)
            saved = endpoint.replace(expected_revision=None, policy=AgentRunPolicy(4).value())
            self.assertEqual(endpoint.inspect(), saved)
            self.assertEqual(selection.call_count, 1)


class PostgreSQLSelectedPolicyTests(SelectedPolicyContract, fixture.PostgreSQLRestoreFixture):
    placeholder = "%s"

    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.initial_history = session.history.current()
        self.storage = self.provider(self.initial_history)
        self.initialize_policy_case()

    def test_startup_rejects_unsupported_legacy_state_without_replacing_it(self):
        self.seed_legacy()
        before = self.facts()
        with self.assertRaises(ComputerDelegationPolicyUnavailable):
            initialize_computer_delegation_policy(storage_provider=self.storage)
        self.assertEqual(self.facts(), before)

    def test_foreign_namespace_stale_history_and_read_committed_refuse(self):
        client = self.client(replace(self.storage, expected_store_id="foreign"))
        self.assertEqual(client.get(CONFIGURATIONS[0][1], headers=self.headers).status_code, 503)
        with self.storage.session() as session:
            session._connection.execute("BEGIN ISOLATION LEVEL READ COMMITTED")
            try:
                with self.assertRaises(ValueError):
                    session.agent_run_policy.inspect()
            finally:
                session._connection.execute("ROLLBACK")
        self.enroll()
        self.assertEqual(self.http.get(CONFIGURATIONS[0][1], headers=self.headers).status_code, 503)
        self.assertEqual(self.put(CONFIGURATIONS[0][1], AgentRunPolicy(4)).status_code, 503)
        self.assertFalse((self.home / "data").exists())
