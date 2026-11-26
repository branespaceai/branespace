"""Disposable staged gateway and an explicitly test-only loopback transport seam."""

from __future__ import annotations

import json
import shutil
import socket
import time
from contextlib import contextmanager, suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.plugins.artifacts import stage_plugin_runtime_artifacts
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.extensions.plugins import PluginManifest
from branespace.plugin_api.contracts.agent_tools_v1 import (
    AgentToolArgumentsSchema,
    AgentToolRemoteEndpointProjection,
)
from tests.contract.tools.remote.test_mcp_contracts import request
from tests.support.extensions.contract_sidecars import install_and_activate
from tests.support.plugins.catalog import conformance_plugin_directory
from tools.repository.repository_paths import REPOSITORY_ROOT

PLUGIN = "ai.branespace.provider.mcp"
DIGEST = "sha256:" + "1" * 64
TOKEN = "fictional-development-token"


def save_client_selection(authority, *, query, options, expected_revision=0):
    """Exercise the explicit save step before a fixture may inspect catalog grants."""
    return authority.save_client_selection(
        **query,
        remote_client_options_snapshot_id=options.remote_client_options_snapshot_id,
        option_id=options.options[0].option_id,
        expected_revision=expected_revision,
        idempotency_key=str(uuid4()),
        command_origin="local.cli",
    )


def catalog_grant_command(authority, *, action, authority_requirement_id):
    """Review current grant revisions before one explicit fixture command."""
    reviewed = authority.inspect_requirement(authority_requirement_id=authority_requirement_id)
    getattr(authority, action)(
        authority_requirement_id=reviewed.authority_requirement_id,
        source_id=reviewed.source_id,
        connection_id=reviewed.connection_id,
        expected_selection_revision=reviewed.selection_revision,
        expected_grant_revision=reviewed.grant_revision,
        idempotency_key=str(uuid4()),
        command_origin="local.cli",
    )
    return authority.inspect_requirement(authority_requirement_id=authority_requirement_id)


@contextmanager
def lose_catalog_writer_acknowledgement(discovery, expected_state, *, error_type=RuntimeError):
    """Lose the acknowledgement after the exact operation's selected writer has committed."""
    from branespace.app.services.governance.connections.catalog import discovery as catalog_service

    writer, lost = catalog_service._catalog_writer, []

    @contextmanager
    def lose_after_commit(owner, observations=None, *, check_receipt_expiry=False):
        identity = None
        with writer(owner, observations, check_receipt_expiry=check_receipt_expiry) as (
            storage,
            scope,
        ):
            yield storage, scope
            if owner is discovery and owner._live is not None and not lost:
                operation_id = owner._live._record.payload["operation_id"]
                operation = storage.catalog_operations.get(operation_id)
                if operation is not None and operation.state == expected_state:
                    identity = operation_id
        if identity is not None:
            lost.append(identity)
            raise error_type("synthetic writer acknowledgement loss")

    with patch.object(catalog_service, "_catalog_writer", lose_after_commit):
        yield lost


def projection(authentication="none"):
    return AgentToolRemoteEndpointProjection(
        {
            "schema_version": 1,
            "connection_type_id": "ai.branespace.fixture.mcp.connection",
            "connection_type_declaration_digest": DIGEST,
            "endpoint_field_projection_digest": DIGEST,
            "transport_class": "streamable_http",
            "authentication_class": authentication,
            "endpoint": "https://mcp.example/endpoint",
        }
    )


class Context:
    """Fixture consent/currentness only; no claim of production grant or vault joins."""

    def __init__(self, authentication="none", commitment=None):
        self.endpoint_projection = projection(authentication)
        self.schema = AgentToolArgumentsSchema.from_canonical_json(
            request()["arguments_schema_canonical_json"]
        )
        self.commitment = (
            request()["request_commitment_digest"] if commitment is None else commitment
        )
        self.calls, self.responses = [], []
        self.marked = False
        self.reject_marker = False
        self.reject_admission = False
        self.deadline_ns = time.monotonic_ns() + 60_000_000_000

    def require_arguments_schema(self):
        self.calls.append("schema")
        return self.schema

    def mark_dispatch_started(self, commitment):
        self.calls.append("mark")
        if self.marked or commitment != self.commitment:
            raise AssertionError("fixture marker mismatch")
        self.marked = True
        if self.reject_marker:
            raise RuntimeError("fixture marker readback unavailable")
        return self.deadline_ns

    def require_secret(self, name):
        assert self.marked and name == "bearer_token"
        assert self.endpoint_projection.payload["authentication_class"] == "static_bearer"
        self.calls.append("secret")
        return TOKEN

    def require_oauth_access_token(self):
        assert (
            self.marked
            and self.endpoint_projection.payload["authentication_class"] == "oauth_bearer"
        )
        self.calls.append("oauth")
        return TOKEN

    def admit_bearer_response(self, raw):
        assert self.marked and type(raw) is bytes
        self.calls.append("admit")
        if self.reject_admission or TOKEN.encode() in raw:
            raise RuntimeError("fixture response admission refused")
        self.responses.append(raw)
        return object()


def stage_gateway(root, *, include_sources=False, include_catalog_caller=False):
    root = root.resolve()
    home = ensure_home(root / "home")
    initialize_selected_core(home)
    plugins = root / "plugins"
    for name in (
        "provider.mcp",
        "core.tools",
        *(("integration.mcp",) if include_sources else ()),
        *(("core.remote_tool_catalog_caller",) if include_catalog_caller else ()),
    ):
        source = plugins / name
        original = (
            conformance_plugin_directory(name)
            if name in {"provider.mcp", "integration.mcp"}
            else REPOSITORY_ROOT / "plugins" / name
        )
        shutil.copytree(original, source, dirs_exist_ok=True)
        if name == "core.tools":
            continue
        path = source / "plugin.json"
        manifest = PluginManifest.from_mapping(json.loads(path.read_text()))
        revision = None
        if manifest.runtime_artifacts:
            revision = stage_plugin_runtime_artifacts(
                app_home=home,
                plugin_id=manifest.id,
                source_root=source,
                artifact_paths=manifest.runtime_artifacts,
            ).runtime_artifact_revision
        install_and_activate(
            app_home=home,
            source_root=plugins,
            manifest_path=path,
            manifest=manifest,
            runtime_artifact_revision=revision,
        )
    return home, plugins


def load_gateway(root, *, include_sources=False, include_catalog_caller=False):
    home, plugins = stage_gateway(
        root, include_sources=include_sources, include_catalog_caller=include_catalog_caller
    )
    runtime = load_plugin_runtime_providers(home=home, plugin_source_roots=(plugins,))
    handlers = {item.capability_name: item.handler for item in runtime.provider_handlers}
    if set(handlers) != {"mcp.catalog.read", "mcp.tool.invoke"}:
        raise AssertionError(
            [(item.plugin_id, item.state, item.detail) for item in runtime.plugin_results]
        )
    return runtime, handlers


def public_dns(host, port, family=socket.AF_UNSPEC, kind=socket.SOCK_STREAM):
    return [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("8.8.8.8", port))]


@contextmanager
def fault_server(http, behavior):
    requests = []
    resolve_native = socket.getaddrinfo

    def resolve(host, port, *args, **kwargs):
        # Gateway modules share socket's resolver. Keep the real resolver and
        # complete signature for local database fixtures in the same process.
        if host in {"127.0.0.1", "::1", "localhost"}:
            return resolve_native(host, port, *args, **kwargs)
        return public_dns(host, port)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append((self.path, dict(self.headers), body))
            status, content_type, content, extra = behavior(body, self.headers)
            if status is None:
                self.close_connection = True
                return
            if isinstance(content, dict):
                content = json.dumps(content, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            for key, value in extra:
                self.send_header(key, value)
            self.end_headers()
            # Deliberate timeout/size-limit fixtures close their client early.
            with suppress(BrokenPipeError, ConnectionResetError):
                self.wfile.write(content)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()

    def connect(endpoint, budget):
        # This replacement exists only in tests. No production setting can select it.
        connection = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        connection.settimeout(budget.remaining())
        connection.connect(server.server_address)
        return connection

    try:
        with (
            patch.object(http, "_open_connection", connect),
            patch.object(http.socket, "getaddrinfo", resolve),
        ):
            yield requests
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=1)


def reply(body, result):
    return 200, "application/json", {"jsonrpc": "2.0", "id": body["id"], "result": result}, []


def tool(name="echo"):
    return {
        "name": name,
        "title": "Echo",
        "description": "A synthetic fixture tool.",
        "inputSchema": json.loads(request()["arguments_schema_canonical_json"]),
        "annotations": {"readOnlyHint": True},
        "icons": [{"src": "https://never-fetched.invalid/icon"}],
    }
