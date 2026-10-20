"""Native Oracle Settings service, exact coordinates and coherent bounded reads."""

import inspect
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch

from branespace.kernel.domain.extensions.plugin_settings import PLUGIN_SETTINGS_DOCUMENT_KEY
from branespace.kernel.domain.substrate.settings import SettingsValidationError
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.substrate.settings.service import SettingsService
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED

COORDINATE = dict(scope_type="global", scope_id="owner", key="appearance")


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleSettingsTests(unittest.TestCase):
    def setUp(self):
        from tests.support.substrate.oracle_identity import initialize_fixture

        self.native = initialize_fixture(self)
        self.session = self.enterContext(self.native.session())
        self.store, self.service = self.participants(self.session)

    @staticmethod
    def participants(session):
        from branespace.data_layer.oracle.substrate.settings import OracleSettingsStore

        store = OracleSettingsStore(session.connection, session.transactions)
        return store, SettingsService(
            settings=store, events=session.events, transactions=session.transactions
        )

    def write(self, value, **coordinate):
        return self.service.set(**(COORDINATE | coordinate), value=value, actor_id="fixture.owner")

    def test_all_json_value_types_and_large_unicode_survive_update_and_reopen(self):
        values = [None, True, False, 2**63 - 1, -1, 1.5, "", [], {}, {"large": "東京🙂" * 17000}]
        first = None
        for value in values:
            written = self.write(value)
            first = first or written
            self.assertEqual(written.created_at, first.created_at)
            with self.native.session() as other:
                _, service = self.participants(other)
                self.assertEqual(service.get(**COORDINATE), written)
        events = self.session.events.list_events_by_type(event_types=("kernel.setting.set",))
        self.assertEqual(len(events), len(values))
        self.assertEqual(events[-1].payload["value"], written.value)

    def test_long_exact_coordinates_order_before_limit_without_reading_other_payloads(self):
        from branespace.data_layer.oracle.substrate import settings

        prefix = "é" * 20000
        keys = (prefix + "z", prefix + "aa", prefix + "a", "Z", "A")
        for key in keys:
            self.write({"value": key[-2:]}, scope_type=prefix, scope_id=prefix, key=key)
        for scope_type, scope_id in ((prefix + "x", prefix), (prefix, prefix + "x")):
            self.write("foreign", scope_type=scope_type, scope_id=scope_id)
        with patch.object(settings, "row", wraps=settings.row) as queries:
            listed = self.store.list_for_scope(scope_type=prefix, scope_id=prefix, limit=2)
        self.assertEqual([item.key for item in listed], sorted(keys)[:2])
        self.assertEqual(queries.call_count, 2)
        self.assertEqual(
            self.store.get(scope_type=prefix, scope_id=prefix, key=prefix + "aa").value,
            {"value": "aa"},
        )

    def test_typed_plugin_documents_are_filtered_before_limit(self):
        from branespace.data_layer.oracle.extensions.settings import OraclePluginSettingsStore

        with self.session.transactions.transaction():
            OraclePluginSettingsStore(self.session.connection, self.session.transactions).upsert(
                plugin_id="fixture.plugin",
                plugin_version="1.0.0",
                manifest_digest="sha256:" + "a" * 64,
                revision="revision",
                settings={},
            )
        wanted = self.write("ordinary", scope_type="plugin", scope_id="fixture.plugin", key="z")
        self.assertEqual(
            self.store.list_for_scope(scope_type="plugin", scope_id="fixture.plugin", limit=1),
            (wanted,),
        )
        with self.assertRaises(SettingsValidationError):
            self.store.get(
                scope_type="plugin", scope_id="fixture.plugin", key=PLUGIN_SETTINGS_DOCUMENT_KEY
            )

    def test_secret_values_invalid_json_and_typed_host_settings_never_publish(self):
        for value in (float("nan"), {1: "invalid"}, {"nested": {"password": "synthetic-secret"}}):
            with self.assertRaises(SettingsValidationError):
                self.write(value)
        for coordinate in (
            dict(scope_type="plugin", scope_id="fixture.plugin", key=PLUGIN_SETTINGS_DOCUMENT_KEY),
            dict(scope_type="capability_policy", scope_id="agent.run", key="execution.v1"),
            dict(
                scope_type="capability_policy", scope_id="computer.execute", key="run_delegated.v1"
            ),
            dict(scope_type="app", scope_id="response_construction", key="selection.v1"),
        ):
            with self.assertRaises(SettingsValidationError):
                self.write({}, **coordinate)
        self.assertIsNone(self.store.get(**COORDINATE))
        self.assertEqual(
            self.session.events.list_events_by_type(event_types=("kernel.setting.set",)), ()
        )
        value = self.write({"secret_ref": "local:fixture-key"}, key="api_key")
        self.assertEqual(value.value, {"secret_ref": "local:fixture-key"})

    def test_canonical_publication_failure_rolls_back_projection_and_event(self):
        original = self.write("original")
        append = self.session.events.append

        def fail(**values):
            append(**values)
            raise RuntimeError("fixture publication failed")

        with (
            patch.object(self.session.events, "append", side_effect=fail),
            self.assertRaisesRegex(RuntimeError, "fixture publication failed"),
        ):
            self.write("tentative")
        self.assertEqual(self.store.get(**COORDINATE), original)
        self.assertEqual(
            len(self.session.events.list_events_by_type(event_types=("kernel.setting.set",))), 1
        )

    def test_coherent_inventory_cannot_mix_key_scan_and_later_values(self):
        from branespace.data_layer.oracle.substrate import settings

        original = self.write("original")
        scan = settings.ordered_text_keys

        def intervene(*args, **kwargs):
            result = scan(*args, **kwargs)
            with self.native.session() as other:
                _, service = self.participants(other)
                service.set(**COORDINATE, value="later", actor_id=None)
            return result

        with patch.object(settings, "ordered_text_keys", side_effect=intervene):
            self.assertEqual(
                self.store.list_for_scope(scope_type="global", scope_id="owner", limit=1),
                (original,),
            )
        self.assertEqual(self.store.get(**COORDINATE).value, "later")

    def test_competing_writers_preserve_latest_canonical_value(self):
        barrier = Barrier(2)

        def write(value):
            with self.native.session() as other:
                _, service = self.participants(other)
                barrier.wait(timeout=5)
                return service.set(**COORDINATE, value=value, actor_id=None)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(write, value) for value in ("first", "second")]
            self.assertEqual(
                {result.result(timeout=15).value for result in results}, {"first", "second"}
            )
        events = self.session.events.list_events_by_type(event_types=("kernel.setting.set",))
        self.assertEqual(len(events), 2)
        self.assertEqual(self.store.get(**COORDINATE).value, events[-1].payload["value"])

    def test_lost_commit_ack_retains_one_setting_and_event_without_replay(self):
        with self.native.session(lost="commit") as other:
            _, service = self.participants(other)
            with self.assertRaises(TransactionCommitOutcomeUnknownError):
                service.set(**COORDINATE, value="written", actor_id=None)
        self.assertEqual(self.store.get(**COORDINATE).value, "written")
        self.assertEqual(
            len(self.session.events.list_events_by_type(event_types=("kernel.setting.set",))), 1
        )

    def test_corrupt_page_retains_no_partial_results_or_decoder_context(self):
        self.write("valid", key="a")
        self.write("valid", key="z")
        with self.session.transactions.transaction(), self.session.connection.cursor() as cursor:
            cursor.execute(
                "UPDATE settings SET value_json=:value WHERE DBMS_LOB.COMPARE(setting_key,:key)=0",
                value='{"private":1,"private":2}',
                key="z",
            )
        with self.assertRaises(SettingsValidationError) as error:
            self.store.list_for_scope(scope_type="global", scope_id="owner", limit=2)
        self.assertIsNone(error.exception.__context__)
        self.assertNotIn("private", str(error.exception))

    def test_forced_key_collision_cannot_read_or_overwrite_another_coordinate(self):
        with patch("branespace.data_layer.oracle.substrate.settings._key", return_value=b"x" * 32):
            original = self.write("original")
            with self.assertRaises(SettingsValidationError):
                self.write("foreign", scope_id="Owner")
            with self.assertRaises(SettingsValidationError):
                self.store.get(**(COORDINATE | {"scope_id": "Owner"}))
            self.assertEqual(self.store.get(**COORDINATE), original)

    def test_bounds_and_foreign_transactions_are_refused(self):
        from branespace.data_layer.oracle.substrate.settings import OracleSettingsStore
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        with patch(
            "branespace.data_layer.oracle.substrate.settings.ordered_text_keys",
            side_effect=AssertionError("native read"),
        ):
            for limit in (True, 0, 101):
                with self.assertRaises(SettingsValidationError):
                    self.store.list_for_scope(scope_type="global", scope_id="owner", limit=limit)
        with self.assertRaises(TransactionScopeError):
            self.store.set_value(**COORDINATE, value="outside")
        foreign = OracleSettingsStore(
            self.session.connection, OracleUnitOfWork(self.session.connection)
        )
        with self.session.transactions.transaction(), self.assertRaises(TransactionScopeError):
            foreign.set_value(**COORDINATE, value="foreign")
        with self.native.session() as other, self.session.transactions.read_snapshot():
            wrong = OracleSettingsStore(other.connection, self.session.transactions)
            with self.assertRaises(TransactionScopeError):
                wrong.list_for_scope(scope_type="global", scope_id="owner", limit=1)

    def test_existing_settings_port_parameter_contracts_match(self):
        from branespace.kernel.ports.substrate.settings import SettingsReader, SettingsStore

        def shape(method):
            return tuple(
                (name, value.kind, value.default)
                for name, value in inspect.signature(method).parameters.items()
                if name != "self"
            )

        for port in (SettingsReader, SettingsStore):
            for name, method in vars(port).items():
                if not name.startswith("_") and callable(method):
                    self.assertEqual(shape(getattr(self.store, name)), shape(method))
