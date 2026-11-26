"""New phone tasks refresh expired saved MCP catalogs without renewing old Runs."""

import re
import time
import unittest
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.governance.connections.catalog.bindings import (
    RemoteFunctionToolPreparationExpired,
)
from branespace.app.services.governance.remote_channels import readiness
from branespace.kernel.domain.governance.scoped_permissions import (
    SCOPED_PERMISSION_GRANTED_EVENT_TYPE,
)
from branespace.kernel.ports.tools.catalog_operations import CatalogObservationChanged
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_preparation as remote_fixture,
)
from tests.integration.governance.channels import test_conversation_host as conversation
from tests.integration.governance.channels import test_run_start as startup
from tests.integration.governance.channels import test_submission as submission
from tests.integration.models.context.agent_fixture import (
    with_context_install,
    with_context_profile,
)
from tests.support.extensions.mcp_gateway import fault_server, reply, tool
from tests.support.substrate.home import sqlite_storage_provider


class ChannelSelectedCatalogBoundaryTests(unittest.TestCase):
    def test_admitted_channel_retains_complete_selected_group_and_rejects_selected_change(self):
        remote = remote_fixture.RemoteFunctionToolPreparationTests()
        self.addCleanup(remote.doCleanups)
        remote.setUp(remote_only=True, tool_names=("first", "second"))
        admitted = submission.RemoteSubmissionTests()
        self.addCleanup(admitted.doCleanups)
        case = submission.fixture.FunctionToolProfilePreparationTests
        arguments = case.arguments
        with (
            patch.object(case, "harness", return_value=remote.harness),
            patch.object(
                case,
                "arguments",
                lambda owner, harness: (
                    arguments(owner, harness) | {"remote_catalog": remote.catalog}
                ),
            ),
        ):
            admitted.setUp()
        # The existing fixture has a canonical paired route and typed intake;
        # only its channel transport is synthetic. No Run/approval is invented.
        admitted.transport.calls.mounted = remote.harness.mounted
        bindings = admitted.profile.record.document.function_tool_bindings.bindings
        value = bindings[0].payload
        target = readiness._Target(value["source_id"], remote.connection.connection_id, bindings)

        def active():
            with readiness._channel_records(admitted.transport.calls._storage_provider) as (
                authority,
                _,
            ):
                authority.require_active(
                    admitted.admission.binding.route_id, admitted.admission.binding.revision
                )

        owner = readiness._ChannelCatalogRefresh(
            remote.catalog,
            admitted.admission,
            admitted.profile.record,
            target,
            active,
            time.monotonic_ns() + 300_000_000_000,
            guard=readiness._GUARD,
        )
        original_profile = admitted.profile.record
        owner.require_current()
        with fault_server(
            remote.http,
            lambda body, _: reply(
                body,
                {
                    "tools": [tool("first"), tool("second"), tool("unselected")],
                },
            ),
        ):
            self.assertEqual(remote.catalog.discover(**remote.command).status, "observed")
        before = tuple(remote.harness.events.list_events())
        with patch("socket.getaddrinfo", side_effect=AssertionError("Currentness rediscovered")):
            owner.require_current()
        self.assertEqual(tuple(remote.harness.events.list_events()), before)
        self.assertEqual(readiness._profile(admitted.admission), original_profile)
        changed = tool("second") | {"description": "Changed selected description"}
        with fault_server(
            remote.http,
            lambda body, _: reply(
                body,
                {
                    "tools": [tool("first"), changed, tool("unselected")],
                },
            ),
        ):
            self.assertEqual(remote.catalog.discover(**remote.command).status, "observed")
        with self.assertRaises(CatalogObservationChanged):
            owner.require_current()
        self.assertEqual(remote.harness.requests(), [])


class ChannelCatalogReadinessTests(unittest.TestCase):
    def fixture(self, *, computer=False):
        remote = remote_fixture.RemoteFunctionToolPreparationTests()
        self.addCleanup(remote.doCleanups)
        source = startup.worker_fixture.WORKER_SOURCE.replace(
            "layout=base,", "layout=(*context.conversation_history_handles, *base),"
        )
        if computer:
            source = source.replace(
                "    transcript = None",
                """    transcript = None
    computer = context.execute_bound_computer(request={
        "schema_version": 1, "executable": "/bin/printf", "arguments": ["%s", "fixture"],
        "cwd": context.computer_plan["approved_cwd"]})
    if computer["response"]["outcome"] != "cancelled":
        raise RuntimeError("unexpected synthetic computer result")""",
            )
        profile = remote_fixture.fixture.FunctionToolProfilePreparationTests
        options = startup.model_fixture.fixture
        with (
            patch.object(startup.model_fixture, "WORKER_SOURCE", source),
            patch.object(options, "_install", with_context_install(options._install)),
            patch.object(profile, "harness", with_context_profile(profile.harness)),
        ):
            remote.setUp(remote_only=True, tool_names=("first",))
        arguments = profile.arguments
        with (
            patch.object(profile, "harness", return_value=remote.harness),
            patch.object(
                profile,
                "arguments",
                lambda owner, harness: (
                    arguments(owner, harness) | {"remote_catalog": remote.catalog}
                ),
            ),
        ):
            f, host, texts = conversation.ChannelConversationHostTests.fixture(self)
        # Restore the real route/generation fence; only the channel provider is synthetic.
        self.enterContext(
            patch.object(
                f.transport,
                "require_current",
                wraps=type(f.transport).require_current.__get__(f.transport),
            )
        )
        f.h.set_response(startup.worker_fixture.FINAL)
        return remote, f, host, texts

    def run_message(self, host, message):
        host.handle(message)
        if host._worker is not None:
            host._worker.join(timeout=60)
            self.assertFalse(host._worker.is_alive())

    def grants(self, f):
        return tuple(
            event.id
            for event in f.h.events.list_events()
            if event.event_type == SCOPED_PERMISSION_GRANTED_EVENT_TYPE
        )

    def test_expired_catalog_refreshes_once_then_original_computer_approval_and_reply(self):
        remote, f, host, texts = self.fixture(computer=True)
        saved, grants = f.h.preset, self.grants(f)
        previous = prepare_function_tool_profile(**remote.arguments()).remote_tools[0]
        witness = previous._readiness_revision
        delivered = host.controls.approvals.delivered

        def approve(action):
            delivered(action)
            self.assertFalse(f.h.computer_calls.exists())
            code = re.search(r"/approve ([A-Z2-9]{8})", texts[-1][1]).group(1)
            host.handle(
                replace(
                    f.message,
                    external_id=str(uuid4()),
                    created_at=datetime.now(UTC).isoformat(),
                    text=f"/approve {code}",
                )
            )

        with (
            patch("time.time_ns", return_value=remote.observation.expires_at_epoch_ms * 1_000_000),
            fault_server(
                remote.http, lambda body, _: reply(body, {"tools": [tool("first")]})
            ) as seen,
            patch.object(host.controls.approvals, "delivered", side_effect=approve),
        ):
            self.run_message(host, f.message)
            self.assertIsNotNone(host.last_terminal, texts)
            self.assertEqual(host.last_terminal.state.value, "completed", texts)
            self.assertEqual(len(seen), 1)
            self.assertEqual([body["method"] for _, _, body in seen], ["tools/list"])
            self.assertEqual([purpose for purpose, _ in texts], ["approval", "answer"])
            self.assertEqual(f.h.computer_calls.read_text(), "computer.execute called\n")
            self.assertEqual(len(f.h.requests()), 1)
            self.assertEqual(f.h.preset, saved)
            self.assertEqual(self.grants(f), grants)
            current = prepare_function_tool_profile(**remote.arguments()).remote_tools[0]
            self.assertEqual(current.binding, previous.binding)
            self.assertNotEqual(current._readiness_revision, witness)
            self.assertEqual(previous._readiness_revision, witness)
            with self.assertRaises(RemoteFunctionToolPreparationExpired):
                previous._require_lifetime_current()
            self.run_message(host, f.message)
            self.assertEqual(len(seen), 1)
            self.assertEqual(len(f.h.requests()), 1)
            self.assertEqual(f.h.computer_calls.read_text(), "computer.execute called\n")
            self.assertEqual([purpose for purpose, _ in texts], ["approval", "answer"])

    def catalog_events(self, f):
        return tuple(
            event
            for event in f.h.events.list_events()
            if event.event_type.startswith("kernel.agent_tool.catalog.")
        )

    def test_fresh_readiness_uses_saved_catalog_without_network(self):
        _, f, host, texts = self.fixture()
        before = self.catalog_events(f)
        with patch("socket.getaddrinfo", side_effect=AssertionError("fresh readiness made DNS")):
            self.run_message(host, f.message)
        self.assertIsNotNone(host.last_terminal, texts)
        self.assertEqual(host.last_terminal.state.value, "completed", texts)
        self.assertEqual(self.catalog_events(f), before)
        self.assertEqual(len(f.h.requests()), 1)
        self.assertEqual([purpose for purpose, _ in texts], ["answer"])
        self.assertFalse(f.h.computer_calls.exists())

    def test_changed_or_quarantined_catalog_never_starts_model_or_computer(self):
        for invalid_schema in (False, True):
            with self.subTest(invalid_schema=invalid_schema):
                remote, f, host, texts = self.fixture()
                selected = tool("first")
                if invalid_schema:
                    selected["inputSchema"] = {"type": "array"}
                else:
                    selected["description"] = "Changed selected tool definition."
                grants = self.grants(f)
                with (
                    patch(
                        "time.time_ns",
                        return_value=remote.observation.expires_at_epoch_ms * 1_000_000,
                    ),
                    fault_server(
                        remote.http,
                        lambda body, _, selected=selected: reply(body, {"tools": [selected]}),
                    ) as seen,
                ):
                    self.run_message(host, f.message)
                    self.assertEqual(len(seen), 1)
                    self.assertEqual(f.h.requests(), [])
                    self.assertFalse(f.h.computer_calls.exists())
                    self.assertIsNone(host.last_terminal)
                    self.assertEqual([purpose for purpose, _ in texts], ["status"])
                    self.assertEqual(self.grants(f), grants)
                    self.run_message(host, f.message)
                    self.assertEqual(len(seen), 1)
                    self.assertEqual(len(texts), 1)

    def test_revoked_catalog_grant_denies_before_refresh_or_model(self):
        from tests.support.extensions.mcp_gateway import catalog_grant_command

        remote, f, host, texts = self.fixture()
        catalog_grant_command(
            remote.authority,
            action="revoke",
            authority_requirement_id=remote.command["authority_requirement_id"],
        )
        before = self.catalog_events(f)
        with (
            patch("time.time_ns", return_value=remote.observation.expires_at_epoch_ms * 1_000_000),
            patch("socket.getaddrinfo", side_effect=AssertionError("revoked catalog made DNS")),
        ):
            self.run_message(host, f.message)
        self.assertEqual(self.catalog_events(f), before)
        self.assertEqual(f.h.requests(), [])
        self.assertFalse(f.h.computer_calls.exists())
        self.assertIsNone(host.last_terminal)
        self.assertEqual([purpose for purpose, _ in texts], ["status"])

    def test_unknown_refresh_dispatch_is_preserved_without_duplicate_retry(self):
        from branespace.app.services.governance.connections.catalog.discovery import (
            RemoteCatalogDiscovery,
        )

        remote, f, host, texts = self.fixture()
        write, read, lost = RemoteCatalogDiscovery._write, RemoteCatalogDiscovery._read, []

        def lost_ack(owner, method, **fields):
            result = write(owner, method, **fields)
            if method == "mark_dispatch_started":
                lost.append(owner)
                raise RuntimeError("synthetic acknowledgement failure")
            return result

        def unavailable(owner, identity):
            if owner in lost:
                raise RuntimeError("synthetic journal unavailable")
            return read(owner, identity)

        with (
            patch("time.time_ns", return_value=remote.observation.expires_at_epoch_ms * 1_000_000),
            fault_server(
                remote.http, lambda body, _: reply(body, {"tools": [tool("first")]})
            ) as seen,
            patch.object(RemoteCatalogDiscovery, "_write", lost_ack),
            patch.object(RemoteCatalogDiscovery, "_read", unavailable),
        ):
            self.run_message(host, f.message)
            self.assertEqual(len(lost), 1)
            self.assertEqual(seen, [])
            self.assertIsNone(host.last_terminal)
            self.assertEqual(f.h.requests(), [])
            self.assertFalse(f.h.computer_calls.exists())
            self.assertEqual([purpose for purpose, _ in texts], ["status"])
            self.assertIn("could not be confirmed", texts[0][1])
            self.assertIn("will not be retried automatically", texts[0][1])
            self.run_message(host, f.message)
            self.assertEqual(len(lost), 1)
            self.assertEqual(seen, [])
            self.assertEqual(len(texts), 1)
        latest = remote.catalog.inspect_latest(
            source_id="ai.branespace.integration.mcp.source.public",
            connection_id=remote.connection.connection_id,
        )
        self.assertEqual((latest.status, latest.dispatch_status), ("dispatch_started", "started"))
        before = self.catalog_events(f)
        with (
            patch("time.time_ns", return_value=remote.observation.expires_at_epoch_ms * 1_000_000),
            patch("socket.getaddrinfo", side_effect=AssertionError("unknown refresh retried DNS")),
        ):
            self.run_message(host, replace(f.message, external_id=str(uuid4())))
        self.assertEqual(self.catalog_events(f), before)
        self.assertEqual(f.h.requests(), [])
        self.assertFalse(f.h.computer_calls.exists())
        self.assertIsNone(host.last_terminal)
        self.assertEqual(len(texts), 2)
        self.assertIn("will not be retried automatically", texts[-1][1])

    def test_uncertain_oauth_renewal_preserves_the_connection_recovery_reason(self):
        from branespace.app.services.governance.connections.catalog.credentials import (
            RemoteCatalogOAuthRecoveryRequired,
        )
        from branespace.app.services.governance.remote_channels import readiness

        remote, f, host, texts = self.fixture()
        before = self.catalog_events(f)
        with (
            patch("time.time_ns", return_value=remote.observation.expires_at_epoch_ms * 1_000_000),
            patch.object(
                readiness._ChannelCatalogRefresh,
                "refresh",
                side_effect=RemoteCatalogOAuthRecoveryRequired,
            ) as refresh,
            patch("socket.getaddrinfo", side_effect=AssertionError("recovery performed DNS")),
        ):
            self.run_message(host, f.message)
        self.assertEqual(refresh.call_count, 1)
        self.assertEqual(self.catalog_events(f), before)
        self.assertEqual(f.h.requests(), [])
        self.assertIsNone(host.last_terminal)
        self.assertEqual([purpose for purpose, _ in texts], ["status"])
        self.assertIn("could not be confirmed", texts[0][1])
        self.assertIn("will not be retried automatically", texts[0][1])

    def test_stop_cancel_or_route_revocation_before_refresh_prevents_dispatch(self):
        from branespace.app.services.governance.remote_channels import readiness
        from branespace.app.services.governance.remote_channels.queries import _channel_records

        for mutation in ("stop", "cancel", "revoke"):
            with self.subTest(mutation=mutation):
                remote, f, host, _ = self.fixture()
                current = readiness._ChannelCatalogRefresh.require_current
                changed = []
                before = self.catalog_events(f)

                def change_then_check(
                    refresh,
                    *args,
                    changed=changed,
                    mutation=mutation,
                    host=host,
                    f=f,
                    current=current,
                    **kwargs,
                ):
                    if not changed:
                        changed.append(mutation)
                        if mutation == "stop":
                            host.request_stop()
                        elif mutation == "cancel":
                            host.handle(
                                replace(f.message, external_id=str(uuid4()), text="/cancel")
                            )
                        else:
                            with (
                                _channel_records(
                                    sqlite_storage_provider(f.h.home), readonly=False
                                ) as (authority, tx),
                                tx.transaction() as s,
                            ):
                                authority.transition_route(
                                    f.transport.binding.route_id,
                                    expected_revision=f.transport.binding.revision,
                                    state="revoked",
                                    actor_id="local.node.operator",
                                    scope=s,
                                )
                    return current(refresh, *args, **kwargs)

                with (
                    patch(
                        "time.time_ns",
                        return_value=remote.observation.expires_at_epoch_ms * 1_000_000,
                    ),
                    patch.object(
                        readiness._ChannelCatalogRefresh, "require_current", change_then_check
                    ),
                    patch(
                        "socket.getaddrinfo",
                        side_effect=AssertionError("closed preflight made DNS"),
                    ),
                ):
                    self.run_message(host, f.message)
                self.assertEqual(changed, [mutation])
                self.assertEqual(self.catalog_events(f), before)
                self.assertEqual(f.h.requests(), [])
                self.assertFalse(f.h.computer_calls.exists())
                self.assertIsNone(host.last_terminal)

    def test_route_revoked_after_reservation_blocks_catalog_dispatch(self):
        from branespace.app.services.governance.connections.catalog.context import _CatalogContext
        from branespace.app.services.governance.remote_channels.queries import _channel_records

        remote, f, host, _ = self.fixture()
        mark, changed = _CatalogContext.mark_dispatch_started, []
        before = self.catalog_events(f)

        def revoke_then_mark(context, commitment):
            self.assertFalse(changed)
            changed.append(True)
            with (
                _channel_records(sqlite_storage_provider(f.h.home), readonly=False) as (
                    authority,
                    tx,
                ),
                tx.transaction() as scope,
            ):
                authority.transition_route(
                    f.transport.binding.route_id,
                    expected_revision=f.transport.binding.revision,
                    state="revoked",
                    actor_id="local.node.operator",
                    scope=scope,
                )
            return mark(context, commitment)

        with (
            patch("time.time_ns", return_value=remote.observation.expires_at_epoch_ms * 1_000_000),
            fault_server(
                remote.http, lambda body, _: reply(body, {"tools": [tool("first")]})
            ) as seen,
            patch.object(_CatalogContext, "mark_dispatch_started", revoke_then_mark),
        ):
            self.run_message(host, f.message)
        self.assertEqual(changed, [True])
        self.assertEqual(seen, [])
        added = [event.event_type for event in self.catalog_events(f)[len(before) :]]
        self.assertIn("kernel.agent_tool.catalog.reserved", added)
        self.assertNotIn("kernel.agent_tool.catalog.dispatch_started", added)
        self.assertEqual(f.h.requests(), [])
        self.assertFalse(f.h.computer_calls.exists())
        self.assertIsNone(host.last_terminal)

    def test_remote_origin_and_counterfeit_refresh_cannot_enter_public_catalog_commands(self):
        from types import SimpleNamespace

        from branespace.app.services.governance.connections.catalog.discovery import (
            RemoteCatalogDiscovery,
            RemoteCatalogDiscoveryUnavailable,
        )

        catalog = object.__new__(RemoteCatalogDiscovery)
        with (
            patch.object(
                catalog, "_discover_command", side_effect=AssertionError("command body reached")
            ) as command,
            patch("socket.getaddrinfo", side_effect=AssertionError("unadmitted command made DNS")),
        ):
            with self.assertRaisesRegex(RemoteCatalogDiscoveryUnavailable, "command_not_allowed"):
                catalog.discover(
                    authority_requirement_id="fixture", command_origin="remote.channel"
                )
            with self.assertRaisesRegex(RemoteCatalogDiscoveryUnavailable, "command_not_allowed"):
                catalog.discover_command(
                    authority_requirement_id="fixture",
                    source_id="fixture",
                    connection_id="fixture",
                    expected_selection_revision=1,
                    expected_grant_revision=1,
                    idempotency_key="fixture",
                    command_origin="remote.channel",
                )
            counterfeit = SimpleNamespace(catalog=catalog, require_current=lambda: None)
            with self.assertRaisesRegex(
                RemoteCatalogDiscoveryUnavailable, "channel_authority_unavailable"
            ):
                catalog._discover_for_channel(counterfeit)
            command.assert_not_called()

    def test_concurrent_unresolved_catalog_after_inspection_blocks_remote_refresh(self):
        from branespace.app.services.governance.connections.catalog.discovery import (
            RemoteCatalogDiscovery,
        )
        from branespace.kernel.domain.substrate.json_values import to_json_compatible
        from branespace.kernel.domain.tools.remote.operations import CatalogOperationRecord

        remote, f, host, texts = self.fixture()
        fields = to_json_compatible(
            remote.catalog._read(remote.observation.operation_id).record.payload
        )
        fields.update(
            operation_id=str(uuid4()),
            nonce=str(uuid4()),
            issued_at_epoch_ms=remote.observation.expires_at_epoch_ms,
            deadline_epoch_ms=remote.observation.expires_at_epoch_ms + 60_000,
        )
        concurrent = CatalogOperationRecord(fields)
        inspect, reserved = RemoteCatalogDiscovery.inspect_latest, []
        before = self.catalog_events(f)

        def reserve_after_inspection(catalog, **query):
            result = inspect(catalog, **query)
            if not reserved:
                reserved.append(remote.catalog._write("reserve", record=concurrent))
            return result

        with (
            patch("time.time_ns", return_value=remote.observation.expires_at_epoch_ms * 1_000_000),
            patch.object(RemoteCatalogDiscovery, "inspect_latest", reserve_after_inspection),
            patch("socket.getaddrinfo", side_effect=AssertionError("concurrent catalog made DNS")),
        ):
            self.run_message(host, f.message)
        self.assertEqual(len(reserved), 1)
        added = self.catalog_events(f)[len(before) :]
        self.assertEqual(
            [event.event_type for event in added], ["kernel.agent_tool.catalog.reserved"]
        )
        self.assertEqual(added[0].payload["operation_id"], fields["operation_id"])
        self.assertEqual(f.h.requests(), [])
        self.assertFalse(f.h.computer_calls.exists())
        self.assertIsNone(host.last_terminal)
        self.assertEqual([purpose for purpose, _ in texts], ["status"])
        self.assertIn("will not be retried automatically", texts[0][1])
