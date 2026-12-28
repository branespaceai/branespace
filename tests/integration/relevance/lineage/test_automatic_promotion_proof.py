"""Canonical promotion links stay mandatory in scalar and bounded set readers."""

import copy
import json
import os
import unittest
from uuid import uuid4

from branespace.data_layer.common.relevance.current.components import CurrentComponents
from branespace.data_layer.common.transactions.query_parts import statement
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


class SQLitePromotionProofTests(
    PromotionProofContract, fixture.SQLiteVectorFixture, unittest.TestCase
):
    pass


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
