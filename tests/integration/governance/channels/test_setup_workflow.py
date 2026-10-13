"""Guided HTTP setup against an installed plugin and a disposable native helper."""

import asyncio
import hashlib
import json
import os
import shutil
import sys
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.governance.channel_setup.composition import (
    AppChannelSetupEndpoint,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolAuthorityUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.governance.channel_setup.profile import prepared_grants
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.app.services.governance.remote_channels.queries import _channel_records
from branespace.app.services.governance.remote_channels.setup import channel_provider_calls
from branespace.app.services.governance.remote_channels.supervisor import ChannelHostSupervisor
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.integration.agents.function_tool_preparation.profiles import test_preparation as fixture
from tests.integration.governance.channels import test_http_setup as http
from tests.integration.governance.channels import test_imessage_plugin as transport
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider

_HELPER = """
import json, sys
chat = CHAT
incomplete = {**chat, 'id': chat['id'] + 1000}
incomplete.pop('account_id')
for line in sys.stdin:
    value = json.loads(line)
    method = value['method']
    if method == 'chats.list':
        result = {'chats':[incomplete, chat]}
    elif method == 'watch.subscribe':
        result = {'subscription':1}
    elif method == 'send':
        with open(SENDS, 'a') as stream:
            stream.write(json.dumps(value['params'])+'\\n')
        result = {'ok':True,'transport':'applescript','service':'iMessage','chat_guid':chat['guid']}
    else:
        raise AssertionError(method)
    print(json.dumps({'jsonrpc':'2.0','id':value['id'],'result':result}), flush=True)
"""


@unittest.skipUnless(
    os.environ.get("BRANESPACE_IMESSAGE_SOURCE"), "independent plugin not selected"
)
class ChannelSetupWorkflowTests(unittest.TestCase):
    def test_http_pair_review_grants_enable_test_and_pause(self):
        self._exercise_setup()

    def test_changed_profile_requires_revoke_fresh_pair_and_explicit_enable(self):
        self._exercise_setup(profile_recovery=True)

    def _exercise_setup(self, *, profile_recovery=False):
        original = fixture._write_computer_plugin

        def install(root, **kwargs):
            original(root, **kwargs)
            for name in ("core.conversations", "core.artifacts"):
                shutil.copytree(fixture.REPOSITORY_ROOT / "plugins" / name, root / name)
            shutil.copytree(
                os.environ["BRANESPACE_IMESSAGE_SOURCE"],
                root / "channel.imessage",
                ignore=shutil.ignore_patterns(".git", "__pycache__", ".ruff_cache", ".venv"),
            )
            install_enable_activate_plugin(kwargs["call_log_path"].parent, transport._PLUGIN, root)

        case = fixture.FunctionToolProfilePreparationTests()
        self.addCleanup(case.doCleanups)
        with patch.object(fixture, "_write_computer_plugin", side_effect=install):
            harness = case.harness()
        self.addCleanup(lambda: asyncio.run(harness.mounted.stop()))
        sends, helper = harness.home / "test-sends", harness.home / "fake-imsg"
        chat = {
            **transport._CHAT,
            "guid": "any;-;" + transport._CHAT["identifier"],
            "account_login": "E:Fixture@example.invalid",
        }
        script = (
            "#!"
            + sys.executable
            + "\n"
            + _HELPER.replace("CHAT", repr(chat)).replace("SENDS", repr(str(sends)))
        )
        helper.write_text(script)
        helper.chmod(0o700)
        settings = canonical_json_bytes(
            {
                "helper_path": str(helper),
                "helper_digest": "sha256:" + hashlib.sha256(script.encode()).hexdigest(),
            }
        ).decode()
        origin, scope = "http://127.0.0.1:8080", f"app_home:{harness.home}"
        generation = harness.mounted.computer_resources.host_generation_id
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        self.addCleanup(registry.close)
        session = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=generation,
        )
        supervisor = ChannelHostSupervisor(
            storage_provider=sqlite_storage_provider(harness.home),
            home=harness.home,
            roots=(harness.root,),
            mounted=harness.mounted,
        )
        supervisor.start()
        self.addCleanup(supervisor.stop)
        endpoint = AppChannelSetupEndpoint(
            storage_provider=sqlite_storage_provider(harness.home),
            app_home=harness.home,
            plugin_source_roots=(harness.root,),
            mounted_runtime=harness.mounted,
            supervisor=supervisor,
            presenter_registry=registry,
            shell_origin=origin,
        )
        self.addCleanup(endpoint._service.close)
        native = {
            "schema_version": 1,
            "supported": True,
            "helper_state": "identified",
            "settings_json": settings,
            "checks": [],
            "actions": [],
            "message": "Synthetic helper identified.",
        }
        with (
            patch.object(endpoint._service, "_native", return_value=native),
            TestClient(http._route_app(endpoint, scope=scope)) as client,
        ):

            def command(operation, payload, route_id=None, action_id=None, *, expected_status=200):
                response = client.post(
                    http.COMMAND_PATH,
                    headers=http.AUTHORIZATION,
                    json={
                        "action_id": action_id or str(uuid4()),
                        "operation": operation,
                        "plugin_id": transport._PLUGIN,
                        "route_id": route_id,
                        "presenter_session_id": session.presenter_session_id,
                        "payload": payload,
                    },
                )
                self.assertEqual(response.status_code, expected_status, response.text)
                return response.json()

            def confirm(review):
                return command("confirm", {"review_id": review["review"]["review_id"]})

            catalog = client.get(http.CATALOG_PATH, headers=http.AUTHORIZATION)
            self.assertEqual(catalog.status_code, 200, catalog.text)
            self.assertEqual(catalog.json()["modules"][0]["plugin_id"], transport._PLUGIN)
            self.assertIn(
                harness.preset.preset_id, {p["profile_id"] for p in catalog.json()["profiles"]}
            )
            inspected = confirm(
                command("review_inspect", {"settings_json": settings, "direction": "incoming"})
            )
            self.assertEqual(inspected["status"], "ok")
            self.assertEqual(len(inspected["destinations"]), 1)
            self.assertFalse(sends.exists())
            destination = inspected["destinations"][0]
            self.assertEqual(destination["chat_id"], chat["guid"])
            self.assertEqual(
                json.loads(destination["settings_json"])["account_login"], chat["account_login"]
            )
            paired = confirm(
                command(
                    "review_pair",
                    {
                        "settings_json": settings,
                        "destination": inspected["destinations"][0],
                        "profile_id": harness.preset.preset_id,
                        "profile_revision": harness.preset.revision,
                        "allow_submit": True,
                        "allow_reply": True,
                        "allow_review": True,
                    },
                )
            )
            route = paired["route"]
            self.assertEqual(route["state"], "inactive")
            if profile_recovery:
                self._recover_changed_profile(
                    case, harness, endpoint, command, confirm, route, settings, destination, sends
                )
                return
            # Grant writes recheck the actual Shell presenter inside their own
            # currentness boundary, after all potentially slow preparation.
            calls = channel_provider_calls(
                home=harness.home,
                roots=(harness.root,),
                mounted=harness.mounted,
                plugin_id=transport._PLUGIN,
            )
            with _channel_records(sqlite_storage_provider(harness.home), readonly=False) as (
                records,
                _,
            ):
                inactive = records.route(route["route_id"])
            with prepared_grants(
                calls, inactive, endpoint._service._surface(session.presenter_session_id)
            ) as (grants, snapshot, _):
                with (
                    patch.object(
                        InMemoryWebShellPresenterRegistry,
                        "resolve_active_successor",
                        return_value=None,
                    ),
                    self.assertRaises(FunctionToolAuthorityUnavailable),
                ):
                    grants.authorize_all(
                        grant_requirements_snapshot_id=snapshot.grant_requirements_snapshot_id,
                        expected_preset_revision=snapshot.preset_revision,
                        idempotency_key=str(uuid4()),
                        command_origin="local.http",
                    )
                after = grants.inspect()
                self.assertEqual(
                    [(r.grant, r.grant_status, r.grant_revision) for r in snapshot.requirements],
                    [(r.grant, r.grant_status, r.grant_revision) for r in after.requirements],
                )
            reviewed = command(
                "review_enable", {"expected_revision": route["revision"]}, route["route_id"]
            )
            self.assertTrue(any(item["label"] == "Shell" for item in reviewed["review"]["items"]))
            enabled = confirm(reviewed)
            self.assertEqual(enabled["status"], "ok", enabled)
            route = enabled["route"]
            self.assertEqual(route["state"], "enabled")
            self.assertEqual(route["listener"]["state"], "listening")
            with _channel_records(sqlite_storage_provider(harness.home), readonly=False) as (
                authority,
                _,
            ):
                saved = authority.route(route["route_id"])
            self.assertEqual(
                saved.configuration.host_policy.computer_predicates[0]["predicate_kind"],
                "advertised_shell",
            )
            self.assertEqual(
                saved.configuration.host_policy.computer_predicates[0]["approval_requirement"],
                "per_operation",
            )
            tested = confirm(
                command("review_test", {"expected_revision": route["revision"]}, route["route_id"])
            )
            self.assertEqual(tested["status"], "ok", tested)
            self.assertEqual(len(sends.read_text().splitlines()), 1)
            sent = json.loads(sends.read_text().splitlines()[0])
            self.assertEqual(sent["chat_guid"], chat["guid"])
            self.assertEqual(sent["service"], "imessage")
            self.assertIs(sent["allow_sms_fallback"], False)
            # Even a newly confirmed explicit test has the same durable send intent.
            confirm(
                command("review_test", {"expected_revision": route["revision"]}, route["route_id"])
            )
            self.assertEqual(len(sends.read_text().splitlines()), 1)
            paused = command("pause", {"expected_revision": route["revision"]}, route["route_id"])
            self.assertEqual(paused["route"]["state"], "paused")
            self.assertEqual(paused["route"]["listener"]["state"], "stopped")
            revoked = command(
                "revoke", {"expected_revision": paused["route"]["revision"]}, route["route_id"]
            )
            self.assertEqual(revoked["route"]["state"], "revoked")
            self.assertEqual(harness.requests(), [])

    def _recover_changed_profile(
        self, case, harness, endpoint, command, confirm, route, settings, destination, sends
    ):
        def review_enable(selected):
            return command(
                "review_enable", {"expected_revision": selected["revision"]}, selected["route_id"]
            )

        route = confirm(review_enable(route))["route"]
        route = command("pause", {"expected_revision": route["revision"]}, route["route_id"])[
            "route"
        ]
        with _channel_records(sqlite_storage_provider(harness.home), readonly=False) as (
            authority,
            _,
        ):
            old = authority.route(route["route_id"])
        sessions = AgentSessionService(app_home=harness.home, plugin_source_roots=(harness.root,))
        original_session = sessions.get_session(session_id=old.configuration.session_id)
        changed = case.replace_profile(harness, display_name="Reviewed Agent revision")
        self.assertNotEqual(changed.revision, old.configuration.profile_revision)
        before = harness.events.list_events()
        rejected = command(
            "review_enable",
            {"expected_revision": route["revision"]},
            route["route_id"],
            expected_status=503,
        )
        self.assertNotIn("review", rejected)
        self.assertEqual(harness.events.list_events(), before)
        self.assertEqual(endpoint._service.reviews._reviews, {})
        revoked = command("revoke", {"expected_revision": route["revision"]}, route["route_id"])
        self.assertEqual(revoked["status"], "ok")
        self.assertEqual(revoked["route"]["route_id"], route["route_id"])
        self.assertEqual(revoked["route"]["state"], "revoked")
        self.assertEqual(revoked["route"]["listener"]["state"], "stopped")
        paired = confirm(
            command(
                "review_pair",
                {
                    "settings_json": settings,
                    "destination": destination,
                    "profile_id": changed.preset_id,
                    "profile_revision": changed.revision,
                    "allow_submit": True,
                    "allow_reply": True,
                    "allow_review": True,
                },
            )
        )
        fresh = paired["route"]
        self.assertNotEqual(fresh["route_id"], old.configuration.route_id)
        self.assertEqual(fresh["profile_revision"], changed.revision)
        self.assertEqual(fresh["state"], "inactive")
        self.assertEqual(fresh["listener"]["state"], "stopped")
        reviewed = review_enable(fresh)
        with _channel_records(sqlite_storage_provider(harness.home), readonly=False) as (
            authority,
            _,
        ):
            replacement = authority.route(fresh["route_id"])
            self.assertEqual(replacement.state, "inactive")
            self.assertEqual(authority.route(old.configuration.route_id).state, "revoked")
        self.assertNotEqual(replacement.configuration.session_id, old.configuration.session_id)
        enabled = confirm(reviewed)
        self.assertEqual(enabled["status"], "ok")
        self.assertEqual(enabled["route"]["state"], "enabled")
        self.assertEqual(enabled["route"]["listener"]["state"], "listening")
        self.assertEqual(
            sessions.get_session(session_id=old.configuration.session_id), original_session
        )
        self.assertEqual(harness.requests(), [])
        self.assertFalse(sends.exists())
