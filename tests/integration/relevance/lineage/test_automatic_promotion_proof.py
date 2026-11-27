"""Canonical promotion links stay mandatory in scalar and bounded set readers."""

import copy
import json
import os
import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.data_layer.common.relevance.commands.automatic_recovery import claim_queries
from branespace.data_layer.common.relevance.current.abandonment import promotion_query_parts
from branespace.data_layer.common.relevance.current.components import CurrentComponents
from branespace.data_layer.common.transactions.query_parts import statement
from branespace.data_layer.sqlite.relevance.projections._records import COLUMN_NAMES
from branespace.data_layer.sqlite.relevance.projections.operation_current import EVENT_COLUMNS
from branespace.kernel.ports.relevance.projection_current import ProjectionOperationCurrentRequest
from tests.integration.relevance.lineage.test_automatic_recovery import AutomaticRecoveryContract
from tests.integration.relevance.performance.test_native_operation_current import freeze_operation
from tests.integration.relevance.storage import fixture
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class PromotionProofContract:
    create = AutomaticRecoveryContract.create
    promote = AutomaticRecoveryContract.promote
    claim = AutomaticRecoveryContract.claim
    abandon = AutomaticRecoveryContract.abandon

    def arrange(self):
        promoted = self.promote(self.create())
        frozen = freeze_operation(
            self.provider, self.create(2, source=promoted.authorization.payload["source_plugin_id"])
        )
        claim, _ = self.claim(frozen)
        abandoned = self.abandon(frozen, claim.id)
        request = ProjectionOperationCurrentRequest(frozen, "abandon_generation")
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            dialect = session.relevance_projections.__class__.__module__.split(".")[2]
            components = CurrentComponents(dialect)
            query, parameters = statement(
                (components.operation_parts(request),), dialect=dialect, maximum_rows=10
            )
            rows = components.read(session._connection, query, parameters)
        self.assertEqual(components.operation_decode(rows, request)["abandoned"], abandoned)
        return frozen, claim, request, components, rows

    def test_set_reader_rejects_missing_future_foreign_and_duplicate_promotion_proofs(self):
        _, claim, request, components, rows = self.arrange()
        _, _, _, _, foreign_rows = self.arrange()
        foreign = next(row for row in foreign_rows if row["record_role"] == "operation_abandoned")
        for kind in ("missing", "future", "foreign", "duplicate", "not_completed"):
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                changed = copy.deepcopy(rows)
                row = next(item for item in changed if item["record_role"] == "operation_abandoned")
                payload = json.loads(row["operation_automatic_claim_payload_json"])
                if kind == "missing":
                    payload["promotion_event_id"] = str(uuid4())
                    for key in row:
                        if key.startswith("operation_ap_"):
                            row[key] = 0 if key.endswith("_terminal_count") else None
                elif kind == "future":
                    row["operation_ap_event_sequence"] = claim.sequence + 1
                elif kind == "foreign":
                    payload["promotion_event_id"] = foreign["operation_ap_event_id"]
                    row.update(
                        {
                            key: value
                            for key, value in foreign.items()
                            if key.startswith("operation_ap_")
                        }
                    )
                elif kind == "duplicate":
                    row["operation_ap_terminal_count"] = 2
                else:
                    row["operation_ap_job_state"] = "running"
                row["operation_automatic_claim_payload_json"] = json.dumps(payload)
                components.operation_decode(changed, request)

    def test_scalar_reader_rejects_tampered_claim_promotion_pointer(self):
        frozen, claim, _, _, _ = self.arrange()
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            event_type = type(session.events)
            original = event_type.get_event

            def changed(owner, identity):
                event = original(owner, identity)
                return (
                    replace(
                        event, payload=dict(claim.payload) | {"promotion_event_id": str(uuid4())}
                    )
                    if identity == claim.id
                    else event
                )

            with patch.object(event_type, "get_event", changed), self.assertRaises(ValueError):
                session.relevance_projections.read_abandonment(frozen)


class SQLitePromotionProofTests(
    PromotionProofContract, fixture.SQLiteVectorFixture, unittest.TestCase
):
    pass


class PromotionQueryShapeTests(unittest.TestCase):
    def test_mysql_json_identity_and_state_comparisons_use_the_native_binary_collation(self):
        promotion, claims = claim_queries("mysql")
        for query, fields in (
            (promotion, ("job_id", "to_state")),
            (claims, ("job_id", "promotion_event_id")),
        ):
            for field in fields:
                self.assertIn(
                    f"JSON_UNQUOTE(JSON_EXTRACT(e.payload_json,'$.{field}')) "
                    "COLLATE utf8mb4_0900_bin",
                    query,
                )
        columns, _ = promotion_query_parts("mysql", COLUMN_NAMES, EVENT_COLUMNS)
        self.assertIn(
            "JSON_UNQUOTE(JSON_EXTRACT(terminal.payload_json,'$.to_state')) "
            "COLLATE utf8mb4_0900_bin",
            " ".join(columns),
        )

    def test_full_proof_aliases_fit_every_native_identifier_limit(self):
        for dialect in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            columns, _ = promotion_query_parts(dialect, COLUMN_NAMES, EVENT_COLUMNS)
            aliases = [column.rsplit(" AS ", 1)[1] for column in columns]
            with self.subTest(dialect=dialect):
                self.assertEqual(len(aliases), len(set(aliases)))
                self.assertTrue(all(len(alias.encode("ascii")) <= 63 for alias in aliases))

    def test_oracle_aliases_preserve_typed_json_paths(self):
        columns, joins = promotion_query_parts("oracle", ("job_id",), ("id",))
        query = " ".join((*columns, *joins))
        self.assertIn(
            "JSON_VALUE(terminal.payload_json,'$.to_state.stringOnly()')='completed'", query
        )
        self.assertIn("'$.job_id.stringOnly()'", query)
        self.assertNotIn("to_statterminal", query)
        self.assertIn("operation_ap.job_id", query)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "requires disposable PostgreSQL",
)
class PostgreSQLPromotionProofTests(PromotionProofContract, fixture.PostgreSQLVectorFixture):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLPromotionProofTests(
    PromotionProofContract, fixture.MySQLVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OraclePromotionProofTests(
    PromotionProofContract, fixture.IsolatedOracleVectorFixture, unittest.TestCase
):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerPromotionProofTests(
    PromotionProofContract, fixture.SQLServerVectorFixture, unittest.TestCase
):
    pass
