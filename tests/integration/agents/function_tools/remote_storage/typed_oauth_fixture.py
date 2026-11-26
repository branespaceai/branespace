"""Selected typed OAuth through a real worker and a disposable HTTP recipient."""

import json
import socket
from contextlib import contextmanager
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.oauth import resource_http
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.tools.preparation.options import FunctionToolOptionsCatalog
from branespace.app.services.agents.tools.preparation.profile import prepare_function_tool_profile
from branespace.app.services.governance.authorizations.ceremony import exchange
from tests.integration.agents.function_tool_approval.worker import test_remote_worker as worker
from tests.integration.agents.function_tool_preparation.storage import fixture as profiles
from tests.integration.agents.function_tools.remote_storage.oauth_fixture import TOKEN
from tests.integration.agents.function_tools.remote_storage.oauth_worker_fixture import (
    OAuthWorkerFixture,
)
from tests.integration.agents.function_tools.remote_storage.test_launch import _CONFIRM
from tests.integration.extensions.authorization.registration_storage import (
    typed_selection_fixture as typed,
)
from tests.integration.extensions.runtime_agents import (
    test_function_tool_contributions as contracts,
)

HANDLER = """
from branespace.plugin_api.contracts.connection_authorization_oauth_v1 import protected_resource_request_commitment
from branespace.plugin_api.runtime.connection_authorization_v1 import send_protected_resource_request
import json
def typed_read(request, context):
    plan = dict(method='GET', target=context.endpoint_projection.payload['endpoint'],
                headers={'accept': 'application/json'}, body=b'')
    address = context.mark_protected_resource_dispatch_started(
        plan['target'], protected_resource_request_commitment(**plan))
    status, body = send_protected_resource_request(address, **plan)
    if request.payload['document_id'] != 'missing_admission':
        context.admit_protected_response(body)
    value = json.loads(body)
    if request.payload['document_id'] == 'reverse':
        value['text'] = value['text'][::-1]
    return value
"""


class TypedOAuthWorkerFixture(OAuthWorkerFixture):
    consumer_class = "typed_capability"

    def arrange(self):
        super().arrange()
        # The model fixture and OAuth contract have independent stewards.
        steward = "ai.branespace.fixture.oauth_documents"
        with patch.object(typed, "STEWARD", steward), patch.object(contracts, "STEWARD", steward):
            typed.TypedSelectionFixture.arrange_typed_provider(self, handler_source=HANDLER)
        self.discovery = None

    @contextmanager
    def ready_profile(self, *, expires_in=3600):
        token = dict(
            access_token=TOKEN,
            refresh_token="synthetic-selected-typed-refresh",
            token_type="Bearer",
            expires_in=expires_in,
        )
        with self.pending_callback(allow_refresh=True, token=token) as (query, uri, vault):
            with self.callback_context(query, uri) as (attempt, validated):
                self.authorization = exchange.exchange_authorization_code(attempt, validated)
            self.vault = vault
            options = FunctionToolOptionsCatalog(
                home=self.home, plugin_source_roots=self.roots, mounted_runtime=self.mounted
            )
            self.addCleanup(options.close)
            snapshot = options.issue(**profiles.QUERY)
            selected = [o.binding_id for o in snapshot.options if o.provider_id == self.source_id]
            self.assertEqual(len(selected), 1)
            bindings = options.resolve(
                **profiles.QUERY,
                tool_options_snapshot_id=snapshot.tool_options_snapshot_id,
                binding_ids=selected,
            )
            self.computer_reference = self.mounted.computer_resources.inspection_records(
                durable_quarantined_physical_resource_lock_ids=()
            )[0].descriptor.resource_reference
            selection = (
                self.mounted.computer_resources.resolve_current_selection_id_for_resource_reference(
                    resource_reference=self.computer_reference,
                    durable_quarantined_physical_resource_lock_ids=(),
                )
            )
            with self.provider.session() as storage:
                self.preset = (
                    profiles.preset_service(storage)
                    .create(
                        preset_id="preset_" + uuid4().hex,
                        document=replace(
                            self.document,
                            function_tool_bindings=bindings,
                            computer_selection_id=selection,
                        ),
                        timestamp=profiles.TIME,
                        **profiles.ORIGIN,
                    )
                    .record
                )
            self.profile = prepare_function_tool_profile(**self.arguments())
            self.bindings = self.profile.record.document.function_tool_bindings
            yield

    def launch_typed(
        self,
        *,
        approve=True,
        body=None,
        document_id="selected-document",
        before_launch=None,
        expected_token=TOKEN,
    ):
        binding = self.bindings.bindings[0]
        self.model_fixture.set_response(
            {
                "schema_version": 1,
                "response_kind": "tool_proposal",
                "proposal": {
                    "tool_alias": binding.definition.payload["tool_alias"],
                    "arguments_json": json.dumps({"document_id": document_id}),
                },
            }
        )
        reviews, seen = [], []
        fixture = self
        payload = (
            body
            or json.dumps(
                {
                    "schema_version": 1,
                    "text": "selected typed OAuth result",
                    "private_trace": "private detail",
                }
            ).encode()
        )

        class Recipient(BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(dict(path=self.path, authorization=self.headers.get("Authorization")))
                fixture.model_fixture.set_response(worker.FINAL)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        def confirm(review, **kwargs):
            reviews.append(review)
            self.assertEqual(review.approval.payload["source_class"], "typed_capability")
            self.assertEqual(review.approval.payload["authentication_class"], "oauth_bearer")
            self.assertNotIn(TOKEN, review.rendering)
            if not approve:
                self.model_fixture.set_response(worker.FINAL)
            return approve

        custody = self.consume()
        if before_launch is not None:
            before_launch(custody)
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
                with (
                    patch(_CONFIRM, confirm),
                    patch.object(
                        resource_http,
                        "open_oauth_pinned_connection",
                        side_effect=connect,
                    ),
                    patch(
                        "branespace.app.services.agents.runs.function_tools.execution.coordinator.default_secret_vault_registry",
                        return_value=self.vault,
                    ),
                ):
                    result = execute_function_tool_cli_turn(custody)
            finally:
                server.shutdown()
                thread.join(timeout=5)
        self.assertTrue(custody._closed)
        self.assertEqual(len(reviews), 1, f"{result.state.value}/{result.reason_code}")
        for request in seen:
            self.assertEqual(request, dict(path="/mcp", authorization="Bearer " + expected_token))
        return result, seen
