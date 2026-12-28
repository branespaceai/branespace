"""Portable closed resource SQL/decoder checks; native execution is separate."""

import json
import sqlite3
import unittest
from contextlib import nullcontext
from datetime import UTC, datetime
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.tools.preparation.observations import PreparationObservations
from branespace.data_layer.common.authorization_journal.ceremony.acquisition import reuse
from branespace.data_layer.common.authorization_journal.phase import queries
from branespace.data_layer.common.authorization_journal.resource.observation_queries import (
    decode_resource,
    default_parts,
    resource_parts,
)
from branespace.data_layer.common.transactions.connections import LocalStorageChanges
from branespace.data_layer.sqlite.substrate.events.store import event_from_row
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageRevision,
    CoreStoreIdentity,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import CorePromptReadObservation
from tests.contract.authorization.ceremonies.test_direct_resource_invocations import records
from tests.contract.tools.agent.test_binding_authority import DIGEST


class ResourceObservationQueryTests(unittest.TestCase):
    def setUp(self):
        self.connection = sqlite3.connect(":memory:")
        self.connection.row_factory = sqlite3.Row
        self.addCleanup(self.connection.close)
        self.connection.executescript(
            "CREATE TABLE connection_defaults(connection_type_id TEXT,connection_id TEXT,set_at TEXT);"
            "CREATE TABLE events(id TEXT PRIMARY KEY,sequence INTEGER,event_type TEXT,actor_id TEXT,"
            "source TEXT,payload_json TEXT,created_at TEXT);"
            "CREATE TABLE oauth_recipient_rejections(binding_digest TEXT);"
        )
        self.base, self.reservation, _ = records()
        self.identity = self.reservation["invocation_id"]
        self.now = datetime.now(UTC).replace(microsecond=0)
        self.reservation["deadline_epoch_ms"] = int(self.now.timestamp() * 1000) + 60000

    def acquire(self, *parts):
        sql, parameters = queries.statement(parts, dialect="sqlite")
        return tuple(dict(row) for row in self.connection.execute(sql, parameters))

    @staticmethod
    def bind(name):
        return ":" + name

    def resource(self):
        return resource_parts(self.identity, DIGEST, bind=self.bind, dialect="sqlite")

    def decode(self, rows):
        return decode_resource(rows, invocation_id=self.identity, event=event_from_row)

    def append(self, payload, *, sequence=1):
        self.connection.execute(
            "INSERT INTO events VALUES(?,?,?,?,?,?,?)",
            (
                str(uuid4()),
                sequence,
                "kernel.capability.invocation.traced",
                "fixture.caller",
                "kernel.capabilities.invocation",
                json.dumps(to_json_compatible(payload)),
                self.now.isoformat(),
            ),
        )

    def test_all_native_parts_compose_with_separate_selector_parameters(self):
        for dialect in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            with self.subTest(dialect=dialect):
                bind = (
                    self.bind
                    if dialect in ("sqlite", "oracle")
                    else lambda name: "%(" + name + ")s"
                )
                sql, parameters = queries.statement(
                    (
                        default_parts("fixture.oauth", bind=bind, dialect=dialect),
                        resource_parts(self.identity, DIGEST, bind=bind, dialect=dialect),
                    ),
                    dialect=dialect,
                )
                self.assertEqual(
                    set(parameters),
                    {
                        "resource_connection_type",
                        "resource_invocation",
                        "resource_binding",
                    }
                    | ({"closed_maximum_rows"} if dialect == "oracle" else set()),
                )
                if dialect == "oracle":
                    self.assertEqual(parameters["closed_maximum_rows"], queries.MAX_PHASE_ROWS + 1)
                    self.assertIn("FETCH FIRST :closed_maximum_rows ROWS ONLY", sql)
                self.assertIn("resource_default", sql)
                self.assertIn("resource_direct", sql)
                self.assertIn("resource_recipient", sql)


class CeremonyDecodeMemoTests(unittest.TestCase):
    """Synthetic pure-decoder values; this does not issue resource authority."""

    def setUp(self):
        from branespace.data_layer.common.authorization_journal.resource.decoding import (
            CeremonyDecodeMemo,
        )

        self.memo = CeremonyDecodeMemo()
        self.calls = 0
        self.columns = ("body", "count")
        self.rows = ({"body": "canonical payload", "count": 1},)

    def decode(self, rows=None, *, columns=None, error=False):
        from branespace.data_layer.common.authorization_journal.phase.facts import (
            _FACTORY,
            CeremonyPhaseFacts,
        )

        observation = object()

        def read():
            self.calls += 1
            if error:
                raise ValueError("Malformed synthetic canonical evidence")
            return CeremonyPhaseFacts(
                observation,
                "authorization",
                {"decoded": {"value": "original"}},
                {"head": {"authorization": {"revision": 1}}},
                {"branes": ()},
                None,
                None,
                None,
                _FACTORY,
            )

        value = self.memo.decode(
            records=self.rows if rows is None else rows,
            columns=self.columns if columns is None else columns,
            observation=observation,
            read=read,
        )
        self.assertIs(value.storage_observation, observation)
        return value

    def test_unsupported_or_oversize_rows_do_not_retain_or_hide_decoder_errors(self):
        for changed in (
            ({"body": object(), "count": 1},),
            ({"body": "x" * (2 * 1024 * 1024 + 1), "count": 1},),
            ({"body": "missing count"},),
        ):
            self.decode(changed)
            self.assertIsNone(self.memo._entry)
            before = self.calls
            self.decode(changed)
            self.assertEqual(self.calls, before + 1)
        self.decode()
        with self.assertRaises(ValueError):
            self.decode(({"body": "malformed", "count": 1},), error=True)
        self.assertIsNone(self.memo._entry)
        before = self.calls
        self.decode()
        self.assertEqual(self.calls, before + 1)

    def test_signed_zero_does_not_inherit_another_native_scalar_representation(self):
        self.decode(({"body": "payload", "count": 0.0},))
        self.decode(({"body": "payload", "count": -0.0},))
        self.assertEqual(self.calls, 2)


class NativeReadonlyClockTests(unittest.TestCase):
    """Local helper guards only; actual trigger and query proof is native."""

    @staticmethod
    def owner(connection, witness, engine):
        return SimpleNamespace(
            _connection=connection,
            _scope=None,
            _observation_witness=Mock(return_value=witness),
            _read_profile_eligible=lambda: import_module(
                f"branespace.data_layer.{engine}.database.change_tracking"
            ).change_tracking_eligible(connection),
        )

    def test_clock_requires_exact_read_owner_and_unchanged_native_witness(self):
        for engine in ("mysql", "oracle", "sqlserver"):
            with self.subTest(engine=engine):
                module = import_module(f"branespace.data_layer.{engine}.database.change_tracking")
                connection, witness = object(), object()
                owner = self.owner(connection, witness, engine)
                record = dict(namespace="fixture", revision=7, commit_scn=900)
                with (
                    patch.object(module, "row", return_value=record) as read,
                    patch.object(
                        module,
                        "change_tracking_eligible",
                        return_value=True,
                    ),
                ):
                    expected = ("fixture", 7, 900) if engine == "oracle" else ("fixture", 7)
                    self.assertEqual(module.readonly_revision(connection, owner), expected)
                    self.assertEqual(owner._observation_witness.call_count, 2)
                    read.reset_mock()
                    self.assertIsNone(module.readonly_revision(object(), owner))
                    read.assert_not_called()
                    owner._scope = object()
                    self.assertIsNone(module.readonly_revision(connection, owner))
                    read.assert_not_called()
                    owner._scope = None
                    owner._observation_witness.side_effect = (witness, object())
                    self.assertIsNone(module.readonly_revision(connection, owner))

    def test_missing_malformed_or_unaudited_clock_never_issues_a_reuse_key(self):
        for engine in ("mysql", "oracle", "sqlserver"):
            with self.subTest(engine=engine):
                module = import_module(f"branespace.data_layer.{engine}.database.change_tracking")
                connection, witness = object(), object()
                owner = self.owner(connection, witness, engine)
                for record in (
                    None,
                    dict(namespace="fixture", revision=True, commit_scn=1),
                    dict(namespace="fixture", revision=-1, commit_scn=1),
                    dict(namespace="", revision=1, commit_scn=1),
                ):
                    with (
                        patch.object(module, "row", return_value=record),
                        patch.object(
                            module,
                            "change_tracking_eligible",
                            return_value=True,
                        ),
                    ):
                        self.assertIsNone(module.readonly_revision(connection, owner))
                # SQL Server's phase witness itself audits its runtime profile;
                # MySQL/Oracle audit explicitly in this capture helper.
                owner._observation_witness.return_value = None if engine == "sqlserver" else witness
                with (
                    patch.object(module, "row") as read,
                    patch.object(
                        module,
                        "change_tracking_eligible",
                        return_value=False,
                    ),
                ):
                    self.assertIsNone(module.readonly_revision(connection, owner))
                    read.assert_not_called()


class FixedResourceClockOwnershipTests(unittest.TestCase):
    def test_fixed_components_are_separate_from_generic_callback_components(self):
        from branespace.data_layer.common.authorization_journal.phase.components import (
            components,
            fixed_resource_components,
            require_components,
        )

        for dialect in ("mysql", "oracle", "sqlserver"):
            with self.subTest(dialect=dialect):
                generic = components(dialect=dialect)
                fixed = fixed_resource_components(generic)
                require_components(fixed)
                self.assertIsNone(generic.mutation_parts)
                self.assertIsNone(generic.mutation_witness)
                self.assertIsNotNone(generic.mutation_revision)
                self.assertIsNone(fixed.mutation_revision)
                self.assertIsNotNone(fixed.mutation_parts)
                self.assertIsNotNone(fixed.mutation_witness)


class NativeOrdinaryGrantFilterTests(unittest.TestCase):
    """The void validator must not replace an exact permission selector."""

    def test_valid_full_selectors_reach_native_batch_without_replacement(self):
        from branespace.kernel.domain.governance.permissions import PermissionGrantStatus

        caller, capability = "fixture." + "é😀" * 2100, "fixture.resource.read"
        for engine in ("mysql", "oracle", "sqlserver"):
            module = import_module(f"branespace.data_layer.{engine}.governance.permissions.reads")
            for filters in (
                {},
                {"caller_plugin_id": caller},
                {"capability_name": capability},
                {"caller_plugin_id": caller, "capability_name": capability},
            ):
                with self.subTest(engine=engine, fields=tuple(filters)):
                    store = SimpleNamespace(get=Mock(side_effect=AssertionError("per-key query")))
                    with (
                        patch.object(module, "_snapshot", return_value=nullcontext()),
                        patch.object(module, "candidate_facts", return_value=()) as batch,
                    ):
                        observed = module.list_current_grants(
                            store,
                            **filters,
                            status=PermissionGrantStatus.ACTIVE,
                            limit=37,
                        )
                    self.assertEqual(observed, ())
                    batch.assert_called_once_with(store, filters, "active", 37, module._TYPES)
                    store.get.assert_not_called()

    def test_invalid_selectors_fail_before_snapshot_or_native_batch(self):
        from branespace.kernel.domain.governance.permissions import PermissionValidationError

        for engine in ("mysql", "oracle", "sqlserver"):
            module = import_module(f"branespace.data_layer.{engine}.governance.permissions.reads")
            for field in ("caller_plugin_id", "capability_name"):
                for invalid in ("", " padded", 42):
                    with (
                        self.subTest(engine=engine, field=field),
                        patch.object(
                            module,
                            "_snapshot",
                        ) as snapshot,
                        patch.object(module, "candidate_facts") as batch,
                    ):
                        with self.assertRaises(PermissionValidationError):
                            module.list_current_grants(object(), **{field: invalid})
                        snapshot.assert_not_called()
                        batch.assert_not_called()


class NativePermissionBatchCandidateTests(unittest.TestCase):
    """Index validation and full-key selection survive a single streamed read."""

    @staticmethod
    def projected(module, caller):
        from branespace.kernel.domain.governance.permissions import PermissionGrantRecord

        projection_module = import_module(module.__package__ + ".projection")
        record = PermissionGrantRecord(caller, "resource.read", "low", "owner", "2026-10-31")
        values = vars(record)
        indices = {
            "coordinate_key": projection_module.coordinate_key(values[k] for k in module.KEYS),
            "scope_key": projection_module.coordinate_key(values[k] for k in module.KEYS),
            "caller_key": projection_module.coordinate_key((caller,)),
            "capability_key": projection_module.coordinate_key(("resource.read",)),
        }
        return {"candidate_kind": 0} | {"p_" + k: v for k, v in (values | indices).items()}

    def test_canonical_only_malformed_key_remains_a_candidate_after_valid_text(self):
        for engine in ("mysql", "oracle", "sqlserver"):
            with self.subTest(engine=engine):
                module = import_module(
                    f"branespace.data_layer.{engine}.governance.permissions.batch"
                )
                projection = import_module(module.__package__ + ".projection")
                store = SimpleNamespace(
                    _connection=object(), _rows=projection.PermissionRows(None, None)
                )
                valid = self.projected(module, "A")
                malformed = {
                    "candidate_kind": 1,
                    "key_caller_plugin_id": None,
                    "key_capability_name": "resource.read",
                    "key_risk_class": "low",
                }
                for limit, expected in ((1, 1), (2, 2)):
                    with patch.object(
                        module, "iter_rows", return_value=(row for row in (malformed, valid))
                    ) as read:
                        result = module.candidate_facts(
                            store, {}, "active", limit, ("grant", "revoke")
                        )
                    self.assertEqual(len(result), expected)
                    self.assertEqual(result[0][0][0], "A")
                    if limit == 2:
                        self.assertIsNone(result[1][0][0])
                    read.assert_called_once()


class CeremonyGuardRaceTests(unittest.TestCase):
    def setUp(self):
        identity = CoreStoreIdentity(str(uuid4()), str(uuid4()), str(uuid4()), "a" * 64)
        self.history = CoreHistoryAdmission(identity, identity.history_id)
        self.revision = CoreStorageRevision(identity, 1, "b" * 64, "a" * 64)
        self.changes = LocalStorageChanges()
        self.generation, self.proof_available, self.invalid = 0, True, False

        class Provider:
            local_changes = self.changes

        self.owner = PreparationObservations(
            provider=Provider(), history=self.history, require_local=lambda: None
        )
        self.addCleanup(self.owner.close)
        self.session = SimpleNamespace(
            admitted_history=self.history,
            require_coherent_read=lambda: None,
            observe_prompt_reads=self.proof,
        )
        self.projection = SimpleNamespace(
            _dialect="oracle",
            _read=Mock(),
            _event=lambda value: value,
            _bind=lambda name: ":" + name,
        )
        self.load = self.enterContext(patch.object(reuse.current, "load", side_effect=self.acquire))
        self.enterContext(
            patch.object(reuse, "decode_closure", side_effect=lambda value, *_args, **_kw: value)
        )

    def proof(self, *, dependency):
        self.assertEqual(dependency, "authorization")
        if not self.proof_available:
            return None
        return CorePromptReadObservation(
            self.history, self.revision, "c" * 64, self.changes, self.generation
        )

    def acquire(self, *_args, **_kwargs):
        if self.invalid:
            raise AuthorizationCeremonyUnavailable
        guard = reuse.DirectGuard("fixed guard", (), (), (), ())
        return (
            reuse.CeremonyClosure(
                "authorization", {"generation": self.generation}, {}, {}, {}, guard
            ),
            {},
            {},
        )

    def read(self):
        return reuse.read_prompt_current(
            self.projection, self.session, self.owner, "authorization", None, {}
        )

    def test_invalid_canonical_graph_after_successful_guard_is_not_released(self):
        self.read()

        def successful_guard(*_args, **_kwargs):
            self.generation += 1
            self.invalid = True
            return True

        with (
            patch.object(reuse, "guard_current", side_effect=successful_guard),
            self.assertRaises(AuthorizationCeremonyUnavailable),
        ):
            self.read()
        self.assertEqual(self.load.call_count, 2)
        self.assertEqual(self.owner._prompt_answers, {})
