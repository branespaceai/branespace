"""Installed plugin → fake phone → real Run/approval → canonical reply.

Only Apple Messages, the model and the computer provider are synthetic.
Activation, local pairing/grants, RPC, intake, session, Run and receipts are real.
"""

import asyncio
import hashlib
import json
import os
import shutil
import sys
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_channel_grants,
)
from branespace.app.services.governance.permissions.commands import grant_permission
from branespace.app.services.governance.remote_channels.queries import _channel_records
from branespace.app.services.governance.remote_channels.setup import (
    _ChannelGrantReview,
    channel_provider_calls,
    inspect_channel_destinations,
    pair_channel,
)
from branespace.app.services.governance.remote_channels.supervisor import ChannelHostSupervisor
from branespace.kernel.domain.governance.channel_transport import CHANNEL_TRANSPORT_CAPABILITIES
from branespace.kernel.domain.governance.remote_channels import ChannelHostPolicy
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.governance.channels import test_imessage_plugin as transport_fixture
from tests.integration.governance.channels import test_run_start as startup
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import sqlite_storage_provider

_HELPER = """
import json, re, sys, threading, time
from pathlib import Path
from datetime import UTC, datetime
chat = CHAT_VALUE
control = Path(CONTROL_FILE)
lock = threading.Lock()
def emit(value):
    with lock:
        print(json.dumps({"jsonrpc":"2.0", **value}), flush=True)
def message(text, guid):
    emit({"method":"message", "params":{"subscription":1, "message":{
        "guid":guid, "chat_id":7, "chat_guid":chat["guid"], "is_group":False,
        "participants":chat["participants"], "is_from_me":False, "sender":chat["identifier"],
        "created_at":datetime.now(UTC).isoformat(), "attachments":[], "text":text}}})
def phone():
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if control.exists():
            time.sleep(0.3)
            message(control.read_text(), "fixture-approval-guid")
            return
        time.sleep(0.05)
for line in sys.stdin:
    request = json.loads(line)
    method, params = request["method"], request["params"]
    if method == "chats.list":
        emit({"id":request["id"], "result":{"chats":[chat]}})
    elif method == "watch.subscribe":
        assert not set(params) - {
            "chat_id", "since_rowid", "participants", "start", "end",
            "attachments", "include_reactions", "debounce_ms", "buffer_limit",
        }
        assert params["attachments"] is True and params["since_rowid"] == 0
        assert params["include_reactions"] is False
        emit({"id":request["id"], "result":{"subscription":1}})
        message("Run the synthetic computer check.", "fixture-input-guid")
        threading.Thread(target=phone, daemon=True).start()
    elif method == "send":
        with open(SEND_LOG, "a") as stream:
            stream.write(json.dumps(params)+"\\n")
        code = re.search(r"/approve ([A-Z2-9]{8})", params["text"])
        if code:
            control.write_text("/approve " + code.group(1))
        emit({"id":request["id"], "result":{
            "ok":True, "transport":"applescript", "service":"iMessage", "chat_guid":chat["guid"]}})
    else:
        raise AssertionError("unexpected helper call")
"""


@unittest.skipUnless(
    os.environ.get("BRANESPACE_IMESSAGE_SOURCE"), "independent plugin source not selected"
)
class InstalledChannelConversationTests(unittest.TestCase):
    def test_installed_plugin_full_remote_computer_approval_and_reply(self):
        original = profile_fixture._write_computer_plugin

        def install(source_root, **kwargs):
            original(source_root, **kwargs)
            home = kwargs["call_log_path"].parent
            for name in ("core.conversations", "core.artifacts"):
                shutil.copytree(
                    profile_fixture.REPOSITORY_ROOT / "plugins" / name, source_root / name
                )
            shutil.copytree(
                os.environ["BRANESPACE_IMESSAGE_SOURCE"],
                source_root / "channel.imessage",
                ignore=shutil.ignore_patterns(".git", "__pycache__", ".ruff_cache", ".venv"),
            )
            install_enable_activate_plugin(home, transport_fixture._PLUGIN, source_root)

        worker = startup.worker_fixture.WORKER_SOURCE.replace(
            "    transcript = None",
            """    transcript = None
    context.execute_bound_computer(request={
        "schema_version": 1, "executable": "/bin/printf", "arguments": ["%s", "fixture"],
        "cwd": context.computer_plan["approved_cwd"]})""",
        )
        fixture = profile_fixture.FunctionToolProfilePreparationTests()
        self.addCleanup(fixture.doCleanups)
        with (
            patch.object(profile_fixture, "_write_computer_plugin", side_effect=install),
            patch.object(startup.model_fixture, "WORKER_SOURCE", worker),
        ):
            h = fixture.harness()
        self.addCleanup(lambda: asyncio.run(h.mounted.stop()))
        h.set_response(startup.worker_fixture.FINAL)
        sends, helper = h.home / "synthetic-sends.jsonl", h.home / "fake-imsg"
        script = (
            "#!"
            + sys.executable
            + "\n"
            + _HELPER.replace("CHAT_VALUE", repr(transport_fixture._CHAT))
            .replace("CONTROL_FILE", repr(str(h.home / "phone-control")))
            .replace("SEND_LOG", repr(str(sends)))
        )
        helper.write_text(script)
        helper.chmod(0o700)
        settings = {
            "helper_path": str(helper),
            "helper_digest": "sha256:" + hashlib.sha256(script.encode()).hexdigest(),
        }
        calls = channel_provider_calls(
            home=h.home, roots=(h.root,), mounted=h.mounted, plugin_id=transport_fixture._PLUGIN
        )
        for capability in CHANNEL_TRANSPORT_CAPABILITIES:
            grant_permission(
                home=h.home,
                caller_plugin_id=transport_fixture._PLUGIN,
                capability_name=capability,
                risk_class="high",
                command_origin="local.cli",
                actor_id="local.node.operator",
            )
        destinations = inspect_channel_destinations(calls, settings=settings, direction="incoming")
        _, request, _ = startup.values.payloads()
        request["computer_predicates"][0]["approval_requirement"] = "per_operation"
        paired = pair_channel(
            calls,
            destination=destinations[0],
            inspection_settings=settings,
            profile_id=h.preset.preset_id,
            profile_revision=h.preset.revision,
            allow_submit=True,
            allow_reply=True,
            allow_review=True,
            host_policy=ChannelHostPolicy(request["computer_predicates"], 1, 600),
        )
        with (
            _channel_records(sqlite_storage_provider(h.home), readonly=False) as (authority, tx),
            tx.transaction() as scope,
        ):
            authority.transition_route(
                paired.configuration.route_id,
                expected_revision=paired.revision,
                state="enabled",
                actor_id="local.node.operator",
                scope=scope,
            )
        review = _ChannelGrantReview(calls, paired.configuration.route_id)
        with prepare_function_tool_channel_grants(
            **fixture.arguments(h),
            review=review,
            predicate_count=1,
            computer_allowance=1,
            delegation_lifetime_seconds=600,
        ) as roles:
            grants = FunctionToolProfileAuthority.from_prepared_roles(roles)
            try:
                snapshot = grants.inspect()
                grants.authorize_all(
                    grant_requirements_snapshot_id=snapshot.grant_requirements_snapshot_id,
                    expected_preset_revision=snapshot.preset_revision,
                    idempotency_key=str(uuid4()),
                    command_origin="local.cli",
                )
            finally:
                grants.close()
        supervisor = ChannelHostSupervisor(
            storage_provider=sqlite_storage_provider(h.home),
            home=h.home,
            roots=(h.root,),
            mounted=h.mounted,
        )
        supervisor.start()
        self.assertEqual(supervisor.status(paired.configuration.route_id).state, "listening")
        host = supervisor._hosts[paired.configuration.route_id].host
        try:
            deadline = time.monotonic() + 45
            while time.monotonic() < deadline and (
                host.last_terminal is None or host._worker.is_alive()
            ):
                time.sleep(0.05)
        finally:
            supervisor.stop()
        self.assertIsNotNone(host.last_terminal)
        self.assertEqual(
            host.last_terminal.state.value,
            "completed",
            {
                "control_written": (h.home / "phone-control").exists(),
                "send_count": len(sends.read_text().splitlines()) if sends.exists() else 0,
            },
        )
        self.assertEqual(h.computer_calls.read_text(), "computer.execute called\n")
        sent = [json.loads(line) for line in sends.read_text().splitlines()]
        self.assertEqual(len(sent), 2)
        self.assertIn("/approve ", sent[0]["text"])
        self.assertIn("/bin/printf", sent[0]["text"])
        self.assertEqual(
            sent[1]["text"], "[Branespace] " + startup.worker_fixture.FINAL["assistant_text"]
        )
        self.assertEqual(len(h.requests()), 1)
        # A new host receives the same synthetic external message identity with
        # fresh transport metadata. Durable admission prevents a second Run/reply.
        restarted = ChannelHostSupervisor(
            storage_provider=sqlite_storage_provider(h.home),
            home=h.home,
            roots=(h.root,),
            mounted=h.mounted,
        )
        restarted.start()
        host = restarted._hosts[paired.configuration.route_id].host
        try:
            deadline = time.monotonic() + 5
            while host._worker is None and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertIsNotNone(host._worker)
            host._worker.join(timeout=5)
            self.assertFalse(host._worker.is_alive())
            self.assertIsNone(host.last_terminal)
            self.assertEqual(len(h.requests()), 1)
            self.assertEqual(len(sends.read_text().splitlines()), 2)
        finally:
            restarted.stop()
