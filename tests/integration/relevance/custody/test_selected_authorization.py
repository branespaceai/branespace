"""Grant/revoke through the production composition and authenticated HTTP surface."""

import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.relevance_federation.composition import (
    AppRelevanceFederationEndpoint,
)
from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
from branespace.app.services.extensions.management.update_setup.contracts import item
from branespace.app.services.extensions.management.update_setup.permission_relevance import (
    RelevancePermissions,
)
from branespace.app.services.relevance.persistence import authorization as persistence
from branespace.app.services.relevance.query.authorization import (
    RelevanceAuthorizationCeremonyConflict,
)
from branespace.app.services.relevance.runtime.production import (
    create_production_relevance_composition,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
    SCOPED_PERMISSION_REVOKED_EVENT_TYPE,
    ScopedPermissionGrant,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
)
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.relevance.custody import test_selected_catalog as catalog
from tests.integration.relevance.federation.test_http import (
    AUTHORIZATION,
    AUTHORIZATIONS_PATH,
    GRANT_PATH,
    REVOKE_PATH,
    _route_app,
)
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture


class SelectedAuthorizationContract:
    arrange = catalog.SelectedCatalogContract.arrange
    conversation = catalog.SelectedCatalogContract.conversation
    message = catalog.SelectedCatalogContract.message
    prepare = catalog.SelectedCatalogContract.prepare
    new_owner = catalog.SelectedCatalogContract.new_owner
    events = catalog.SelectedCatalogContract.events

    def prepare_authorization(self):
        self.prepare()
        self.lifecycle_arguments = self.arguments
        composition = create_production_relevance_composition(
            app_home=self.home, plugin_source_roots=(self.root,), mounted_runtime=self.mounted
        )
        self.owner = composition.query_service
        self.ceremony = composition.authorization_ceremony
        self.addCleanup(self.owner._settlement_recovery.stop)
        endpoint = AppRelevanceFederationEndpoint(
            query_service=self.owner, authorization_ceremony=self.ceremony
        )
        self.client = self.enterContext(TestClient(_route_app(endpoint)))
        response = self.client.get(
            AUTHORIZATIONS_PATH,
            headers=AUTHORIZATION,
            params={"focus_session_id": self.focus},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.arguments = {
            "focus_session_id": self.focus,
            "source_plugin_id": catalog.MESSAGE_SOURCE_PLUGIN_ID,
            "authority_scope_digest": response.json()["routes"][0]["authority_scope_digest"],
        }

    def request(self, *, active, **overrides):
        return self.client.post(
            GRANT_PATH if active else REVOKE_PATH,
            headers=AUTHORIZATION,
            json={
                **self.arguments,
                "authorize_exact_scope" if active else "revoke_exact_scope": True,
                **overrides,
            },
        )

    def test_actual_production_http_grant_and_revoke_are_idempotent_on_selected_storage(self):
        self.prepare_authorization()
        for active, state in ((True, "authorized"), (False, "permission_needed")):
            first = self.request(active=active)
            self.assertEqual(first.status_code, 200, first.text)
            self.assertEqual(first.json()["routes"][0]["state"], state)
            before = self.events()
            repeated = self.request(active=active)
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(repeated.json()["routes"][0]["state"], state)
            self.assertEqual(self.events(), before)
        self.assertEqual(self.count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 1)
        self.assertEqual(self.count(SCOPED_PERMISSION_REVOKED_EVENT_TYPE), 1)

    def count(self, event_type):
        return sum(kind == event_type for _, kind in self.events())

    def test_combined_review_adapter_grants_real_query_scope_without_query_dispatch(self):
        self.prepare_authorization()
        adapter = RelevancePermissions(None, self.ceremony)
        target = item(
            "conversation_relevance",
            self.arguments["source_plugin_id"],
            "Related conversation items",
            "permissions",
            (self.arguments["source_plugin_id"],),
            source_plugin_id=self.arguments["source_plugin_id"],
            focus_session_id=self.focus,
        )
        observed = adapter.observe(target, {}, {}, actionable=True)
        grant = next(iter(observed.states))
        self.assertEqual(observed.states[grant], (None, None))
        self.assertEqual(
            observed.requirements[0]["capability_name"], RELEVANCE_QUERY_CAPABILITY_NAME
        )
        before = self.events()
        proof = adapter.authorize(
            observed, "query-adapter-test", {}, require_review_current=lambda **_: None
        )
        record, revision = self.ceremony.read_grant_state(grant)
        self.assertEqual(proof, {grant: ("active", revision)})
        self.assertEqual(record.to_grant(), grant)
        # The production fixture's provider handler raises on any dispatch.
        self.assertEqual(
            tuple(kind for _, kind in self.events()[len(before) :]),
            (SCOPED_PERMISSION_GRANTED_EVENT_TYPE,),
        )

    def test_review_custody_rejection_rolls_back_before_and_after_grant_write(self):
        self.prepare_authorization()
        before = self.events()
        for fail_at in (1, 2):
            with self.subTest(check=fail_at):
                checks = []

                def require_current(fail_at=fail_at, checks=checks, *, storage_session):
                    checks.append(True)
                    if len(checks) == fail_at:
                        raise RelevanceAuthorizationCeremonyConflict("Review expired.")

                with self.assertRaises(RelevanceAuthorizationCeremonyConflict):
                    self.ceremony.grant(
                        **self.arguments,
                        focus_turn_id=None,
                        caller_coordinate="local-node:test",
                        authorize_exact_scope=True,
                        expected_grant_state=(None, None),
                        return_grant_state=True,
                        require_review_current=require_current,
                    )
                self.assertEqual(len(checks), fail_at)
                self.assertEqual(self.events(), before)

    def test_returned_writer_proof_does_not_adopt_a_postcommit_regrant(self):
        self.prepare_authorization()
        context = dict(
            focus_session_id=self.focus,
            focus_turn_id=None,
            caller_coordinate="local-node:test",
        )
        scope = self.ceremony.inspect(**context).routes[0].authority_scope
        original = self.ceremony._require_postcondition

        def regrant_after_writer(**values):
            persistence.change_query_authority(self.owner, scope, False)
            persistence.change_query_authority(self.owner, scope, True)
            return original(**values)

        with patch.object(self.ceremony, "_require_postcondition", regrant_after_writer):
            after, applied_state = self.ceremony.grant(
                **context,
                source_plugin_id=self.arguments["source_plugin_id"],
                authority_scope_digest=scope.digest,
                authorize_exact_scope=True,
                expected_grant_state=(None, None),
                return_grant_state=True,
            )
        current = self.ceremony.read_grant_state(applied_state[0].to_grant())
        self.assertEqual(after.routes[0].state.value, "authorized")
        self.assertLess(applied_state[1], current[1])
        self.assertNotEqual(applied_state, current)

    def test_reviewed_occurrence_is_checked_under_writer_after_inspection(self):
        self.prepare_authorization()
        context = dict(
            focus_session_id=self.focus,
            focus_turn_id=None,
            caller_coordinate="local-node:test",
        )
        scope = self.ceremony.inspect(**context).routes[0].authority_scope
        grant = ScopedPermissionGrant(
            caller_plugin_id=scope.payload["caller"]["plugin_id"],
            capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
            risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
            authority_scope_schema_id=scope.schema_id,
            authority_scope_digest=scope.digest,
        )
        reviewed = self.ceremony.read_grant_state(grant)
        self.assertEqual(reviewed, (None, None))
        original = self.ceremony._apply_change

        def revoke_before_writer(selected_scope, active, **guards):
            original(selected_scope, True)
            original(selected_scope, False)
            original(selected_scope, active, **guards)

        arguments = dict(
            **context,
            source_plugin_id=self.arguments["source_plugin_id"],
            authority_scope_digest=scope.digest,
            authorize_exact_scope=True,
        )
        with (
            patch.object(self.ceremony, "_apply_change", revoke_before_writer),
            self.assertRaises(RelevanceAuthorizationCeremonyConflict),
        ):
            self.ceremony.grant(**arguments, expected_grant_state=reviewed)
        self.assertEqual(self.count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 1)
        self.assertEqual(self.count(SCOPED_PERMISSION_REVOKED_EVENT_TYPE), 1)
        revoked = self.ceremony.read_grant_state(grant)
        self.ceremony.grant(**arguments, expected_grant_state=revoked)
        active = self.ceremony.read_grant_state(grant)
        before = self.events()
        self.ceremony.grant(**arguments, expected_grant_state=active)
        self.assertEqual(self.events(), before)

    def test_unconfirmed_unauthorized_or_changed_scope_cannot_mutate(self):
        self.prepare_authorization()
        before = self.events()
        response = self.client.post(
            GRANT_PATH, json={**self.arguments, "authorize_exact_scope": True}
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.request(active=True, authorize_exact_scope=False).status_code, 422)
        self.assertEqual(
            self.request(active=True, authority_scope_digest="sha256:" + "f" * 64).status_code,
            409,
        )
        self.assertEqual(self.events(), before)

    def test_disable_after_inspection_rejects_under_writer_without_a_grant(self):
        self.prepare_authorization()
        original = self.ceremony._apply_change

        def disable_before_writer(scope, active):
            disable_plugin(**self.lifecycle_arguments)
            original(scope, active)

        with patch.object(self.ceremony, "_apply_change", disable_before_writer):
            response = self.request(active=True)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 0)

    def test_lost_commit_ack_is_unavailable_without_automatic_mutation_retry(self):
        self.prepare_authorization()
        original = persistence.query_storage
        entries = []

        @contextmanager
        def lost_ack(*args, **kwargs):
            entries.append(True)
            with original(*args, **kwargs) as storage:
                yield storage
            raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        for active, event_type in (
            (True, SCOPED_PERMISSION_GRANTED_EVENT_TYPE),
            (False, SCOPED_PERMISSION_REVOKED_EVENT_TYPE),
        ):
            with patch.object(persistence, "query_storage", lost_ack):
                response = self.request(active=active)
            self.assertEqual(response.status_code, 503, response.text)
            self.assertNotIn("synthetic", response.text)
            self.assertEqual(self.count(event_type), 1)
            retry = self.request(active=active)
            self.assertEqual(retry.status_code, 200, retry.text)
            self.assertEqual(self.count(event_type), 1)
        self.assertEqual(len(entries), 2)

    def test_failure_after_mutation_rolls_back_projection_and_event_together(self):
        self.prepare_authorization()
        method = persistence.ScopedPermissionGrantService.grant_in_current_transaction
        before = self.events()

        def fail_after_grant(service, **kwargs):
            method(service, **kwargs)
            raise RuntimeError("synthetic post-grant failure")

        with patch.object(
            persistence.ScopedPermissionGrantService,
            "grant_in_current_transaction",
            fail_after_grant,
        ):
            response = self.request(active=True)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.events(), before)
        state = self.client.get(
            AUTHORIZATIONS_PATH,
            headers=AUTHORIZATION,
            params={"focus_session_id": self.focus},
        )
        self.assertEqual(state.status_code, 200, state.text)
        self.assertEqual(state.json()["routes"][0]["state"], "permission_needed")
        self.assertEqual(self.request(active=True).status_code, 200)

    def test_concurrent_grants_commit_one_canonical_event(self):
        self.prepare_authorization()
        barrier = Barrier(2, timeout=5)
        original = self.ceremony._apply_change

        def synchronize_before_writer(scope, active):
            barrier.wait()
            original(scope, active)

        with (
            patch.object(self.ceremony, "_apply_change", synchronize_before_writer),
            ThreadPoolExecutor(2) as pool,
        ):
            responses = tuple(pool.map(lambda _: self.request(active=True), range(2)))
        self.assertEqual(
            [r.status_code for r in responses], [200, 200], [r.text for r in responses]
        )
        self.assertEqual(self.count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 1)

    def test_foreign_permission_participant_rolls_back_without_a_grant(self):
        self.prepare_authorization()
        original = persistence.query_storage
        before = self.events()

        @contextmanager
        def mixed(*args, **kwargs):
            with (
                original(*args, **kwargs) as storage,
                patch.object(storage.session.scoped_permissions, "_connection", object()),
            ):
                yield storage

        with patch.object(persistence, "query_storage", mixed):
            response = self.request(active=True)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.events(), before)


class SQLiteSelectedAuthorizationTests(SelectedAuthorizationContract, unittest.TestCase):
    setUp = catalog.SQLiteSelectedCatalogTests.setUp


class PostgreSQLSelectedAuthorizationTests(SelectedAuthorizationContract, PostgreSQLRestoreFixture):
    def setUp(self):
        super().setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())) / "home"
        with self.provider().session(readonly=True) as session, session.read_snapshot():
            self.history = session.history.current()
        self.storage = self.provider(self.history)

    def test_actual_history_enrollment_after_inspection_prevents_mutation(self):
        self.prepare_authorization()
        original = self.ceremony._apply_change

        def enroll_before_writer(scope, active):
            self.storage = self.provider(self.enroll())
            original(scope, active)

        with patch.object(self.ceremony, "_apply_change", enroll_before_writer):
            response = self.request(active=True)
        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(self.count(SCOPED_PERMISSION_GRANTED_EVENT_TYPE), 0)
