from __future__ import annotations

import asyncio
import copy
import json
import pickle
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from branespace.app.services.extensions.runtime import mount_plugin_runtime
from branespace.app.services.governance.connections import (
    create_connection,
    disable_connection,
    update_connection,
)
from branespace.app.services.governance.connections.catalog.authority import RemoteCatalogAuthority
from branespace.app.services.governance.connections.catalog.context import (
    RemoteCatalogContextUnavailable,
)
from branespace.app.services.governance.connections.catalog.discovery import (
    RemoteCatalogDiscovery,
    RemoteCatalogDiscoveryUnavailable,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.connections.fixtures import last_event_sequence
from tests.support.extensions.mcp_gateway import (
    catalog_grant_command,
    fault_server,
    load_gateway,
    public_dns,
    reply,
    save_client_selection,
    tool,
)
from tests.support.substrate.home import sqlite_storage_provider

OWNER = "ai.branespace.integration.mcp"


class CatalogDiscoveryTests(unittest.TestCase):
    def setUp(self):
        if "runtime" not in vars(self):
            self.temp = tempfile.TemporaryDirectory()
            self.addCleanup(self.temp.cleanup)
            self.root = Path(self.temp.name).resolve()
            self.runtime, handlers = load_gateway(
                self.root,
                include_sources=True,
                include_catalog_caller=True,
            )
            self.gateway = handlers["mcp.catalog.read"].__wrapped__.__globals__
            self.http = self.gateway["http"]
            self.home, self.roots = self.root / "home", (self.root / "plugins",)
        self.now = [10.0]
        self.mounted = mount_plugin_runtime(
            home=self.home,
            loading_result=self.runtime,
            source_roots=self.roots,
        )
        self.addCleanup(lambda: asyncio.run(self.mounted.stop()))
        self.authority = RemoteCatalogAuthority(
            storage_provider=sqlite_storage_provider(
                self.home,
                expected_history=self.runtime._publication_metadata.history,
            ),
            home=self.home,
            plugin_source_roots=self.roots,
            mounted_runtime=self.mounted,
            monotonic=lambda: self.now[0],
        )
        self.addCleanup(self.authority.close)
        self.discovery = RemoteCatalogDiscovery(authority=self.authority)
        self.addCleanup(self.discovery.close)
        self.connection = create_connection(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            plugin_source_roots=self.roots,
            connection_type_id=OWNER + ".public",
            display_name="Disposable catalog discovery",
            settings={"endpoint": "https://mcp.example/endpoint"},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        self.query = {
            "source_id": OWNER + ".source.public",
            "connection_id": self.connection.connection_id,
        }
        options = self.authority.client_options(**self.query)
        save_client_selection(self.authority, query=self.query, options=options)
        self.inspection = self.authority.inspect(
            **self.query,
            remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
            option_id=options.options[0].option_id,
        )

    def authorize(self):
        catalog_grant_command(
            self.authority,
            action="authorize",
            authority_requirement_id=self.inspection.authority_requirement_id,
        )

    def discover(self):
        return self.discovery.discover(
            authority_requirement_id=self.inspection.authority_requirement_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

    def test_real_discover_journals_before_bytes_and_publishes_complete_catalog_after_commit(self):
        self.authorize()
        before = last_event_sequence(self.home)
        states = []
        database_dns = socket.getaddrinfo

        def behavior(body, headers):
            identity = self.discovery._live._record.payload["operation_id"]
            states.append(self.discovery.inspect_operation(operation_id=identity))
            if "cursor" not in body["params"]:
                return reply(body, {"tools": [tool("z")], "nextCursor": "next"})
            return reply(body, {"tools": [tool("a")]})

        with fault_server(self.http, behavior) as seen:
            # The gateway's synthetic DNS must preserve native DB resolution,
            # including the six-argument call used by the Oracle driver.
            native = ("127.0.0.1", 1521, socket.AF_UNSPEC, socket.SOCK_STREAM, 0, 0)
            self.assertEqual(socket.getaddrinfo(*native), database_dns(*native))
            self.assertEqual(
                self.http.socket.getaddrinfo("mcp.example", 443), public_dns("mcp.example", 443)
            )
            result = self.discover()
        self.assertEqual(result.status, "observed", result)
        self.assertEqual(result.dispatch_status, "started")
        self.assertEqual([item.status for item in states], ["dispatch_started", "dispatch_started"])
        self.assertEqual(len(seen), 2)
        self.assertEqual(last_event_sequence(self.home), before + 3)
        definitions = json.loads(result.response.payload["catalog_canonical_json"])
        self.assertEqual([row["remote_tool_id"] for row in definitions], ["a", "z"])
        with patch("socket.getaddrinfo", side_effect=AssertionError("inspection made a request")):
            self.assertEqual(self.discovery.observation(operation_id=result.operation_id), result)
            reopened = RemoteCatalogDiscovery(authority=self.authority)
            self.addCleanup(reopened.close)
            metadata = reopened.inspect_operation(operation_id=result.operation_id)
            self.assertEqual(metadata.status, "observed")
            self.assertIsNone(metadata.response)
        self.assertNotIn("catalog_canonical_json", repr(result))
        self.assertNotIn("https://", repr(result))

    def test_missing_grant_and_invalid_origin_fail_before_dns_or_reservation(self):
        before = last_event_sequence(self.home)
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("DNS was not authorized")
        ) as dns:
            with self.assertRaisesRegex(
                RemoteCatalogDiscoveryUnavailable, "^remote_catalog_authorization_required$"
            ):
                self.discover()
            with self.assertRaisesRegex(
                RemoteCatalogDiscoveryUnavailable, "^remote_catalog_command_not_allowed$"
            ):
                self.discovery.discover(authority_requirement_id={}, command_origin="model")
            dns.assert_not_called()
        self.assertEqual(last_event_sequence(self.home), before)
        for identity in ({}, [], True, "not-an-operation"):
            with (
                self.subTest(identity=identity),
                self.assertRaisesRegex(
                    RemoteCatalogDiscoveryUnavailable,
                    "^remote_catalog_observation_unavailable$",
                ),
            ):
                self.discovery.observation(operation_id=identity)

    def test_grant_revocation_before_marker_blocks_all_request_bytes(self):
        self.authorize()
        marker = self.discovery._mark

        def revoke(context):
            catalog_grant_command(
                self.authority,
                action="revoke",
                authority_requirement_id=self.inspection.authority_requirement_id,
            )
            return marker(context)

        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen,
            patch.object(self.discovery, "_mark", revoke),
        ):
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("rejected", "not_started"))
        self.assertEqual(seen, [])
        self.assertIsNone(result.response)

    def test_connection_edit_before_marker_rejects_old_operation(self):
        self.authorize()
        marker = self.discovery._mark

        def edit(context):
            update_connection(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                plugin_source_roots=self.roots,
                connection_id=self.connection.connection_id,
                display_name="Edited",
                settings={"endpoint": "https://mcp.example/changed"},
                secret_refs={},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            return marker(context)

        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})) as seen,
            patch.object(self.discovery, "_mark", edit),
        ):
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("rejected", "not_started"))
        self.assertEqual(seen, [])

    def _disable_at_catalog_writer(self, method, *, foreign):
        self.authorize()
        original = self.discovery._write
        changes = []

        def write(current_method, **fields):
            if current_method == method and not changes:
                changes.append(current_method)
                if foreign:
                    script = """
import sys
from pathlib import Path
from branespace.app.services.governance.connections import disable_connection
from tests.support.substrate.home import sqlite_storage_provider
home = Path(sys.argv[1])
disable_connection(home=home, connection_id=sys.argv[2], command_origin="local.cli",
                   storage_provider=sqlite_storage_provider(home))
"""
                    subprocess.run(
                        [
                            sys.executable,
                            "-c",
                            script,
                            str(self.home),
                            self.connection.connection_id,
                        ],
                        check=True,
                        capture_output=True,
                        text=True,
                        timeout=20,
                    )
                else:
                    disable_connection(
                        home=self.home,
                        connection_id=self.connection.connection_id,
                        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                        storage_provider=sqlite_storage_provider(self.home),
                    )
            return original(current_method, **fields)

        with (
            patch.object(self.discovery, "_write", write),
            fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})) as requests,
        ):
            result = self.discover()
        self.assertEqual(changes, [method])
        self.assertNotEqual(result.status, "observed")
        self.assertIsNone(result.response)
        self.assertEqual(len(requests), 0 if method == "mark_dispatch_started" else 1)
        self.assertEqual(
            result.dispatch_status,
            "not_started" if method == "mark_dispatch_started" else "started",
        )

    def test_dispatch_writer_rechecks_a_local_connection_change(self):
        self._disable_at_catalog_writer("mark_dispatch_started", foreign=False)

    def test_dispatch_writer_rechecks_a_foreign_connection_change(self):
        self._disable_at_catalog_writer("mark_dispatch_started", foreign=True)

    def test_observation_writer_rechecks_a_local_connection_change(self):
        self._disable_at_catalog_writer("observe", foreign=False)

    def test_observation_writer_rechecks_a_foreign_connection_change(self):
        self._disable_at_catalog_writer("observe", foreign=True)

    def test_host_dns_drift_at_marker_prevents_dispatch(self):
        self.authorize()
        check = self.discovery._network.require_current

        def changed(pin, *, deadline_ns):
            answers = public_dns("mcp.example", 443)
            answers[0] = (*answers[0][:-1], ("9.9.9.9", 443))
            with patch("socket.getaddrinfo", return_value=answers):
                return check(pin, deadline_ns=deadline_ns)

        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})) as seen,
            patch.object(self.discovery._network, "require_current", changed),
        ):
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("rejected", "not_started"))
        self.assertEqual(seen, [])

    def test_lost_marker_ack_preserves_possibly_dispatched_state_without_retry(self):
        self.authorize()
        write, markers = self.discovery._write, []

        def lost_ack(method, **fields):
            result = write(method, **fields)
            if method == "mark_dispatch_started":
                markers.append(result)
                raise RuntimeError("synthetic commit acknowledgement loss")
            return result

        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})) as seen,
            patch.object(self.discovery, "_write", lost_ack),
        ):
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("rejected", "started"))
        self.assertEqual(seen, [])
        self.assertEqual(len(markers), 1)
        self.assertIsNone(result.response)
        self.assertEqual(
            self.discovery.inspect_operation(operation_id=result.operation_id).status, "rejected"
        )

    def test_second_page_failure_never_publishes_a_prefix_or_retries(self):
        self.authorize()

        def behavior(body, _):
            if "cursor" not in body["params"]:
                return reply(
                    body, {"tools": [tool("prefix-must-not-escape")], "nextCursor": "next"}
                )
            return 200, "application/json", b'{"malformed":', []

        with fault_server(self.http, behavior) as seen:
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("rejected", "started"))
        self.assertEqual(len(seen), 2)
        self.assertIsNone(result.response)
        self.assertNotIn("prefix-must-not-escape", repr(result))
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.discovery.observation(operation_id=result.operation_id)

    def test_revocation_after_dispatch_prevents_catalog_admission(self):
        self.authorize()

        def behavior(body, _):
            catalog_grant_command(
                self.authority,
                action="revoke",
                authority_requirement_id=self.inspection.authority_requirement_id,
            )
            return reply(body, {"tools": [tool()]})

        with fault_server(self.http, behavior) as seen:
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("rejected", "started"))
        self.assertEqual(len(seen), 1)
        self.assertIsNone(result.response)

    def test_context_is_thread_affine_noncopyable_and_unusable_after_return(self):
        self.authorize()
        operation, retained, failures = self.gateway["_Operation"], [], []

        def capture(context, commitment):
            retained.append(context)
            for action in (copy.copy, copy.deepcopy, pickle.dumps):
                with self.assertRaises(RemoteCatalogContextUnavailable):
                    action(context)

            def foreign():
                try:
                    _ = context.endpoint_projection
                except RemoteCatalogContextUnavailable:
                    failures.append("foreign_thread")

            thread = Thread(target=foreign, daemon=True)
            thread.start()
            thread.join(1)
            self.assertFalse(thread.is_alive(), "foreign context access waited on provider locks")
            return operation(context, commitment)

        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})),
            patch.dict(self.gateway, {"_Operation": capture}),
        ):
            result = self.discover()
        self.assertEqual(result.status, "observed", result)
        self.assertEqual(failures, ["foreign_thread"])
        context = retained[0]
        for action in (
            lambda: context.endpoint_projection,
            lambda: context.mark_dispatch_started(
                context._record.payload["request_commitment_digest"]
            ),
            context.require_arguments_schema,
            lambda: context.require_secret("bearer_token"),
            context.require_oauth_access_token,
            lambda: context.admit_bearer_response(b"response"),
        ):
            with self.assertRaises(RemoteCatalogContextUnavailable):
                action()

    def test_live_operation_can_finish_after_original_options_expire_without_renewal(self):
        self.authorize()
        operation = self.gateway["_Operation"]

        def expire_options(context, commitment):
            self.now[0] += 61
            return operation(context, commitment)

        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})),
            patch.dict(self.gateway, {"_Operation": expire_options}),
        ):
            result = self.discover()
        self.assertEqual(result.status, "observed", result)
        self.assertEqual(self.discovery.observation(operation_id=result.operation_id), result)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("expired selection reused")),
            self.assertRaises(RemoteCatalogDiscoveryUnavailable),
        ):
            self.discover()

    def test_catalog_custody_is_finite_and_never_recovered_from_a_digest(self):
        self.authorize()
        with fault_server(self.http, lambda body, _: reply(body, {"tools": []})):
            result = self.discover()
        reopened = RemoteCatalogDiscovery(authority=self.authority)
        self.addCleanup(reopened.close)
        before = last_event_sequence(self.home)
        with patch("socket.getaddrinfo", side_effect=AssertionError("inspection rediscovers")):
            with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                reopened.observation(operation_id=result.operation_id)
            cutoff = self.discovery._observations[result.operation_id].cutoff_ns
            with (
                patch("time.monotonic_ns", return_value=cutoff),
                self.assertRaises(RemoteCatalogDiscoveryUnavailable),
            ):
                self.discovery.observation(operation_id=result.operation_id)
            self.assertLess(cutoff, time.monotonic_ns() + 300_000_000_001)
        self.assertEqual(last_event_sequence(self.home), before)
        self.assertEqual(
            reopened.inspect_operation(operation_id=result.operation_id).status, "observed"
        )

    def test_duplicate_marker_is_consumed_once_and_poisons_the_context(self):
        self.authorize()
        operation, cutoffs = self.gateway["_Operation"], []

        def duplicate(context, commitment):
            cutoff = context.mark_dispatch_started(commitment)
            cutoffs.append(cutoff)
            self.assertIs(type(cutoff), int)
            self.assertLess(time.monotonic_ns(), cutoff)
            self.assertLessEqual(cutoff, context._cutoff)
            with self.assertRaises(RemoteCatalogContextUnavailable):
                context.mark_dispatch_started(commitment)
            return operation(context, commitment)

        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})) as seen,
            patch.dict(self.gateway, {"_Operation": duplicate}),
        ):
            result = self.discover()
        self.assertEqual(len(cutoffs), 1)
        self.assertEqual((result.status, result.dispatch_status), ("rejected", "started"))
        self.assertEqual(seen, [])

    def test_unreadable_journal_after_marker_leaves_dispatch_unknown_and_reopenable(self):
        self.authorize()
        write, read, lost = self.discovery._write, self.discovery._read, []

        def lost_ack(method, **fields):
            result = write(method, **fields)
            if method == "mark_dispatch_started":
                lost.append(True)
                raise RuntimeError("synthetic acknowledgement failure")
            return result

        def unavailable(identity):
            if lost:
                raise RuntimeError("synthetic journal unavailable")
            return read(identity)

        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": []})) as seen,
            patch.object(self.discovery, "_write", lost_ack),
            patch.object(self.discovery, "_read", unavailable),
        ):
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("unavailable", "unknown"))
        self.assertEqual(seen, [])
        self.assertIsNone(result.response)
        current = self.discovery.inspect_operation(operation_id=result.operation_id)
        self.assertEqual((current.status, current.dispatch_status), ("dispatch_started", "started"))

    def test_lost_observation_ack_releases_no_content_despite_durable_observed_fact(self):
        self.authorize()
        write = self.discovery._write

        def lost_ack(method, **fields):
            result = write(method, **fields)
            if method == "observe":
                raise RuntimeError("synthetic acknowledgement failure")
            return result

        with (
            fault_server(self.http, lambda body, _: reply(body, {"tools": [tool()]})) as seen,
            patch.object(self.discovery, "_write", lost_ack),
        ):
            result = self.discover()
        self.assertEqual((result.status, result.dispatch_status), ("unavailable", "started"))
        self.assertIsNone(result.response)
        self.assertEqual(len(seen), 1)
        self.assertEqual(
            self.discovery.inspect_operation(operation_id=result.operation_id).status, "observed"
        )
        with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
            self.discovery.observation(operation_id=result.operation_id)

    def test_expired_operation_and_owner_close_before_return_release_no_catalog(self):
        self.authorize()
        for mode in ("expiry", "close"):

            def behavior(body, _, mode=mode):
                if mode == "expiry":
                    self.discovery._live._cutoff = time.monotonic_ns() - 1
                else:
                    self.discovery.close()
                return reply(body, {"tools": [tool()]})

            with self.subTest(mode=mode), fault_server(self.http, behavior) as seen:
                result = self.discover()
                self.assertEqual((result.status, result.dispatch_status), ("rejected", "started"))
                self.assertEqual(len(seen), 1)
                self.assertIsNone(result.response)

    def test_later_observed_catalog_drift_invalidates_older_custody_even_if_it_changes_back(self):
        self.authorize()
        another = RemoteCatalogDiscovery(authority=self.authority)
        self.addCleanup(another.close)
        names = iter(("original", "changed", "original"))
        with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool(next(names))]})):
            first = self.discover()
            second, third = (
                another.discover(
                    authority_requirement_id=self.inspection.authority_requirement_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                for _ in range(2)
            )
        self.assertEqual([item.status for item in (first, second, third)], ["observed"] * 3)
        with patch(
            "socket.getaddrinfo", side_effect=AssertionError("inspection must not rediscover")
        ):
            for owner, result in ((self.discovery, first), (another, second)):
                with self.assertRaises(RemoteCatalogDiscoveryUnavailable):
                    owner.observation(operation_id=result.operation_id)
            self.assertEqual(another.observation(operation_id=third.operation_id), third)

    def test_catalogs_for_distinct_connections_do_not_invalidate_each_other(self):
        self.authorize()
        names = iter(("first-server", "second-server"))
        with fault_server(self.http, lambda body, _: reply(body, {"tools": [tool(next(names))]})):
            first = self.discover()
            connection = create_connection(
                storage_provider=sqlite_storage_provider(self.home),
                home=self.home,
                plugin_source_roots=self.roots,
                connection_type_id=OWNER + ".public",
                display_name="Another connection",
                settings={"endpoint": "https://mcp.example/another"},
                secret_refs={},
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            query = dict(self.query, connection_id=connection.connection_id)
            options = self.authority.client_options(**query)
            save_client_selection(self.authority, query=query, options=options)
            inspection = self.authority.inspect(
                **query,
                remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
                option_id=options.options[0].option_id,
            )
            fields = dict(
                authority_requirement_id=inspection.authority_requirement_id,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            catalog_grant_command(
                self.authority,
                action="authorize",
                authority_requirement_id=inspection.authority_requirement_id,
            )
            second = self.discovery.discover(**fields)
        self.assertEqual((first.status, second.status), ("observed", "observed"))
        self.assertEqual(self.discovery.observation(operation_id=first.operation_id), first)
        self.assertEqual(self.discovery.observation(operation_id=second.operation_id), second)
