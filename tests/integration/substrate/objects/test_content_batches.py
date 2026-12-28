"""Bounded selected content sets preserve scalar results and read ownership."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

from branespace.app.services.agents.conversations.messages.content import (
    MessageContentReader,
)
from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_bytes_from_text,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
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
