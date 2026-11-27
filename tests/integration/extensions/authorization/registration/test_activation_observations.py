"""Prompt-owned activation facts, freshly joined to the caller's OAuth source."""

import json
import os
import subprocess
import sys
import unittest
from contextlib import contextmanager, nullcontext
from hashlib import sha256
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.app.services.governance.authorizations.registration.observation import (
    _observe_oauth_sources,
)
from branespace.app.services.governance.authorizations.registration.sources import (
    resolve_oauth_source_origin,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
)
from branespace.data_layer.common.transactions.observations import fixed_writer_reads_excluded
from branespace.kernel.domain.extensions.plugins import PluginLifecycleValidationError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.extensions.authorization.registration_storage.fixture import runtime, storage
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.catalogs.test_selected_client_selections import (
    write_graph_fixture,
)
from tests.integration.substrate.restore.mysql import test_authorization_contracts as mysql
from tests.integration.substrate.restore.oracle import test_authorization_contracts as oracle
from tests.integration.substrate.restore.sqlserver import test_authorization_contracts as sqlserver
from tests.support.substrate.database import mutate_native_from_process


class ActivationObservationContract(SelectionFixture):
    def prepare_observation(self):
        discovery = discover_source_plugins(self.roots)
        self.inputs = discovery, discover_activation_manifest_candidates(discovery)
        module = (
            "sqlite.extensions.plugins.store"
            if self.dialect == "sqlite"
            else self.dialect + ".extensions.plugins"
        )
        self.lifecycle_module = import_module("branespace.data_layer." + module)
        with self.provider.session(readonly=True) as reader:
            self.reader_code = type(reader.lifecycle).current_activation_facts.__code__

    def owner(self):
        return PreparationObservations(
            provider=self.provider,
            history=self.provider.expected_history,
            require_local=lambda: None,
        )

    def observe(self, session):
        return _observe_oauth_sources(
            home=self.home,
            plugin_source_roots=self.roots,
            storage_session=session,
            _source_inputs=self.inputs,
        )

    def require_source_origin(self, session, observation):
        return resolve_oauth_source_origin(
            home=self.home,
            plugin_source_roots=self.roots,
            runtime=self.runtime,
            source_id=self.source_id,
            revision=None,
            connection_id=self.connection.connection_id,
            storage_session=session,
            _source_observation=observation,
        )

    def acquire(self, owner, *, require_source=True, proof_available=True):
        reads, previous = [], sys.getprofile()

        def profile(frame, event, argument):
            if event == "call" and frame.f_code is self.reader_code:
                reads.append(True)
            if previous is not None:
                previous(frame, event, argument)

        with owner.stage() as stage, self.mounted.open_operation_scope():
            proof = stage.session.observe_prompt_reads(dependency="authorization")
            with (
                nullcontext()
                if proof_available
                else patch.object(type(stage.session), "observe_prompt_reads", return_value=None)
            ):
                sys.setprofile(profile)
                try:
                    observed = self.observe(stage.session)
                    if require_source:
                        self.require_source_origin(stage.session, observed)
                finally:
                    sys.setprofile(previous)
        return observed, len(reads), proof is not None

    def test_unchanged_activation_is_read_once_but_join_is_bound_to_each_new_session(self):
        with self.owner() as owner:
            cold, count, proof = self.acquire(owner)
            self.assertEqual(count, 1)
            warm, count, next_proof = self.acquire(owner)
            self.assertEqual(next_proof, proof)
            self.assertEqual(count == 0, proof)
            if self.dialect == "sqlite":
                self.assertTrue(proof, "The fixture must exercise protected prompt reuse")
            self.assertEqual(warm.activated_plugins, cold.activated_plugins)
            self.assertEqual(warm.activation_statuses, cold.activation_statuses)
            self.assertIsNot(warm.participant, cold.participant)
            owner.discard_prompt_facts()
            self.assertEqual(self.acquire(owner)[1], 1)
        with self.owner() as next_prompt:
            self.assertEqual(self.acquire(next_prompt)[1], 1)

    def mutate_activation(self, *, foreign, corruption=False):
        table = "[__core__].plugin_lifecycle" if self.dialect == "sqlserver" else "plugin_lifecycle"
        change = (
            "activation_event_sequence=activation_event_sequence+1"
            if corruption
            else "state='disabled'"
        )
        column, plugin = self.activation_key(self.data["id"])
        sql = f"UPDATE {table} SET {change} WHERE {column}=?"
        if not foreign:
            with self.provider.session() as writer, writer.transaction():
                write_graph_fixture(writer, sql, (plugin,))
        elif self.dialect == "sqlite":
            script = (
                "import json,sqlite3,sys; p,s,k=json.loads(sys.stdin.read()); "
                "c=sqlite3.connect(p); c.execute(s,(k,)); c.commit(); c.close()"
            )
            subprocess.run(
                [sys.executable, "-c", script],
                input=json.dumps([str(self.path), sql, plugin]),
                text=True,
                capture_output=True,
                check=True,
                timeout=10,
            )
        else:
            marker = ":plugin" if self.dialect == "oracle" else "%(plugin)s"
            mutate_native_from_process(
                self,
                self.provider,
                dialect=self.dialect,
                statement=sql.replace("?", marker),
                parameters={"plugin": plugin},
            )

    def activation_key(self, plugin):
        return (
            ("plugin_id", plugin)
            if self.dialect in ("sqlite", "postgresql")
            else ("plugin_key", sha256(plugin.encode("utf-8")).digest())
        )

    def assert_mutation_refuses(self, *, foreign, corruption=False):
        with self.owner() as owner:
            self.acquire(owner)
            warm = self.acquire(owner)
            self.assertEqual(warm[1] == 0, warm[2])
            generation = self.provider.local_changes.prompt_generation
            self.mutate_activation(foreign=foreign, corruption=corruption)
            if foreign:
                self.assertEqual(self.provider.local_changes.prompt_generation, generation)
            with self.assertRaises(
                PluginLifecycleValidationError if corruption else ConnectionContractResolutionError
            ):
                self.acquire(owner)

    def test_local_activation_change_refuses_the_next_source_join(self):
        self.assert_mutation_refuses(foreign=False)

    def test_invocation_activation_query_uses_only_selected_keys_and_original_reader(self):
        from branespace.data_layer.common.authorization_journal.phase import activation

        def bind(key):
            return ":" + key if self.dialect in ("sqlite", "oracle") else "%(" + key + ")s"

        with self.owner() as owner, owner.stage() as stage:
            for selected in (
                ("fixture.first",),
                ("fixture.second",),
                ("fixture.first", "fixture.second"),
            ):
                part = activation.invocation_query_part(
                    stage.session, selected, bind=bind, dialect=self.dialect
                )
                expected = tuple(self.activation_key(plugin_id)[1] for plugin_id in selected)
                self.assertEqual(tuple(part[4].values()), expected)
            with patch.object(self.lifecycle_module, "activation_facts_query") as substituted:
                self.assertIsNone(
                    activation.invocation_query_part(
                        stage.session,
                        selected,
                        bind=bind,
                        dialect=self.dialect,
                    )
                )
                substituted.assert_not_called()

    def test_foreign_activation_change_refuses_the_next_source_join(self):
        self.assert_mutation_refuses(foreign=True)

    def test_foreign_activation_corruption_cannot_reuse_checked_facts(self):
        self.assert_mutation_refuses(foreign=True, corruption=True)

    def test_substituted_query_decoder_and_reader_keep_the_ordinary_path(self):
        from branespace.kernel.domain.extensions import plugins

        with self.owner() as owner:
            self.acquire(owner)
            self.acquire(owner)
            with owner.stage() as stage:
                for target, name in (
                    (self.lifecycle_module, "activation_facts_query"),
                    (self.lifecycle_module, "decode_activation_facts"),
                    (type(stage.session.lifecycle), "current_activation_facts"),
                    (plugins.PluginLifecycleRecord, "__post_init__"),
                    (plugins, "validate_lifecycle_version"),
                ):
                    with (
                        self.subTest(reader=name),
                        patch.object(
                            target, name, side_effect=RuntimeError("substituted")
                        ) as changed,
                        self.assertRaisesRegex(RuntimeError, "substituted"),
                    ):
                        self.observe(stage.session)
                    changed.assert_called_once()

    def test_writer_and_missing_proof_always_read_activation_facts(self):
        with self.owner() as owner:
            self.acquire(owner)
            self.acquire(owner)
            self.assertEqual(self.acquire(owner, proof_available=False)[1], 1)
            with (
                self.provider.session() as writer,
                writer.transaction(),
                owner.bind_session(writer),
            ):
                self.observe(writer)
                table = (
                    "[__core__].plugin_lifecycle"
                    if self.dialect == "sqlserver"
                    else "plugin_lifecycle"
                )
                column, plugin = self.activation_key(self.data["id"])
                write_graph_fixture(
                    writer,
                    f"UPDATE {table} SET activation_event_sequence=activation_event_sequence+1 "
                    f"WHERE {column}=?",
                    (plugin,),
                )
                with self.assertRaises(PluginLifecycleValidationError):
                    self.observe(writer)

    @contextmanager
    def activation_writer_phase(self, owner):
        with (
            self.provider.phase_session(
                readonly=False,
                expected_history=self.provider.expected_history,
            ) as lease,
            lease.admitted_readback_transaction() as (session, scope, _),
            owner.bind_session(session),
        ):
            yield session, scope

    def measured_writer_activation(self, session):
        reads, previous = [], sys.getprofile()

        def profile(frame, event, argument):
            if event == "call" and frame.f_code is self.reader_code:
                reads.append(True)
            if previous is not None:
                previous(frame, event, argument)

        sys.setprofile(profile)
        try:
            result = self.observe(session)
        finally:
            sys.setprofile(previous)
        return result, len(reads)

    def test_activation_admitted_writer_reuses_only_its_pristine_excluded_phase(self):
        with self.owner() as owner:
            self.acquire(owner)
            for _ in range(2):
                with self.activation_writer_phase(owner) as (session, _):
                    eligible = (
                        fixed_writer_reads_excluded(session)
                        and session.transactions._observation_witness() is not None
                    )
                    first, cold = self.measured_writer_activation(session)
                    second, warm = self.measured_writer_activation(session)
                    self.assertEqual(first.activated_plugins, second.activated_plugins)
                    self.assertIsNot(first, second)
                    self.assertIs(second.participant, session)
                    self.assertEqual(cold, 1)
                    self.assertEqual(warm, 0 if eligible else 1)
                    if self.dialect == "sqlite":
                        self.assertTrue(eligible)

    def test_activation_writer_rechecks_after_savepoint_rollback_and_releases_nothing(self):
        released = []
        with self.owner() as owner:
            self.acquire(owner)
            with self.assertRaises(TransactionScopeError):
                with self.activation_writer_phase(owner) as (session, scope):
                    first, _ = self.measured_writer_activation(session)
                    phase = session.transactions._storage_phase
                    checkpoint = phase.checkpoint(scope)
                    begin = (
                        "SAVE TRANSACTION activation_probe"
                        if self.dialect == "sqlserver"
                        else "SAVEPOINT activation_probe"
                    )
                    rollback = (
                        "ROLLBACK TRANSACTION activation_probe"
                        if self.dialect == "sqlserver"
                        else "ROLLBACK TO SAVEPOINT activation_probe"
                    )
                    write_graph_fixture(session, begin, ())
                    table = (
                        "[__core__].plugin_lifecycle"
                        if self.dialect == "sqlserver"
                        else "plugin_lifecycle"
                    )
                    column, plugin = self.activation_key(self.data["id"])
                    write_graph_fixture(
                        session,
                        f"UPDATE {table} SET activation_event_sequence=activation_event_sequence+1 "
                        f"WHERE {column}=?",
                        (plugin,),
                    )
                    with self.assertRaises(PluginLifecycleValidationError):
                        self.measured_writer_activation(session)
                    write_graph_fixture(session, rollback, ())
                    if self.dialect not in ("oracle", "sqlserver"):
                        write_graph_fixture(session, "RELEASE SAVEPOINT activation_probe", ())
                    restored, reads = self.measured_writer_activation(session)
                    self.assertEqual(restored.activated_plugins, first.activated_plugins)
                    self.assertEqual(reads, 1)
                    phase.require_unchanged(scope, checkpoint)
                released.append(True)
            self.assertEqual(released, [])
            with self.activation_writer_phase(owner) as (session, _):
                self.assertEqual(self.measured_writer_activation(session)[1], 1)

    def test_activation_next_writer_rejects_foreign_change_without_local_notification(self):
        with self.owner() as owner:
            with self.activation_writer_phase(owner) as (session, _):
                self.measured_writer_activation(session)
                self.measured_writer_activation(session)
            generation = self.provider.local_changes.prompt_generation
            self.mutate_activation(foreign=True, corruption=True)
            self.assertEqual(self.provider.local_changes.prompt_generation, generation)
            with (
                self.assertRaises(PluginLifecycleValidationError),
                self.activation_writer_phase(owner) as (session, _),
            ):
                self.measured_writer_activation(session)

    def test_activation_warm_writer_does_not_hide_substituted_decoder(self):
        with self.owner() as owner, self.activation_writer_phase(owner) as (session, _):
            self.measured_writer_activation(session)
            with (
                patch.object(
                    self.lifecycle_module,
                    "decode_activation_facts",
                    side_effect=RuntimeError("substituted"),
                ) as changed,
                self.assertRaisesRegex(RuntimeError, "substituted"),
            ):
                self.measured_writer_activation(session)
            changed.assert_called_once()

    def test_rolled_back_activation_change_discards_prior_prompt_facts(self):
        with self.owner() as owner:
            self.acquire(owner)
            self.acquire(owner)
            with (
                self.provider.session() as writer,
                self.assertRaisesRegex(RuntimeError, "rollback"),
                writer.transaction(),
                owner.bind_session(writer),
            ):
                self.observe(writer)
                raise RuntimeError("rollback")
            self.assertEqual(self.acquire(owner)[1], 1)

    def test_provider_without_optional_reader_uses_ordinary_activation_entry(self):
        calls = []

        def read(*, plugin_ids):
            calls.append(plugin_ids)
            return ()

        session = SimpleNamespace(lifecycle=SimpleNamespace(current_activation_facts=read))
        inputs = SimpleNamespace(errors=(), conflicts=()), ()
        for _ in range(2):
            observed = _observe_oauth_sources(
                home=self.home,
                plugin_source_roots=(),
                storage_session=session,
                _source_inputs=inputs,
            )
            self.assertEqual(observed.activated_plugins, ())
            self.assertIs(observed.participant, session)
        self.assertEqual(calls, [(), ()])


class ActivationEventReaderSelectionTests(unittest.TestCase):
    def test_unknown_engine_cannot_be_used_as_a_runtime_import_path(self):
        from branespace.data_layer.common.authorization_journal.source.provenance import (
            _activation_event_readers,
        )

        with patch(
            "importlib.import_module", side_effect=AssertionError("Dynamic loading forbidden")
        ):
            for dialect in ("", "os", "provider.mcp", "sqlite/../oracle"):
                with self.subTest(dialect=dialect), self.assertRaises(ValueError):
                    _activation_event_readers(dialect)


class ActivationObservationTests(ActivationObservationContract, unittest.TestCase):
    dialect = "sqlite"
    reopen = runtime.SQLiteRuntimeStorageTests.reopen

    def setUp(self):
        self.sqlite_setup()
        self.prepare_observation()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLActivationObservationTests(ActivationObservationContract, unittest.TestCase):
    dialect = "postgresql"
    reopen = storage.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        self.postgres_setup()
        self.prepare_observation()


class OracleActivationObservationTests(
    ActivationObservationContract, oracle._OracleAuthorizationFixture
):
    dialect = "oracle"

    def setUp(self):
        super().setUp()
        self.prepare_observation()


class MySQLActivationObservationTests(
    ActivationObservationContract, mysql._MySQLAuthorizationFixture
):
    dialect = "mysql"

    def setUp(self):
        super().setUp()
        self.prepare_observation()


class SQLServerActivationObservationTests(
    ActivationObservationContract, sqlserver._SQLServerAuthorizationFixture
):
    dialect = "sqlserver"

    def setUp(self):
        super().setUp()
        self.prepare_observation()
