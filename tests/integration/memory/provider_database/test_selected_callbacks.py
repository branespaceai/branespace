"""One portable callback-custody contract on disposable selected databases."""

import unittest

from tests.integration.memory.provider_database import test_corpus_controller as existing
from tests.integration.relevance.storage.fixture import (
    MySQLVectorFixture,
    OracleVectorFixture,
    PostgreSQLVectorFixture,
    SQLiteVectorFixture,
    SQLServerVectorFixture,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class SelectedCallbackContract:
    facts = existing.CorpusControllerTests.facts
    controller = existing.CorpusControllerTests.controller


class _NativeSelectedCallbackAliases:
    test_view_expires_and_cannot_cross_threads_or_reenter = (
        existing.CorpusControllerTests.test_view_expires_and_cannot_cross_threads_or_reenter
    )
    test_failed_callback_rolls_back_and_revokes = (
        existing.CorpusControllerTests.test_failed_callback_rolls_back_and_revokes
    )
    test_async_or_generator_results_do_not_escape_transaction = (
        existing.CorpusControllerTests.test_async_or_generator_results_do_not_escape_transaction
    )


class SQLiteSelectedCallbackTests(SelectedCallbackContract, SQLiteVectorFixture, unittest.TestCase):
    pass


class PostgreSQLSelectedCallbackTests(
    _NativeSelectedCallbackAliases, SelectedCallbackContract, PostgreSQLVectorFixture
):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleSelectedCallbackTests(
    _NativeSelectedCallbackAliases,
    SelectedCallbackContract,
    OracleVectorFixture,
    unittest.TestCase,
):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLSelectedCallbackTests(
    _NativeSelectedCallbackAliases,
    SelectedCallbackContract,
    MySQLVectorFixture,
    unittest.TestCase,
):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerSelectedCallbackTests(
    _NativeSelectedCallbackAliases,
    SelectedCallbackContract,
    SQLServerVectorFixture,
    unittest.TestCase,
):
    pass
