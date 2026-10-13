"""Channel host command handling and local CLI presentation boundaries."""

import io
import json
import unittest
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.cli.commands.common import channels
from branespace.app.services.governance.remote_channels import setup
from branespace.app.services.governance.remote_channels.commands import _ChannelProviderCalls
from branespace.app.services.governance.remote_channels.worker import ChannelConversationHost
from branespace.kernel.domain.governance.remote_channels import (
    ChannelRoute,
    ChannelRouteConfiguration,
)


class ChannelHostCliTests(unittest.TestCase):
    def test_pairing_keeps_answer_and_approval_disclosure_independent(self):
        calls = object.__new__(_ChannelProviderCalls)
        calls.home, calls.roots, calls.mounted, calls.plugin_id = (
            Path("/unused"),
            (),
            object(),
            "plugin",
        )
        calls.runtime = object()
        calls._storage_provider = object()
        destination = {
            "account_id": "account",
            "chat_id": "chat",
            "participant_id": "person",
            "settings_json": "{}",
            "direction": "incoming",
        }
        provider = SimpleNamespace(provider_id="provider", runtime_artifact_revision="release")
        profile = SimpleNamespace(record=SimpleNamespace(preset_id="profile", revision="revision"))
        sessions = SimpleNamespace(
            create_session=lambda **_: SimpleNamespace(
                session=SimpleNamespace(session_id="session"),
            )
        )
        authority = SimpleNamespace(create_route=lambda config, **_: config)
        tx = SimpleNamespace(transaction=nullcontext)
        with (
            patch.object(setup, "_channel_provider", return_value=provider),
            patch.object(setup, "inspect_channel_destinations", return_value=[destination]),
            patch.object(setup, "prepare_function_tool_profile", return_value=profile),
            patch.object(setup, "AgentSessionService", return_value=sessions),
            patch.object(
                setup,
                "_channel_records",
                side_effect=lambda _, **options: nullcontext((authority, tx)),
            ),
        ):
            for reply, review in ((True, False), (False, True)):
                config = setup.pair_channel(
                    calls,
                    destination=destination,
                    inspection_settings={},
                    profile_id="profile",
                    profile_revision="revision",
                    allow_submit=True,
                    allow_reply=reply,
                    allow_review=review,
                )
                self.assertIs(config.allow_reply, reply)
                self.assertIs(config.allow_review, review)

    def test_list_displays_frozen_route_settings_as_json(self):
        config = ChannelRouteConfiguration(
            "route",
            "provider",
            "plugin",
            "release",
            "account",
            "chat",
            "participant",
            "conversation",
            "profile",
            "revision",
            {"helper_path": "/fixture"},
            True,
            True,
            True,
            direction="incoming",
        )
        route = ChannelRoute(config, 1, "inactive", "event")
        out = io.StringIO()
        with (
            patch.object(channels, "plugin_source_roots_from_args", return_value=()),
            patch.object(channels, "select_core_storage"),
            patch.object(
                channels,
                "_channel_records",
                return_value=nullcontext(
                    (
                        SimpleNamespace(routes=lambda: (route,)),
                        None,
                    )
                ),
            ),
            redirect_stdout(out),
        ):
            result = channels.run(SimpleNamespace(home=Path("/unused"), channel_command="list"))
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(out.getvalue())[0]["configuration"], config.payload())

    def test_malformed_controls_never_start_worker_or_stop_host(self):
        # No initialized host internals: parsing must reject before touching any owner.
        host = object.__new__(ChannelConversationHost)
        for text in ("/approve", "/approve BAD", "/deny ALL", "/new extra", "/unknown"):
            with self.subTest(text=text):
                host.handle(SimpleNamespace(text=text))
