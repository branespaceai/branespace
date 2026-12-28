"""Closed personal submission keeps its canonical graph and failure boundaries."""

import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from tests.integration.agents.function_tool_preparation.storage import fixture as profiles
from tests.integration.agents.function_tool_preparation.storage import test_profile
from tests.integration.agents.function_tools.write_ownership import (
    test_submission_owner as owner_tests,
)
from tests.integration.relevance.storage.fixture import select_initialized_native_provider
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class SubmissionCommandContract(owner_tests.SubmissionOwnerContract):
    """Selected-provider contract; native harnesses reuse these same assertions."""


class SQLiteSubmissionCommandTests(SubmissionCommandContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSubmissionCommandTests(SubmissionCommandContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen


class _NativeSubmissionFixture:
    def setUp(self):
        from tests.support.substrate.sqlserver import restore_fixture_runtime_artifact_acls

        native = self.fixture_type()
        self.addCleanup(native.doCleanups)
        native.setUp()
        self.home = Path(self.enterContext(TemporaryDirectory())) / "home"
        self.addCleanup(restore_fixture_runtime_artifact_acls, self.home)
        self.provider = select_initialized_native_provider(
            self,
            native.provider(),
            engine=self.engine,
            identity=native.identity,
        )
        profiles.arrange(self)

    def reopen(self):
        return replace(self.provider)


class OracleSubmissionCommandTests(
    _NativeSubmissionFixture,
    SubmissionCommandContract,
    OracleRestoreFixture,
):
    fixture_type, engine = OracleRestoreFixture, "oracle"


class MySQLSubmissionCommandTests(
    _NativeSubmissionFixture,
    SubmissionCommandContract,
    MySQLRestoreFixture,
):
    fixture_type, engine = MySQLRestoreFixture, "mysql"


class SQLServerSubmissionCommandTests(
    _NativeSubmissionFixture,
    SubmissionCommandContract,
    SQLServerRestoreFixture,
):
    fixture_type, engine = SQLServerRestoreFixture, "sqlserver"
