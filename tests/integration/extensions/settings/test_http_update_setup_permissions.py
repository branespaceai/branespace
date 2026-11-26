"""Consent-driven permission continuation through HTTP and disposable canonical SQLite."""

from __future__ import annotations

import hashlib
import unittest
from contextlib import closing, contextmanager
from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.sequential_agent_run_composition_presets.function_tools import (
    AppFunctionToolPresetEndpoint,
)
from branespace.app.server.features.extensions.update_setup.endpoint import compose_update_setup
from branespace.app.services.agents.sequential_presets import (
    function_tool_authority,
    function_tool_grant_reviews,
)
from branespace.app.services.governance.local_access.browser_bindings import (
    BrowserBindingAuthorityGate,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterBootstrap,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    LocalShellBrowserBindingRevocation,
    SQLiteLocalShellBrowserBindingStore,
)
from branespace.kernel.domain.computer.resources.resource_selections import ComputerSelectionId
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.status import KernelStatus
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from branespace.surfaces.http.features.extensions.update_setup.contracts import (
    UpdateSetupUnavailable,
)
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN, TIME
from tests.integration.extensions.settings import test_http_update_setup as fixture
from tests.integration.governance.authority.test_local_shell_browser_binding_store import (
    _registration,
)
from tests.support.http.fakes import FakeAuthorityVerifier, StaticStatusService
from tests.support.substrate.home import sqlite_storage_provider

PATH = "/api/v1/update-setup/permissions"


class HttpUpdateSetupPermissionTests(unittest.TestCase):
    harness = fixture.MountedUpdateSetupAgentTests.harness
    arguments = fixture.MountedUpdateSetupAgentTests.arguments
    web_review = fixture.MountedUpdateSetupAgentTests.web_review

    def setUp(self):
        self.runtime = self.harness()
        self.storage = sqlite_storage_provider(self.runtime.home)
        self.open_shell()

    def open_shell(self):
        self.registry, unused_reviews, _, request = self.web_review(self.runtime)
        unused_reviews.close()
        self.request = request
        self.function_tools = AppFunctionToolPresetEndpoint(
            app_home=self.runtime.home,
            storage_provider=self.storage,
            plugin_source_roots=(self.runtime.root,),
            mounted_runtime=self.runtime.mounted,
            presenter_registry=self.registry,
            shell_origin=request["shell_origin"],
        )
        self.addCleanup(self.function_tools.close)
        self.grants = self.function_tools.grants.permission_owner
        self.grants._clock = lambda: 100.0
        self.endpoint = compose_update_setup(
            home=self.runtime.home,
            roots=(self.runtime.root,),
            mounted=self.runtime.mounted,
            presenters=self.registry,
            origin=request["shell_origin"],
            agent_endpoints={"function_tool_preset_endpoint": self.function_tools},
            relevance=None,
            storage_provider=self.storage,
        )
        self.verifier = FakeAuthorityVerifier(authority_scope=request["authority_scope"])
        self.client = TestClient(
            create_asgi_app(
                services=HttpServices(
                    status_service=StaticStatusService(KernelStatus(checks=())),
                    local_http_command_authority_verifier=self.verifier,
                    update_setup_endpoint=self.endpoint,
                    function_tool_preset_endpoint=self.function_tools,
                )
            )
        )
        self.addCleanup(self.client.close)
        self.headers = {
            "Authorization": fixture.HEADERS["Authorization"],
            "Origin": request["shell_origin"],
            "Branespace-Presenter-Session-Id": request["presenter_session_id"],
        }
        self.context = {
            "updated_plugin_ids": [self.runtime.preset.document.model_provider_plugin_id],
            "computer_allowance": request["computer_allowance"],
            "delegation_lifetime_seconds": request["delegation_lifetime_seconds"],
        }

    def digest(self):
        return hashlib.sha256(self.runtime.connection.serialize()).hexdigest()

    def read_grant_revision(self, grant):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            return session.scoped_permissions.get_current_with_event_revision(**asdict(grant))

    def create_profile(self, name, **changes):
        return self.runtime.preset_service.create(
            preset_id="preset_" + uuid4().hex,
            document=replace(self.runtime.document, display_name=name, **changes),
            timestamp=TIME,
            **ORIGIN,
        ).record

    def review(self):
        response = self.client.post(PATH + "/review", json=self.context, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        return response.json()

    def authorize(self, review, owner, *, key=None, headers=None, **changes):
        return self.client.post(
            PATH + "/authorize",
            json={
                "review_id": review["review_id"],
                "owner_key": owner,
                "idempotency_key": key or str(uuid4()),
                **changes,
            },
            headers=self.headers if headers is None else headers,
        )

    def owner(self, profile=None):
        return "agent_profile:" + (profile or self.runtime.preset).preset_id

    def assert_no_effects(self):
        self.assertEqual(self.runtime.requests(), [])
        self.assertFalse(self.runtime.computer_calls.exists())

    def test_readiness_is_opt_in_and_uses_the_permission_reviews_existing_inspection(self):
        self.assertNotIn("setup_complete", self.review())
        self.headers["Prefer"] = "include-setup-readiness"
        inspection = self.endpoint._inspection
        with patch.object(inspection, "inspect", wraps=inspection.inspect) as inspect:
            review = self.review()
        inspect.assert_called_once()
        self.assertFalse(review["setup_complete"])
        self.assert_no_effects()

    def test_expired_tool_catalog_identifies_the_saved_profile_for_renewal(self):
        with patch.object(
            self.grants,
            "inspect_status",
            side_effect=function_tool_authority.FunctionToolAuthorityCatalogExpired("expired"),
        ):
            reviewed = self.review()
        row = next(item for item in reviewed["entries"] if item["owner_key"] == self.owner())
        self.assertEqual(
            (row["state"], row["reason_code"]), ("needs_attention", "profile_catalog_expired")
        )
        self.assertEqual(row["target"]["profile_revision"], self.runtime.preset.revision)
        self.assertEqual(row["requirements"], [])
        self.assert_no_effects()

    def test_one_review_applies_multiple_owners_with_shared_grants_and_keeps_blocked_owner(self):
        second = self.create_profile("Second eligible Agent")
        blocked = self.create_profile(
            "Needs computer selection",
            computer_selection_id=ComputerSelectionId("sha256:" + "f" * 64),
        )
        before = self.digest()
        before_event_count = len(self.runtime.events.list_events())
        resources = self.runtime.mounted.computer_resources
        preparations = set(resources._preparations)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("permission flow used DNS")),
            patch("subprocess.Popen", side_effect=AssertionError("permission flow started work")),
        ):
            review = self.review()
            rows = {row["owner_key"]: row for row in review["entries"]}
            self.assertEqual(rows[self.owner()]["state"], "eligible")
            self.assertEqual(rows[self.owner(second)]["state"], "eligible")
            self.assertEqual(rows[self.owner(blocked)]["state"], "needs_attention")
            self.assertEqual(rows[self.owner(blocked)]["requirements"], [])
            for requirement in rows[self.owner()]["requirements"]:
                self.assertTrue(requirement["risk_class"])
                self.assertIn("effect_class", requirement)
                self.assertTrue(requirement["recipient"])
                self.assertTrue(requirement["label"])
            shared = {row["key"] for row in rows[self.owner()]["requirements"]} & {
                row["key"] for row in rows[self.owner(second)]["requirements"]
            }
            self.assertTrue(shared, "The fixture must exercise shared exact authority scopes")
            self.assertEqual(self.digest(), before)
            self.assertEqual(self.grants._reviews, {})
            for owner in (self.owner(), self.owner(second)):
                response = self.authorize(review, owner)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertIn(response.json()["state"], {"authorized", "already_active"})
            refreshed = self.review()
        current = {row["owner_key"]: row for row in refreshed["entries"]}
        self.assertEqual(current[self.owner()]["state"], "ready")
        self.assertEqual(current[self.owner(second)]["state"], "ready")
        self.assertEqual(current[self.owner(blocked)]["state"], "needs_attention")
        self.assertNotEqual(self.digest(), before)
        events = [
            event
            for event in self.runtime.events.list_events()[before_event_count:]
            if event.event_type == SCOPED_PERMISSION_GRANTED_EVENT_TYPE
        ]
        self.assertTrue(events, "Success must have canonical permission events")
        granted_scopes = [
            (
                event.payload["caller_plugin_id"],
                event.payload["capability_name"],
                event.payload["authority_scope_schema_id"],
                event.payload["authority_scope_digest"],
            )
            for event in events
        ]
        self.assertEqual(len(granted_scopes), len(set(granted_scopes)))
        self.assertEqual(set(resources._preparations), preparations)
        self.assert_no_effects()

    def test_review_and_authorization_require_current_origin_presenter_and_home(self):
        before = self.digest()
        for override in (
            {"Origin": "http://127.0.0.1:18874"},
            {"Branespace-Presenter-Session-Id": str(uuid4())},
        ):
            with self.subTest(headers=tuple(override)):
                rejected = self.client.post(
                    PATH + "/review", json=self.context, headers=self.headers | override
                )
                self.assertEqual(rejected.status_code, 503, rejected.text)
                review = self.review()
                response = self.authorize(review, self.owner(), headers=self.headers | override)
                self.assertEqual(response.status_code, 409, response.text)
        review = self.review()
        self.verifier._authority_scope = "app_home:/different/disposable/home"
        response = self.authorize(review, self.owner())
        self.assertEqual(response.status_code, 409, response.text)
        rejected = self.client.post(PATH + "/review", json=self.context, headers=self.headers)
        self.assertEqual(rejected.status_code, 503, rejected.text)
        self.assertEqual(self.digest(), before)
        self.assert_no_effects()

    def test_pairing_revoked_after_prechecks_is_read_in_the_exact_grant_writer(self):
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        registration = _registration(shell_origin=self.request["shell_origin"])
        store = SQLiteLocalShellBrowserBindingStore(
            database_path(self.runtime.home),
            expected_identity=history.identity,
            expected_history=history,
        )
        binding = store.register(registration, active_binding_limit=16).binding
        gate = BrowserBindingAuthorityGate(
            store=store,
            installation_id=binding.installation_id,
            shell_origin=binding.shell_origin,
            expected_history=history,
        )
        original_writer = function_tool_authority.grant_writer
        original_surface = self.endpoint._permissions.require_surface
        writers, revoked, after_revocation, checked_before, denied = [], [], [], [], []
        unexpected, expected_denial = [], []

        @contextmanager
        def revoke_before_writer(provider, expected_history):
            # The canonical revocation commits after the preliminary checks,
            # before SQLite acquires its exclusive writer. No row is forged.
            try:
                self.assertEqual(len(checked_before), 2)
                revoked.append(
                    store.revoke(
                        LocalShellBrowserBindingRevocation(
                            binding.binding_id,
                            str(uuid4()),
                            "user_requested",
                        )
                    ).binding
                )
                # The grant worker must own its connection, including this read.
                with closing(
                    connect_readonly_database(database_path(self.runtime.home))
                ) as database:
                    after_revocation.append(hashlib.sha256(database.serialize()).hexdigest())
                with original_writer(provider, expected_history) as (storage, scope):
                    writers.append((storage, scope))
                    yield storage, scope
            except BaseException as error:
                if not expected_denial or error is not expected_denial[0]:
                    unexpected.append(error)
                raise

        def require_current_surface(**values):
            storage = values.get("_storage_session")
            if storage is None:
                result = original_surface(**values)
                checked_before.append(True)
                return result
            self.assertEqual(len(writers), 1)
            self.assertIs(storage, writers[0][0])
            self.assertTrue(values["mutation"])
            storage.transactions.require_active(writers[0][1])
            read = storage.read_browser_binding
            current = []

            def read_current(identity):
                value = read(identity)
                current.append(value)
                return value

            with (
                patch.object(
                    storage, "read_browser_binding", side_effect=read_current
                ) as read_binding,
                self.assertRaises(UpdateSetupUnavailable) as rejected,
            ):
                original_surface(**values)
            expected_denial.append(rejected.exception)
            read_binding.assert_called_once_with(binding.binding_id)
            self.assertEqual(current, revoked)
            self.assertEqual(current[0].lifecycle_state, "revoked")
            denied.append(storage)
            raise rejected.exception

        with (
            patch.object(self.registry, "_binding_authority_validator", gate.allows),
            patch.object(self.registry, "_binding_observation_validator", gate.allows_preliminary),
            patch.object(self.registry, "_binding_snapshot_validator", gate.allows_in_storage),
        ):
            presenter = self.registry.issue_binding_session(
                binding_id=binding.binding_id,
                page_instance_id=str(uuid4()),
            )
            self.headers["Branespace-Presenter-Session-Id"] = presenter.presenter_session_id
            review = self.review()
            with (
                patch.object(function_tool_authority, "grant_writer", revoke_before_writer),
                patch.object(
                    self.endpoint._permissions, "require_surface", require_current_surface
                ),
                patch.object(
                    ScopedPermissionGrantService,
                    "grant_many_in_current_transaction",
                    side_effect=AssertionError("revoked pairing reached grant writes"),
                ) as grant,
            ):
                response = self.authorize(review, self.owner())
            if unexpected:
                raise unexpected[0]
            self.assertEqual(response.status_code, 503, response.text)
            self.assertEqual(len(writers), 1)
            self.assertEqual(denied, [writers[0][0]])
            grant.assert_not_called()
            self.assertEqual(self.digest(), after_revocation[0])
            self.assertEqual(store.get(binding.binding_id), revoked[0])
            response = self.authorize(review, self.owner())
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(self.digest(), after_revocation[0])
        self.assert_no_effects()

    def test_other_active_presenter_cannot_use_review_and_closed_presenter_cannot_continue(self):
        review = self.review()
        before = self.digest()
        other = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=self.registry.issue_handoff()),
            shell_origin=self.request["shell_origin"],
            actor_id="local.node.operator",
            authority_scope=self.request["authority_scope"],
            host_generation_id=self.runtime.mounted.computer_resources.host_generation_id,
        )
        response = self.authorize(
            review,
            self.owner(),
            headers=self.headers | {"Branespace-Presenter-Session-Id": other.presenter_session_id},
        )
        self.assertEqual(response.status_code, 409, response.text)
        review = self.review()
        self.registry.close()
        response = self.authorize(review, self.owner())
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.digest(), before)
        self.assert_no_effects()

    def test_changed_saved_profile_or_expired_review_never_grants(self):
        review = self.review()
        original = self.grants.inspect

        def changed_configuration(**values):
            current = original(**values)
            return replace(
                current,
                inspection=replace(
                    current.inspection,
                    compaction_configuration_revision="changed-compactor-settings",
                ),
            )

        before = self.digest()
        with patch.object(self.grants, "inspect", side_effect=changed_configuration):
            changed = self.authorize(review, self.owner())
        self.assertEqual(changed.status_code, 409, changed.text)
        self.assertEqual(self.digest(), before)
        clock = [100.0]
        self.endpoint._permissions.clock = lambda: clock[0]
        review = self.review()
        self.assertGreater(review["expires_in_seconds"], 0)
        before = self.digest()
        clock[0] += review["expires_in_seconds"]
        response = self.authorize(review, self.owner())
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.digest(), before)
        review = self.review()
        grant_many = ScopedPermissionGrantService.grant_many_in_current_transaction

        def expire_inside_writer(service, **values):
            result = grant_many(service, **values)
            clock[0] += review["expires_in_seconds"]
            return result

        # Expiry after the writes but before commit must roll back the entire
        # owner command, including its idempotency reservation.
        with patch.object(
            ScopedPermissionGrantService,
            "grant_many_in_current_transaction",
            autospec=True,
            side_effect=expire_inside_writer,
        ) as grant:
            response = self.authorize(review, self.owner())
        # The composed owner conservatively reports an unconfirmed command;
        # durable inspection proves this local writer committed nothing.
        self.assertEqual(response.status_code, 503, response.text)
        grant.assert_called_once()
        self.assertEqual(self.digest(), before)
        response = self.authorize(review, self.owner())
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.digest(), before)
        review = self.review()
        self.runtime.preset_service.replace(
            preset_id=self.runtime.preset.preset_id,
            expected_revision=self.runtime.preset.revision,
            document=replace(self.runtime.preset.document, display_name="Changed after consent"),
            timestamp="2026-10-01T12:01:00.000Z",
            **ORIGIN,
        )
        after_profile_change = self.digest()
        response = self.authorize(review, self.owner())
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.digest(), after_profile_change)
        self.assert_no_effects()

    def test_intervening_revocation_is_preserved_and_stops_remaining_owners(self):
        second = self.create_profile("Second eligible Agent")
        initial = self.review()
        response = self.authorize(initial, self.owner())
        self.assertEqual(response.status_code, 200, response.text)
        review = self.review()
        grant = self.grants.inspect_status(**self.request).inspection.requirements[0].grant
        with self.storage.session() as session:
            revoked = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            ).revoke(**asdict(grant), actor_id="fixture.explicit-revocation")
        self.assertTrue(revoked.grant_found)
        self.assertFalse(revoked.already_revoked)
        before = self.digest()
        response = self.authorize(review, self.owner(second))
        self.assertEqual(response.status_code, 409, response.text)
        response = self.authorize(review, self.owner())
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.digest(), before)
        current, _ = self.read_grant_revision(grant)
        self.assertEqual(current.status.value, "revoked")
        self.assert_no_effects()

    def test_reused_idempotency_key_cannot_authorize_another_owner_or_replay_success(self):
        second = self.create_profile("Second eligible Agent")
        review, key = self.review(), str(uuid4())
        response = self.authorize(review, self.owner(), key=key)
        self.assertEqual(response.status_code, 200, response.text)
        before = self.digest()
        response = self.authorize(review, self.owner(second), key=key)
        self.assertEqual(response.status_code, 409, response.text)
        response = self.authorize(review, self.owner(), key=key)
        self.assertEqual(response.status_code, 409, response.text)
        response = self.authorize(review, self.owner(second))
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.digest(), before)
        self.assert_no_effects()

    def test_reactivation_does_not_hide_intervening_revocation(self):
        initial = self.review()
        response = self.authorize(initial, self.owner())
        self.assertEqual(response.status_code, 200, response.text)
        review = self.review()
        grant = self.grants.inspect_status(**self.request).inspection.requirements[0].grant
        prior, prior_revision = self.read_grant_revision(grant)
        with self.storage.session() as session:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session.transactions,
            )
            service.revoke(**asdict(grant), actor_id="fixture.explicit-revocation")
            service.grant(
                **asdict(grant),
                authority_scope=prior.authority_scope,
                actor_id="fixture.separate-consent",
            )
        current, current_revision = self.read_grant_revision(grant)
        self.assertEqual(current.status, prior.status)
        self.assertNotEqual(current_revision, prior_revision)
        before = self.digest()
        response = self.authorize(review, self.owner())
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.digest(), before)
        self.assert_no_effects()

    def test_bulk_continuation_releases_only_its_own_consumed_owner_reviews(self):
        second = self.create_profile("Second eligible Agent")
        review = self.review()
        with patch.object(function_tool_grant_reviews, "_MAX_REVIEWS", 1):
            for owner in (self.owner(), self.owner(second)):
                response = self.authorize(review, owner)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(self.grants._reviews, {})
        manual = self.grants.inspect(**self.request)
        manual_id = manual.inspection.grant_requirements_snapshot_id
        review = self.review()
        with patch.object(function_tool_grant_reviews, "_MAX_REVIEWS", 2):
            for owner in (self.owner(), self.owner(second)):
                response = self.authorize(review, owner)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(set(self.grants._reviews), {manual_id})
        self.assert_no_effects()

    def test_uncertain_owner_reply_stops_without_repeating_a_committed_grant(self):
        second = self.create_profile("Second eligible Agent")
        review = self.review()
        original = self.grants.authorize_all

        def grant_then_lose_reply(**values):
            original(**values)
            raise RuntimeError("private simulated reply loss")

        before = self.digest()
        with patch.object(self.grants, "authorize_all", side_effect=grant_then_lose_reply) as grant:
            response = self.authorize(review, self.owner())
            self.assertEqual(response.status_code, 503, response.text)
            self.assertNotIn("private simulated reply loss", response.text)
            after = self.digest()
            self.assertNotEqual(after, before, "The lost reply follows a real committed grant")
            for owner in (self.owner(), self.owner(second)):
                response = self.authorize(review, owner)
                self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(grant.call_count, 1)
            self.assertEqual(self.digest(), after)
        refreshed = self.review()
        rows = {row["owner_key"]: row for row in refreshed["entries"]}
        self.assertEqual(rows[self.owner()]["state"], "ready")
        self.assert_no_effects()

    def test_post_commit_revocation_and_reactivation_cannot_be_accepted_as_batch_progress(self):
        second = self.create_profile("Second eligible Agent")
        review = self.review()
        grant = self.grants.inspect_status(**self.request).inspection.requirements[0].grant
        original = self.grants.authorize_all

        def grant_then_independent_reactivation(**values):
            result = original(**values)
            prior, prior_revision = self.read_grant_revision(grant)
            with self.storage.session() as session:
                service = ScopedPermissionGrantService(
                    grants=session.scoped_permissions,
                    events=session.events,
                    transactions=session.transactions,
                )
                service.revoke(**asdict(grant), actor_id="fixture.explicit-revocation")
                service.grant(
                    **asdict(grant),
                    authority_scope=prior.authority_scope,
                    actor_id="fixture.separate-consent",
                )
            current, revision = self.read_grant_revision(grant)
            self.assertEqual(current.status, prior.status)
            self.assertNotEqual(revision, prior_revision)
            return result

        with patch.object(
            self.grants, "authorize_all", side_effect=grant_then_independent_reactivation
        ) as authorize:
            response = self.authorize(review, self.owner())
            self.assertEqual(response.status_code, 503, response.text)
            after = self.digest()
            for owner in (self.owner(second), self.owner()):
                response = self.authorize(review, owner)
                self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(authorize.call_count, 1)
            self.assertEqual(self.digest(), after)
        self.assert_no_effects()

    def test_requests_are_closed_and_require_bearer_origin_and_presenter(self):
        before = self.digest()
        cases = (
            (self.context | {"unreviewed_permission": "all"}, self.headers, 422),
            (
                self.context,
                {key: value for key, value in self.headers.items() if key != "Origin"},
                401,
            ),
            (self.context, {"Origin": self.headers["Origin"]}, 401),
            (
                self.context,
                {
                    key: value
                    for key, value in self.headers.items()
                    if key != "Branespace-Presenter-Session-Id"
                },
                422,
            ),
        )
        for body, headers, expected in cases:
            with self.subTest(body=tuple(body), headers=tuple(headers)):
                response = self.client.post(PATH + "/review", json=body, headers=headers)
                self.assertEqual(response.status_code, expected, response.text)
        review = self.review()
        response = self.authorize(review, self.owner(), computer_allowance=100)
        self.assertEqual(response.status_code, 422, response.text)
        self.assertEqual(self.digest(), before)
        self.assert_no_effects()


if __name__ == "__main__":
    unittest.main()
