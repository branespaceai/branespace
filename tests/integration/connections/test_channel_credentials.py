"""ADR-170 2026-09-28: channel transports use only their own declared connection."""

from __future__ import annotations

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
from branespace.app.services.governance.connections import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.governance.permissions.commands import grant_permission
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
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.governance.remote_channels import (
    CHANNEL_LOCAL_ACTOR,
    ChannelRouteConfiguration,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.secrets.recording_vault import RecordingReadWriteVault
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

_PLUGIN = "ai.example.credentialchannel"
_TYPE = _PLUGIN + ".connection.account"
_FOREIGN = "ai.example.other.connection.account"
_SECRET = "fixture-channel-token-value"
_CONTRACTS = {**CHANNEL_CONTRACT_DIGESTS, **CHANNEL_SETUP_CONTRACT_DIGESTS}
_RUNTIME = """
import json
from branespace.plugin_api.contracts.channels.text_v1 import (
    CHANNEL_CONTRACT_DIGESTS, CHANNEL_CONTRACT_STEWARD,
)
from branespace.plugin_api.contracts.channels.setup_v1 import (
    CHANNEL_SETUP_CONTRACT_DIGESTS, CHANNEL_SETUP_RISKS,
)
def probe(context, connection_type):
    try:
        connection = context.require_default_connection(connection_type)
        return connection.require_secret("token").reveal()
    except Exception as error:
        return type(error).__name__
def handle(request, context):
    with open(PROBE_LOG, "a") as stream:
        stream.write(json.dumps([request.capability_name, probe(context, OWN_TYPE),
                                 probe(context, FOREIGN_TYPE)]) + "\\n")
    if request.capability_name == "channel.setup.inspect":
        return {"schema_version": 1, "supported": True, "helper_state": "missing",
                "settings_json": "", "checks": [], "actions": [], "message": "Fixture."}
    if request.capability_name == "channel.send_text":
        return {"schema_version": 1, "state": "accepted"}
    return {"schema_version": 1, "destinations": []}
def register(context):
    for name, digest in {**CHANNEL_CONTRACT_DIGESTS, **CHANNEL_SETUP_CONTRACT_DIGESTS}.items():
        provider = PLUGIN + "." + name.removeprefix("channel.").replace(".", "_")
        context.provide_capability(provider_id=provider, capability_name=name,
                                   risk_class=CHANNEL_SETUP_RISKS.get(name, "high"), handler=handle)
        context.declare_provider_contract(provider_id=provider,
            steward_plugin_id=CHANNEL_CONTRACT_STEWARD, contract_id=name+".v1",
            contract_digest=digest)
"""


def _manifest():
    reference = lambda name, digest: {  # noqa: E731
        "steward_plugin_id": CHANNEL_CONTRACT_STEWARD,
        "contract_id": name + ".v1",
        "contract_digest": digest,
    }
    return {
        "id": _PLUGIN,
        "name": "Credential fixture channel",
        "version": "0.1.0",
        "type": "channel",
        "entrypoints": {"python": "credential_channel:register"},
        "runtime_artifacts": ["credential_channel.py"],
        "capabilities": {
            "requires": list(_CONTRACTS),
            "provides": [
                {
                    "name": name,
                    "risk_class": CHANNEL_SETUP_RISKS.get(name, "high"),
                    "contract_references": [reference(name, digest)],
                }
                for name, digest in _CONTRACTS.items()
            ],
            "contract_requirements": [
                {"name": name, "accepts": [reference(name, digest)]}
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
        "connection_types": [
            {
                "id": _TYPE,
                "display_name": "Fixture account",
                "aliases": ["fixture"],
                "settings_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {},
                    "required": [],
                },
                "secret_requirements": {
                    "token": {"kind": "bearer_token", "required": True, "display_name": "Token"},
                },
                "advertised_roles": ["channel.send_message"],
                "default_recommended": False,
            }
        ],
    }


class ChannelTransportCredentialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.folder.cleanup)
        root = Path(cls.folder.name)
        cls.home = initialized_home(root)
        cls.sources = root / "plugins"
        cls.sources.mkdir()
        repository = Path(__file__).resolve().parents[3]
        shutil.copytree(
            repository / "plugins/core.conversations", cls.sources / "core.conversations"
        )
        provider = cls.sources / "credential.fixture"
        provider.mkdir()
        cls.log = root / "probes.jsonl"
        (provider / "credential_channel.py").write_text(
            _RUNTIME.replace("PROBE_LOG", repr(str(cls.log)))
            .replace("OWN_TYPE", repr(_TYPE))
            .replace("FOREIGN_TYPE", repr(_FOREIGN))
            .replace("PLUGIN", repr(_PLUGIN))
        )
        (provider / "plugin.json").write_text(json.dumps(_manifest()))
        install_enable_activate_plugin(cls.home, _PLUGIN, cls.sources)
        cls.mounted = load_and_mount_plugin_runtime(
            home=cls.home, plugin_source_roots=(cls.sources,)
        )
        cls.addClassCleanup(lambda: asyncio.run(cls.mounted.stop()))
        cls.calls = _ChannelProviderCalls(
            home=cls.home,
            roots=(cls.sources,),
            mounted=cls.mounted,
            plugin_id=_PLUGIN,
            _guard=_GUARD,
        )
        connection = create_connection(
            storage_provider=sqlite_storage_provider(cls.home),
            home=cls.home,
            plugin_source_roots=(cls.sources,),
            connection_type_id=_TYPE,
            display_name="Fixture",
            settings={},
            secret_refs={"token": "env:FIXTURE_CHANNEL"},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        set_global_default_connection(
            storage_provider=sqlite_storage_provider(cls.home),
            home=cls.home,
            connection_type_id=_TYPE,
            connection_id=connection.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        for name in (
            CHANNEL_INSPECT_CAPABILITY,
            CHANNEL_SEND_CAPABILITY,
            CHANNEL_RECEIVE_CAPABILITY,
            CHANNEL_SETUP_INSPECT_CAPABILITY,
        ):
            grant_permission(
                home=cls.home,
                caller_plugin_id=_PLUGIN,
                capability_name=name,
                risk_class=CHANNEL_SETUP_RISKS.get(name, "high"),
                command_origin="local.cli",
            )

    def setUp(self):
        self.log.unlink(missing_ok=True)
        vault = RecordingReadWriteVault()
        vault.store_secret(SecretRef("env", "FIXTURE_CHANNEL"), SecretValue(_SECRET))
        registry = patch(
            "branespace.app.services.governance.capabilities.invocations.queries."
            "default_secret_vault_registry",
            return_value=vault,
        )
        registry.start()
        self.addCleanup(registry.stop)

    def probes(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_transport_calls_resolve_only_their_own_declared_connection(self):
        self.assertEqual(self.calls.connection_type_id, _TYPE)
        self.calls.invoke(
            CHANNEL_INSPECT_CAPABILITY,
            {"schema_version": 1, "settings_json": "{}", "direction": "incoming"},
            command_origin="local.cli",
            require_authority=lambda: True,
        )
        [(capability, own, foreign)] = self.probes()
        self.assertEqual((capability, own), (CHANNEL_INSPECT_CAPABILITY, _SECRET))
        self.assertEqual(foreign, "RuntimeConnectionResolutionError")

    def test_setup_calls_receive_no_credentials(self):
        self.calls.invoke(
            CHANNEL_SETUP_INSPECT_CAPABILITY,
            {"schema_version": 1},
            command_origin="local.http",
            require_authority=lambda: True,
        )
        [(capability, own, foreign)] = self.probes()
        self.assertEqual(capability, CHANNEL_SETUP_INSPECT_CAPABILITY)
        self.assertEqual((own, foreign), ("RuntimeConnectionResolutionError",) * 2)

    def test_canonical_send_resolves_credentials_inside_dispatch_custody(self):
        provider = self.calls.require_current(CHANNEL_RECEIVE_CAPABILITY)
        route_id, session_id = str(uuid4()), str(uuid4())
        with _channel_records(self.home) as (service, tx), tx.transaction() as scope:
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
            service.create_route(
                ChannelRouteConfiguration(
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
                ),
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
            service.transition_route(
                route_id,
                expected_revision=1,
                state="enabled",
                actor_id=CHANNEL_LOCAL_ACTOR,
                scope=scope,
            )
        transport = _ChannelRouteTransport(self.calls, route_id)
        self.addCleanup(transport.close)
        delivery = transport.send(
            source_event_id=source.id, purpose="answer", text="[Branespace] fixture"
        )
        self.assertEqual(delivery.state, "accepted")
        [(capability, own, _)] = self.probes()
        self.assertEqual((capability, own), (CHANNEL_SEND_CAPABILITY, _SECRET))


if __name__ == "__main__":
    unittest.main()
