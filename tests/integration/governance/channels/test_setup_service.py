"""Local setup review and replay fences with disposable state and fake native calls."""

from __future__ import annotations

import copy
import json
import os
import shutil
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.governance.channel_setup.composition import (
    AppChannelSetupEndpoint,
)
from branespace.app.services.agents.tools.preparation.profile import (
    FunctionToolProfileToolsChanged,
    FunctionToolProfileToolsExpired,
    FunctionToolProfileUnavailable,
)
from branespace.app.services.governance.channel_setup import journal
from branespace.app.services.governance.channel_setup.reviews import (
    ChannelSetupConflict,
    ChannelSetupUnavailable,
    Reviews,
)
from branespace.app.services.governance.channel_setup.service import ChannelSetupService
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.governance.channel_setup_contracts import (
    CHANNEL_SETUP_ACTION_CAPABILITY,
    CHANNEL_SETUP_INSPECT_CAPABILITY,
    CHANNEL_SETUP_RISKS,
)
from branespace.kernel.domain.governance.remote_channels import (
    RemoteChannelUnavailable,
)
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray, freeze_json_like
from tests.integration.governance.channels.test_http_setup import COMMAND_PATH, _route_app
from tests.support.http.local_server import LocalHttpTestCase
from tests.support.substrate.home import sqlite_storage_provider

MODULE = "branespace.app.services.governance.channel_setup.service"
PRESENTER = "11111111-1111-4111-8111-111111111111"
OTHER_PRESENTER = "22222222-2222-4222-8222-222222222222"
ORIGIN = "http://127.0.0.1:8080"
PLUGIN = "ai.example.channel"
NATIVE = {
    "schema_version": 1,
    "supported": True,
    "helper_state": "missing",
    "settings_json": "",
    "checks": [],
    "actions": [
        {
            "id": "install_helper",
            "title": "Install helper",
            "description": "Install the fixed native helper package.",
            "available": True,
        }
    ],
    "message": "A helper must be installed.",
}


def _issue(reviews, *, payload=None, facts=None):
    return reviews.issue(
        operation="review_native_action",
        plugin_id=PLUGIN,
        route_id=None,
        presenter=PRESENTER,
        runtime_revision="release-a",
        payload={} if payload is None else payload,
        facts={} if facts is None else facts,
        title="Review setup",
        items=[],
    )["review"]["review_id"]


class SetupReviewTests(unittest.TestCase):
    def test_expired_reviews_cannot_execute_and_do_not_exhaust_capacity(self):
        clock = [10.0]
        reviews = Reviews(clock=lambda: clock[0])
        tokens = [_issue(reviews) for _ in range(16)]
        with self.assertRaises(ChannelSetupUnavailable):
            _issue(reviews)
        clock[0] = 70.0
        with self.assertRaises(ChannelSetupConflict):
            reviews.take(tokens[0], PRESENTER)
        self.assertIsNotNone(reviews.take(_issue(reviews), PRESENTER))


class SetupServiceTests(LocalHttpTestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        home = ensure_home(root / "baseline")
        initialize_selected_core(home)
        cls.baseline = database_path(home)

    def prepare_storage(self):
        self.home = self.new_root().resolve()
        database_path(self.home).parent.mkdir(parents=True)
        shutil.copyfile(self.baseline, database_path(self.home))
        self.storage_provider = sqlite_storage_provider(self.home)

    def setUp(self):
        self.prepare_storage()
        self.scope = f"app_home:{self.home}"
        self.native = copy.deepcopy(NATIVE)
        self.action_result = {
            "schema_version": 1,
            "state": "completed",
            "reason_code": "setup_completed",
            "message": "Native action completed.",
        }
        self.native_effects = []
        self.inspect_calls = []
        self.action_error = None
        self.release = "release-a"
        self.presenter_active = True
        self.mounted = SimpleNamespace(
            computer_resources=SimpleNamespace(host_generation_id="host-a"),
            open_operation_scope=lambda: nullcontext(),
        )
        self.presenters = Mock()
        self.presenters.resolve_active_successor.side_effect = lambda **args: (
            SimpleNamespace(presenter_session_id=PRESENTER)
            if self.presenter_active and args["presenter_session_id"] == PRESENTER
            else None
        )
        self.supervisor = Mock()
        runtime = SimpleNamespace(
            active_capabilities=SimpleNamespace(
                descriptors_for=lambda name: [
                    SimpleNamespace(
                        provider_id="native-provider",
                        risk_class=SimpleNamespace(value=CHANNEL_SETUP_RISKS.get(name, "high")),
                    )
                ]
            )
        )
        self.calls = SimpleNamespace(plugin_id=PLUGIN, runtime=runtime, invoke=self._invoke)
        self._patch("channel_provider_calls", return_value=self.calls)
        self._patch(
            "_channel_provider",
            side_effect=lambda *_: SimpleNamespace(
                provider_id="native-provider", runtime_artifact_revision=self.release
            ),
        )
        self.grant = self._patch("_grant_permission_through_lifecycle")
        self.options = {
            "storage_provider": self.storage_provider,
            "home": self.home,
            "roots": (),
            "mounted": self.mounted,
            "supervisor": self.supervisor,
            "presenter_registry": self.presenters,
            "shell_origin": ORIGIN,
        }
        self.service = ChannelSetupService(**self.options)
        # A restart closes the old owner and replaces it before teardown.
        self.addCleanup(lambda: self.service.close())

    def _patch(self, name, **options):
        return self.enterContext(patch(f"{MODULE}.{name}", **options))

    def _invoke(self, name, payload, **options):
        self.assertEqual(options["command_origin"], "local.http")
        options["require_authority"]()
        if name == CHANNEL_SETUP_INSPECT_CAPABILITY:
            self.inspect_calls.append(payload)
            return copy.deepcopy(self.native)
        self.assertEqual(name, CHANNEL_SETUP_ACTION_CAPABILITY)
        self.native_effects.append(payload)
        if self.action_error:
            raise self.action_error
        return dict(self.action_result)

    def _command(self, operation, payload, *, action_id="action-1", **overrides):
        arguments = {
            "operation": operation,
            "action_id": action_id,
            "plugin_id": PLUGIN,
            "payload": payload,
            "authority_scope": self.scope,
            "presenter_session_id": PRESENTER,
            "request_origin": ORIGIN,
        }
        return self.service.command(**(arguments | overrides))

    def _review(self):
        result = self._command(
            "review_native_action", {"action_id": "install_helper", "settings_json": ""}
        )
        return result["review"]["review_id"]

    def _confirm(self, token, **overrides):
        return self._command("confirm", {"review_id": token}, **overrides)

    def _reserve(self, review_id):
        return journal.reserve(
            self.home,
            storage_provider=self.storage_provider,
            action_id="action-a",
            operation="confirm",
            payload={"review_id": review_id},
        )

    def _setup_client(self):
        endpoint = AppChannelSetupEndpoint(
            storage_provider=self.storage_provider,
            app_home=self.home,
            plugin_source_roots=(),
            mounted_runtime=self.mounted,
            supervisor=self.supervisor,
            presenter_registry=self.presenters,
            shell_origin=ORIGIN,
        )
        self.addCleanup(endpoint._service.close)
        return self.client(_route_app(endpoint, scope=self.scope))

    def _post(self, client, action_id, operation, payload):
        result = client.post(
            COMMAND_PATH,
            headers={"Authorization": "Bearer test", "Origin": ORIGIN},
            json={
                "action_id": action_id,
                "presenter_session_id": PRESENTER,
                "operation": operation,
                "plugin_id": PLUGIN,
                "payload": payload,
            },
        )
        self.assertEqual(result.status_code, 200, result.text)
        return result

    def _identify_helper(self):
        self.native["helper_state"] = "identified"
        self.native["settings_json"] = '{"helper_path":"/native/helper"}'

    def _review_inspect(self, direction):
        return self._command(
            "review_inspect",
            {"settings_json": self.native["settings_json"], "direction": direction},
        )

    def _pair_request(self):
        self._identify_helper()
        destination = {
            "account_id": "account-a",
            "chat_id": "chat-a",
            "participant_id": "participant-a",
            "direction": "self",
            "settings_json": "{}",
            "label": "My conversation",
        }
        self._patch("inspect_channel_destinations", return_value=[destination])
        self._patch("catalog", side_effect=lambda _: nullcontext(None))
        return {
            "destination": destination,
            "settings_json": self.native["settings_json"],
            "profile_id": "profile-a",
            "profile_revision": "revision-a",
            "allow_submit": True,
            "allow_reply": True,
            "allow_review": True,
        }

    def test_pair_review_profile_failure_has_actionable_private_http_response(self):
        payload = self._pair_request()
        derive = self._patch("derive_policy")
        pair = self._patch("pair_channel")
        with self._setup_client() as client:
            for error, expected in (
                (FunctionToolProfileToolsExpired, "MCP tool check expired"),
                (FunctionToolProfileToolsChanged, "tool definitions changed"),
                (FunctionToolProfileUnavailable, "Agent Profile is unavailable"),
            ):
                with self.subTest(error=error):
                    derive.side_effect = error("private provider sentinel")
                    result = self._post(client, "pair-review", "review_pair", payload)
                    self.assertEqual(result.json()["status"], "failed")
                    self.assertIn(expected, result.json()["message"])
                    self.assertNotIn("private provider sentinel", result.text)
                    self.assertNotIn("review", result.json())
        pair.assert_not_called()
        self.grant.assert_not_called()
        self.assertEqual(self.native_effects, [])

    def test_expired_profile_during_pair_confirmation_settles_without_pair_or_replay(self):
        payload = self._pair_request()
        policy = SimpleNamespace(payload=lambda: {"unchanged": True})
        derive = self._patch("derive_policy", return_value=(policy, "Agent", "Computer"))
        pair = self._patch("pair_channel")
        with patch.object(self.service, "_policy_items", return_value=[]):
            reviewed = self._command("review_pair", payload)
        derive.side_effect = FunctionToolProfileToolsExpired("private provider sentinel")
        token = reviewed["review"]["review_id"]
        result = self._confirm(token)
        self.assertEqual(result["status"], "failed")
        self.assertIn("MCP tool check expired", result["message"])
        self.assertNotIn("private provider sentinel", json.dumps(result))
        replay = self._confirm(token)
        self.assertEqual(replay["status"], "ok")
        self.assertIn("not repeated", replay["message"])
        self.assertEqual(derive.call_count, 2)
        pair.assert_not_called()
        self.grant.assert_not_called()
        self.assertEqual(self.native_effects, [])

    def test_wrong_origin_presenter_or_scope_cannot_inspect_or_dispatch(self):
        for override in (
            {"request_origin": "http://other.invalid"},
            {"presenter_session_id": OTHER_PRESENTER},
            {"authority_scope": "app_home:/other"},
        ):
            with self.subTest(override=override), self.assertRaises(ChannelSetupUnavailable):
                self._command("inspect_native", {}, **override)
        self.assertEqual(self.inspect_calls, [])
        self.assertEqual(self.native_effects, [])
        self.grant.assert_not_called()

    def _assert_confirmation_blocked(self, token, error):
        with self.assertRaises(error):
            self._confirm(token)
        self.assertEqual(self.native_effects, [])
        self.grant.assert_not_called()

    def test_changed_native_action_invalidates_review(self):
        token = self._review()
        self.native["actions"][0]["description"] = "A different native effect."
        self._assert_confirmation_blocked(token, ChannelSetupConflict)

    def test_duplicate_confirmation_never_replays_after_owner_restart(self):
        token = self._review()
        self.assertEqual(self._confirm(token)["status"], "ok")
        self.service.close()
        self.service = ChannelSetupService(**self.options)
        result = self._confirm(token)
        self.assertEqual(result["status"], "ok")
        self.assertIn("not repeated", result["message"])
        self.assertEqual(len(self.native_effects), 1)
        with self.assertRaises(ChannelSetupConflict):
            self._confirm("different-review")
        self.assertEqual(len(self.native_effects), 1)

    def test_failed_and_uncertain_native_results_do_not_report_success(self):
        for state, expected in (("failed", "failed"), ("outcome_unknown", "outcome_unknown")):
            with self.subTest(state=state):
                token = self._review()
                self.action_result["state"] = state
                result = self._confirm(token, action_id=f"confirm-{state}")
                self.assertEqual(result["status"], expected)
                if state == "outcome_unknown":
                    duplicate = self._confirm(token, action_id=f"confirm-{state}")
                    self.assertEqual(duplicate["status"], "outcome_unknown")
        self.assertEqual(len(self.native_effects), 2)

    def test_lost_native_result_leaves_in_progress_fence_and_never_retries(self):
        token = self._review()
        self.action_error = RuntimeError("private native output")
        with self.assertRaises(ChannelSetupUnavailable):
            self._confirm(token)
        self.action_error = None
        result = self._confirm(token)
        self.assertEqual(result["status"], "outcome_unknown")
        self.assertEqual(len(self.native_effects), 1)

    def test_unknown_operations_and_extra_native_arguments_never_dispatch(self):
        for operation, payload in (
            ("arbitrary_effect", {}),
            (
                "review_native_action",
                {"action_id": "install_helper", "settings_json": "", "argv": []},
            ),
        ):
            with self.subTest(operation=operation), self.assertRaises(ValueError):
                self._command(operation, payload)
        self.assertEqual(self.native_effects, [])
        self.grant.assert_not_called()

    def test_helper_replacement_after_metadata_review_fails_before_grant(self):
        self.native["helper_state"] = "identified"
        self.native["settings_json"] = '{"helper_digest":"digest-a","helper_path":"/native/helper"}'
        metadata = self._patch("inspect_channel_destinations")
        review = self._review_inspect("incoming")
        self.native["settings_json"] = '{"helper_digest":"digest-b","helper_path":"/native/helper"}'
        with self.assertRaises(ChannelSetupConflict):
            self._confirm(review["review"]["review_id"])
        self.grant.assert_not_called()
        metadata.assert_not_called()
        self.assertEqual(self.native_effects, [])

    def test_frozen_native_actions_and_destinations_are_json_compatible(self):
        self._identify_helper()
        frozen_native = freeze_json_like(self.native)
        self.assertIsInstance(frozen_native["actions"], FrozenJsonArray)
        self.calls.invoke = Mock(return_value=frozen_native)
        inspected = self._command("inspect_native", {})
        self.assertEqual(inspected["message"], "Host computer setup checked.")
        self.assertEqual(json.loads(json.dumps(inspected))["native"], self.native)
        destinations = [
            {
                "account_id": "account-a",
                "chat_id": "chat-a",
                "participant_id": "participant-a",
                "direction": "incoming",
                "settings_json": self.native["settings_json"],
                "label": "My conversation",
            }
        ]
        frozen_destinations = freeze_json_like(destinations)
        self.assertIsInstance(frozen_destinations, FrozenJsonArray)
        self._patch("inspect_channel_destinations", return_value=frozen_destinations)
        review = self._review_inspect("incoming")
        result = self._confirm(review["review"]["review_id"])
        self.assertEqual(json.loads(json.dumps(result))["destinations"], destinations)

    def test_metadata_read_failure_is_reported_without_uncertain_send_or_retry(self):
        self._identify_helper()
        metadata = self._patch(
            "inspect_channel_destinations",
            side_effect=RemoteChannelUnavailable("private-diagnostic-sentinel"),
        )
        review = self._review_inspect("self")
        token = review["review"]["review_id"]
        result = self._confirm(token)
        self.assertEqual(result["status"], "failed")
        self.assertIn("conversation list", result["message"])
        self.assertIn("No message was sent", result["message"])
        self.assertIn("host computer's read access and channel helper", result["message"])
        self.assertNotIn("private-diagnostic-sentinel", json.dumps(result))
        self.assertNotIn("destinations", result)
        self.assertNotEqual(self._confirm(token)["status"], "outcome_unknown")
        metadata.assert_called_once()
        self.assertEqual(self.native_effects, [])

    def test_catalog_keeps_old_enabled_route_after_a_page_of_revoked_routes(self):
        self.mounted.loading_result_for_host = Mock(
            return_value=SimpleNamespace(
                _published_activation_candidates=(), provider_contract_sidecars=()
            )
        )
        revoked = tuple(
            SimpleNamespace(state="revoked", source_event_id=f"event-{1000 - index}")
            for index in range(100)
        )
        enabled = SimpleNamespace(state="enabled", source_event_id="event-100")
        authority = Mock()
        authority.routes.side_effect = (revoked, (enabled,), ())
        authority.events.get_event.side_effect = lambda identity: SimpleNamespace(
            sequence=int(identity.removeprefix("event-"))
        )
        self._patch("_channel_records", return_value=nullcontext((authority, None)))
        with patch.object(
            self.service, "_route_value", side_effect=lambda route: {"state": route.state}
        ) as present:
            result = self.service.catalog()
        self.assertEqual(result["routes"], [{"state": "enabled"}])
        present.assert_called_once_with(enabled)
        self.assertEqual(
            authority.routes.call_args_list,
            [
                call(limit=100, before=None),
                call(limit=100, before=901),
                call(limit=100, before=100),
            ],
        )


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLSetupServiceTests(SetupServiceTests):
    @classmethod
    def setUpClass(cls):
        pass

    def prepare_storage(self):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            PostgreSQLConversationStorageTests,
        )

        fixture = PostgreSQLConversationStorageTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.home, self.storage_provider = fixture.home.resolve(), fixture.provider


if __name__ == "__main__":
    unittest.main()
