"""Query outcomes when the focus conversation is changed or archived."""

from contextlib import contextmanager
from unittest.mock import PropertyMock, patch

from branespace.app.services.operational_failures.query import reconcile_existing_query_failures
from branespace.app.services.relevance.query.response_validation import RelevanceQueryValidation
from branespace.app.services.relevance.sources.query_access import RelevanceQuerySourceAccess
from branespace.kernel.domain.substrate.notifications import PUBLISHED
from branespace.kernel.domain.substrate.operational_failures import OPERATIONAL_FAILURE_EVENT_TYPES
from tests.integration.relevance.custody import test_selected_sources as sources


class ArchivedFocusQueryContract:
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
