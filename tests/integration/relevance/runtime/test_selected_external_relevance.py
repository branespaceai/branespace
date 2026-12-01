"""Selected Core custody with a conforming external provider and controlled replies.

CRM 0.7.0's relevance adapter predates paged message references. One case preserves
that incompatibility. The remaining cases install a disposable provider consumer
in its copied package, exercising Core's real mount, grants, pages and credentials.
The ordinary CRM domain-record handlers and HTTP transport remain unchanged.
"""

import io
import json
import runpy
import shutil
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.governance.connection_context import queries as connection_context
from branespace.app.services.governance.connections.lifecycle.commands import disable_connection
from branespace.app.services.relevance.runtime.production import (
    create_production_relevance_composition,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.domain_records import test_selected_external_authority as external
from tests.integration.relevance.custody.test_selected_sources import SelectedSourcesContract
from tests.integration.relevance.runtime import test_selected_retrieval as retrieval

_CONFORMING_CONSUMER = """from crm_supabase_transport import SupabaseRpcTransport
from crm_supabase_adapter import CRM_SUPABASE_CONNECTION_TYPE_ID
from collections.abc import Mapping, Sequence

def json_value(value):
    if isinstance(value, Mapping):
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return [json_value(item) for item in value]
    return value

class CrmSupabaseRelevanceRejected(ValueError):
    pass

class CrmSupabaseRelevanceUnavailable(RuntimeError):
    pass

def transport(context):
    connection = context.require_default_connection(CRM_SUPABASE_CONNECTION_TYPE_ID)
    return SupabaseRpcTransport(
        project_url=connection.settings["project_url"],
        secret_key=connection.require_secret("secret_key").reveal(),
    )

class CrmSupabaseRelevanceReadinessAdapter:
    def execute(self, *, request_payload, context):
        return transport(context).post_edge_function("crm-semantic-readiness", json_value(request_payload))

class CrmSupabaseRelevanceAdapter:
    def execute(self, *, request_payload, context):
        remote = transport(context)
        page = context.read_focus_page(include_text=True)
        return remote.post_edge_function("crm-semantic-query", json_value({
            **request_payload, "synthetic_focus_page": page,
        }))
"""


class SelectedExternalRelevanceContract:
    arrange = external.SelectedExternalAuthorityContract.arrange
    prepare_record_schema = external.SelectedExternalAuthorityContract.prepare_record_schema
    prepare_external = external.SelectedExternalAuthorityContract.prepare_external
    create_account = external.SelectedExternalAuthorityContract.create_account
    select_external = external.SelectedExternalAuthorityContract.select_external
    state = external.SelectedExternalAuthorityContract.state
    message = SelectedSourcesContract.message
    bind_client = retrieval.SelectedRetrievalContract.bind_client
    authorize_query = retrieval.SelectedRetrievalContract.authorize_query
    query = retrieval.SelectedRetrievalContract.query
    query_facts = retrieval.SelectedRetrievalContract.query_facts

    def prepare(self):
        copy = shutil.copytree

        def copy_consumer(source, destination, *args, **kwargs):
            result = copy(source, destination, *args, **kwargs)
            if Path(destination).name == "crm.simple" and not self.original_crm:
                (Path(destination) / "crm_supabase_relevance.py").write_text(_CONFORMING_CONSUMER)
            return result

        with patch.object(shutil, "copytree", copy_consumer):
            external.SelectedExternalAuthorityContract.prepare(self)

    def prepare_relevance(self, *, authorize=True, original_crm=False):
        self.original_crm = original_crm
        self.prepare_external()
        self.create_account()
        selection = self.select_external()
        self.assertEqual(selection.status_code, 200, selection.text)
        self.record_client = self.client
        self.message(self.focus, text="Synthetic private remote relevance focus")
        self.constants = runpy.run_path(self.catalog / "crm.simple/crm_relevance_constants.py")
        self.target, self.version = str(uuid4()), str(uuid4())
        self.composition = create_production_relevance_composition(
            app_home=self.home,
            plugin_source_roots=(self.catalog,),
            mounted_runtime=self.mounted,
            vault=self.vault,
        )
        self.addCleanup(self.composition.query_service._settlement_recovery.stop)
        self.bind_client()
        if authorize:
            self.authorize_query()

    def constant(self, name):
        return self.constants["CRM_SUPABASE_RELEVANCE_" + name.upper()]

    def readiness(self, request):
        scope = request["authority_scope"]
        return {
            "schema_id": self.constant("readiness_response_schema_id"),
            "schema_version": 1,
            "operation_id": request["operation_id"],
            "operation_route_digest": request["operation_route_digest"],
            "authority_scope_digest": request["authority_scope_digest"],
            "authority_id": scope["authority"]["authority_id"],
            "corpus_id": scope["corpus_id"],
            "provider_id": scope["provider"]["provider_id"],
            "provider_runtime_artifact_digest": scope["provider"]["runtime_artifact_digest"],
            "state": "ready",
            "coverage": "complete",
            "freshness": "current",
            "corpus_revision": 7,
            "indexed_through_revision": 7,
            "generation_digest": self.constant("generation_digest"),
            "ranking": {
                name: self.constant(name)
                for name in (
                    "algorithm_id",
                    "algorithm_digest",
                    "index_generation",
                    "ranking_space_id",
                    "ranking_space_digest",
                    "rerank_rule_digest",
                )
            },
        }

    def response(self, request):
        route = request["route"]
        ranking = route["ranking"]
        target = {
            "authority_id": route["authority_id"],
            "brane_type_id": "crm.account",
            "brane_id": self.target,
            "version_brane_type_id": "crm.account.version",
            "version_brane_id": self.version,
        }
        facet = next(
            item
            for item in request["target_classes"]
            if item["facet_id"] == "crm.account.name.text.v1"
        )
        return {
            "schema_id": "relevance.query.response.v1",
            "schema_version": 1,
            "operation_id": request["operation_id"],
            "route_digest": route["route_digest"],
            "state": "ready",
            "coverage": "complete",
            "freshness": "current",
            "corpus_revision": 7,
            "indexed_through_revision": 7,
            "provider_trace": {
                **{
                    name: route[name]
                    for name in (
                        "authority_id",
                        "provider_id",
                        "provider_plugin_id",
                        "provider_class",
                        "provider_runtime_artifact_digest",
                        "contract_id",
                        "contract_digest",
                        "corpus_id",
                    )
                },
                **ranking,
            },
            "claims": [
                {
                    "rank": 1,
                    "target": target,
                    "facet": {
                        name: facet[name]
                        for name in (
                            "source_plugin_id",
                            "facet_id",
                            "facet_declaration_digest",
                        )
                    },
                    "presentable_parent": target,
                    "source_lineage": [
                        {"relation_type_id": "crm.account.has_version", "source": target}
                    ],
                    "evidence": {
                        "evidence_type_id": "crm.semantic.pgvector_hnsw.evidence.v1",
                        "evidence_digest": "sha256:" + "3" * 64,
                    },
                    "basis": {
                        "provider_id": route["provider_id"],
                        "algorithm_digest": ranking["algorithm_digest"],
                        "corpus_id": route["corpus_id"],
                        "index_generation": ranking["index_generation"],
                        "ranking_space_digest": ranking["ranking_space_digest"],
                        "corpus_revision": 7,
                        "indexed_through_revision": 7,
                        "coverage": "complete",
                        "freshness": "current",
                    },
                    "score": {
                        "value": "0.875",
                        "ranking_space_id": ranking["ranking_space_id"],
                        "ranking_space_digest": ranking["ranking_space_digest"],
                        "score_semantics_id": self.constant("score_semantics_id"),
                        "score_semantics_digest": self.constant("score_semantics_digest"),
                    },
                }
            ],
        }

    def open(self, request, *, timeout):
        self.assertTrue(request.full_url.startswith("https://synthetic.invalid/functions/v1/"))
        operation, payload = request.full_url.rsplit("/", 1)[-1], json.loads(request.data)
        self.requests.append((operation, payload))
        if operation == "crm-semantic-readiness":
            result = self.readiness(payload)
        elif operation == "crm-semantic-query":
            result = self.response(payload)
        else:
            raise AssertionError("unexpected synthetic RPC")
        if self.rpc_hook is not None:
            self.rpc_hook(operation, payload)
        response = io.BytesIO(json.dumps(result).encode())
        response.status = 200
        return response

    def test_real_external_query_uses_selected_connection_and_durable_custody(self):
        self.prepare_relevance()
        response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.target, response.text)
        self.assertEqual(
            [name for name, _ in self.requests],
            [
                "crm-semantic-readiness",
                "crm-semantic-query",
                "crm-semantic-readiness",
            ],
        )
        self.assertEqual(len(self.vault.reads), 3)
        self.assertIn("Synthetic private remote relevance focus", str(self.requests[1][1]))
        facts = self.query_facts()
        terminal = [
            event.payload["record"]
            for event in facts
            if event.payload["record"]["state"] == "succeeded"
        ]
        self.assertEqual(
            [record["operation_kind"] for record in terminal], ["readiness", "readiness", "query"]
        )
        self.assertNotIn(
            "Synthetic private remote relevance focus", str([e.payload for e in facts])
        )

    def test_original_crm_inline_contract_is_rejected_without_network_or_credentials(self):
        self.prepare_relevance(original_crm=True)
        response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.requests, [])
        self.assertEqual(self.vault.reads, [])

    def test_external_credentials_do_not_reselect_database_after_runtime_mount(self):
        self.prepare_relevance()
        with patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("captured storage must not be reselected"),
        ) as select_storage:
            response = self.query()
        select_storage.assert_not_called()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.target, response.text)

    def change_grant(self, *, regrant=False):
        owner = self.composition.query_service
        (route,) = owner._discover_routes(resolve_grants=True)
        grant = route.active_grant
        self.assertIsNotNone(grant)
        key = {
            name: getattr(grant, name)
            for name in (
                "caller_plugin_id",
                "capability_name",
                "risk_class",
                "authority_scope_schema_id",
                "authority_scope_digest",
            )
        }
        with self.storage.session() as session, session.transaction() as scope:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            service.revoke_in_current_transaction(scope=scope, **key, actor_id=None)
            if regrant:
                service.grant_in_current_transaction(
                    scope=scope,
                    **key,
                    authority_scope=route.authority_scope.payload,
                    actor_id=None,
                )

    def assert_withheld(self, response):
        self.assertNotEqual(response.status_code, 200, response.text)
        self.assertNotIn(self.target, response.text)
        self.assertNotIn("Synthetic private remote relevance focus", response.text)
        self.assertNotIn("results", response.json())

    def test_record_authority_permission_does_not_authorize_query_disclosure(self):
        self.prepare_relevance(authorize=False)
        self.assert_withheld(self.query())
        self.assertEqual(self.requests, [])
        self.assertEqual(self.vault.reads, [])

    def test_missing_canonical_grant_revision_cannot_use_legacy_currentness(self):
        self.prepare_relevance()
        for missing in (None, True, 0):
            with (
                self.subTest(revision=missing),
                patch(
                    "branespace.app.services.relevance.sources.catalog.query_grant_revision",
                    return_value=missing,
                ),
            ):
                self.assert_withheld(self.query())
        self.assertEqual(self.requests, [])
        self.assertEqual(self.vault.reads, [])

    def test_revocation_after_remote_response_withholds_results(self):
        self.prepare_relevance()
        self.rpc_hook = lambda name, _: (
            self.change_grant() if name == "crm-semantic-query" else None
        )
        self.assert_withheld(self.query())
        self.assertEqual(
            [name for name, _ in self.requests], ["crm-semantic-readiness", "crm-semantic-query"]
        )

    def assert_regrant_does_not_resume(self, operation):
        self.prepare_relevance()
        changed = []

        def regrant(name, _):
            if name == operation and not changed:
                changed.append(True)
                self.change_grant(regrant=True)

        self.rpc_hook = regrant
        self.assert_withheld(self.query())
        self.assertEqual(changed, [True])
        self.rpc_hook = None
        response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.target, response.text)

    def test_regrant_after_readiness_does_not_revive_prepared_query(self):
        self.assert_regrant_does_not_resume("crm-semantic-readiness")

    def test_regrant_after_query_does_not_revive_inflight_response(self):
        self.assert_regrant_does_not_resume("crm-semantic-query")

    def disable(self):
        disable_connection(
            home=self.home,
            connection_id=self.connection_id,
            command_origin="local.cli",
            storage_provider=self.storage,
        )

    def test_connection_disabled_after_resolution_denies_query_secret_and_network(self):
        self.prepare_relevance()
        resolve = connection_context._resolve_default_connection

        def disable_after_capture(**kwargs):
            result = resolve(**kwargs)
            if self.requests:
                self.disable()
            return result

        with patch.object(connection_context, "_resolve_default_connection", disable_after_capture):
            self.assert_withheld(self.query())
        self.assertEqual([name for name, _ in self.requests], ["crm-semantic-readiness"])
        self.assertEqual(len(self.vault.reads), 1)

    def assert_change_during_vault_read_is_withheld(self, change):
        self.prepare_relevance()
        read = self.vault.read_secret

        def change_after_read(reference):
            value = read(reference)
            if self.requests:
                change()
            return value

        with patch.object(self.vault, "read_secret", change_after_read):
            self.assert_withheld(self.query())
        self.assertEqual([name for name, _ in self.requests], ["crm-semantic-readiness"])
        self.assertEqual(len(self.vault.reads), 2)

    def test_connection_disabled_during_vault_read_prevents_query_disclosure(self):
        self.assert_change_during_vault_read_is_withheld(self.disable)

    def test_grant_replaced_during_vault_read_prevents_query_disclosure(self):
        self.assert_change_during_vault_read_is_withheld(lambda: self.change_grant(regrant=True))

    def test_remote_timeout_does_not_retry_or_claim_custody_succeeded(self):
        self.prepare_relevance()

        def timeout(name, _):
            if name == "crm-semantic-query":
                raise TimeoutError("synthetic unavailable reply")

        self.rpc_hook = timeout
        self.assert_withheld(self.query())
        self.assertEqual(
            [name for name, _ in self.requests], ["crm-semantic-readiness", "crm-semantic-query"]
        )
        query_facts = [
            event.payload["record"]
            for event in self.query_facts()
            if event.payload["record"]["operation_kind"] == "query"
        ]
        self.assertEqual(query_facts[-1]["state"], "outcome_unknown")

    def test_new_remote_corpus_revision_withholds_old_claims(self):
        self.prepare_relevance()
        readiness = self.readiness

        def changed(request):
            result = readiness(request)
            if any(name == "crm-semantic-query" for name, _ in self.requests):
                result.update(corpus_revision=8, indexed_through_revision=8)
            return result

        with patch.object(self, "readiness", changed):
            self.assert_withheld(self.query())

    def test_unwitnessed_connection_projection_cannot_create_a_query_scope(self):
        self.prepare_relevance()
        with self.storage.session() as session, session.transaction():
            record = session.connections.get(self.connection_id)
            session.connections.update(
                connection_id=record.connection_id,
                display_name="Unattested name",
                connection_type_id=record.connection_type_id,
                declaring_plugin_id=record.declaring_plugin_id,
                connection_type_digest=record.connection_type_digest,
                settings=record.settings,
                secret_refs=record.secret_refs,
            )
        route = self.composition.query_service.inspect_source(external.PLUGIN)
        self.assertEqual(route.failure_code, "relevance.authority_scope_unavailable")
        self.assert_withheld(self.query())
        self.assertEqual(self.requests, [])
        self.assertEqual(self.vault.reads, [])

    def test_changed_history_after_remote_response_withholds_results(self):
        self.prepare_relevance()
        owner = self.composition.query_service

        def change(name, _):
            if name == "crm-semantic-query":
                history = owner._storage_history
                changed = str(uuid4())
                self.enterContext(
                    patch.object(
                        owner,
                        "_storage_history",
                        replace(
                            history,
                            history_id=changed,
                            identity=replace(history.identity, history_id=changed),
                        ),
                    )
                )

        self.rpc_hook = change
        self.assert_withheld(self.query())


class SQLiteSelectedExternalRelevanceTests(SelectedExternalRelevanceContract, unittest.TestCase):
    setUp = external.SQLiteSelectedExternalAuthorityTests.setUp


class PostgreSQLSelectedExternalRelevanceTests(
    SelectedExternalRelevanceContract, external.local.PostgreSQLRestoreFixture
):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)
        self.addCleanup(lambda: self.assertFalse(external.local.database_path(self.home).exists()))
