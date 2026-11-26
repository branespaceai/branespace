"""Real Local Vector retrieval through selected Core storage and the HTTP surface."""

import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import PropertyMock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.plugins import manifest_io
from branespace.app.server.features.relevance_federation.composition import (
    AppRelevanceFederationEndpoint,
)
from branespace.app.services.operational_failures.query import reconcile_existing_query_failures
from branespace.app.services.relevance.query.response_validation import RelevanceQueryValidation
from branespace.app.services.relevance.sources.query_access import RelevanceQuerySourceAccess
from branespace.kernel.domain.relevance.query_history import QUERY_OPERATION_EVENT
from branespace.kernel.domain.substrate.notifications import PUBLISHED
from branespace.kernel.domain.substrate.operational_failures import OPERATIONAL_FAILURE_EVENT_TYPES
from tests.contract.extensions.catalogs.manifests.test_plugin_manifests import valid_manifest_data
from tests.integration.relevance.custody import test_selected_sources as sources
from tests.integration.relevance.federation.test_http import AUTHORIZATION, _route_app
from tests.integration.relevance.runtime import test_selected_planner as planner
from tests.integration.relevance.runtime import test_selected_reindex as reindex
from tests.integration.relevance.runtime import test_selected_worker as worker
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.support.substrate.mysql import MYSQL_AVAILABLE, MYSQL_REQUIRED
from tests.support.substrate.oracle import ORACLE_AVAILABLE, ORACLE_REQUIRED
from tests.support.substrate.sqlserver import SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED


class SelectedRetrievalContract:
    arrange = worker.SelectedWorkerContract.arrange
    message = worker.SelectedWorkerContract.message
    prepare = worker.SelectedWorkerContract.prepare
    route = worker.SelectedWorkerContract.route
    authorize = worker.SelectedWorkerContract.authorize
    finish = worker.SelectedWorkerContract.finish
    conversation = sources.SelectedSourcesContract.conversation
    revoke = worker.SelectedWorkerContract.revoke
    inspect_index = reindex.SelectedReindexContract.inspect
    confirm_reindex = reindex.SelectedReindexContract.confirm
    upgrade_model = reindex.SelectedReindexContract.upgrade_model
    upgrade_participant = reindex.SelectedReindexContract.upgrade_participant
    authorize_current = reindex.SelectedReindexContract.authorize_current

    def prepare_index(self):
        self.prepare()
        self.target_conversation = self.conversation()
        self.target, _ = self.message(
            self.target_conversation, text="Synthetic related private retrieval material"
        )
        self.maintenance_authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        result = service.reconcile()
        self.assertEqual((result.created, result.unavailable), (1, 0), result)
        self.finish(service, self.maintenance_authorization)
        self.bind_client()

    def bind_client(self):
        endpoint = AppRelevanceFederationEndpoint(
            query_service=self.composition.query_service,
            authorization_ceremony=self.composition.authorization_ceremony,
            maintenance_runtime=self.composition.maintenance_runtime,
            maintenance_authorization_ceremony=self.composition.maintenance_authorization_ceremony,
        )
        self.client = self.enterContext(TestClient(_route_app(endpoint)))

    def authorize_query(self):
        response = self.client.get(
            planner.API + "/authorizations",
            headers=AUTHORIZATION,
            params={"focus_session_id": self.focus},
        )
        self.assertEqual(response.status_code, 200, response.text)
        (route,) = response.json()["routes"]
        self.assertIn(route["state"], ("permission_needed", "authorized"), route)
        if route["state"] == "permission_needed":
            response = self.client.post(
                planner.API + "/authorizations/grant",
                headers=AUTHORIZATION,
                json={
                    "focus_session_id": self.focus,
                    "source_plugin_id": route["source_plugin_id"],
                    "authority_scope_digest": route["authority_scope_digest"],
                    "authorize_exact_scope": True,
                },
            )
            self.assertEqual(response.status_code, 200, response.text)

    def query_facts(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return tuple(session.events.list_events_by_type(event_types=(QUERY_OPERATION_EVENT,)))

    def query(self):
        return self.client.post(
            planner.API + "/query",
            headers=AUTHORIZATION,
            json={"focus_session_id": self.focus, "max_results": 8},
        )

    def test_query_uses_fresh_sessions_reuses_transport_and_releases_leases_before_dispatch(self):
        from branespace.app.services.governance.capabilities.invocations import membrane
        from branespace.app.services.relevance.runtime import query_binding
        from branespace.data_layer.transactions.connections import ConnectionOwner
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        self.prepare_index()
        self.authorize_query()
        observed, transports, owners, dispatches = {}, [], set(), []
        original = query_binding.require_relevance_host_projection_maintenance_authorization
        lease = ConnectionOwner.lease
        pre_handler = membrane._pre_handler_revalidation_result

        @contextmanager
        def borrow(owner, *args, **kwargs):
            owners.add(owner)
            with lease(owner, *args, **kwargs) as selected:
                yield selected

        def before_handler(**kwargs):
            result = pre_handler(**kwargs)
            if result is None:
                self.assertTrue(owners)
                self.assertTrue(all(owner.state().active == 0 for owner in owners))
                dispatches.append(kwargs["request_envelope"].capability_name)
            return result

        def validate(**kwargs):
            session = kwargs["storage"].source.session
            observed.setdefault(threading.get_ident(), []).append(session)
            transports.append(session._connection.native_for_validation())
            return original(**kwargs)

        with (
            patch.object(
                query_binding,
                "require_relevance_host_projection_maintenance_authorization",
                validate,
            ),
            patch.object(ConnectionOwner, "lease", borrow),
            patch.object(membrane, "_pre_handler_revalidation_result", before_handler),
        ):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["results"], response.text)
        # Keep references so closed session objects cannot recycle their identity.
        worker_checks = max(observed.values(), key=len)
        self.assertGreater(len(worker_checks), 2)
        self.assertGreater(len({id(session) for session in worker_checks}), 1)
        sessions = {id(session): session for group in observed.values() for session in group}
        self.assertLess(len({id(connection) for connection in transports}), len(sessions))
        self.assertIn("relevance.query", dispatches)
        self.assertTrue(all(owner.state().active == 0 for owner in owners))
        for session in sessions.values():
            with self.assertRaises(TransactionScopeError):
                session._connection.execute("SELECT 1")
        # A later query gets its own worker scope rather than a retained session.
        later = self.query()
        self.assertEqual(later.status_code, 200, later.text)
        self.assertTrue(later.json()["results"], later.text)

    def test_maintenance_revocation_between_transactions_blocks_further_reads(self):
        from branespace.app.services.relevance.persistence.provider_query import (
            SelectedProjectionQueryController,
        )

        self.prepare_index()
        self.authorize_query()
        completed = []
        original = SelectedProjectionQueryController.with_snapshot

        def read(controller, work):
            result = original(controller, work)
            completed.append(controller)
            if len(completed) == 1:
                self.revoke(self.maintenance_authorization)
            return result

        with patch.object(SelectedProjectionQueryController, "with_snapshot", read):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(len(completed), 1)
        self.assertNotIn("results", response.json())
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_real_query_returns_indexed_private_target(self):
        self.prepare_index()
        self.authorize_query()
        result = self.query()
        self.assertEqual(tuple((self.home / "data" / "plugins").rglob("plugin.sqlite3")), ())
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertTrue(result.json()["results"], result.text)
        self.assertIn(self.target, result.text)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        facts = self.query_facts()
        self.assertEqual(
            [event.payload["record"]["state"] for event in facts],
            ["prepared", "prepared", "in_flight", "succeeded"],
        )
        record = facts[-1].payload["record"]
        self.assertEqual(record["focus_session_id"], self.focus)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            operation = session.relevance_queries.get(record["operation_id"])
            self.assertEqual(operation.state.value, "succeeded")

    def test_warm_query_reuses_model_planning_but_observes_revoked_maintenance_access(self):
        from branespace.app.services.relevance.runtime import embedding_plans

        self.prepare_index()
        self.authorize_query()
        self.assertEqual(self.query().status_code, 200)
        with patch.object(
            embedding_plans,
            "resolve_projection_embedding_binding",
            side_effect=AssertionError("Repeated planning metadata"),
        ):
            result = self.query()
            self.assertEqual(result.status_code, 200, result.text)
            self.assertIn(self.target, result.text)
            self.revoke(self.maintenance_authorization)
            result = self.query()
        self.assertEqual(result.status_code, 503, result.text)
        self.assertNotIn(self.target, result.text)

    def test_binding_preparation_shares_source_grant_and_dependency_observation(self):
        from branespace.app.services.relevance.runtime import query_binding

        self.prepare_index()
        self.authorize_query()
        self.assertEqual(self.query().status_code, 200)
        resolver = self.composition.query_service._resolve_host_local_execution_binding.__self__
        select = resolver._select_embedding
        selections = {}
        observed, configurations = {}, []
        authorize = query_binding.require_relevance_host_projection_maintenance_authorization
        capture = query_binding.prepare_query_recovery_revalidation

        def check_authority(**values):
            observed[threading.get_ident()] = values["storage"]
            return authorize(**values)

        def capture_dependencies(**values):
            configuration = values["configuration"]
            self.assertIs(configuration.storage, observed[threading.get_ident()])
            self.assertIs(configuration, selections[threading.get_ident()])
            configurations.append(configuration)
            return capture(**values)

        def select_embedding(**values):
            self.assertIsNotNone(values.get("configuration"))
            selections[threading.get_ident()] = values["configuration"]
            return select(**values)

        with (
            patch.object(resolver, "_select_embedding", select_embedding),
            patch.object(
                query_binding,
                "require_relevance_host_projection_maintenance_authorization",
                check_authority,
            ),
            patch.object(
                query_binding, "prepare_query_recovery_revalidation", capture_dependencies
            ),
        ):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.target, response.text)
        self.assertTrue(configurations)
        for configuration in configurations:
            with self.assertRaises(ValueError):
                configuration.read_configuration(())

    def test_lane_currentness_shares_one_snapshot_and_rejects_failed_cleanup(self):
        from branespace.app.services.relevance.query import preparation

        self.prepare_index()
        self.authorize_query()
        owner = self.composition.query_service
        original = owner._lane_is_current
        captured = []

        def capture(*args, **kwargs):
            captured.append((args, kwargs))
            return original(*args, **kwargs)

        with patch.object(owner, "_lane_is_current", capture):
            result = self.query()
        self.assertEqual(result.status_code, 200, result.text)
        args, kwargs = captured[-1]
        kwargs.pop("storage", None)  # The original phase has already closed.
        with patch.object(
            type(self.storage), "phase_session", wraps=self.storage.phase_session
        ) as phases:
            self.assertTrue(original(*args, **kwargs))
        self.assertEqual(phases.call_count, 1)
        read = preparation.query_storage_read

        @contextmanager
        def unsettled(value):
            with read(value) as storage:
                yield storage
            raise RuntimeError("synthetic cleanup failure")

        with patch.object(preparation, "query_storage_read", unsettled):
            self.assertFalse(original(*args, **kwargs))

    def test_dispatch_and_release_share_one_closed_read_each(self):
        from branespace.app.services.relevance.query.response_validation import (
            RelevanceQueryValidation,
        )
        from branespace.data_layer.transactions.connections import ConnectionOwner

        self.prepare_index()
        self.authorize_query()
        original, lease = RelevanceQueryValidation.check, ConnectionOwner.lease
        counts, phases, owners = {}, [], set()
        matching = self.composition.query_service._matching_active_grant

        def grant(scope, *, storage=None):
            self.assertIsNotNone(storage, "Preparation already captured the exact grant")
            return matching(scope, storage=storage)

        @contextmanager
        def borrow(owner, *args, **kwargs):
            key = threading.get_ident()
            counts[key] = counts.get(key, 0) + 1
            owners.add(owner)
            with lease(owner, *args, **kwargs) as selected:
                yield selected

        def check(validator, request, route, response=None):
            key = threading.get_ident()
            before = counts.get(key, 0)
            result = original(validator, request, route, response)
            phases.append((response is not None, counts.get(key, 0) - before))
            return result

        with (
            patch.object(ConnectionOwner, "lease", borrow),
            patch.object(
                RelevanceQueryValidation,
                "check",
                check,
            ),
            patch.object(
                self.composition.query_service,
                "_matching_active_grant",
                grant,
            ),
        ):
            result = self.query()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn(self.target, result.text)
        self.assertEqual(phases, [(False, 1), (True, 1)])
        self.assertTrue(all(owner.state().active == 0 for owner in owners))

    def test_revoke_regrant_after_preparation_prevents_dispatch(self):
        from tests.integration.relevance.commands.prepared_grant import (
            assert_prepared_grant_revocation,
        )

        assert_prepared_grant_revocation(self)

    def query_alerts(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(
                event_types=(*OPERATIONAL_FAILURE_EVENT_TYPES, PUBLISHED)
            )

    def test_archiving_the_focus_skips_an_admitted_lookup_without_alerting(self):
        self.prepare_index()
        self.authorize_query()
        check = RelevanceQueryValidation.check

        def archive_before_dispatch(validator, request, route, response=None):
            sources.SelectedSourcesContract.mutate(self, self.focus, "archive")
            return check(validator, request, route, response)

        before = self.query_alerts()
        service = self.composition.query_service
        with (
            patch.object(RelevanceQueryValidation, "check", archive_before_dispatch),
            patch.object(service, "_query_once", wraps=service._query_once) as attempts,
            self.assertNoLogs("branespace", level="WARNING"),
        ):
            response = self.query()
        attempts.assert_called_once()
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["results"], [])
        self.assertEqual(
            [route["failure_code"] for route in payload["routes"]["failed"]],
            ["relevance.invocation.focus_archived"],
        )
        receipts = [event.payload["record"] for event in self.query_facts()]
        self.assertEqual(
            [record["state"] for record in receipts], ["prepared", "prepared", "failed"]
        )
        self.assertEqual(receipts[-1]["failure_code"], "relevance.invocation.focus_archived")
        self.assertIsNone(receipts[-1]["nonce_consumed_at"])
        self.assertEqual(self.query_alerts(), before)

    def archive_during_page_read(self):
        read_page = RelevanceQuerySourceAccess.read_feedback_page

        def archive_before_read(source, **page):
            sources.SelectedSourcesContract.mutate(self, self.focus, "archive")
            return read_page(source, **page)

        return patch.object(RelevanceQuerySourceAccess, "read_feedback_page", archive_before_read)

    def test_archiving_the_focus_during_a_provider_page_read_withholds_the_lookup_quietly(self):
        self.check_archive_after_dispatch(self.archive_during_page_read())

    def test_archiving_after_the_provider_returns_withholds_the_lookup_quietly(self):
        check = RelevanceQueryValidation.check

        def archive_on_release(validation, request, route, response=None):
            if response is not None:
                sources.SelectedSourcesContract.mutate(self, self.focus, "archive")
            return check(validation, request, route, response)

        self.check_archive_after_dispatch(
            patch.object(RelevanceQueryValidation, "check", archive_on_release)
        )

    def check_archive_after_dispatch(self, archive):
        self.prepare_index()
        self.authorize_query()
        before = self.query_alerts()
        with archive, self.assertNoLogs("branespace", level="WARNING"):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["results"], [])
        self.assertEqual(
            [r["failure_code"] for r in response.json()["routes"]["failed"]],
            ["relevance.invocation.focus_archived"],
        )
        receipts = [event.payload["record"] for event in self.query_facts()]
        self.assertEqual(
            [r["state"] for r in receipts],
            ["prepared", "prepared", "in_flight", "response_rejected"],
        )
        self.assertEqual(receipts[-1]["failure_code"], "relevance.invocation.focus_archived")
        self.assertIsNotNone(receipts[-1]["nonce_consumed_at"])
        self.assertEqual(self.query_alerts(), before)

    def test_unconfirmed_child_during_archive_keeps_the_incident(self):
        from branespace.app.services.relevance.runtime.context import (
            _RelevanceQueryCompletionEvidence,
        )

        self.prepare_index()
        self.authorize_query()
        with (
            self.archive_during_page_read(),
            patch.object(
                _RelevanceQueryCompletionEvidence,
                "_local_work_settled",
                new_callable=PropertyMock,
                return_value=False,
            ),
        ):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        receipt = self.query_facts()[-1].payload["record"]
        self.assertEqual(receipt["state"], "outcome_unknown")
        self.assertEqual(
            receipt["failure_code"], "relevance.invocation.local_completion_unconfirmed"
        )
        reconcile_existing_query_failures(storage_provider=self.storage)
        with self.storage.session(readonly=True) as session:
            self.assertIsNotNone(
                session.operational_failures.get_active(
                    "relevance-query:" + receipt["operation_id"]
                )
            )

    def test_an_archive_signal_from_another_lookup_cannot_prove_completion(self):
        from branespace.app.services.relevance.sources.query_access import _ArchivedFocusRead

        self.prepare_index()
        self.authorize_query()
        with patch.object(
            RelevanceQuerySourceAccess,
            "read_feedback_page",
            side_effect=_ArchivedFocusRead(object()),
        ):
            self.assertEqual(self.query().status_code, 503)
        receipt = self.query_facts()[-1].payload["record"]
        self.assertEqual(receipt["state"], "outcome_unknown")
        self.assertEqual(
            receipt["failure_code"], "relevance.invocation.local_completion_unconfirmed"
        )

    @contextmanager
    def archive_during_embedding(self, *, legacy=False):
        from branespace.app.services.models.embedding import invocation_events
        from branespace.app.services.relevance.runtime.context import RelevanceQueryProviderContext

        feedback = RelevanceQueryProviderContext.read_feedback_page
        record_terminal = invocation_events.record_model_embedding_terminal_event

        def embed_then_read(context, **page):
            # This fixture indexes conversations and usually reuses the focus vector.
            # A cross-source lookup can need an actual embedding before reading feedback.
            context.embed_focus_page()
            return feedback(context, **page)

        def archive_before_terminal(**kwargs):
            sources.SelectedSourcesContract.mutate(self, self.focus, "archive")
            return record_terminal(**kwargs)

        read = RelevanceQuerySourceAccess.read_feedback_page

        def page_read(source, **kwargs):
            if legacy:
                source._archive_stop = None
            return read(source, **kwargs)

        with (
            patch.object(RelevanceQueryProviderContext, "read_feedback_page", embed_then_read),
            patch.object(
                invocation_events, "record_model_embedding_terminal_event", archive_before_terminal
            ),
            patch.object(RelevanceQuerySourceAccess, "read_feedback_page", page_read),
        ):
            yield

    def test_archiving_during_a_successful_embedding_withholds_the_lookup_quietly(self):
        self.check_archive_after_dispatch(self.archive_during_embedding())

    def legacy_archive_incident(self):
        self.prepare_index()
        self.authorize_query()
        with (
            self.archive_during_embedding(legacy=True),
            self.assertLogs("branespace", level="WARNING"),
        ):
            self.assertEqual(self.query().status_code, 503)
        receipts = self.query_facts()
        record = receipts[-1].payload["record"]
        self.assertEqual(record["state"], "outcome_unknown")
        key = "relevance-query:" + record["operation_id"]
        with self.storage.session(readonly=True) as session:
            original = session.operational_failures.get_active(key)
            self.assertIsNotNone(original)
        return receipts, original

    def test_startup_resolves_only_the_archived_availability_and_retains_the_old_receipt(self):
        receipts, original = self.legacy_archive_incident()
        reconcile_existing_query_failures(storage_provider=self.storage)
        reconcile_existing_query_failures(storage_provider=self.storage)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNone(session.operational_failures.get_active(original.problem_key))
            self.assertEqual(
                session.operational_failures.get(original.failure_id).observation,
                original.observation,
            )
            history = session.operational_failures.history(original.failure_id)
            self.assertEqual(len(history), 2)
            resolved = history[-1]
            self.assertTrue(resolved.event_type.endswith(".resolved"))
            archive, terminal = [
                session.events.get_event(e["target_id"]) for e in resolved.payload["evidence"]
            ]
            self.assertEqual(
                (archive.event_type, archive.payload["session_id"]),
                ("kernel.conversation.session.archived", self.focus),
            )
            self.assertEqual(terminal.id, receipts[-1].id)
        self.assertEqual(self.query_facts(), receipts)

    def test_legacy_archive_with_a_missing_embedding_receipt_keeps_the_warning(self):
        from branespace.kernel.domain.models.model_embedding_invocations import (
            MODEL_EMBEDDING_COMPLETED_EVENT_TYPE,
        )

        receipts, original = self.legacy_archive_incident()
        with self.storage.session(readonly=True) as session:
            event_store = type(session.events)
        read = event_store.read_event_windows

        def without_embedding_completion(store, windows):
            return tuple(
                tuple(
                    event
                    for event in events
                    if event.event_type != MODEL_EMBEDDING_COMPLETED_EVENT_TYPE
                )
                for events in read(store, windows)
            )

        with patch.object(event_store, "read_event_windows", without_embedding_completion):
            reconcile_existing_query_failures(storage_provider=self.storage)
        with self.storage.session(readonly=True) as session:
            self.assertEqual(
                session.operational_failures.get_active(original.problem_key), original
            )
        self.assertEqual(self.query_facts(), receipts)

    def test_archiving_after_a_provider_failure_leaves_its_warning_active(self):
        self.prepare_index()
        self.authorize_query()
        with (
            patch.object(
                RelevanceQuerySourceAccess, "read_feedback_page", side_effect=RuntimeError
            ),
            self.assertLogs("branespace", level="WARNING"),
        ):
            self.assertEqual(self.query().status_code, 503)
        record = self.query_facts()[-1].payload["record"]
        sources.SelectedSourcesContract.mutate(self, self.focus, "archive")
        reconcile_existing_query_failures(storage_provider=self.storage)
        with self.storage.session(readonly=True) as session:
            issue = session.operational_failures.get_active(
                "relevance-query:" + record["operation_id"]
            )
            self.assertIsNotNone(issue)
            self.assertTrue(issue.active)

    def test_active_focus_change_can_still_refresh_an_undispatched_lookup(self):
        self.prepare_index()
        self.authorize_query()
        check = RelevanceQueryValidation.check
        service = self.composition.query_service
        changed = False

        def change_before_dispatch(validator, request, route, response=None):
            nonlocal changed
            if not changed:
                self.message(self.focus, text="A new message in the active conversation")
                changed = True
            return check(validator, request, route, response)

        with (
            patch.object(RelevanceQueryValidation, "check", change_before_dispatch),
            patch.object(service, "_query_once", wraps=service._query_once) as attempts,
        ):
            self.query()
        self.assertEqual(attempts.call_count, 2)
        receipts = [event.payload["record"] for event in self.query_facts()]
        first = next(record for record in receipts if record["state"] == "failed")
        self.assertEqual(first["failure_code"], "relevance.invocation.source_no_longer_current")
        self.assertIsNone(first["nonce_consumed_at"])

    def test_large_source_catalog_reuses_parsing_during_real_retrieval(self):
        self.prepare_index()
        for index in range(65):
            data = valid_manifest_data()
            data["id"] = f"example.inert{index:02}"
            data["migrations"] = []
            directory = self.catalog / data["id"]
            directory.mkdir()
            (directory / "plugin.json").write_text(json.dumps(data))
        self.authorize_query()
        warm = self.query()
        self.assertEqual(warm.status_code, 200, warm.text)
        self.assertIn(self.target, warm.text)
        with patch.object(
            manifest_io, "validate_plugin_manifest", wraps=manifest_io.validate_plugin_manifest
        ) as validate:
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.target, response.text)
        self.assertEqual(validate.call_count, 0)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def reject_after_provider_response(self, intervene):
        owner = self.composition.query_service
        response_is_current = owner._response_is_current
        observations = []

        def change_before_release(*args, **values):
            observations.append(values["response"])
            self.assertTrue(values["response"].payload["claims"])
            if len(observations) == 1:
                intervene()
            return response_is_current(*args, **values)

        with patch.object(owner, "_response_is_current", change_before_release):
            result = self.query()
        self.assertTrue(observations)
        self.assertEqual(result.status_code, 503, result.text)
        self.assertNotIn(self.target, result.text)
        self.assertNotIn("results", result.json())
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        self.assertNotEqual(self.query_facts()[-1].payload["record"]["state"], "succeeded")

    def test_maintenance_revocation_after_provider_response_withholds_results(self):
        self.prepare_index()
        self.authorize_query()
        self.reject_after_provider_response(lambda: self.revoke(self.maintenance_authorization))

    def test_corpus_commit_after_provider_response_withholds_results_without_indexing(self):
        self.prepare_index()
        self.authorize_query()
        service = self.composition.maintenance_runtime.service
        original = service.read_recovery_record(self.inspect_index(self.client)["job_id"])
        self.reject_after_provider_response(
            lambda: self.message(
                self.target_conversation, text="Synthetic newly committed material"
            )
        )
        self.assertEqual(service.read_recovery_record(original.job_id), original)

    def test_fresh_promotion_rejects_retained_generation_and_new_query_uses_replacement(self):
        self.prepare_index()
        self.authorize_query()
        owner = self.composition.query_service
        lane_is_current = owner._lane_is_current
        retained = []

        def capture_lane(*args, **values):
            if values["host_projection"] is not None:
                retained.append((args, values))
            return lane_is_current(*args, **values)

        with patch.object(owner, "_lane_is_current", capture_lane):
            result = self.query()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertTrue(retained)
        prior = self.inspect_index(self.client)
        response = self.confirm_reindex(self.client, prior)
        self.assertEqual(response.status_code, 200, response.text)
        self.finish(
            self.composition.maintenance_runtime.service, self.maintenance_authorization, calls=2
        )
        args, values = retained[-1]
        self.assertFalse(lane_is_current(*args, **values))
        self.authorize_query()
        result = self.query()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn(self.target, result.text)
        self.assertNotEqual(self.inspect_index(self.client)["job_id"], prior["job_id"])
        self.assertEqual(self.call_log.read_text().splitlines(), ["called", "called"])

    def test_foreign_projection_history_denies_before_query_custody(self):
        self.prepare_index()
        self.authorize_query()
        before = self.query_facts()
        selected = self.composition.query_service._projection_storage
        foreign_history = str(uuid4())
        foreign = replace(
            selected.history,
            history_id=foreign_history,
            identity=replace(selected.history.identity, history_id=foreign_history),
        )
        with patch.object(selected, "_history", foreign):
            result = self.query()
        self.assertEqual(result.status_code, 503, result.text)
        self.assertEqual(self.query_facts(), before)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_query_owner_restart_retains_index_and_old_terminal_receipt(self):
        self.prepare_index()
        self.authorize_query()
        self.assertEqual(self.query().status_code, 200)
        before = self.query_facts()
        self.composition.query_service._settlement_recovery.stop()
        self.composition = planner.create_production_relevance_composition(
            app_home=self.home, plugin_source_roots=(self.catalog,), mounted_runtime=self.mounted
        )
        self.addCleanup(self.composition.query_service._settlement_recovery.stop)
        self.bind_client()
        result = self.query()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn(self.target, result.text)
        self.assertEqual(self.query_facts()[: len(before)], before)
        self.assertNotEqual(
            self.query_facts()[-1].payload["record"]["operation_id"],
            before[-1].payload["record"]["operation_id"],
        )
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_compatible_model_upgrade_queries_retained_vectors_without_embedding(self):
        self.prepare_index()
        self.upgrade_model()
        self.authorize_current()
        self.bind_client()
        self.authorize_query()
        result = self.query()
        self.assertEqual(result.status_code, 200, result.text)
        self.assertIn(self.target, result.text)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_selected_query_view_is_readonly_scoped_and_excludes_model_dispatch(self):
        from branespace.app.services.governance.connection_context import (
            RuntimeConnectionResolutionError,
        )
        from branespace.app.services.relevance.persistence.provider_query import (
            SelectedProjectionQueryController,
        )
        from branespace.app.services.relevance.runtime.context import (
            _seal_relevance_provider_execution_context,
        )
        from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
            ProjectionStorageUnavailable,
        )

        self.prepare_index()
        self.authorize_query()
        observed, model_calls, contexts = [], [], []
        original = SelectedProjectionQueryController.with_snapshot

        def inspect(controller, work):
            if observed:
                return original(controller, work)
            with (
                ThreadPoolExecutor(max_workers=1) as workers,
                self.assertRaises(ProjectionStorageUnavailable),
            ):
                workers.submit(original, controller, lambda view: view.generation()).result(
                    timeout=5
                )
            context = _seal_relevance_provider_execution_context(
                operation_binding_context=controller._operation,
                projection_storage=controller,
                vector_space=controller._space,
                embed_query=lambda: model_calls.append(True),
                operation_authority_guard=lambda: True,
            )
            contexts.append(context)

            def check(view):
                observed.append(view)
                for name in (
                    "execute",
                    "fetch_one",
                    "connection",
                    "transaction",
                    "publish_vectors",
                ):
                    self.assertFalse(hasattr(view, name), name)
                with self.assertRaises(RuntimeConnectionResolutionError):
                    context.embed_query()
                return work(view)

            result = original(controller, check)
            with self.assertRaises(ProjectionStorageUnavailable):
                observed[0].generation()
            return result

        with patch.object(SelectedProjectionQueryController, "with_snapshot", inspect):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.target, response.text)
        self.assertEqual(model_calls, [])
        with self.assertRaises(RuntimeConnectionResolutionError):
            contexts[0].embed_query()
        self.assertEqual(model_calls, [])

    def test_native_query_of_exact_generation_cannot_fall_back_or_release_partial_results(self):
        from branespace.app.services.relevance.persistence.provider_query import (
            SelectedProjectionQueryController,
        )
        from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
            ProjectionStorageUnavailable,
        )

        self.prepare_index()
        self.authorize_query()
        original = SelectedProjectionQueryController.with_snapshot
        attempts = []

        def invalid(controller, work):
            def read(view):
                (vector, *_) = view.vectors()
                attempts.append(True)
                with self.assertRaises(ValueError):
                    view.native_candidates(query_f32le=vector.vector_f32le)
                # Catching unsupported native nomination cannot release another
                # result or turn this descriptor into a full-scan fallback.
                with self.assertRaises(ProjectionStorageUnavailable):
                    view.vector_count()
                return "must not be released"

            return original(controller, read)

        with patch.object(SelectedProjectionQueryController, "with_snapshot", invalid):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(attempts, [True])
        self.assertNotIn("results", response.json())
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_caught_invalid_vector_read_cannot_release_a_query_snapshot(self):
        from branespace.app.services.relevance.persistence.provider_query import (
            SelectedProjectionQueryController,
        )

        self.prepare_index()
        self.authorize_query()
        original = SelectedProjectionQueryController.with_snapshot
        attempts = []

        def invalid(controller, work):
            def read(view):
                attempts.append(True)
                with self.assertRaises(ValueError):
                    view.vectors(after_message_id="not-a-message-id")
                return work(view)

            return original(controller, read)

        with patch.object(SelectedProjectionQueryController, "with_snapshot", invalid):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(attempts, [True])
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_oversized_exact_query_rejects_before_loading_vectors(self):
        self.prepare_index()
        self.authorize_query()
        with self.storage.session(readonly=True) as session:
            store_type = type(session.message_vectors)
        with (
            patch.object(store_type, "count", return_value=4097),
            patch.object(
                store_type, "read_page", side_effect=AssertionError("Unbounded vector read")
            ) as reads,
        ):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        reads.assert_not_called()
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_composed_read_rejects_unconfirmed_cleanup_and_owner_substitution(self):
        from types import SimpleNamespace

        from branespace.app.services.relevance.persistence.operations import query_storage_read
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        self.prepare()
        query_owner = self.composition.query_service
        projection_owner = query_owner._projection_storage
        provider = query_owner._storage_provider
        original = type(provider).phase_session
        released = []

        @contextmanager
        def unconfirmed(selected, **kwargs):
            with original(selected, **kwargs) as phase:
                yield phase
            phase._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
            released.append(phase)

        for name, read, owner, field in (
            ("route", lambda: query_storage_read(query_owner), query_owner, "_storage_provider"),
            ("projection", projection_owner.read, projection_owner, "_provider"),
        ):
            with self.subTest(owner=name):
                with (
                    patch.object(type(provider), "phase_session", unconfirmed),
                    self.assertRaises(CoreStorageUnavailable),
                    read(),
                ):
                    pass
                before = getattr(owner, field)
                try:
                    with self.assertRaises(CoreStorageUnavailable), read():
                        setattr(owner, field, object())
                finally:
                    setattr(owner, field, before)
                # Neither failure silently changes the retained provider.
                with read() as current:
                    self.assertEqual(current.source.history, query_owner._storage_history)
        self.assertEqual(len(released), 2)

    def test_supplied_projection_open_override_keeps_its_original_query_boundary(self):
        self.prepare_index()
        self.authorize_query()
        resolver = self.composition.query_service._resolve_host_local_execution_binding.__self__
        owner = resolver._storage
        original = owner.open
        reads = []

        @contextmanager
        def supplied_open(*, readonly=False):
            reads.append(readonly)
            with original(readonly=readonly) as storage:
                yield storage

        with patch.object(owner, "open", supplied_open):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.target, response.text)
        self.assertTrue(reads)
        self.assertTrue(all(reads))


class SQLiteSelectedRetrievalTests(SelectedRetrievalContract, unittest.TestCase):
    setUp = reindex.SQLiteSelectedReindexTests.setUp


class PostgreSQLSelectedRetrievalTests(SelectedRetrievalContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)


@unittest.skipUnless(MYSQL_AVAILABLE, MYSQL_REQUIRED)
class MySQLSelectedRetrievalTests(SelectedRetrievalContract, unittest.TestCase):
    setUp = worker.MySQLSelectedWorkerTests.setUp


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleSelectedRetrievalTests(SelectedRetrievalContract, unittest.TestCase):
    setUp = worker.OracleSelectedWorkerTests.setUp


@unittest.skipUnless(SQLSERVER_AVAILABLE, SQLSERVER_REQUIRED)
class SQLServerSelectedRetrievalTests(SelectedRetrievalContract, unittest.TestCase):
    setUp = worker.SQLServerSelectedWorkerTests.setUp


@unittest.skipUnless(ORACLE_AVAILABLE, ORACLE_REQUIRED)
class OracleNativeSelectedRetrievalTests(unittest.TestCase):
    """Actual source activation, grants, worker, native DDL and HTTP retrieval."""

    arrange = SelectedRetrievalContract.arrange
    message = SelectedRetrievalContract.message
    route = SelectedRetrievalContract.route
    authorize = SelectedRetrievalContract.authorize
    finish = SelectedRetrievalContract.finish
    conversation = SelectedRetrievalContract.conversation
    prepare_index = SelectedRetrievalContract.prepare_index
    bind_client = SelectedRetrievalContract.bind_client
    authorize_query = SelectedRetrievalContract.authorize_query
    query = SelectedRetrievalContract.query
    query_facts = SelectedRetrievalContract.query_facts

    def setUp(self):
        worker.OracleSelectedWorkerTests.setUp(self)
        from branespace.data_layer.oracle.models.native_vector_provisioning import (
            OracleNativeVectorLayoutProvisioner,
        )
        from branespace.kernel.domain.substrate.storage import CoreStorageRevision

        revision = CoreStorageRevision(
            self.initialization_identity, 1, "2" * 64, self.initialization_identity.bootstrap_digest
        )
        self.provisioner = OracleNativeVectorLayoutProvisioner(self.owner, self.runtime, revision)

    def prepare(self):
        planner.SelectedPlannerContract.prepare(self, native_vector_layouts=self.provisioner)

    def reconcile_after_lost_ddl_acknowledgement(self, kind):
        from branespace.data_layer.oracle.models import native_vector_provisioning as native

        self.prepare()
        authorization = self.authorize()
        service = self.composition.maintenance_runtime.service
        self.assertEqual(service.reconcile().created, 1)
        execute = native.execute
        entered = []

        def lose_reply(connection, statement, *args, **kwargs):
            result = execute(connection, statement, *args, **kwargs)
            prefix = 'CREATE TABLE "BNV_' if kind == "table" else "CREATE VECTOR INDEX "
            if statement.startswith(prefix):
                entered.append(kind)
                raise RuntimeError("Synthetic lost DDL acknowledgement")
            return result

        with patch.object(native, "execute", lose_reply):
            for _ in range(6):
                outcome = service.run_once()
                if entered:
                    break
            else:
                self.fail("native DDL was not reached")
        self.assertEqual(entered, [kind])
        self.assertEqual(str(outcome.state), "retry", outcome)
        if kind == "table":
            self.assertFalse(self.call_log.exists())
        else:
            self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            current = session.relevance_projections.get(outcome.job_id)
            self.assertIsNone(current.inflight_operation)
        repeated = []

        def observe(connection, statement, *args, **kwargs):
            if statement.startswith('CREATE TABLE "BNV_') or statement.startswith(
                "CREATE VECTOR INDEX "
            ):
                repeated.append(statement.split()[1])
            return execute(connection, statement, *args, **kwargs)

        with patch.object(native, "execute", observe):
            self.finish(service, authorization)
        self.assertNotIn("TABLE" if kind == "table" else "VECTOR", repeated)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_lost_layout_reply_reconciles_without_duplicate_ddl_or_embedding(self):
        self.reconcile_after_lost_ddl_acknowledgement("table")

    def test_lost_index_reply_reconciles_without_repeating_embedding(self):
        self.reconcile_after_lost_ddl_acknowledgement("index")

    def test_incremental_generation_seeds_native_vectors_and_promotes_replacement(self):
        self.prepare_index()
        self.authorize_query()
        response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        service = self.composition.maintenance_runtime.service
        route = self.maintenance_authorization.source_coordinate.maintenance_route_digest(
            self.maintenance_authorization.sealed_route
        )
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            prior = session.relevance_projections.get_promoted_for_route(route)
        new_message, _ = self.message(
            self.target_conversation, text="Synthetic new related material"
        )
        result = service.reconcile()
        self.assertEqual(result.created, 1, result)
        self.finish(service, self.maintenance_authorization, calls=2)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            current = session.relevance_projections.get_promoted_for_route(route)
            self.assertNotEqual(current.job_id, prior.job_id)
            self.assertEqual(current.base_generation.job_id, prior.job_id)
            self.assertEqual(session.message_vectors.count(job_id=current.job_id), 3)
        self.authorize_query()
        response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(new_message, response.text)
        self.assertEqual(self.call_log.read_text().splitlines(), ["called", "called"])

    def test_published_generation_remains_queryable_during_native_rebuild_preparation(self):
        self.prepare_index()
        self.authorize_query()
        before = reindex.SelectedReindexContract.inspect(self, self.client)
        response = reindex.SelectedReindexContract.confirm(self, self.client, before)
        self.assertEqual(response.status_code, 200, response.text)
        prepare_layout = self.provisioner.prepare_message_layout
        observed = []

        def prepare_and_query(request):
            receipt = prepare_layout(request)
            response = self.query()
            observed.append(response.status_code)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn(self.target, response.text)
            with self.storage.session(readonly=True) as session, session.read_snapshot():
                route = self.maintenance_authorization.source_coordinate.maintenance_route_digest(
                    self.maintenance_authorization.sealed_route
                )
                old = session.relevance_projections.get_promoted_for_route(route)
                self.assertEqual(old.job_id, before["job_id"])
                self.assertNotEqual(old.job_id, request.job_id)
            return receipt

        with patch.object(self.provisioner, "prepare_message_layout", prepare_and_query):
            self.finish(
                self.composition.maintenance_runtime.service,
                self.maintenance_authorization,
                calls=2,
            )
        self.assertEqual(observed, [200])
        after = reindex.SelectedReindexContract.inspect(self, self.client)
        self.assertNotEqual(after["job_id"], before["job_id"])

    def test_missing_promoted_index_does_not_trigger_ddl_embedding_or_exact_fallback(self):
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import execute
        from branespace.data_layer.oracle.models.native_vector_indexes import index_name

        self.prepare_index()
        self.authorize_query()
        warm = self.query()
        self.assertEqual(warm.status_code, 200, warm.text)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            parent = session.relevance_projections.get_promoted_for_route(
                self.maintenance_authorization.source_coordinate.maintenance_route_digest(
                    self.maintenance_authorization.sealed_route
                )
            )
        with open_connection(self.owner) as connection:
            execute(connection, f'DROP INDEX "{index_name(parent.job_id)}"')
        with (
            patch.object(
                self.provisioner, "prepare_message_layout", side_effect=AssertionError("DDL")
            ),
            patch.object(
                self.provisioner, "build_message_index", side_effect=AssertionError("DDL")
            ),
        ):
            response = self.query()
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("results", response.json())
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_revocation_after_warm_lexical_cache_hit_withholds_results(self):
        from branespace.app.services.relevance.persistence.provider_query import (
            SelectedProjectionQueryController,
        )

        self.prepare_index()
        self.authorize_query()
        initial = self.query()
        self.assertEqual(initial.status_code, 200, initial.text)
        original = SelectedProjectionQueryController.with_snapshot
        hits = []

        def read(controller, work):
            result = original(controller, work)
            if (
                work.__module__.endswith(".native_lexical")
                and "partition" in work.__code__.co_freevars
            ):
                hits.append(result[-1] is not None)
                SelectedRetrievalContract.revoke(self, self.maintenance_authorization)
            return result

        with patch.object(SelectedProjectionQueryController, "with_snapshot", read):
            response = self.query()
        self.assertEqual(hits, [True], "query did not reach a warm lexical cache")
        self.assertEqual(response.status_code, 503, response.text)
        self.assertNotIn("results", response.json())
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_native_queries_reuse_lexical_snapshot_without_whole_corpus_vector_reads(self):
        self.prepare_index()
        self.authorize_query()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            store_type = type(session.message_vectors)
        reads = []
        lexical_page = store_type.read_lexical_page

        def observe(store, **kwargs):
            reads.append(kwargs)
            return lexical_page(store, **kwargs)

        with (
            patch.object(store_type, "read_page", side_effect=AssertionError("whole vector scan")),
            patch.object(store_type, "read_lexical_page", observe),
        ):
            first = self.query()
            self.assertEqual(first.status_code, 200, first.text)
            self.assertIn(self.target, first.text)
            cold_reads = len(reads)
            self.assertGreater(cold_reads, 0)
            second = self.query()
            self.assertEqual(second.status_code, 200, second.text)
            self.assertIn(self.target, second.text)
            self.assertEqual(len(reads), cold_reads, "unchanged generation reread lexical corpus")
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])

    def test_configured_model_automatically_prepares_publishes_and_queries_native_index(self):
        self.prepare_index()
        self.authorize_query()
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            route = self.maintenance_authorization.source_coordinate.maintenance_route_digest(
                self.maintenance_authorization.sealed_route
            )
            parent = session.relevance_projections.get_promoted_for_route(route)
            self.assertEqual(
                parent.ranking_descriptor.index_kind_id, "oracle.hnsw.float32.cosine.v1"
            )
            self.assertEqual(
                parent.ranking_descriptor.algorithm_id,
                "relevance.local_vector.hybrid_native_hnsw.v1",
            )
            self.assertEqual(session.message_vectors.count(job_id=parent.job_id), 2)
            store_type = type(session.message_vectors)
        calls = []
        native_search = store_type.search_native

        def observe(store, request):
            calls.append(request)
            return native_search(store, request)

        with patch.object(store_type, "search_native", observe):
            response = self.query()
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn(self.target, response.text)
        self.assertTrue(calls, "HTTP relevance did not use native nomination")
        self.assertTrue(all(item.generation.job_id == parent.job_id for item in calls))
        self.assertEqual(self.call_log.read_text().splitlines(), ["called"])
        from branespace.data_layer.oracle.database.connection import open_connection
        from branespace.data_layer.oracle.database.statements import rows
        from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges

        with open_connection(self.owner) as connection:
            steps = rows(
                connection,
                "SELECT step,completion_event_id FROM relevance_native_vector_steps WHERE job_id=:job",
                {"job": parent.job_id},
            )
        self.assertEqual({item["step"] for item in steps}, {"table", "grant", "index"})
        self.assertTrue(all(item["completion_event_id"] for item in steps))
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            require_runtime_privileges(session._connection, self.runtime)
