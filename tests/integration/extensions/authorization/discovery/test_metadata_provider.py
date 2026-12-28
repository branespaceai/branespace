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
    require_current_metadata_adapter,
)
from branespace.app.services.governance.authorizations.custody.metadata import (
    OAuthMetadataCustody,
    OAuthMetadataCustodyUnavailable,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import (
    OAUTH_METADATA_READ,
    OAuthMetadataReadRequest,
    OAuthPublicMetadataDocument,
)
from branespace.plugin_api.runtime.connection_authorization_v1 import (
    OAuthMetadataHttpResponse,
    OAuthPrivateMetadataResult,
)
from tests.contract.authorization.protocol.oauth_metadata_support import (
    SOURCE,
    document,
    resource_document,
)
from tests.contract.authorization.protocol.test_oauth_contracts import request
from tests.support.extensions.contract_sidecars import install_and_activate
from tests.support.plugins.catalog import conformance_plugin_directory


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
        cls.runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=(plugins,))
        cls.addClassCleanup(cls.runtime.close)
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
