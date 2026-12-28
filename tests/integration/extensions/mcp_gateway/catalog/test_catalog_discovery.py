from __future__ import annotations

import asyncio
import copy
import pickle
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

    def test_dispatch_writer_rechecks_a_foreign_connection_change(self):
        self._disable_at_catalog_writer("mark_dispatch_started", foreign=True)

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
