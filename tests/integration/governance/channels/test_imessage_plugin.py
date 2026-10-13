"""Opt-in cross-repository transport rehearsal; never accesses Apple Messages.

BRANESPACE_IMESSAGE_SOURCE names the independent source candidate. This checks
actual activation, artifact loading and native subprocess I/O, not Agent Runs.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from uuid import uuid4

from branespace.app.services.extensions.runtime import load_and_mount_plugin_runtime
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
from branespace.kernel.domain.governance.channel_transport import (
    CHANNEL_INSPECT_CAPABILITY,
    CHANNEL_RECEIVE_CAPABILITY,
    CHANNEL_TRANSPORT_CAPABILITIES,
)
from branespace.kernel.domain.governance.remote_channels import (
    CHANNEL_LOCAL_ACTOR,
    ChannelRouteConfiguration,
)
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home, sqlite_storage_provider

_PLUGIN = "ai.branespace.channel.imessage"
_CHAT = {
    "id": 7,
    "guid": "iMessage;-;+15555550123",
    "identifier": "+15555550123",
    "service": "iMessage",
    "is_group": False,
    "participants": ["+15555550123"],
    "account_id": "fixture-account",
    "account_login": "fixture@example.invalid",
}
_HELPER = """
import json, sys
from datetime import UTC, datetime
chat = CHAT_VALUE
def emit(value):
    print(json.dumps({"jsonrpc":"2.0", **value}), flush=True)
for line in sys.stdin:
    value = json.loads(line)
    method, params = value["method"], value["params"]
    if method == "chats.list":
        emit({"id":value["id"], "result":{"chats":[chat]}})
    elif method == "watch.subscribe":
        assert not set(params) - {
            "chat_id", "since_rowid", "participants", "start", "end",
            "attachments", "include_reactions", "debounce_ms", "buffer_limit",
        }
        assert params["attachments"] is True and params["since_rowid"] == 0
        assert params["include_reactions"] is False
        emit({"id":value["id"], "result":{"subscription":1}})
        emit({"method":"message", "params":{"subscription":1, "message":{
            "guid":"fixture-guid", "chat_id":7, "chat_guid":chat["guid"],
            "is_group":False, "participants":chat["participants"], "is_from_me":False,
            "sender":chat["identifier"], "created_at":datetime.now(UTC).isoformat(),
            "attachments":[], "text":"Fixture phone request",
        }}})
    elif method == "send":
        with open(SEND_LOG, "a") as stream:
            stream.write(json.dumps(params)+"\\n")
        emit({"id":value["id"], "result":{
            "ok":True, "transport":"applescript", "service":"iMessage", "chat_guid":chat["guid"],
        }})
    else:
        raise AssertionError("unexpected fixture helper method")
"""


@unittest.skipUnless(
    os.environ.get("BRANESPACE_IMESSAGE_SOURCE"), "independent plugin source not selected"
)
class IMessagePluginRehearsal(unittest.TestCase):
    def test_loaded_plugin_receives_and_sends_once_through_canonical_route(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            home = initialized_home(root)
            sources = root / "plugins"
            sources.mkdir()
            repository = Path(__file__).resolve().parents[4]
            shutil.copytree(
                repository / "plugins/core.conversations", sources / "core.conversations"
            )
            shutil.copytree(
                Path(os.environ["BRANESPACE_IMESSAGE_SOURCE"]),
                sources / "channel.imessage",
                ignore=shutil.ignore_patterns(".git", "__pycache__", ".ruff_cache", ".venv"),
            )
            helper = root / "fake-imsg"
            sends = root / "sends.jsonl"
            script = (
                "#!"
                + sys.executable
                + "\n"
                + _HELPER.replace("CHAT_VALUE", repr(_CHAT)).replace("SEND_LOG", repr(str(sends)))
            )
            helper.write_text(script)
            helper.chmod(0o700)
            settings = {
                "helper_path": str(helper),
                "helper_digest": "sha256:" + hashlib.sha256(script.encode()).hexdigest(),
            }
            install_enable_activate_plugin(home, _PLUGIN, sources)
            mounted = load_and_mount_plugin_runtime(home=home, plugin_source_roots=(sources,))
            self.addCleanup(lambda: asyncio.run(mounted.stop()))
            calls = _ChannelProviderCalls(
                home=home, roots=(sources,), mounted=mounted, plugin_id=_PLUGIN, _guard=_GUARD
            )
            self.assertFalse(sends.exists())
            for capability in CHANNEL_TRANSPORT_CAPABILITIES:
                grant_permission(
                    home=home,
                    caller_plugin_id=_PLUGIN,
                    capability_name=capability,
                    risk_class="high",
                    command_origin="local.cli",
                )
            inspected = calls.invoke(
                CHANNEL_INSPECT_CAPABILITY,
                {
                    "schema_version": 1,
                    "settings_json": json.dumps(settings, sort_keys=True, separators=(",", ":")),
                    "direction": "incoming",
                },
                command_origin="local.cli",
                require_authority=lambda: True,
            )
            self.assertEqual(len(inspected["destinations"]), 1)
            destination = inspected["destinations"][0]
            route_id, session_id, profile_id = (str(uuid4()) for _ in range(3))
            provider = calls.require_current(CHANNEL_RECEIVE_CAPABILITY)
            with (
                _channel_records(sqlite_storage_provider(home), readonly=False) as (
                    service,
                    transactions,
                ),
                transactions.transaction() as scope,
            ):
                source = service.events.append(
                    event_type="fixture.output",
                    source="fixture",
                    actor_id=CHANNEL_LOCAL_ACTOR,
                    payload={"conversation_id": session_id, "text": "Fixture final response"},
                )
                service.branes.create_brane(
                    brane_id=session_id, brane_type="core.conversation", source_event_id=source.id
                )
                service.events.append(
                    event_type=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_CREATED_EVENT_TYPE,
                    source=SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_EVENT_SOURCE,
                    actor_id=CHANNEL_LOCAL_ACTOR,
                    payload={"preset_id": profile_id, "revision": "revision", "status": "active"},
                )
                config = ChannelRouteConfiguration(
                    route_id,
                    provider.provider_id,
                    _PLUGIN,
                    provider.runtime_artifact_revision,
                    destination["account_id"],
                    destination["chat_id"],
                    destination["participant_id"],
                    session_id,
                    profile_id,
                    "revision",
                    json.loads(destination["settings_json"]),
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
            transport = _ChannelRouteTransport(calls, route_id)
            outcome = []

            def listen():
                try:
                    outcome.append(transport.listen())
                except Exception as error:
                    outcome.append(type(error).__name__)

            worker = threading.Thread(target=listen, daemon=True)
            worker.start()
            try:
                incoming = None
                deadline = time.monotonic() + 5
                while incoming is None and time.monotonic() < deadline:
                    incoming = transport.receiver.take(timeout=0.25)
                self.assertIsNotNone(incoming, outcome)
                self.assertEqual(incoming.text, "Fixture phone request")
                self.assertEqual(incoming.chat_id, destination["chat_id"])
                result = transport.send(
                    source_event_id=source.id,
                    purpose="answer",
                    text="[Branespace] Fixture final response",
                )
                self.assertEqual(result.state, "accepted")
                repeated = transport.send(
                    source_event_id=source.id,
                    purpose="answer",
                    text="[Branespace] Fixture final response",
                )
                self.assertEqual(repeated, result)
                sent = [json.loads(line) for line in sends.read_text().splitlines()]
                self.assertEqual(len(sent), 1)
                self.assertEqual(sent[0]["chat_guid"], destination["chat_id"])
                self.assertIs(sent[0]["allow_sms_fallback"], False)
                self.assertEqual(sent[0]["transport"], "applescript")
            finally:
                transport.close()
                worker.join(timeout=3)
            self.assertFalse(worker.is_alive())
            self.assertEqual(outcome, [{"schema_version": 1, "state": "stopped"}])


if __name__ == "__main__":
    unittest.main()
