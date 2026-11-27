"""Native pure decoders consume real canonical operation facts; no native SQL claim."""

import copy
import importlib
import re
import unittest
from dataclasses import replace
from unittest.mock import patch

from branespace.data_layer.common.transactions.query_parts import statement
from branespace.data_layer.sqlite.relevance.projections import operation_current as sqlite_parts
from branespace.kernel.ports.relevance.projection_current import ProjectionOperationCurrentRequest

from . import test_operation_current as fixture
from .test_native_operation_current import (
    append_abandonment,
    freeze_operation,
    read_source_frozen,
)


class NativeOperationPartsTests(unittest.TestCase):
    def setUp(self):
        self.case = fixture.SQLiteProjectionCurrentTests()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()

    def modules(self):
        for engine, driver in (
            ("postgresql", "psycopg"),
            ("mysql", "pymysql"),
            ("oracle", "oracledb"),
            ("sqlserver", "pyodbc"),
        ):
            if importlib.util.find_spec(driver) is not None:
                yield importlib.import_module(
                    f"branespace.data_layer.{engine}.relevance.projection_records"
                )

    def grants(self, module):
        grants = importlib.import_module(
            module.__name__.split(".relevance.")[0] + ".governance.permissions.scoped"
        )
        return grants if hasattr(grants, "GRANT_COLUMNS") else module

    def rows(self, request):
        query, parameters = statement(
            (sqlite_parts.query_parts(request),), dialect="sqlite", maximum_rows=10
        )
        with self.case.storage.read() as selected:
            return [
                dict(row)
                for row in selected.source.session._connection.execute(query, parameters).fetchall()
            ]

    def native_rows(self, module, rows):
        rows = copy.deepcopy(rows)
        grants = self.grants(module)
        if "coordinate_key" in grants.GRANT_COLUMNS:
            for row in rows:
                if row["record_role"] != "operation_grant":
                    continue
                fields = {name: row["operation_grant_" + name] for name in grants.GRANT_KEY}
                indexes = {
                    "coordinate_key": grants.coordinate_key(fields.values()),
                    "caller_key": grants.coordinate_key((fields["caller_plugin_id"],)),
                    "capability_key": grants.coordinate_key((fields["capability_name"],)),
                    "scope_key": grants.coordinate_key(
                        fields[name] for name in grants.GRANT_KEY[:3]
                    ),
                }
                row.update({"operation_grant_" + key: value for key, value in indexes.items()})
        return rows

    def test_full_canonical_parity_and_revocation_are_preserved(self):
        for state in ("active", "revoked"):
            if state == "revoked":
                self.case._permission("revoke")
            rows = self.rows(self.case.request)
            expected = sqlite_parts.decode_records(rows, self.case.request)
            for module in self.modules():
                with self.subTest(engine=module.__name__, state=state):
                    actual = module.decode_current_operation_records(
                        self.native_rows(module, rows), self.case.request
                    )
                    self.assertEqual(actual, expected)
                    self.assertEqual(actual["grant"].status.value, state)

    def test_retained_canonical_grant_preserves_revocation_and_exact_selector(self):
        for state in ("active", "revoked"):
            if state == "revoked":
                self.case._permission("revoke")
            rows = self.rows(self.case.request)
            expected = sqlite_parts.decode_records(rows, self.case.request)
            retained = expected["grant"], expected["grant_revision"]
            for module in self.modules():
                native = self.native_rows(module, rows)
                without_payload = [row for row in native if row["record_role"] != "operation_grant"]
                with self.subTest(engine=module.__name__, state=state):
                    self.assertEqual(
                        module.decode_current_operation_records(
                            without_payload,
                            self.case.request,
                            retained_grant=retained,
                        ),
                        expected,
                    )
                    for bad in (
                        (retained[0], True),
                        (retained[0], 0),
                        (replace(retained[0], caller_plugin_id="another.plugin"), retained[1]),
                    ):
                        with self.assertRaises(ValueError):
                            module.decode_current_operation_records(
                                without_payload,
                                self.case.request,
                                retained_grant=bad,
                            )
                    with self.assertRaises(ValueError):
                        module.decode_current_operation_records(
                            native,
                            self.case.request,
                            retained_grant=retained,
                        )

    def test_missing_ambiguous_and_corrupt_evidence_is_rejected(self):
        source = self.rows(self.case.request)
        for module in self.modules():
            rows = self.native_rows(module, source)
            cases = []
            for role in ("durable", "job", "grant"):
                role = "operation_" + role
                cases.append([row for row in rows if row["record_role"] != role])
                cases.append(rows + [next(row for row in rows if row["record_role"] == role)])
            for column, value in (
                ("operation_durable_authorization_json", "{}"),
                ("operation_job_payload_json", "{malformed"),
                ("operation_grant_payload_json", "{}"),
                ("operation_grant_source", "foreign"),
                ("operation_grant_sequence", None),
            ):
                changed = copy.deepcopy(rows)
                role = "_".join(column.split("_")[:2])
                next(row for row in changed if row["record_role"] == role)[column] = value
                cases.append(changed)
            if "coordinate_key" in self.grants(module).GRANT_COLUMNS:
                for index in ("coordinate_key", "caller_key", "capability_key", "scope_key"):
                    changed = copy.deepcopy(rows)
                    next(row for row in changed if row["record_role"] == "operation_grant")[
                        "operation_grant_" + index
                    ] = b"incorrect"
                    cases.append(changed)
            for index, changed in enumerate(cases):
                with (
                    self.subTest(engine=module.__name__, case=index),
                    self.assertRaises(ValueError),
                ):
                    module.decode_current_operation_records(changed, self.case.request)

    def test_recovery_withholds_grants_and_has_bounded_retirement_evidence(self):
        for mode in ("recover_receipt", "abandon_generation"):
            request = ProjectionOperationCurrentRequest(self.case.record, mode)
            rows = self.rows(request)
            expected = sqlite_parts.decode_records(rows, request)
            for module in self.modules():
                with self.subTest(engine=module.__name__, mode=mode):
                    self.assertEqual(
                        module.decode_current_operation_records(rows, request), expected
                    )
                    self.assertIsNone(expected["grant"])
                    self.assertIsNone(expected["abandoned"])
                    with self.assertRaises(ValueError):
                        module.decode_current_operation_records(
                            rows + [{"record_role": "operation_grant"}], request
                        )

    def test_frozen_and_canonical_abandonment_parity(self):
        provider = self.case.storage.provider
        frozen = freeze_operation(provider, self.case.record)
        request = ProjectionOperationCurrentRequest(frozen, "abandon_generation")
        rows = self.rows(request)
        expected = sqlite_parts.decode_records(rows, request)
        self.assertEqual(expected["durable"], frozen)
        self.assertEqual(expected["frozen"], frozen)
        self.assertIsNone(expected["abandoned"])
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(expected["frozen"], read_source_frozen(session, frozen))
        frozen_row = next(row for row in rows if row["record_role"] == "operation_frozen")
        for module in self.modules():
            with self.subTest(engine=module.__name__, abandoned=False):
                self.assertEqual(module.decode_current_operation_records(rows, request), expected)
                with self.assertRaises(ValueError):
                    module.decode_current_operation_records(rows + [frozen_row], request)

        receipt = append_abandonment(provider, frozen)
        rows = self.rows(request)
        expected = sqlite_parts.decode_records(rows, request)
        self.assertEqual(expected["durable"], frozen)
        self.assertIsNone(expected["frozen"])
        self.assertEqual(expected["abandoned"], receipt)
        with provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(expected["frozen"], read_source_frozen(session, frozen))
            self.assertEqual(
                expected["abandoned"], session.relevance_projections.read_abandonment(frozen)
            )
        for module in self.modules():
            with self.subTest(engine=module.__name__, abandoned=True):
                self.assertEqual(module.decode_current_operation_records(rows, request), expected)

    def test_missing_and_malformed_canonical_abandonment_is_rejected(self):
        provider = self.case.storage.provider
        frozen = freeze_operation(provider, self.case.record)
        append_abandonment(provider, frozen)
        request = ProjectionOperationCurrentRequest(frozen, "abandon_generation")
        source = self.rows(request)
        for column, value in (
            ("operation_abandonment_event_id", None),
            ("operation_abandonment_event_payload_json", "{malformed"),
            ("operation_abandonment_event_source", "foreign"),
            ("operation_abandonment_event_event_type", "fixture.foreign"),
            ("operation_abandoned_request_digest", "sha256:" + "8" * 64),
        ):
            rows = copy.deepcopy(source)
            next(row for row in rows if row["record_role"] == "operation_abandoned")[column] = value
            for module in self.modules():
                with (
                    self.subTest(engine=module.__name__, column=column),
                    self.assertRaises(ValueError),
                ):
                    module.decode_current_operation_records(rows, request)

    def test_native_binds_and_indexes_match_each_existing_adapter(self):
        for module in self.modules():
            for mode in ("execute", "recover_receipt", "abandon_generation"):
                request = (
                    self.case.request
                    if mode == "execute"
                    else replace(self.case.request, mode=mode, grant=None)
                )
                ctes, keys, columns, joins, parameters = module.current_operation_query_parts(
                    request
                )
                query = " ".join((*ctes, *keys, *columns, *joins))
                with self.subTest(engine=module.__name__, mode=mode):
                    oracle = ".oracle." in module.__name__
                    binds = r":(operation_\w+)" if oracle else r"%\((\w+)\)s"
                    self.assertEqual(set(re.findall(binds, query)), set(parameters))
                    self.assertTrue(all(name.startswith("operation_") for name in parameters))
                    if oracle:
                        self.assertNotIn("%(operation_", query)
                        self.assertIn("FETCH FIRST 2 ROWS ONLY", query)
                        self.assertIn("FROM dual", query)
                    else:
                        self.assertNotIn(":operation_", query)
                        self.assertIn(
                            "FETCH NEXT 2 ROWS ONLY"
                            if ".sqlserver." in module.__name__
                            else "LIMIT 2",
                            query,
                        )
                    if mode == "execute" and ".mysql." in module.__name__:
                        self.assertIn("operation_grant.coordinate_key=", query)
                        self.assertIn("JSON_TYPE", query)
                    elif mode == "execute" and oracle:
                        self.assertIn("operation_grant.coordinate_key=", query)
                        self.assertIn("DBMS_LOB.COMPARE", query)
                        self.assertIn("stringOnly()", query)
                    elif mode == "execute" and ".sqlserver." in module.__name__:
                        self.assertIn("operation_grant.coordinate_key=", query)
                        self.assertIn("CONVERT(varbinary(max)", query)
                    elif mode == "execute":
                        self.assertIn('COLLATE "C"', query)

    def test_provider_delegates_capture_supplied_history_and_shared_owner(self):
        specs = (
            ("postgresql", "agents.composition.provider", "PostgreSQL", "connection_owner"),
            ("mysql", "agents.composition.provider", "MySQL", "resources"),
            ("oracle", "agents.composition.provider", "Oracle", "connection_owner"),
            ("sqlserver", "agents.composition.provider", "SQLServer", "connections"),
        )
        for engine, path, prefix, owner_name in specs:
            module = importlib.import_module(f"branespace.data_layer.{engine}.{path}")
            destination, owner, history = object(), object(), object()
            provider = getattr(module, prefix + "ConversationProofProvider")(
                destination, "store", **{owner_name: owner}
            )
            with patch(
                "branespace.data_layer.common.relevance.current.phase.projection_operation_session"
            ) as delegate:
                provider.projection_operation_session(
                    self.case.request, readonly=True, expected_history=history
                )
            options = delegate.call_args.kwargs
            reader = options["confirmation_factory"](history)
            self.addCleanup(reader.close)
            with self.subTest(engine=engine):
                self.assertIs(options["expected_history"], history)
                self.assertIs(reader._expected_history, history)
                self.assertIs(reader._destination, destination)
                self.assertIs(getattr(reader, "_" + owner_name), owner)
                self.assertEqual(options["dialect"], engine)
                self.assertTrue(options["readonly"])
