"""Bounded selected content sets preserve scalar results and read ownership."""

import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.agents.conversations.messages.content import (
    MessageContentReader,
    message_content_batch,
)
from branespace.data_layer.sqlite.substrate.content.store import SQLiteStructuredContentStore
from branespace.kernel.domain.substrate import objects as content_domain
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_bytes_from_text,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    ObjectValidationError,
    StructuredContentReadRequest,
    StructuredContentReadState,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.substrate.objects import test_object_store as fixtures


class ContentBatchContract:
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        # Keep class-owned native state and cleanup separate from the original
        # fixture suite, including Oracle's schema and initial identity.
        cls._fixture_case_type = type("ContentBatchFixture", (cls.fixture_type,), {})
        cls.addClassCleanup(cls._cleanup_fixture_class)
        cls._fixture_case_type.setUpClass()
        cls.addClassCleanup(cls._fixture_case_type.tearDownClass)

    @classmethod
    def _cleanup_fixture_class(cls):
        cls._fixture_case_type.doClassCleanups()
        errors = cls._fixture_case_type.tearDown_exceptions
        if errors:
            raise ExceptionGroup(
                "Nested content fixture class cleanup failed", [error[1] for error in errors]
            )

    def _cleanup_fixture_case(self):
        if self.case.doCleanups() is not True:
            self.fail("Nested content fixture cleanup failed")

    def setUp(self):
        self.case = self._fixture_case_type("runTest")
        self.addCleanup(self._cleanup_fixture_case)
        self.case.setUp()
        self.addCleanup(self.case.tearDown)
        self.provider = self.case.provider

    def publish(self, text="Exact 🌦️ message"):
        raw = message_content_bytes_from_text(text)
        identity, stored = self.case.publish(raw, MESSAGE_CONTENT_SCHEMA_ID)
        return StructuredContentReadRequest(
            identity, MESSAGE_CONTENT_SCHEMA_ID, stored.object_id
        ), raw

    def test_order_duplicates_reference_identity_and_oversized_probe(self):
        first, raw = self.publish()
        large, large_raw = self.publish("x" * 70_000)
        missing = StructuredContentReadRequest(first.brane_id, "other.schema", first.object_id)
        requests = (large, first, first, missing)
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            results = tuple(session.structured_content.read_batch(requests, max_bytes=65_536))
            self.assertEqual(tuple(result.request for result in results), requests)
            self.assertEqual(results[0].state, StructuredContentReadState.TOO_LARGE)
            self.assertIsNone(results[0].resolve())
            self.assertEqual(results[1].resolve(), raw)
            self.assertEqual(results[2].resolve(), raw)
            with self.assertRaises(ObjectNotFoundError):
                results[3].resolve()
            with message_content_batch(
                session.structured_content,
                (
                    (large.brane_id, large.object_id.value),
                    (first.brane_id, first.object_id.value),
                ),
            ) as selected:
                self.assertEqual(
                    MessageContentReader(selected, large.brane_id).get_bounded(
                        large.object_id, max_bytes=1_048_576
                    ),
                    large_raw,
                )
                self.assertEqual(
                    MessageContentReader(selected, first.brane_id).get_bounded(
                        first.object_id, max_bytes=1_048_576
                    ),
                    raw,
                )

    def test_original_snapshot_and_thread_are_required_for_each_result(self):
        request, _ = self.publish()
        with self.provider.session(readonly=True) as session:
            with session.read_snapshot():
                results = session.structured_content.read_batch(
                    (request, request), max_bytes=65_536
                )
                self.assertIsNotNone(next(results).resolve())
                other_thread = session.structured_content.read_batch((request,), max_bytes=65_536)
                with (
                    ThreadPoolExecutor(max_workers=1) as workers,
                    self.assertRaises(TransactionScopeError),
                ):
                    workers.submit(next, other_thread).result(timeout=5)
            with session.read_snapshot(), self.assertRaises(TransactionScopeError):
                next(results)

    def test_unicode_selectors_never_truncate_into_an_existing_schema(self):
        schema = "🌦" * 256
        raw = message_content_bytes_from_text("Exact selector, including UTF-16 width")
        parent, stored = self.case.publish(raw, schema)
        requests = tuple(
            StructuredContentReadRequest(parent, value, stored.object_id)
            for value in (schema + "🌦", schema, schema[:-1])
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            results = tuple(session.structured_content.read_batch(requests, max_bytes=65_536))
            self.assertEqual(results[1].resolve(), raw)
            for index in (0, 2):
                with self.assertRaises(ObjectNotFoundError):
                    results[index].resolve()
                with self.assertRaises(ObjectNotFoundError):
                    session.structured_content.read(
                        brane_id=parent,
                        schema_id=requests[index].schema_id,
                        object_id=stored.object_id,
                        max_bytes=65_536,
                    )

    def test_exact_probe_limit_retains_complete_multibyte_content_and_trailing_spaces(self):
        for raw in (b"{}", '{"text":"🌦語"}'.encode()):
            content = raw + b" " * (65_536 - len(raw))
            parent, stored = self.case.publish(content, MESSAGE_CONTENT_SCHEMA_ID)
            request = StructuredContentReadRequest(
                parent, MESSAGE_CONTENT_SCHEMA_ID, stored.object_id
            )
            with (
                self.subTest(multibyte=len(raw) > 2),
                self.provider.session(readonly=True) as session,
                session.read_snapshot(),
            ):
                result = next(session.structured_content.read_batch((request,), max_bytes=65_536))
                self.assertEqual(result.resolve(), content)

    def test_scalar_store_and_message_reader_substitutions_keep_their_callbacks(self):
        request, raw = self.publish()
        selectors = ((request.brane_id, request.object_id.value),) * 2
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store = session.structured_content
            original = store.read
            with patch.object(store, "read", wraps=original) as scalar:
                self.assertIsNone(store.read_batch((request, request), max_bytes=65_536))
                with message_content_batch(store, selectors) as selected:
                    for _ in range(2):
                        self.assertEqual(
                            MessageContentReader(selected, request.brane_id).get_bounded(
                                request.object_id, max_bytes=1_048_576
                            ),
                            raw,
                        )
                self.assertEqual(scalar.call_count, 2)
            read = MessageContentReader.get_bounded
            with patch.object(
                MessageContentReader, "get_bounded", autospec=True, side_effect=read
            ) as scalar:
                with message_content_batch(store, selectors) as selected:
                    self.assertIs(selected, store)
                    MessageContentReader(selected, request.brane_id).get_bounded(
                        request.object_id, max_bytes=1_048_576
                    )
                self.assertEqual(scalar.call_count, 1)

    def test_foreign_bound_original_scalar_keeps_its_owner_and_refusal(self):
        request, _ = self.publish()
        selectors = ((request.brane_id, request.object_id.value),) * 2
        with (
            self.provider.session(readonly=True) as active,
            active.read_snapshot(),
            self.provider.session(readonly=True) as inactive,
            patch.object(active.structured_content, "read", inactive.structured_content.read),
        ):
            self.assertIs(active.structured_content.read.__self__, inactive.structured_content)
            self.assertIsNone(
                active.structured_content.read_batch((request, request), max_bytes=65_536)
            )
            with (
                message_content_batch(active.structured_content, selectors) as selected,
                self.assertRaises(TransactionScopeError),
            ):
                MessageContentReader(selected, request.brane_id).get_bounded(
                    request.object_id,
                    max_bytes=1_048_576,
                )

    def test_substitution_after_prefetch_discards_pending_results_and_closed_view_refuses(self):
        request, raw = self.publish()
        selectors = ((request.brane_id, request.object_id.value),) * 2
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store = session.structured_content
            with message_content_batch(store, selectors) as selected:
                reader = MessageContentReader(selected, request.brane_id)
                self.assertEqual(reader.get_bounded(request.object_id, max_bytes=1_048_576), raw)
                with patch.object(store, "read", wraps=store.read) as changed:
                    self.assertEqual(
                        reader.get_bounded(request.object_id, max_bytes=1_048_576), raw
                    )
                    self.assertEqual(changed.call_count, 1)
            with self.assertRaises(TransactionScopeError):
                reader.get_bounded(request.object_id, max_bytes=1_048_576)

    def test_each_probe_is_bounded_and_custom_batch_absence_keeps_scalar_equivalence(self):
        request, raw = self.publish()
        selectors = ((request.brane_id, request.object_id.value),) * 33

        def read_all(store):
            with message_content_batch(store, selectors) as selected:
                return tuple(
                    MessageContentReader(selected, request.brane_id).get_bounded(
                        request.object_id, max_bytes=1_048_576
                    )
                    for _ in selectors
                )

        with self.provider.session(readonly=True) as session, session.read_snapshot():
            store = session.structured_content
            expected = (raw,) * len(selectors)
            with patch.object(store, "read_set", wraps=store.read_set) as read_set:
                self.assertEqual(read_all(store), expected)
                read_set.assert_called_once_with((request,) * 33, max_bytes=65_536)
            with patch.object(store, "read_set", None):
                with patch.object(store, "read_batch", wraps=store.read_batch) as read_batch:
                    self.assertEqual(read_all(store), expected)
                    self.assertEqual(read_batch.call_count, 2)
                    for call in read_batch.call_args_list:
                        self.assertEqual(call.args, ((request,) * 16,))
                        self.assertEqual(call.kwargs, {"max_bytes": 65_536})
                with patch.object(store, "read_batch", None):
                    self.assertEqual(read_all(store), expected)

    def test_batch_refuses_writer_and_invalid_bounds_without_changing_scalar_api(self):
        request, raw = self.publish()
        with self.provider.session() as session, session.transaction():
            self.assertIsNone(session.structured_content.read_batch((request,), max_bytes=65_536))
            self.assertEqual(
                MessageContentReader(session.structured_content, request.brane_id).get_bounded(
                    request.object_id, max_bytes=1_048_576
                ),
                raw,
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(tuple(session.structured_content.read_batch((), max_bytes=65_536)), ())
            for requests, bound in (
                ((request,) * 17, 65_536),
                ((request,), 65_537),
                ((request,), True),
            ):
                with (
                    self.subTest(size=len(requests), bound=bound),
                    self.assertRaises(ObjectValidationError),
                ):
                    session.structured_content.read_batch(requests, max_bytes=bound)


class SQLiteContentBatchTests(ContentBatchContract, unittest.TestCase):
    fixture_type = fixtures.SQLiteStructuredContentTests


@unittest.skipIf(
    getattr(fixtures.PostgreSQLStructuredContentTests, "__unittest_skip__", False),
    getattr(
        fixtures.PostgreSQLStructuredContentTests,
        "__unittest_skip_why__",
        "native fixture unavailable",
    ),
)
class PostgreSQLContentBatchTests(ContentBatchContract, unittest.TestCase):
    fixture_type = fixtures.PostgreSQLStructuredContentTests

    def setUp(self):
        from tests.integration.relevance.storage.fixture import select_initialized_native_provider

        super().setUp()
        self.case.provider = self.provider = select_initialized_native_provider(
            self.case,
            self.provider,
            engine="postgresql",
            identity=self.case.identity,
        )
        self.assertIsNotNone(self.provider.expected_revision)
        self.assertIsNotNone(self.provider.expected_history)


@unittest.skipIf(
    getattr(fixtures.MySQLStructuredContentTests, "__unittest_skip__", False),
    getattr(
        fixtures.MySQLStructuredContentTests, "__unittest_skip_why__", "native fixture unavailable"
    ),
)
class MySQLContentBatchTests(ContentBatchContract, unittest.TestCase):
    fixture_type = fixtures.MySQLStructuredContentTests


@unittest.skipIf(
    getattr(fixtures.OracleStructuredContentTests, "__unittest_skip__", False),
    getattr(
        fixtures.OracleStructuredContentTests, "__unittest_skip_why__", "native fixture unavailable"
    ),
)
class OracleContentBatchTests(ContentBatchContract, unittest.TestCase):
    fixture_type = fixtures.OracleStructuredContentTests


@unittest.skipIf(
    getattr(fixtures.SQLServerStructuredContentTests, "__unittest_skip__", False),
    getattr(
        fixtures.SQLServerStructuredContentTests,
        "__unittest_skip_why__",
        "native fixture unavailable",
    ),
)
class SQLServerContentBatchTests(ContentBatchContract, unittest.TestCase):
    fixture_type = fixtures.SQLServerStructuredContentTests


class ContentBatchFixtureLifecycleTests(unittest.TestCase):
    def test_nested_fixture_owns_class_and_instance_lifetimes(self):
        events = []

        class Fixture(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                events.append("class.setup")
                cls.initialization_identity = object()
                cls.addClassCleanup(events.append, "class.cleanup")

            @classmethod
            def tearDownClass(cls):
                events.append("class.teardown")

            def setUp(self):
                events.append("instance.setup")
                self.addCleanup(events.append, "instance.cleanup")
                self.provider = self.initialization_identity

            def tearDown(self):
                events.append("instance.teardown")

        class Wrapper(ContentBatchContract, unittest.TestCase):
            fixture_type = Fixture

            def runTest(self):
                self.assertIs(self.provider, self.case.initialization_identity)
                events.append("body")

        result = unittest.TestResult()
        unittest.TestSuite((Wrapper("runTest"), Wrapper("runTest"))).run(result)
        self.assertTrue(result.wasSuccessful(), result.errors)
        self.assertEqual(
            events,
            ["class.setup"]
            + [
                "instance.setup",
                "body",
                "instance.teardown",
                "instance.cleanup",
            ]
            * 2
            + ["class.teardown", "class.cleanup"],
        )
        self.assertNotIn("initialization_identity", Fixture.__dict__)

    def test_failed_class_setup_still_runs_and_reports_class_cleanups(self):
        events = []

        def failed_cleanup():
            events.append("class.cleanup")
            raise RuntimeError("Synthetic fixture cleanup failure")

        class Fixture(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                cls.addClassCleanup(failed_cleanup)
                raise RuntimeError("Synthetic fixture initialization failure")

            @classmethod
            def tearDownClass(cls):
                events.append("unexpected.class.teardown")

        class Wrapper(ContentBatchContract, unittest.TestCase):
            fixture_type = Fixture

            def runTest(self):
                events.append("unexpected.body")

        result = unittest.TestResult()
        unittest.TestSuite((Wrapper("runTest"),)).run(result)
        self.assertEqual(result.testsRun, 0)
        self.assertEqual(len(result.errors), 2)
        self.assertEqual(events, ["class.cleanup"])
        self.assertTrue(any("initialization failure" in text for _, text in result.errors))
        self.assertTrue(any("cleanup failure" in text for _, text in result.errors))


class SQLiteContentFaultTests(unittest.TestCase):
    """Real SQLite payload SQL with corrupt rows unavailable in the guarded schema."""

    def setUp(self):
        self.db = self.enterContext(closing(sqlite3.connect(":memory:")))
        self.db.execute(
            "CREATE TABLE structured_content_objects("
            "object_id TEXT PRIMARY KEY,size_bytes INTEGER,payload_text TEXT)"
        )
        self.db.execute(
            "CREATE TABLE structured_content_references(brane_id TEXT,schema_id TEXT,object_id TEXT)"
        )
        self.db.execute("BEGIN")
        self.transactions = SimpleNamespace(
            _connection=self.db,
            _scope=None,
            _read_token=object(),
            _storage_phase=None,
        )

        def readable():
            if not self.db.in_transaction:
                raise TransactionScopeError("Read snapshot ended")

        self.store = SQLiteStructuredContentStore(
            self.db, self.transactions, require_readable=readable
        )

    def put(self, name, raw, *, stored_text=None, size=None):
        identity = ObjectId.from_bytes(raw)
        self.db.execute(
            "INSERT OR IGNORE INTO structured_content_objects VALUES(?,?,?)",
            (
                identity.value,
                len(raw) if size is None else size,
                raw.decode() if stored_text is None else stored_text,
            ),
        )
        self.db.execute(
            "INSERT INTO structured_content_references VALUES(?,?,?)",
            (
                name,
                MESSAGE_CONTENT_SCHEMA_ID,
                identity.value,
            ),
        )
        return StructuredContentReadRequest(name, MESSAGE_CONTENT_SCHEMA_ID, identity)

    def test_invalid_unconsumed_suffix_is_lazy_but_consumed_failure_matches_scalar(self):
        good = self.put("good", message_content_bytes_from_text("good"))
        bad = self.put(
            "bad", message_content_bytes_from_text("expected"), stored_text='{"wrong":true}'
        )
        selectors = ((good.brane_id, good.object_id.value), (bad.brane_id, bad.object_id.value))
        with message_content_batch(self.store, selectors) as selected:
            self.assertEqual(
                MessageContentReader(selected, good.brane_id).get_bounded(
                    good.object_id, max_bytes=1_048_576
                ),
                message_content_bytes_from_text("good"),
            )
        with message_content_batch(self.store, selectors) as selected:
            MessageContentReader(selected, good.brane_id).get_bounded(
                good.object_id, max_bytes=1_048_576
            )
            with self.assertRaises(ObjectStoreIntegrityError):
                MessageContentReader(selected, bad.brane_id).get_bounded(
                    bad.object_id, max_bytes=1_048_576
                )
        with self.assertRaises(ObjectStoreIntegrityError):
            MessageContentReader(self.store, bad.brane_id).get_bounded(
                bad.object_id, max_bytes=1_048_576
            )

    def test_corrupt_size_cannot_materialize_an_unbounded_payload(self):
        from branespace.data_layer.sqlite.substrate.content import store as adapter

        request = self.put(
            "corrupt", b'{"text":"expected"}', stored_text='{"text":"' + "🌦" * 70_000 + '"}', size=1
        )
        observed = []
        convert = content_domain.structured_content_read_result

        def bounded(request, **values):
            observed.append(len(values["text"]))
            return convert(request, **values)

        with patch.object(adapter, "structured_content_read_result", bounded):
            results = tuple(self.store.read_batch((request,) * 16, max_bytes=65_536))
        self.assertEqual(observed, [65_536] * 16)
        self.assertTrue(
            all(result.state is StructuredContentReadState.INVALID for result in results)
        )

    def test_exact_hash_does_not_admit_duplicate_json_or_wrong_size(self):
        duplicate = self.put("duplicate", b'{"a":1,"a":2}')
        wrong_size = self.put("size", b'{"a":2}', size=3)
        for request in (duplicate, wrong_size):
            with self.subTest(request=request):
                result = next(self.store.read_batch((request,), max_bytes=65_536))
                with self.assertRaises(ObjectStoreIntegrityError):
                    result.resolve()
                with self.assertRaises(ObjectStoreIntegrityError):
                    self.store.read(
                        brane_id=request.brane_id,
                        schema_id=request.schema_id,
                        object_id=request.object_id,
                        max_bytes=65_536,
                    )

    def test_valid_hashed_prefix_does_not_hide_a_corrupt_stored_suffix(self):
        prefix = b"{}" + b" " * (65_536 - 2)
        request = self.put("forged-prefix", prefix, stored_text=(prefix + b" ").decode())
        with self.assertRaises(ObjectStoreIntegrityError):
            self.store.read(
                brane_id=request.brane_id,
                schema_id=request.schema_id,
                object_id=request.object_id,
                max_bytes=1_048_576,
            )
        result = next(self.store.read_batch((request,), max_bytes=65_536))
        with self.assertRaises(ObjectStoreIntegrityError):
            result.resolve()

    def test_duplicate_native_result_ordinal_is_not_silently_collapsed(self):
        request = self.put("duplicate", b'{"a":1}')
        self.db.execute(
            "INSERT INTO structured_content_references VALUES(?,?,?)",
            (
                request.brane_id,
                request.schema_id,
                request.object_id.value,
            ),
        )
        with self.assertRaises(ObjectStoreIntegrityError):
            self.store.read_batch((request,), max_bytes=65_536)

    def test_invalid_later_selector_keeps_original_scalar_failure_order(self):
        request = self.put("good", b'{"a":1}')
        with message_content_batch(
            self.store,
            (
                (request.brane_id, request.object_id.value),
                ("bad", "not-a-content-hash"),
            ),
        ) as selected:
            self.assertIs(selected, self.store)
            self.assertEqual(
                MessageContentReader(selected, request.brane_id).get_bounded(
                    request.object_id, max_bytes=1_048_576
                ),
                b'{"a":1}',
            )

    def test_oversized_suffix_uses_scalar_only_if_consumed(self):
        good = self.put("good", message_content_bytes_from_text("small"))
        large = self.put("large", message_content_bytes_from_text("x" * 70_000))
        statements = []
        self.db.set_trace_callback(statements.append)
        self.addCleanup(self.db.set_trace_callback, None)
        selectors = ((good.brane_id, good.object_id.value), (large.brane_id, large.object_id.value))
        for consume_large in (False, True):
            statements.clear()
            with message_content_batch(self.store, selectors) as selected:
                MessageContentReader(selected, good.brane_id).get_bounded(
                    good.object_id, max_bytes=1_048_576
                )
                if consume_large:
                    self.assertEqual(
                        MessageContentReader(selected, large.brane_id).get_bounded(
                            large.object_id, max_bytes=1_048_576
                        ),
                        message_content_bytes_from_text("x" * 70_000),
                    )
            self.assertEqual(len(statements), 2 if consume_large else 1)
            self.assertTrue(statements[0].startswith("WITH requested"))

    def test_cursor_cleanup_failure_withholds_every_prefetched_result(self):
        request = self.put("good", b'{"a":1}')
        connection = self.db
        closed = []

        class FailedCursor:
            def __init__(self, native):
                self.native = native

            def fetchall(self):
                return self.native.fetchall()

            def close(self):
                self.native.close()
                closed.append(True)
                raise RuntimeError("Synthetic cursor close failure")

        class FailedConnection:
            def execute(self, *values):
                return FailedCursor(connection.execute(*values))

        failing = FailedConnection()
        self.transactions._connection = failing
        store = SQLiteStructuredContentStore(
            failing, self.transactions, require_readable=self.store._require_readable
        )
        with self.assertRaisesRegex(RuntimeError, "cursor close failure"):
            store.read_batch((request, request), max_bytes=65_536)
        self.assertEqual(closed, [True])


class OracleContentLocatorTests(unittest.TestCase):
    """Locator calls remain bounded and are completed before any content escapes."""

    def fixture(self, *, fail_close=False, fail_locator=False, actual_units=None, small=False):
        from branespace.data_layer.oracle.substrate.content import OracleStructuredContentStore

        content = message_content_bytes_from_text(
            "Exact 🌦️ locator content" + ("" if small else "x" * 1100)
        )
        request = StructuredContentReadRequest(
            "message", MESSAGE_CONTENT_SCHEMA_ID, ObjectId.from_bytes(content)
        )
        calls = []

        class Locator:
            def read(self, offset, amount):
                calls.append(("locator", offset, amount))
                if fail_locator:
                    raise RuntimeError("Synthetic locator failure")
                return content.decode()

        class Cursor:
            arraysize = 100

            def __enter__(self):
                return self

            def execute(self, statement, values, *, fetch_lobs):
                calls.append(("execute", values, fetch_lobs))

            def fetchall(self):
                units = (
                    len(content.decode().encode("utf-16-le")) // 2
                    if actual_units is None
                    else actual_units
                )
                return [
                    (
                        0,
                        request.object_id.value,
                        len(content),
                        None if units <= 1000 else Locator(),
                        units,
                        content.decode() if units <= 1000 else None,
                    ),
                    (1, request.object_id.value, 70_000, Locator(), 70_000, None),
                ]

            def __exit__(self, *error):
                calls.append(("close",))
                if fail_close:
                    raise RuntimeError("Synthetic cursor close failure")

        connection = SimpleNamespace(cursor=Cursor)
        transactions = SimpleNamespace(
            _connection=connection,
            _read_token=object(),
            _storage_phase=None,
            _scope=None,
        )
        store = OracleStructuredContentStore(
            connection, transactions, require_readable=lambda: None
        )
        return store, request, content, calls

    def test_only_bounded_locator_is_read_and_all_cursors_close_before_yield(self):
        store, request, content, calls = self.fixture()
        results = store.read_batch((request, request), max_bytes=65_536)
        self.assertEqual(
            calls,
            [
                (
                    "execute",
                    (request.brane_id, request.schema_id, request.object_id.value) * 2,
                    True,
                ),
                ("locator", 1, 65_536),
                ("close",),
            ],
        )
        self.assertEqual(next(results).resolve(), content)
        self.assertEqual(next(results).state, StructuredContentReadState.TOO_LARGE)
        self.assertEqual(len(calls), 3)

    def test_small_content_uses_the_set_query_without_a_locator_round_trip(self):
        store, request, content, calls = self.fixture(small=True)
        results = store.read_batch((request, request), max_bytes=65_536)
        self.assertEqual([call[0] for call in calls], ["execute", "close"])
        self.assertEqual(next(results).resolve(), content)
        self.assertEqual(next(results).state, StructuredContentReadState.TOO_LARGE)

    def test_native_locator_or_close_failure_withholds_results(self):
        for kind in ("fail_close", "fail_locator"):
            store, request, _, calls = self.fixture(**{kind: True})
            with self.subTest(kind=kind), self.assertRaises(RuntimeError):
                store.read_batch((request, request), max_bytes=65_536)
            self.assertEqual(calls[-1], ("close",))

    def test_native_full_extent_prevents_accepting_a_valid_hashed_prefix(self):
        store, request, _, calls = self.fixture(actual_units=65_537)
        results = store.read_batch((request, request), max_bytes=65_536)
        self.assertFalse(any(call[0] == "locator" for call in calls))
        with self.assertRaises(ObjectStoreIntegrityError):
            next(results).resolve()
