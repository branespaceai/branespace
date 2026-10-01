"""Exact, content-free scope for an operator's native tool compatibility check."""

from __future__ import annotations

from contextlib import closing
from dataclasses import fields

from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import ImageGenerationRequest
from branespace.kernel.domain.tools.capabilities.web_search import WebSearchRequest


def synthetic_request(capability_name, model_id):
    """These fixed templates never contain profile, conversation or user content."""
    if capability_name == "image.generate":
        return ImageGenerationRequest.from_payload(
            {
                "schema_version": 2,
                "prompt": "Generate a small plain blue circle on a white background.",
                "display_name": "compatibility-check.png",
                "model": {"requested_model_id": model_id},
                "generation": {},
                "metadata": {},
            }
        )
    if capability_name == "web.search":
        return WebSearchRequest.from_payload(
            {
                "schema_version": 1,
                "query": "Find the official website of the World Wide Web Consortium.",
                "model": {"requested_model_id": model_id},
                "search": {"max_sources": 1},
                "metadata": {},
            }
        )
    raise ValueError("native_tool_check_unavailable")


def native_tool_check_route(*, app_home, plugin_source_roots, resolved):
    """Capture current canonical connection identity without reading credentials."""
    authority = resolved.authority
    connection_id = connection_revision = binding_digest = None
    if authority.connection_type_id is not None:
        default = resolve_global_default_connection(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            connection_type_id=authority.connection_type_id,
        )
        if not default.available or default.connection is None:
            raise ValueError("native_tool_check_unavailable")
        with (
            closing(connect_readonly_database(database_path(app_home))) as database,
            sqlite_read_snapshot(database),
        ):
            record, connection_revision = SQLiteConnectionStore(
                database
            ).get_active_with_event_revision(default.connection.connection_id)
            if any(
                getattr(record, item.name) != getattr(default.connection, item.name)
                for item in fields(record)
            ) or (
                record.declaring_plugin_id != authority.provider_plugin_id
                or record.connection_type_id != authority.connection_type_id
            ):
                raise ValueError("native_tool_check_unavailable")
            connection_id = record.connection_id
            binding_digest = connection_binding_digest(record)
    template = dict(synthetic_request(authority.capability_name, "check-template").payload)
    del template["model"]
    return {
        "schema_id": "native_tool.compatibility_scope.v1",
        "provider_id": resolved.provider.provider_id,
        "provider_plugin_id": resolved.provider.provider_plugin_id,
        "capability_name": authority.capability_name,
        "manifest_digest": resolved.activation.manifest_digest,
        "runtime_artifact_revision": resolved.activation.runtime_artifact_revision,
        "contract_id": resolved.contract.contract_id,
        "contract_digest": resolved.contract.contract_digest,
        "connection_id": connection_id,
        "connection_revision": connection_revision,
        "connection_binding_digest": binding_digest,
        "template_digest": scoped_authority_scope_digest(template),
    }


def native_tool_check_scope(route, model_id):
    # Reuse contract validation for byte and identifier bounds.
    synthetic_request(route["capability_name"], model_id)
    return dict(route, model_id=model_id, route_digest=scoped_authority_scope_digest(route))


def require_captured_connection(route):
    """Validate the record actually captured by the context, closing default ABA."""

    def validate(record):
        if (
            record.connection_id != route["connection_id"]
            or connection_binding_digest(record) != route["connection_binding_digest"]
        ):
            raise ValueError("native tool connection changed")

    return validate
