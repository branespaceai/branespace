"""Portable checks for known native SQL syntax defects, without a database.

These guard adapter source literals; they do not replace native SQL Server
contract tests or claim to parse all of Transact-SQL.
"""

import ast
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from branespace.data_layer.sqlserver.database import statements


class SQLServerParameterBindingTests(unittest.TestCase):
    def test_only_null_values_become_sql_constants_and_quoted_text_is_untouched(self):
        hostile = "'); DROP TABLE events; --"
        sql, values = statements._bind(
            "SELECT '%(missing)s',CAST(%(missing)s AS nvarchar(36)),"
            "%(present)s,'it''s %(missing)s',%(present)s,%(other)s",
            {"missing": None, "present": hostile, "other": b"\x00\xff"},
            literal_nulls=True,
        )
        self.assertEqual(
            sql, "SELECT '%(missing)s',CAST(NULL AS nvarchar(36)),?,'it''s %(missing)s',?,?"
        )
        self.assertEqual(values, (hostile, hostile, b"\x00\xff"))
        self.assertNotIn(hostile, sql)

    def test_single_statement_does_not_ask_odbc_to_infer_null_parameter_types(self):
        cursor = Mock()
        connection = SimpleNamespace(destination=SimpleNamespace(namespace="dbo"))
        statements._execute(
            connection, cursor, "SELECT %(nil)s,%(value)s", {"nil": None, "value": "bound"}
        )
        cursor.execute.assert_called_once_with("SELECT NULL,?", "bound")

    def test_batches_keep_one_parameter_shape_across_null_and_nonnull_rows(self):
        cursor = Mock(rowcount=2)
        connection = SimpleNamespace(
            destination=SimpleNamespace(namespace="dbo"), cursor=lambda: cursor
        )
        self.assertEqual(
            statements.execute_many(
                connection,
                "INSERT INTO example(value) VALUES (%(value)s)",
                ({"value": None}, {"value": "present"}),
            ),
            2,
        )
        cursor.executemany.assert_called_once_with(
            "INSERT INTO example(value) VALUES (?)", [(None,), ("present",)]
        )
        cursor.close.assert_called_once_with()


class SQLServerStatementSyntaxTests(unittest.TestCase):
    def test_distinct_precedes_top_in_native_selects(self):
        # SQL Server's SELECT grammar puts ALL/DISTINCT before TOP. Synapse's
        # alternate order is not valid for this adapter's SQL Server target.
        # https://learn.microsoft.com/en-us/sql/t-sql/queries/select-clause-transact-sql
        invalid_order = re.compile(
            r"\bSELECT\s+TOP\s*(?:\([^)]*\)|[0-9]+)"
            r"(?:\s+PERCENT)?(?:\s+WITH\s+TIES)?\s+(?:DISTINCT|ALL)\b",
            re.IGNORECASE,
        )
        root = Path(__file__).resolve().parents[5] / "branespace/data_layer/sqlserver"
        sources = tuple(root.rglob("*.py"))
        self.assertTrue(sources)
        violations = []
        for source in sources:
            # Python's AST joins adjacent literals, including split SQL lines.
            # Constant portions of f-strings are visited too.
            for node in ast.walk(ast.parse(source.read_text(), filename=str(source))):
                if (
                    isinstance(node, ast.Constant)
                    and isinstance(node.value, str)
                    and invalid_order.search(node.value)
                ):
                    violations.append(f"{source.relative_to(root)}:{node.lineno}")
        self.assertEqual(violations, [], "Invalid SELECT modifier order in SQL Server queries")
