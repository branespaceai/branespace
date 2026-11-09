"""Installation defaults, explicit local settings and real selected-store indexing."""

import json
import unittest
from unittest.mock import patch

from branespace.app.services.extensions.management.settings.commands import replace_plugin_settings
from tests.integration.relevance.federation.test_http import AUTHORIZATION
from tests.integration.relevance.runtime import test_selected_planner as planner
from tests.integration.relevance.runtime import test_selected_record_retrieval as records
from tests.integration.relevance.storage.fixture import (
    SelectedMySQLRecordFixture,
    SelectedOracleRecordFixture,
    SelectedPostgreSQLRecordFixture,
    SelectedSQLServerRecordFixture,
)
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class SettingsHandoffContract:
    arrange = records.SelectedRecordRetrievalContract.arrange
    prepare_record_schema = records.SelectedRecordRetrievalContract.prepare_record_schema
    message = records.SelectedRecordRetrievalContract.message
    bind_client = records.SelectedRecordRetrievalContract.bind_client
    send = records.SelectedRecordRetrievalContract.send
    create = records.SelectedRecordRetrievalContract.create
    route = records.SelectedRecordRetrievalContract.route
    authorize_query = records.SelectedRecordRetrievalContract.authorize_query
    query = records.SelectedRecordRetrievalContract.query

    def prepare(self):
        write_plugin = records.records.fixture._write_plugin

        def with_local_defaults(root):
            write_plugin(root)
            path = root / "catalog_item" / "plugin.json"
            manifest = json.loads(path.read_text())
            manifest["settings_schema"] = {
                "type": "object",
                "properties": {"storage_mode": {"type": "string", "enum": ["local"]}},
                "required": ["storage_mode"],
                "additionalProperties": False,
            }
            manifest["domain_record_authority"] = {
                "selector_setting": "/storage_mode",
                "default_mode": "local",
                "modes": [{"id": "local", "kind": "core_local"}],
            }
            path.write_text(json.dumps(manifest))

        with patch.object(records.records.fixture, "_write_plugin", with_local_defaults):
            records.SelectedRecordRetrievalContract.prepare(self)
        self.service = self.composition.maintenance_runtime.service

    def authorize_current(self):
        route = self.route()
        missing = route.get("embedding_permission")
        source_id = records.records.fixture.PLUGIN_ID
        if missing is not None:
            response = self.client.post(
                planner.API + "/embedding-authorizations/grant",
                headers=AUTHORIZATION,
                json={
                    "source_plugin_id": source_id,
                    "authority_scope_digest": missing["authority_scope_digest"],
                    "embedding_binding_digest": missing["binding_digest"],
                    "authorize_exact_scope": True,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
            route = self.route()
        self.assertIn(route["state"], ("permission_needed", "authorized"), route)
        if route["state"] == "permission_needed":
            response = self.client.post(
                planner.API + "/maintenance-authorizations/grant",
                headers=AUTHORIZATION,
                json={
                    "source_plugin_id": source_id,
                    "authority_scope_digest": route["authority_scope_digest"],
                    "authorize_exact_scope": True,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)
        (source,), declarations = self.planner.source_catalogs()
        return self.planner.prepare_authorization_route(
            source=source, records=declarations[source_id], generation=None
        )

    def settle(self, authorization, *, calls):
        result = self.service.reconcile()
        self.assertEqual((result.created, result.unavailable), (1, 0), result)
        states = []
        for _ in range(12):
            attempt = self.service.run_once()
            states.append(str(attempt.state))
            self.assertNotIn(str(attempt.state), ("retry", "outcome_unknown"), attempt)
            if str(attempt.state) == "idle":
                break
        else:
            self.fail("indexing did not settle within twelve transitions")
        self.assertIn("promoted", states)
        self.assertEqual(
            self.call_log.read_text().splitlines() if self.call_log.exists() else [],
            ["called"] * calls,
        )
        # Repeated planner polls must not produce a fresh generation storm.
        for _ in range(3):
            self.assertEqual(self.service.reconcile().created, 0)
            self.assertEqual(str(self.service.run_once().state), "idle")
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            current = session.relevance_projections.get_promoted_for_route(
                authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
            )
            self.assertIsNotNone(current)
            self.assertTrue(
                all(
                    str(row.state) == "completed"
                    for row in session.relevance_journal.list_page(job_id=current.job_id)
                )
            )
            return current

    def test_empty_install_then_repeated_local_settings_and_first_record(self):
        self.prepare()
        original = self.settle(self.authorize_current(), calls=0)
        self.assertEqual(original.checkpoint.indexed_through_revision, 0)
        previous = original
        revision = None
        for _ in range(2):
            saved = replace_plugin_settings(
                home=self.home,
                plugin_source_roots=(self.catalog,),
                plugin_id=records.records.fixture.PLUGIN_ID,
                settings={"storage_mode": "local"},
                expected_revision=revision,
                command_origin="local.cli",
                storage_provider=self.storage,
            )
            revision = saved.revision
            current = self.settle(self.authorize_current(), calls=0)
            self.assertNotEqual(current.maintenance_route_digest, previous.maintenance_route_digest)
            self.assertEqual(current.base_generation, previous.as_promoted_base_generation())
            retained = self.service.read_recovery_record(previous.job_id)
            self.assertEqual(retained.authorization, previous.authorization)
            self.assertEqual(retained.checkpoint, previous.checkpoint)
            previous = current

        created, _ = self.create("First record after local settings handoffs")
        populated = self.settle(self.authorize_current(), calls=1)
        self.assertEqual(populated.base_generation, previous.as_promoted_base_generation())
        replace_plugin_settings(
            home=self.home,
            plugin_source_roots=(self.catalog,),
            plugin_id=records.records.fixture.PLUGIN_ID,
            settings={"storage_mode": "local"},
            expected_revision=revision,
            command_origin="local.cli",
            storage_provider=self.storage,
        )
        retained = self.settle(self.authorize_current(), calls=1)
        self.assertEqual(retained.base_generation, populated.as_promoted_base_generation())
        later, _ = self.create("Second record after populated settings handoff")
        self.settle(self.authorize_current(), calls=2)
        self.authorize_query()
        result = self.query()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn(created["record_id"], result.text)
        self.assertIn(later["record_id"], result.text)
        self.assertEqual(
            self.service.read_recovery_record(original.job_id).authorization, original.authorization
        )


class SQLiteSettingsHandoffTests(SettingsHandoffContract, unittest.TestCase):
    setUp = records.SQLiteSelectedRecordRetrievalTests.setUp
    prepare_record_schema = records.SQLiteSelectedRecordRetrievalTests.prepare_record_schema


class PostgreSQLSettingsHandoffTests(SettingsHandoffContract, SelectedPostgreSQLRecordFixture):
    pass


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleSettingsHandoffTests(SettingsHandoffContract, SelectedOracleRecordFixture):
    pass


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLSettingsHandoffTests(SettingsHandoffContract, SelectedMySQLRecordFixture):
    pass


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerSettingsHandoffTests(SettingsHandoffContract, SelectedSQLServerRecordFixture):
    pass
