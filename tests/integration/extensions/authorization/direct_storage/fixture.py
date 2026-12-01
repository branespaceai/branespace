"""Real direct capability invocation and a disposable protected-resource recipient."""

import json
import socket
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import patch

from branespace.app.runtime.oauth import resource_http
from branespace.app.services.governance.authorizations.ceremony import exchange
from branespace.app.services.governance.capabilities.invocations import (
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.connections import set_global_default_connection
from branespace.app.services.governance.permissions.commands import grant_permission
from tests.integration.agents.function_tools.remote_storage.oauth_fixture import TOKEN
from tests.integration.agents.function_tools.remote_storage.typed_oauth_fixture import HANDLER
from tests.integration.extensions.authorization.registration_storage.selection_fixture import (
    SelectionFixture,
)
from tests.integration.extensions.authorization.registration_storage.test_callback_recovery import (
    CallbackRecoveryFixture,
)
from tests.integration.extensions.authorization.registration_storage.typed_selection_fixture import (
    TypedSelectionFixture,
)


class DirectOAuthFixture(CallbackRecoveryFixture):
    consumer_class = "typed_capability"

    def arrange(self):
        SelectionFixture.arrange(self)
        TypedSelectionFixture.arrange_typed_provider(self, handler_source=HANDLER)

    @contextmanager
    def ready(self, *, expires_in=3600):
        token = dict(
            access_token=TOKEN,
            refresh_token="synthetic-direct-refresh",
            token_type="Bearer",
            expires_in=expires_in,
        )
        with self.pending_callback(allow_refresh=True, token=token) as (query, uri, vault):
            with self.callback_context(query, uri) as (attempt, validated):
                self.authorization = exchange.exchange_authorization_code(attempt, validated)
            self.vault = vault
            self.caller = self.data["id"]
            granted = grant_permission(
                home=self.home,
                caller_plugin_id=self.caller,
                capability_name="document.read",
                risk_class="low",
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            self.assertEqual(granted.status, "active")
            set_global_default_connection(
                home=self.home,
                connection_type_id=self.connection.connection_type_id,
                connection_id=self.connection.connection_id,
                command_origin="local.cli",
                storage_provider=self.provider,
            )
            yield

    def prepare(self, *, document_id="selected-direct-document"):
        return prepare_capability_provider_invocation(
            home=self.home,
            caller_plugin_id=self.caller,
            capability_name="document.read",
            command_origin="local.cli",
            payload={"schema_version": 1, "document_id": document_id},
            provider_id=self.source_id,
            plugin_source_roots=self.roots,
            vault=self.vault,
            runtime_loading_result=self.runtime,
            storage_provider=self.mounted_storage_provider,
        )

    @contextmanager
    def recipient(self, *, body=None):
        seen = []
        payload = (
            body
            or json.dumps(
                dict(
                    schema_version=1,
                    text="selected direct OAuth result",
                    private_trace="private typed detail",
                )
            ).encode()
        )

        class Recipient(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(dict(path=self.path, authorization=self.headers.get("Authorization")))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Recipient) as server:
            thread = Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def connect(*_args, **_kwargs):
                connection = socket.socket()
                try:
                    connection.settimeout(5)
                    connection.connect(server.server_address)
                    return connection
                except BaseException:
                    connection.close()
                    raise

            try:
                with patch.object(
                    resource_http, "open_oauth_pinned_connection", side_effect=connect
                ):
                    yield seen
            finally:
                server.shutdown()
                thread.join(timeout=5)

    def invoke(self, prepared):
        return invoke_prepared_capability_provider(prepared)
