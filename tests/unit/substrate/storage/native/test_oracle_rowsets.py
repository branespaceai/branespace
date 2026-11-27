"""Oracle selector JSON uses bounded binds without changing the selected set."""

import importlib.util
import json
import re
import unittest
from unittest.mock import Mock, patch

from branespace.data_layer.common.agent_custody.graph_sets.rowsets import (
    oracle_json_parameter,
    selector_table,
)


class OracleSelectorParameterTests(unittest.TestCase):
    def test_unicode_boundaries_preserve_order_duplicates_and_null(self):
        values = [[0, "🪐" * 1000], [1, "é" * 2500], [2, 'quote"\\\n'], [3, None], [4, "🪐" * 1000]]
        expression, parameters = oracle_json_parameter("wanted", values)
        self.assertGreater(len(parameters), 1)
        self.assertEqual(json.loads("".join(parameters.values())), values)
        self.assertTrue(
            all(
                value.isascii() and 0 < len(value.encode("utf-8")) <= 4000
                for value in parameters.values()
            )
        )
        self.assertEqual(re.findall(r":(\w+)", expression), list(parameters))
        self.assertNotIn("🪐", expression)
        self.assertNotIn("quote", expression)

    def test_exact_bound_and_empty_set_keep_one_plain_parameter(self):
        for value in ([], ["a" * 3996]):
            with self.subTest(value_length=len(value)):
                expression, parameters = oracle_json_parameter("wanted", value)
                self.assertEqual(expression, ":wanted")
                self.assertEqual(json.loads(parameters["wanted"]), value)
                self.assertLessEqual(len(parameters["wanted"]), 4000)
        expression, parameters = oracle_json_parameter("wanted", ["a" * 3997])
        self.assertEqual(expression, "TO_CLOB(:wanted_0)||:wanted_1")
        self.assertEqual(tuple(map(len, parameters.values())), (4000, 1))

    @unittest.skipUnless(
        importlib.util.find_spec("oracledb"), "requires the optional Oracle driver"
    )
    def test_large_set_uses_the_existing_native_rows_without_lob_parameters(self):
        from branespace.data_layer.common.agent_custody.graph_sets import read
        from branespace.data_layer.oracle.database import statements

        values = [[f"id-{index:04}-" + "🪐" * 20] for index in range(600)]
        with patch("json.dumps", wraps=json.dumps) as encoded:
            query, parameters = selector_table("ids", values, ("identity_id",), dialect="oracle")
        self.assertEqual(encoded.call_count, 1)
        with patch.object(statements, "rows", return_value=()) as selected:
            self.assertEqual(read._rows(Mock(), query, parameters, "oracle"), ())
        self.assertEqual(selected.call_args.kwargs["clob_parameters"], ())
        self.assertEqual(json.loads("".join(parameters.values())), values)
        self.assertIn("JSON_TABLE(TO_CLOB(:rel_set_ids_json_0)||", query)

    def test_other_engines_keep_original_unicode_parameter_bytes(self):
        values = [["🪐"], ["duplicate"], ["duplicate"], [None]]
        encoded = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
        for dialect in ("sqlite", "postgresql", "mysql", "sqlserver"):
            with self.subTest(dialect=dialect):
                _, parameters = selector_table("ids", values, ("identity_id",), dialect=dialect)
                self.assertEqual(parameters, {"rel_set_ids_json": encoded})

    def test_catalog_currentness_retains_its_existing_chunk_shape(self):
        from branespace.data_layer.common.agent_custody.graph_sets.catalog_bindings import (
            selected_currentness_query,
        )

        selected = tuple((f"tool_{index}", "sha256:" + f"{index:064x}") for index in range(128))
        query = "SELECT later.sequence FROM events later WHERE 1=1 AND coalesce(x,y)<>:digest ORDER BY later.sequence"
        original = {"digest": "fixed"}
        changed, parameters = selected_currentness_query(
            query,
            original,
            selected_definitions=selected,
            dialect="oracle",
        )
        expected = json.dumps(sorted({digest for _, digest in selected}), separators=(",", ":"))
        self.assertEqual(
            parameters,
            original
            | {
                f"sc_selected_{index}": expected[offset : offset + 4000]
                for index, offset in enumerate(range(0, len(expected), 4000))
            },
        )
        self.assertIn("TO_CLOB(:sc_selected_0)||:sc_selected_1||:sc_selected_2", changed)
        self.assertEqual(original, {"digest": "fixed"})


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OraclePermissionParameterTests(unittest.TestCase):
    def test_validated_risks_bind_exact_text_without_lob_or_coordinate_changes(self):
        from unittest.mock import MagicMock

        from branespace.data_layer.oracle.governance.permissions.queries import (
            current_scoped_fact,
            latest_fact,
        )
        from branespace.kernel.domain.governance.permissions import RiskClass

        for risk in RiskClass:
            for reader in (latest_fact, current_scoped_fact):
                with self.subTest(risk=risk, reader=reader.__name__):
                    fields = dict(
                        caller_plugin_id="fixture",
                        capability_name="fixture.read",
                        risk_class=risk,
                        authority_scope_schema_id="fixture.v1",
                        authority_scope_digest="sha256:" + "a" * 64,
                    )
                    cursor = MagicMock()
                    cursor.__enter__.return_value = cursor
                    cursor.fetchone.return_value = None
                    connection = Mock(cursor=Mock(return_value=cursor))
                    self.assertIsNone(
                        reader(connection, fields, ("kernel.permission.scoped_granted",))
                    )
                    statement, parameters = cursor.execute.call_args.args
                    self.assertIs(type(parameters["risk_class"]), str)
                    self.assertEqual(parameters["risk_class"], risk.value)
                    self.assertIs(fields["risk_class"], risk)
                    self.assertIn("DBMS_LOB.COMPARE", statement)
                    self.assertIn("scoped_fact_coordinate", statement)
                    connection.createlob.assert_not_called()

    def test_long_coordinate_keeps_locator_fallback_after_risk_normalization(self):
        from branespace.data_layer.oracle.database.statements import _read_parameters
        from branespace.data_layer.oracle.governance.permissions.queries import (
            _latest_fact_statement,
        )
        from branespace.kernel.domain.governance.permissions import RiskClass

        fields = dict(
            caller_plugin_id="🪐" * 1001, capability_name="fixture.read", risk_class=RiskClass.LOW
        )
        _, parameters = _latest_fact_statement(fields, ("kernel.permission.granted",), 12)
        connection = Mock()
        bound = _read_parameters(connection, parameters, tuple(fields))
        self.assertEqual(connection.createlob.call_count, 1)
        self.assertEqual(connection.createlob.call_args.args[1], fields["caller_plugin_id"])
        self.assertIs(bound["caller_plugin_id"], connection.createlob.return_value)
        self.assertEqual(bound["risk_class"], "low")
        self.assertEqual(bound["before_sequence"], 12)


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleDmlParameterTests(unittest.TestCase):
    def test_nonempty_dml_text_is_not_limited_by_select_or_plsql_bind_sizes(self):
        from branespace.data_layer.oracle.database.statements import dml_parameters

        for value in ("short", "x" * 32768, "🪐" * 10000, None):
            for parameters, names in (({"text": value}, ("text",)), ([value], ("1",))):
                with self.subTest(value_length=None if value is None else len(value), names=names):
                    connection = Mock()
                    result = dml_parameters(connection, parameters, names)
                    self.assertEqual(result, parameters)
                    self.assertIsNot(result, parameters)
                    connection.createlob.assert_not_called()

    def test_empty_dml_text_stays_a_nonnull_lob_and_does_not_mutate_input(self):
        from oracledb import DB_TYPE_CLOB

        from branespace.data_layer.oracle.database.statements import dml_parameters

        connection = Mock()
        parameters = {"empty": "", "null": None, "ordinary": "value"}
        result = dml_parameters(connection, parameters, ("empty", "null"))
        connection.createlob.assert_called_once_with(DB_TYPE_CLOB, "")
        self.assertIs(result["empty"], connection.createlob.return_value)
        self.assertIsNone(result["null"])
        self.assertEqual(result["ordinary"], "value")
        self.assertEqual(parameters, {"empty": "", "null": None, "ordinary": "value"})

    def test_projection_insert_and_update_keep_long_text_as_values(self):
        from contextlib import nullcontext

        from branespace.data_layer.oracle.database import records

        connection, transactions = Mock(), Mock()
        transactions.savepoint.side_effect = nullcontext
        value = "🪐" * 10000
        parameters = {"identity": "fixture", "text": value}
        with patch.object(records, "execute", side_effect=(0, 1, 1)) as execute:
            records.project(
                connection,
                transactions,
                "fixture",
                parameters,
                keys=("identity",),
                clob_parameters=("text",),
            )
            records.project(
                connection,
                transactions,
                "fixture",
                parameters,
                keys=("identity",),
                clob_parameters=("text",),
            )
        self.assertEqual(
            [call.args[1].split()[0] for call in execute.call_args_list],
            ["UPDATE", "INSERT", "UPDATE"],
        )
        for call in execute.call_args_list:
            self.assertEqual(call.args[2], {"field_identity": "fixture", "field_text": value})
            self.assertNotIn(value, call.args[1])
        connection.createlob.assert_not_called()
        self.assertEqual(transactions.require_writable.call_count, 2)
        self.assertEqual(transactions.savepoint.call_count, 2)

    def test_empty_projection_values_use_sql_clobs_but_null_remains_bound(self):
        from contextlib import nullcontext

        from branespace.data_layer.oracle.database import records

        connection, transactions = Mock(), Mock()
        transactions.savepoint.side_effect = nullcontext
        parameters = {"identity": "fixture", "empty": "", "null": None}
        with patch.object(records, "execute", side_effect=(0, 1, 1)) as execute:
            records.project(
                connection,
                transactions,
                "fixture",
                parameters,
                keys=("identity",),
                clob_parameters=("empty", "null"),
            )
            records.project(
                connection,
                transactions,
                "fixture",
                parameters,
                keys=("identity",),
                clob_parameters=("empty", "null"),
            )
        for call in execute.call_args_list:
            self.assertIn("EMPTY_CLOB()", call.args[1])
            self.assertNotIn(":field_empty", call.args[1])
            self.assertEqual(call.args[2], {"field_identity": "fixture", "field_null": None})
        connection.createlob.assert_not_called()
        self.assertEqual(parameters, {"identity": "fixture", "empty": "", "null": None})


@unittest.skipUnless(importlib.util.find_spec("oracledb"), "requires the optional Oracle driver")
class OracleTextParameterTests(unittest.TestCase):
    def test_bounded_stream_fetches_batches_and_closes_on_partial_consumption(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from branespace.data_layer.oracle.database.statements import iter_rows

        cursor = MagicMock()
        cursor.__enter__.return_value = cursor
        cursor.description = (SimpleNamespace(name="POSITION"),)
        cursor.fetchmany.side_effect = [[(i,) for i in range(64)], [(64,)], []]
        connection = Mock(cursor=Mock(return_value=cursor))
        stream = iter_rows(connection, "SELECT fixture")
        self.assertEqual(next(stream), {"position": 0})
        cursor.fetchmany.assert_called_once_with(64)
        stream.close()
        cursor.__exit__.assert_called_once()
        cursor.__iter__.assert_not_called()
        cursor.reset_mock()
        cursor.fetchmany.side_effect = [[(i,) for i in range(64)], [(64,)], []]
        self.assertEqual(
            tuple(iter_rows(connection, "SELECT fixture")),
            tuple({"position": i} for i in range(65)),
        )
        self.assertEqual(cursor.fetchmany.call_count, 3)
        cursor.__exit__.assert_called_once()

    def test_short_nonempty_text_uses_value_binds_without_mutating_parameters(self):
        from branespace.data_layer.oracle.database.statements import _read_parameters

        for value in ("synthetic   ", "x" * 4000, "🪐" * 1000, None):
            for parameters, names in (({"text": value}, ("text",)), ([value], ("1",))):
                with self.subTest(value_length=None if value is None else len(value), names=names):
                    connection = Mock()
                    result = _read_parameters(connection, parameters, names)
                    self.assertEqual(result, parameters)
                    self.assertIsNot(result, parameters)
                    connection.createlob.assert_not_called()

    def test_empty_and_long_text_keep_temporary_lob_semantics(self):
        from oracledb import DB_TYPE_CLOB

        from branespace.data_layer.oracle.database.statements import _read_parameters

        for value in ("", "x" * 4001, "🪐" * 1001):
            with self.subTest(value_length=len(value)):
                connection = Mock()
                parameters = {"text": value}
                result = _read_parameters(connection, parameters, ("text",))
                connection.createlob.assert_called_once_with(DB_TYPE_CLOB, value)
                self.assertIs(result["text"], connection.createlob.return_value)
                self.assertEqual(parameters, {"text": value})
