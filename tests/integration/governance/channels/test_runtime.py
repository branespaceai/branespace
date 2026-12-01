from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import conversation_storage_scope
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.permissions.commands import (
    grant_permission,
    revoke_permission,
)
from branespace.app.services.governance.remote_channels.commands import (
    _ChannelProviderCalls,
    _ChannelRouteTransport,
)
from branespace.app.services.governance.remote_channels.dtos import _GUARD
from branespace.app.services.governance.remote_channels.queries import _channel_records
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
)
from branespace.kernel.domain.governance.channel_contracts import CHANNEL_CONTRACT_DIGESTS
from branespace.kernel.domain.governance.channel_setup_contracts import (
    CHANNEL_SETUP_ACTION_CAPABILITY,
    CHANNEL_SETUP_CONTRACT_DIGESTS,
    CHANNEL_SETUP_INSPECT_CAPABILITY,
    CHANNEL_SETUP_RISKS,
)
from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_CONTRACT_STEWARD,
    CHANNEL_INSPECT_CAPABILITY,
    CHANNEL_RECEIVE_CAPABILITY,
    CHANNEL_SEND_CAPABILITY,
)
from branespace.kernel.domain.governance.remote_channels import (
    CHANNEL_LOCAL_ACTOR,
    ChannelRouteConfiguration,
    RemoteChannelUnavailable,
)
from tests.support.substrate.home import initialized_home

_PLUGIN = "ai.example.channel"
_CONTRACTS = {**CHANNEL_CONTRACT_DIGESTS, **CHANNEL_SETUP_CONTRACT_DIGESTS}
_RUNTIME = """
from datetime import UTC, datetime
from pathlib import Path
from time import sleep
from uuid import uuid4
from unittest.mock import patch
from branespace.plugin_api.contracts.channels.text_v1 import (
    CHANNEL_CONTRACT_DIGESTS, CHANNEL_CONTRACT_STEWARD,
)
from branespace.plugin_api.contracts.channels.setup_v1 import (
    CHANNEL_SETUP_CONTRACT_DIGESTS, CHANNEL_SETUP_RISKS,
)
from branespace.plugin_api.runtime.channel_receive_v1 import ChannelIncomingText
def handle(request, context):
    with open(CALL_LOG, "a") as stream:
        stream.write(request.capability_name + "\\n")
    if request.capability_name == "channel.setup.inspect":
        return {"schema_version": 1, "supported": True, "helper_state": "missing",
                "settings_json": "", "checks": [], "actions": [], "message": "Fixture."}
    if request.capability_name == "channel.setup.action":
        if request.payload["action_id"] == "uncertain":
            return {"invalid": True}
        return {"schema_version": 1, "state": "completed",
                "reason_code": "fixture_completed", "message": "Fixture action completed."}
    if request.capability_name == "channel.send_text":
        if request.payload["text"].endswith("uncertain"):
            return {"invalid": True}
        return {"schema_version": 1, "state": "accepted"}
    if request.capability_name == "channel.receive_text" and Path(RECEIVE_MODE).exists():
        route = request.payload["route"]
        context.channel_receive.offer(ChannelIncomingText(
            str(uuid4()), route["account_id"], route["chat_id"], route["participant_id"],
            route["direction"], datetime.now(UTC).isoformat(), "/status",
        ))
        while context.channel_receive.active:
            sleep(0.01)
        return {"schema_version": 1, "state": "stopped"}
    return {"schema_version": 1, "destinations": []}
def register(context):
    for name, digest in {**CHANNEL_CONTRACT_DIGESTS, **CHANNEL_SETUP_CONTRACT_DIGESTS}.items():
        provider = "ai.example.channel." + name.removeprefix("channel.").replace(".", "_")
        context.provide_capability(provider_id=provider, capability_name=name,
                                   risk_class=CHANNEL_SETUP_RISKS.get(name, "high"), handler=handle)
        context.declare_provider_contract(provider_id=provider,
            steward_plugin_id=CHANNEL_CONTRACT_STEWARD, contract_id=name+".v1",
            contract_digest=digest)
"""


class ChannelRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        root = Path(cls.folder.name)
        cls.prepare_storage(root)
        cls.sources = root / "plugins"
        cls.sources.mkdir()
        repository = Path(__file__).resolve().parents[4]
        shutil.copytree(
            repository / "plugins/core.conversations", cls.sources / "core.conversations"
        )
        provider = cls.sources / "channel.fixture"
        provider.mkdir()
        cls.marker = root / "invocations.txt"
        cls.receive_mode = root / "receive-mode"
        (provider / "fixture_channel.py").write_text(
            _RUNTIME.replace("CALL_LOG", repr(str(cls.marker))).replace(
                "RECEIVE_MODE", repr(str(cls.receive_mode))
            )
        )
        (provider / "plugin.json").write_text(
            json.dumps(
                {
                    "id": _PLUGIN,
                    "name": "Fixture channel",
                    "version": "0.1.0",
                    "type": "channel",
                    "entrypoints": {"python": "fixture_channel:register"},
                    "runtime_artifacts": ["fixture_channel.py"],
                    "capabilities": {
                        "requires": list(_CONTRACTS),
                        "provides": [
                            {
                                "name": name,
                                "risk_class": CHANNEL_SETUP_RISKS.get(name, "high"),
                                "contract_references": [
                                    {
                                        "steward_plugin_id": CHANNEL_CONTRACT_STEWARD,
                                        "contract_id": name + ".v1",
                                        "contract_digest": digest,
                                    }
                                ],
                            }
                            for name, digest in _CONTRACTS.items()
                        ],
                        "contract_requirements": [
                            {
                                "name": name,
                                "accepts": [
                                    {
                                        "steward_plugin_id": CHANNEL_CONTRACT_STEWARD,
                                        "contract_id": name + ".v1",
                                        "contract_digest": digest,
                                    }
                                ],
                            }
                            for name, digest in _CONTRACTS.items()
                        ],
                    },
                    "brane_types": [],
                    "relation_types": [],
                    "event_types": [],
                    "projections": [],
                    "streams": [],
                    "migrations": [],
                    "settings_schema": {},
                }
            )
        )
        common = dict(
            home=cls.home,
            plugin_id=_PLUGIN,
            command_origin="local.cli",
            storage_provider=cls.storage_provider,
        )
        install_plugin(**common, plugin_source_roots=(cls.sources,))
        enable_plugin(**common)
        activated = activate_plugin(**common, plugin_source_roots=(cls.sources,))
        if not activated.activated:
            raise AssertionError(activated.failure_code)
        cls.mounted = load_and_mount_plugin_runtime(
            home=cls.home, plugin_source_roots=(cls.sources,), storage_provider=cls.storage_provider
        )
        cls.addClassCleanup(lambda: asyncio.run(cls.mounted.stop()))
        cls.calls = _ChannelProviderCalls(
            home=cls.home,
            roots=(cls.sources,),
            mounted=cls.mounted,
            plugin_id=_PLUGIN,
            _guard=_GUARD,
        )

    @classmethod
    def prepare_storage(cls, root):
        cls.home = initialized_home(root)
        cls.storage_provider = cls.enterClassContext(conversation_storage_scope(cls.home))

    @property
    def invocations(self):
        return self.marker.read_text().splitlines() if self.marker.exists() else []

    def setUp(self):
        self.marker.unlink(missing_ok=True)
        self.receive_mode.unlink(missing_ok=True)

    def paired(self):
        for capability in (CHANNEL_RECEIVE_CAPABILITY, CHANNEL_SEND_CAPABILITY):
            grant_permission(
                home=self.home,
                storage_provider=self.storage_provider,
                caller_plugin_id=_PLUGIN,
                capability_name=capability,
                risk_class="high",
                command_origin="local.cli",
            )
        provider = self.calls.require_current(CHANNEL_RECEIVE_CAPABILITY)
        route_id = str(uuid4())
        session_id = str(uuid4())
        with (
            _channel_records(self.storage_provider, readonly=False) as (
                service,
                transactions,
            ),
            transactions.transaction() as scope,
        ):
            source = service.events.append(
                event_type="fixture.output",
                source="fixture",
                payload={},
                actor_id=CHANNEL_LOCAL_ACTOR,
            )
            service.branes.create_brane(
                brane_id=session_id, brane_type="core.conversation", source_event_id=source.id
            )
            service.events.append(
                event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                actor_id=CHANNEL_LOCAL_ACTOR,
                payload={"preset_id": route_id, "revision": "revision", "status": "active"},
            )
            config = ChannelRouteConfiguration(
                route_id,
                provider.provider_id,
                _PLUGIN,
                provider.runtime_artifact_revision,
                route_id,
                "chat",
                "person",
                session_id,
                route_id,
                "revision",
                {},
                True,
                True,
                True,
                direction="incoming",
            )
            service.create_route(config, actor_id=CHANNEL_LOCAL_ACTOR, scope=scope)
            service.transition_route(
                route_id,
                expected_revision=1,
                state="enabled",
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
        transport = _ChannelRouteTransport(self.calls, route_id)
        self.addCleanup(transport.close)
        return transport, source

    def invoke(self, *, current=lambda: True, origin="local.cli"):
        return self.calls.invoke(
            CHANNEL_INSPECT_CAPABILITY,
            {"schema_version": 1, "settings_json": "{}", "direction": "incoming"},
            command_origin=origin,
            require_authority=current,
        )

    def test_real_activation_and_grant_revocation_fence_invocation(self):
        self.assertEqual(self.invocations, [])
        with self.assertRaises(RemoteChannelUnavailable):
            self.invoke()
        self.assertEqual(self.invocations, [])
        grant = dict(
            home=self.home,
            storage_provider=self.storage_provider,
            caller_plugin_id=_PLUGIN,
            capability_name=CHANNEL_INSPECT_CAPABILITY,
            risk_class="high",
            command_origin="local.cli",
        )
        grant_permission(**grant)
        self.assertEqual(self.invoke()["destinations"], ())
        self.assertEqual(self.invocations, [CHANNEL_INSPECT_CAPABILITY])

        with self.assertRaises(RemoteChannelUnavailable):
            self.invoke(current=lambda: False)
        with self.assertRaises(RemoteChannelUnavailable):
            self.invoke(origin="remote.channel")
        self.assertEqual(self.invocations, [CHANNEL_INSPECT_CAPABILITY])
        revoke_permission(**grant)
        with self.assertRaises(RemoteChannelUnavailable):
            self.invoke()
        self.assertEqual(self.invocations, [CHANNEL_INSPECT_CAPABILITY])

    def test_native_setup_is_local_only_and_requires_critical_registered_grant(self):
        status = self.calls.invoke(
            CHANNEL_SETUP_INSPECT_CAPABILITY,
            {"schema_version": 1},
            command_origin="local.http",
            require_authority=lambda: True,
        )
        self.assertEqual(status["helper_state"], "missing")
        payload = {"schema_version": 1, "action_id": "open_messages", "settings_json": ""}
        for origin in ("remote.channel", "local.http"):
            with self.assertRaises(RemoteChannelUnavailable):
                self.calls.invoke(
                    CHANNEL_SETUP_ACTION_CAPABILITY,
                    payload,
                    command_origin=origin,
                    require_authority=lambda: True,
                )
        self.assertEqual(self.invocations, [CHANNEL_SETUP_INSPECT_CAPABILITY])
        grant = dict(
            home=self.home,
            storage_provider=self.storage_provider,
            caller_plugin_id=_PLUGIN,
            capability_name=CHANNEL_SETUP_ACTION_CAPABILITY,
            risk_class="critical",
            command_origin="local.cli",
        )
        grant_permission(**grant)
        self.addCleanup(lambda: revoke_permission(**grant))
        result = self.calls.invoke(
            CHANNEL_SETUP_ACTION_CAPABILITY,
            payload,
            command_origin="local.http",
            require_authority=lambda: True,
        )
        self.assertEqual(result["state"], "completed")
        result = self.calls.invoke(
            CHANNEL_SETUP_ACTION_CAPABILITY,
            {**payload, "action_id": "uncertain"},
            command_origin="local.http",
            require_authority=lambda: True,
        )
        self.assertEqual(result["state"], "outcome_unknown")
        self.assertEqual(
            self.invocations,
            [
                CHANNEL_SETUP_INSPECT_CAPABILITY,
                CHANNEL_SETUP_ACTION_CAPABILITY,
                CHANNEL_SETUP_ACTION_CAPABILITY,
            ],
        )

    def test_fixed_permission_bracket_rejects_a_substituted_storage_owner(self):
        self.paired()
        with (
            patch.object(self.calls, "_storage_provider", object()),
            self.assertRaises(RemoteChannelUnavailable),
        ):
            self.calls.require_current(CHANNEL_SEND_CAPABILITY)
        self.assertEqual(self.invocations, [])

    def test_canonical_dispatch_is_sent_once_and_survives_reopening(self):
        transport, source = self.paired()
        first = transport.send(
            source_event_id=source.id, purpose="answer", text="[Branespace] result"
        )
        self.assertEqual(first.state, "accepted")
        reopened = _ChannelRouteTransport(self.calls, transport.binding.route_id)
        self.addCleanup(reopened.close)
        second = reopened.send(
            source_event_id=source.id, purpose="answer", text="[Branespace] result"
        )
        self.assertEqual(first, second)
        self.assertEqual(self.invocations, [CHANNEL_SEND_CAPABILITY])

    def test_malformed_provider_result_is_durably_uncertain_and_not_retried(self):
        transport, source = self.paired()
        result = transport.send(
            source_event_id=source.id, purpose="answer", text="[Branespace] uncertain"
        )
        self.assertEqual(result.state, "outcome_unknown")
        again = transport.send(
            source_event_id=source.id, purpose="answer", text="[Branespace] uncertain"
        )
        self.assertEqual(again, result)
        self.assertEqual(self.invocations, [CHANNEL_SEND_CAPABILITY])

    def test_send_keeps_fresh_authority_after_contributed_string_validation(self):
        transport, source = self.paired()
        grant = dict(
            home=self.home,
            storage_provider=self.storage_provider,
            caller_plugin_id=_PLUGIN,
            capability_name=CHANNEL_SEND_CAPABILITY,
            risk_class="high",
            command_origin="local.cli",
        )

        class RevokingText(str):
            def startswith(self, *args, **kwargs):
                revoke_permission(**grant)
                return super().startswith(*args, **kwargs)

        with (
            patch(
                "branespace.kernel.services.permissions.remote_channels."
                "RemoteChannelAuthority.begin_delivery"
            ) as begin,
            self.assertRaises(RemoteChannelUnavailable),
        ):
            transport.send(
                source_event_id=source.id,
                purpose="answer",
                text=RevokingText("[Branespace] result"),
            )
        begin.assert_not_called()
        self.assertEqual(self.invocations, [])

    def test_send_rechecks_revocation_after_intent_without_replaying_its_dispatch(self):
        transport, source = self.paired()
        invoke = self.calls.invoke
        grant = dict(
            home=self.home,
            storage_provider=self.storage_provider,
            caller_plugin_id=_PLUGIN,
            capability_name=CHANNEL_SEND_CAPABILITY,
            risk_class="high",
            command_origin="local.cli",
        )

        def revoked(*args, **kwargs):
            revoke_permission(**grant)
            return invoke(*args, **kwargs)

        with patch.object(self.calls, "invoke", side_effect=revoked):
            result = transport.send(
                source_event_id=source.id, purpose="answer", text="[Branespace] result"
            )
        self.assertEqual(result.state, "outcome_unknown")
        self.assertEqual(self.invocations, [])
        grant_permission(**grant)
        again = transport.send(
            source_event_id=source.id, purpose="answer", text="[Branespace] result"
        )
        self.assertEqual(again, result)
        self.assertEqual(self.invocations, [])

    def test_receiver_failure_pauses_canonical_route_and_closes_send_authority(self):
        transport, source = self.paired()
        with self.assertRaises(RemoteChannelUnavailable):
            transport.listen()
        with _channel_records(self.storage_provider, readonly=False) as (service, _):
            self.assertEqual(service.route(transport.binding.route_id).state, "paused")
        with self.assertRaises(RemoteChannelUnavailable):
            transport.send(source_event_id=source.id, purpose="answer", text="[Branespace] blocked")
        self.assertEqual(self.invocations, [CHANNEL_RECEIVE_CAPABILITY])

    def test_receive_observation_allows_authority_check_to_finish_a_writer(self):
        from branespace.app.services.governance.remote_channels.operational import (
            ChannelReceiveObservation,
        )

        transport, _ = self.paired()
        validate = self.calls.require_current
        recorded = []

        def validate_with_writer(*args, **kwargs):
            provider = validate(*args, **kwargs)
            with self.storage_provider.session() as session, session.transaction():
                recorded.append(
                    session.events.append(
                        event_type="fixture.authority_checked",
                        source="fixture",
                        actor_id=CHANNEL_LOCAL_ACTOR,
                        payload={},
                    ).id
                )
            return provider

        with patch.object(self.calls, "require_current", side_effect=validate_with_writer):
            observation = ChannelReceiveObservation(transport)
        self.assertTrue(observation.key.startswith("channel-receive:"))
        self.assertEqual(len(recorded), 1)
        with self.storage_provider.session(readonly=True) as session, session.read_snapshot():
            self.assertIsNotNone(session.events.get_event(recorded[0]))

    def test_running_provider_reception_resolves_after_durable_admission_only(self):
        from branespace.app.services.governance.remote_channels.control import record_channel_notice
        from branespace.app.services.operational_failures.commands import read_active_failure

        failed, _ = self.paired()
        with self.assertRaises(RemoteChannelUnavailable):
            failed.listen()
        key = failed.receiver._observation.key
        original = read_active_failure(key, storage_provider=self.storage_provider)
        self.assertIsNotNone(original)
        with (
            _channel_records(self.storage_provider, readonly=False) as (authority, tx),
            tx.transaction() as scope,
        ):
            route = authority.route(failed.binding.route_id)
            authority.transition_route(
                route.configuration.route_id,
                expected_revision=route.revision,
                state="enabled",
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
        recovered = _ChannelRouteTransport(self.calls, failed.binding.route_id)
        self.addCleanup(recovered.close)
        self.receive_mode.touch()
        errors = []

        def listen():
            try:
                recovered.listen()
            except Exception as exc:
                errors.append(type(exc).__name__)

        listener = Thread(target=listen, daemon=True)
        listener.start()
        try:
            message, deadline = None, monotonic() + 10
            while message is None and monotonic() < deadline:
                message = recovered.receiver.take(timeout=0.1)
            self.assertIsNotNone(message)
            self.assertEqual(
                read_active_failure(key, storage_provider=self.storage_provider),
                original,
            )
            record_channel_notice(recovered, message)
            self.assertIsNone(read_active_failure(key, storage_provider=self.storage_provider))
            self.assertTrue(listener.is_alive())
        finally:
            recovered.close()
            listener.join(timeout=10)
        self.assertFalse(listener.is_alive())
        self.assertEqual(errors, [])


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL was not explicitly supplied",
)
class PostgreSQLChannelRuntimeTests(ChannelRuntimeTests):
    @classmethod
    def prepare_storage(cls, root):
        from tests.integration.substrate.persistence.test_conversation_storage import (
            PostgreSQLConversationStorageTests,
        )

        fixture = PostgreSQLConversationStorageTests()
        cls.addClassCleanup(fixture.doCleanups)
        fixture.setUp()
        cls.home, cls.storage_provider = fixture.home.resolve(), fixture.provider


if __name__ == "__main__":
    unittest.main()


class ChannelParticipantLifetimeTests(unittest.TestCase):
    def test_permission_cleanup_cannot_release_a_closed_channel_participant(self):
        # Closing a mount must not retire the shared class fixture of other tests.
        fixture = type("IsolatedChannelLifetimeFixture", (ChannelRuntimeTests,), {})
        fixture.setUpClass()
        self.addCleanup(fixture.doClassCleanups)
        case = fixture()
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.paired()
        provider = case.calls._storage_provider
        acquire = type(provider).permission_admission_facts
        observed = []

        def close_after_read(owner, request):
            facts = acquire(owner, request)
            observed.append(facts)
            case.calls.mounted._close_profile_preparations()
            return facts

        with (
            patch.object(type(provider), "permission_admission_facts", close_after_read),
            self.assertRaises(ValueError),
        ):
            case.calls.require_current(CHANNEL_SEND_CAPABILITY)
        self.assertEqual(len(observed), 1)
        self.assertEqual(case.invocations, [])
