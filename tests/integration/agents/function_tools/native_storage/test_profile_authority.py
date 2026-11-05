"""Profile grant ownership contract on the three additional native adapters."""

from tests.integration.agents.function_tool_preparation.storage.test_authority import (
    AuthorityContract,
)
from tests.integration.agents.function_tools.storage import test_launch
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    _NativeFactsFixture,
)


class _NativeAuthorityFixture(AuthorityContract, _NativeFactsFixture):
    setUp = _NativeFactsFixture.setup_selected_fixture


class MySQLAuthorityTests(_NativeAuthorityFixture, test_launch.MySQLRestoreFixture):
    fixture_type = test_launch.MySQLRestoreFixture
    reopen = test_launch.MySQLLaunchTests.reopen


class OracleAuthorityTests(_NativeAuthorityFixture, test_launch.OracleRestoreFixture):
    fixture_type = test_launch.OracleRestoreFixture


class SQLServerAuthorityTests(_NativeAuthorityFixture, test_launch.SQLServerRestoreFixture):
    fixture_type = test_launch.SQLServerRestoreFixture
