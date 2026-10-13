"""Real activation and handler custody; dispatch consent/networking are explicit fixtures."""

from __future__ import annotations

import copy
import json
import pickle
import shutil
import socketserver
import ssl
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch

from branespace.app.runtime.oauth import metadata_http
from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.extensions.runtime.facets.authorization_metadata import (
    normalize_authorization_metadata,
    require_current_metadata_adapter,
)
from branespace.app.services.extensions.runtime.facets.authorization_profiles import (
    require_current_authorization_profile,
)
from branespace.app.services.extensions.runtime.loading.dtos import PluginRuntimeLoadState
from branespace.app.services.governance.authorizations.custody.metadata import (
    OAuthMetadataCustody,
    OAuthMetadataCustodyUnavailable,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_AUTHORIZATION_PROFILE_ID,
    OAUTH_METADATA_READ,
    STANDARD_OAUTH_AUTHORIZATION_PROFILE,
    OAuthMetadataReadRequest,
    OAuthPublicMetadataDocument,
    OAuthPublicMetadataRequest,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import (
    OAuthMetadataHttpResponse,
    OAuthPrivateMetadataResult,
)
from tests.contract.authorization.protocol.test_oauth_contracts import request
from tests.contract.authorization.protocol.test_oauth_metadata import (
    SOURCE,
    document,
    resource_document,
)
from tests.support.extensions.contract_sidecars import install_and_activate
from tests.support.extensions.mcp_gateway import public_dns
from tests.support.plugins.catalog import conformance_plugin_directory
from tests.unit.connections.test_oauth_metadata_http import FakeTlsSocket
from tests.unit.connections.test_oauth_metadata_http import response as http_response


class OAuthMetadataProviderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="branespace-oauth-metadata-")
        cls.addClassCleanup(temporary.cleanup)
        root = Path(temporary.name).resolve()
        home = ensure_home(root / "home")
        from branespace.app.runtime.storage.selection import initialize_selected_core

        initialize_selected_core(home)
        plugins = root / "plugins"
        for name in ("core.connections", "integration.mcp"):
            source = plugins / name
            shutil.copytree(conformance_plugin_directory(name), source)
            manifest_path = source / "plugin.json"
            manifest = PluginManifest.from_mapping(json.loads(manifest_path.read_text()))
            revision = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id=manifest.id,
                source_root=source,
                artifact_paths=manifest.runtime_artifacts,
            ).runtime_artifact_revision
            install_and_activate(
                app_home=home,
                source_root=plugins,
                manifest_path=manifest_path,
                manifest=manifest,
                runtime_artifact_revision=revision,
            )
        from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
            SQLiteConversationStorageProvider,
        )

        cls.runtime = load_plugin_runtime_providers(
            home=home,
            plugin_source_roots=(plugins,),
            storage_provider=SQLiteConversationStorageProvider(database_path(home)),
        )
        handlers = tuple(
            handler
            for handler in cls.runtime.provider_handlers
            if handler.provider_id == OAUTH_METADATA_READ.provider_id
        )
        if len(handlers) != 1 or handlers[0].provider_id != OAUTH_METADATA_READ.provider_id:
            raise AssertionError(
                [(item.plugin_id, item.state, item.detail) for item in cls.runtime.plugin_results]
            )
        cls.read_metadata = staticmethod(handlers[0].handler)

    def setUp(self):
        self.sent = OAuthMetadataReadRequest(
            request() | {"deadline_epoch_ms": time.time_ns() // 1_000_000 + 30_000}
        )
        self.body = json.dumps(resource_document()).encode()
        self.calls = []

    def adapter(self, runtime=None, **changes):
        (facet,) = self.runtime.authorization_metadata_adapters
        value = facet.descriptor.payload
        arguments = {
            "adapter_id": value["adapter_id"],
            "descriptor_digest": facet.descriptor.digest,
            "connection_type_owner_plugin_id": value["connection_type_owner_plugin_id"],
            "connection_type_id": value["connection_type_id"],
            "connection_type_declaration_digest": value["connection_type_declaration_digest"],
            "profile_id": value["authorization_profile_id"],
            "profile_digest": value["authorization_profile_digest"],
        }
        return require_current_metadata_adapter(
            self.runtime if runtime is None else runtime, **(arguments | changes)
        )

    def test_actual_adapter_preserves_complete_public_metadata_and_has_no_capability(self):
        facet = self.adapter()
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("unapproved metadata did DNS")),
            self.assertRaisesRegex(RuntimeError, "^oauth_metadata_unavailable$"),
        ):
            self.read_metadata(self.sent, None)
        self.assertFalse(self.calls)
        supplied = document()
        value = facet.descriptor.payload
        request = OAuthPublicMetadataRequest(
            {
                "schema_id": OAuthPublicMetadataRequest.SCHEMA_ID,
                "schema_version": 1,
                "document": supplied.payload,
                **{
                    name: value[name]
                    for name in (
                        "connection_type_id",
                        "connection_type_declaration_digest",
                        "authorization_profile_id",
                        "authorization_profile_digest",
                    )
                },
            }
        )
        with patch("socket.getaddrinfo", side_effect=AssertionError("pure adapter did DNS")):
            returned = normalize_authorization_metadata(
                facet, request, require_current=self.adapter
            )
        self.assertEqual(returned, supplied)
        (owner,) = (
            item for item in self.runtime.plugin_results if item.plugin_id == facet.plugin_id
        )
        self.assertFalse(owner.provider_ids)
        self.assertIs(owner._authorization_metadata_adapters[0], facet)
        self.assertEqual(len(self.runtime.provider_handlers), 1)
        changed = OAuthPublicMetadataRequest(
            dict(request.payload, connection_type_declaration_digest="sha256:" + "2" * 64)
        )
        with self.assertRaisesRegex(ValueError, "normalization_unavailable"):
            normalize_authorization_metadata(facet, changed, require_current=self.adapter)
        checks = iter((facet, None))
        with self.assertRaisesRegex(ValueError, "normalization_unavailable"):
            normalize_authorization_metadata(facet, request, require_current=lambda: next(checks))

    def test_adapter_requires_exact_owner_artifact_facet_and_connection_type(self):
        facet = self.adapter()
        for changes in (
            {"authorization_metadata_adapters": ()},
            {"authorization_metadata_adapters": (None,)},
            {"authorization_metadata_adapters": (facet, facet)},
            {
                "authorization_metadata_adapters": (
                    replace(facet, runtime_artifact_revision="sha256:" + "2" * 64),
                )
            },
            {
                "authorization_metadata_adapters": (
                    replace(facet, _normalizer=lambda request: request),
                )
            },
            {
                "plugin_results": tuple(
                    replace(item, _authorization_metadata_adapters=())
                    for item in self.runtime.plugin_results
                )
            },
            {"source_error_count": 1},
        ):
            with self.subTest(fields=tuple(changes)), self.assertRaises(ValueError):
                self.adapter(replace(self.runtime, **changes))
        for changes in (
            {"adapter_id": "missing.adapter"},
            {"descriptor_digest": "sha256:" + "2" * 64},
            {"connection_type_id": "other.connection"},
            {"connection_type_owner_plugin_id": "ai.fixture.other"},
        ):
            with self.subTest(fields=tuple(changes)), self.assertRaises(ValueError):
                self.adapter(**changes)

    def test_real_staged_profile_requires_complete_current_runtime_owner(self):
        def current(runtime):
            return require_current_authorization_profile(
                runtime,
                profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
                profile_digest=STANDARD_OAUTH_AUTHORIZATION_PROFILE.digest,
            )

        facet = current(self.runtime)
        self.assertEqual(facet.profile, STANDARD_OAUTH_AUTHORIZATION_PROFILE)
        for changes in (
            {"authorization_profiles": ()},
            {"authorization_profiles": (facet, facet)},
            {"activated_manifest_digests": ()},
            {"activated_manifest_digests": self.runtime.activated_manifest_digests * 2},
            {"source_error_count": 1},
            {"activation_error": "fixture_uncertain"},
            {"plugin_results": ()},
            {
                "plugin_results": (
                    replace(
                        self.runtime.plugin_results[0],
                        state=PluginRuntimeLoadState.FAILED_ENTRYPOINT,
                    ),
                )
            },
            {
                "plugin_results": (
                    replace(self.runtime.plugin_results[0], _authorization_profiles=()),
                )
            },
            {
                "authorization_profiles": (
                    replace(facet, runtime_artifact_revision="sha256:" + "2" * 64),
                )
            },
        ):
            with self.subTest(fields=tuple(changes)), self.assertRaises(ValueError):
                current(replace(self.runtime, **changes))
        with self.assertRaises(ValueError):
            require_current_authorization_profile(
                self.runtime,
                profile_id=OAUTH_AUTHORIZATION_PROFILE_ID,
                profile_digest="sha256:" + "2" * 64,
            )

    def custody(self, *, mark=None, current=None, read=None):
        def marked(commitment):
            self.assertEqual(commitment, self.sent.digest)
            self.calls.append("mark")
            if mark is not None:
                return mark()

        def received():
            self.assertEqual(self.calls, ["mark"])
            self.calls.append("read")
            return (200, self.body) if read is None else read()

        result = OAuthMetadataCustody(
            request=self.sent,
            metadata_role="protected_resource",
            source_uri=SOURCE,
            require_current=(lambda: None) if current is None else current,
            mark_dispatch=marked,
            read_metadata=received,
        )
        self.addCleanup(result.close)
        return result

    def test_activated_handler_uses_sealed_http_after_dispatch_and_retains_exact_private_document(
        self,
    ):
        def authorized(sent, source):
            self.assertIs(sent, self.sent)
            self.assertEqual(source, SOURCE)
            self.assertTrue(custody.dispatch_acknowledged)
            self.assertEqual(self.calls, ["mark", "read"])

        transport = metadata_http.OAuthMetadataHttpTransport(
            request=self.sent,
            source_uri=SOURCE,
            resolver=metadata_http.OAuthPublicDnsResolver(),
            require_authorized_dispatch=authorized,
        )
        custody = self.custody(read=transport.get_once)
        connection = FakeTlsSocket(http_response(self.body), chunk_size=11)
        with (
            patch.object(metadata_http.socket, "getaddrinfo", side_effect=public_dns),
            patch.object(transport, "_open_connection", return_value=connection),
        ):
            self.assertEqual(custody.run(self.read_metadata), document())
        self.assertEqual(self.calls, ["mark", "read"])
        self.assertEqual(len(connection.sent), 1)
        self.assertNotIn(b"Authorization:", connection.sent[0])
        self.assertTrue(connection.closed)

    def test_numeric_public_metadata_transport_preserves_real_tls_identity_and_no_key_log(self):
        executable = shutil.which("openssl")
        if executable is None:
            self.skipTest("openssl is required for this disposable TLS certificate")
        with tempfile.TemporaryDirectory(prefix="branespace-oauth-tls-") as directory:
            folder = Path(directory)
            cert, key, key_log = (
                folder / "certificate.pem",
                folder / "key.pem",
                folder / "unexpected-key-log",
            )
            subprocess.run(
                [
                    executable,
                    "req",
                    "-x509",
                    "-newkey",
                    "rsa:2048",
                    "-nodes",
                    "-keyout",
                    str(key),
                    "-out",
                    str(cert),
                    "-days",
                    "1",
                    "-subj",
                    "/CN=mcp.example",
                    "-addext",
                    "subjectAltName=DNS:mcp.example",
                ],
                check=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=10,
            )
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(cert, key)

            class Handler(socketserver.BaseRequestHandler):
                def handle(self):
                    if self.request.recv(1):
                        self.request.sendall(b"ok")

            server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
            server.socket = context.wrap_socket(server.socket, server_side=True)
            thread = Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
            )
            thread.start()
            native_load = ssl.SSLContext.load_default_certs
            contexts = []

            def fixture_trust(value, purpose):
                native_load(value, purpose)
                value.load_verify_locations(cafile=str(cert))
                contexts.append(value)

            transport = metadata_http.OAuthMetadataHttpTransport(
                request=self.sent,
                source_uri=SOURCE,
                resolver=metadata_http.OAuthPublicDnsResolver(),
                require_authorized_dispatch=lambda *_: None,
            )
            # Only this private TLS seam uses the disposable listener. Public
            # destination admission always rejects its loopback address.
            pin = metadata_http.OAuthMetadataEndpointPin(
                SOURCE, "mcp.example", server.server_address[1], ("127.0.0.1",)
            )
            try:
                with (
                    patch.object(
                        metadata_http.socket,
                        "getaddrinfo",
                        side_effect=AssertionError("numeric connect must not resolve"),
                    ),
                    patch.dict("os.environ", {"SSLKEYLOGFILE": str(key_log)}),
                ):
                    with patch.object(ssl.SSLContext, "load_default_certs", fixture_trust):
                        connection = transport._open_connection(pin)
                        try:
                            connection.sendall(b"x")
                            self.assertEqual(connection.recv(2), b"ok")
                        finally:
                            connection.close()
                        with self.assertRaises(metadata_http.OAuthMetadataTransportUnavailable):
                            transport._open_connection(replace(pin, host="wrong.example"))
                    with self.assertRaises(metadata_http.OAuthMetadataTransportUnavailable):
                        transport._open_connection(pin)
                self.assertEqual(len(contexts), 2)
                self.assertTrue(
                    all(
                        value.check_hostname
                        and value.verify_mode == ssl.CERT_REQUIRED
                        and value.keylog_filename is None
                        for value in contexts
                    )
                )
                self.assertFalse(key_log.exists())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=1)

    def test_activated_handler_returns_only_a_commitment_and_releases_checked_private_metadata(
        self,
    ):
        custody = self.custody()
        context = custody.context
        response = self.read_metadata(self.sent, context)
        self.assertEqual(self.calls, ["mark", "read"])
        self.assertTrue(custody.dispatch_acknowledged)
        self.assertEqual(
            set(response),
            {
                "schema_version",
                "operation_id",
                "outcome",
                "private_result_commitment_digest",
                "private_payload_serialized",
            },
        )
        self.assertNotIn("https:", repr(response))
        self.assertIs(response["private_payload_serialized"], False)
        self.assertEqual(custody.finish(response), document())
        with self.assertRaises(OAuthMetadataCustodyUnavailable):
            context.require_metadata_operation(self.sent)
        with self.assertRaises(OAuthMetadataCustodyUnavailable):
            custody.finish(response)

    def test_metadata_context_exposes_no_browser_credential_or_general_network_operation(self):
        context = self.custody().context
        for value in (context, context.transport, context.result_sink):
            for name in (
                "launch_browser",
                "exchange_code",
                "refresh_token",
                "require_secret",
                "require_access_token",
                "request",
                "get",
                "post",
                "finish",
            ):
                self.assertFalse(hasattr(value, name), name)
            for serialize in (pickle.dumps, json.dumps, copy.copy, copy.deepcopy, asdict):
                with self.assertRaises(TypeError):
                    serialize(value)
            self.assertNotIn(SOURCE, repr(value))

    def test_lost_dispatch_acknowledgement_cannot_read_or_retry(self):
        def lost():
            raise RuntimeError("synthetic-private-diagnostic")

        custody = self.custody(mark=lost)
        context = custody.context
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, "^oauth_metadata_unavailable$"):
                self.read_metadata(self.sent, context)
        self.assertEqual(self.calls, ["mark"])
        self.assertTrue(custody.dispatch_attempted)
        self.assertFalse(custody.dispatch_acknowledged)

    def test_parent_drift_after_marker_or_response_releases_no_metadata(self):
        for drift_after in ("mark", "read"):
            self.calls.clear()

            def current(drift_after=drift_after):
                if drift_after in self.calls:
                    raise ValueError("synthetic-private-diagnostic")

            custody = self.custody(current=current)
            with self.assertRaisesRegex(RuntimeError, "^oauth_metadata_unavailable$"):
                self.read_metadata(self.sent, custody.context)
            self.assertEqual(self.calls, ["mark"] if drift_after == "mark" else ["mark", "read"])

    def test_provider_success_without_sink_or_with_another_commitment_cannot_release(self):
        forged = {
            "schema_version": 1,
            "operation_id": self.sent.payload["operation_id"],
            "outcome": "succeeded",
            "private_result_commitment_digest": "sha256:" + "0" * 64,
            "private_payload_serialized": False,
        }
        custody = self.custody()
        with self.assertRaises(OAuthMetadataCustodyUnavailable):
            custody.finish(forged)
        self.assertEqual(self.calls, [])
        custody = self.custody()
        response = self.read_metadata(self.sent, custody.context)
        with self.assertRaises(OAuthMetadataCustodyUnavailable):
            custody.finish(
                dict(
                    response,
                    private_result_commitment_digest=forged["private_result_commitment_digest"],
                )
            )

    def test_invented_metadata_and_second_sink_submission_invalidate_custody(self):
        custody = self.custody()
        context = custody.context
        context.transport.read_public_metadata(
            request_commitment_digest=self.sent.digest
        ).consume_for(self.sent)
        forged = OAuthPublicMetadataDocument(
            dict(
                document(
                    resource_document(authorization_servers=["https://invented.example"])
                ).payload,
                source_document_digest=document().payload["source_document_digest"],
            )
        )
        with self.assertRaises(OAuthMetadataCustodyUnavailable):
            context.result_sink.submit_metadata(
                OAuthPrivateMetadataResult(self.sent, document=forged)
            )
        self.calls.clear()
        custody = self.custody()
        context = custody.context
        response = self.read_metadata(self.sent, context)
        with self.assertRaises(OAuthMetadataCustodyUnavailable):
            context.result_sink.submit_metadata(
                OAuthPrivateMetadataResult(self.sent, document=document())
            )
        with self.assertRaises(OAuthMetadataCustodyUnavailable):
            custody.finish(response)

    def test_malformed_remote_body_has_one_dispatch_and_no_public_diagnostic_echo(self):
        self.body = b'{"resource":"synthetic-private-diagnostic","authorization_servers":[]}'
        custody = self.custody()
        context = custody.context
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, "^oauth_metadata_unavailable$"):
                self.read_metadata(self.sent, context)
        self.assertEqual(self.calls, ["mark", "read"])

    def test_absence_is_bounded_private_evidence_and_does_not_choose_a_fallback(self):
        custody = self.custody(read=lambda: (404, b""))
        response = self.read_metadata(self.sent, custody.context)
        self.assertIsNone(custody.finish(response))
        self.assertEqual(self.calls, ["mark", "read"])

    def test_private_values_are_not_serializable_copyable_or_reusable_across_operations(self):
        for create in (
            lambda: OAuthMetadataHttpResponse(self.sent, status=200, body=self.body),
            lambda: OAuthPrivateMetadataResult(self.sent, document=document()),
        ):
            private = create()
            for serialize in (pickle.dumps, json.dumps, copy.copy, copy.deepcopy, asdict):
                with self.assertRaises(TypeError):
                    serialize(private)
            self.assertNotIn(SOURCE, repr(private))
            wrong = OAuthMetadataReadRequest(dict(self.sent.payload, nonce="d" * 64))
            with self.assertRaises(ValueError):
                private.consume_for(wrong)
            with self.assertRaises(ValueError):
                private.consume_for(self.sent)
            private = create()
            private.consume_for(self.sent)
            with self.assertRaises(ValueError):
                private.consume_for(self.sent)

    def test_concurrent_private_consumers_have_exactly_one_winner(self):
        for private in (
            OAuthMetadataHttpResponse(self.sent, status=200, body=self.body),
            OAuthPrivateMetadataResult(self.sent, document=document()),
        ):

            def consume(_, private=private):
                try:
                    private.consume_for(self.sent)
                    return True
                except ValueError:
                    return False

            with ThreadPoolExecutor(max_workers=8) as pool:
                self.assertEqual(sum(pool.map(consume, range(8))), 1)

    def test_concurrent_read_cannot_repeat_a_dispatch_whose_acknowledgement_is_pending(self):
        entered, release = Event(), Event()

        def marked():
            entered.set()
            if not release.wait(2):
                raise AssertionError("fixture release timeout")

        custody = self.custody(mark=marked)
        transport = custody.context.transport
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                transport.read_public_metadata, request_commitment_digest=self.sent.digest
            )
            try:
                self.assertTrue(entered.wait(2))
                with self.assertRaises(OAuthMetadataCustodyUnavailable):
                    transport.read_public_metadata(request_commitment_digest=self.sent.digest)
            finally:
                release.set()
            with self.assertRaises(OAuthMetadataCustodyUnavailable):
                pending.result(timeout=2)
        self.assertEqual(self.calls, ["mark"])
        self.assertTrue(custody.dispatch_attempted)

    def test_owning_invocation_closes_context_on_provider_failure_and_success(self):
        custody = self.custody()
        context = custody.context
        self.assertEqual(custody.run(self.read_metadata), document())
        with self.assertRaises(OAuthMetadataCustodyUnavailable):
            context.require_metadata_operation(self.sent)
        self.calls.clear()
        custody = self.custody()
        context = custody.context

        def failed(request, context):
            raise ValueError("synthetic-private-diagnostic")

        with self.assertRaisesRegex(
            OAuthMetadataCustodyUnavailable, "^oauth_metadata_custody_unavailable$"
        ):
            custody.run(failed)
        with self.assertRaises(OAuthMetadataCustodyUnavailable):
            context.require_metadata_operation(self.sent)
        self.assertEqual(self.calls, [])

    def test_expiry_during_parent_validation_prevents_the_next_effect(self):
        expiring = False

        def current():
            if expiring:
                custody._deadline_ns = time.monotonic_ns() - 1

        custody = self.custody(current=current)
        context = custody.context
        expiring = True
        with self.assertRaisesRegex(RuntimeError, "^oauth_metadata_unavailable$"):
            self.read_metadata(self.sent, context)
        self.assertEqual(self.calls, [])
