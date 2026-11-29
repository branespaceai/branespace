"""Exact, content-free scope for an operator's native tool compatibility check."""

from __future__ import annotations

from dataclasses import fields

from branespace.app.services.governance.connections.lifecycle.queries import (
    resolve_global_default_connection_in_session,
)
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.substrate.connections import (
    CONNECTION_DEFAULT_SET_EVENT_TYPE,
    CONNECTION_EVENT_SOURCE,
    connection_binding_digest,
    parse_connection_default_set_payload,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import ImageGenerationRequest
from branespace.kernel.domain.tools.capabilities.web_search import WebSearchRequest
from branespace.kernel.ports.substrate.events import EventReadWindow


def synthetic_request(capability_name, model_id, contract_id=None):
    """These fixed templates never contain profile, conversation or user content."""
    if capability_name == "model.infer":
        from branespace.kernel.domain.tools.capabilities.model_compatibility_check import (
            model_check_request,
        )

        return model_check_request(contract_id, model_id)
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


def native_tool_check_route(*, app_home, plugin_source_roots, resolved, storage_provider):
    """Capture current canonical connection identity without reading credentials."""
    if resolved.provider.capability_name == "model.infer":
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            return model_check_route_in_session(resolved, session)
    authority = resolved.authority
    connection_id = connection_revision = binding_digest = None
    if authority.connection_type_id is not None:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            default = resolve_global_default_connection_in_session(
                home=app_home,
                plugin_source_roots=plugin_source_roots,
                connection_type_id=authority.connection_type_id,
                storage_session=session,
            )
            if not default.available or default.connection is None:
                raise ValueError("native_tool_check_unavailable")
            record, connection_revision = session.connections.get_active_with_event_revision(
                default.connection.connection_id
            )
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


def model_check_route_in_session(route, session):
    from branespace.kernel.domain.tools.capabilities.model_compatibility_check import (
        model_check_template_digest,
    )

    authority = route.authority
    default = session.connections.get_global_default(authority.connection_type_id)
    if default is None:
        raise ValueError("model check connection unavailable")
    (events,) = session.events.read_event_windows(
        (
            EventReadWindow(
                (CONNECTION_DEFAULT_SET_EVENT_TYPE,),
                1,
                connection_type_id=authority.connection_type_id,
                latest=True,
            ),
        )
    )
    if len(events) != 1 or events[0].source != CONNECTION_EVENT_SOURCE:
        raise ValueError("model check default selection unavailable")
    selected = parse_connection_default_set_payload(events[0].payload)
    if (selected["connection_type_id"], selected["connection_id"]) != (
        authority.connection_type_id,
        default.connection_id,
    ):
        raise ValueError("model check default selection changed")
    record, revision = session.connections.get_active_with_event_revision(default.connection_id)
    if (record.declaring_plugin_id, record.connection_type_id) != (
        authority.provider_plugin_id,
        authority.connection_type_id,
    ):
        raise ValueError("model check connection changed")
    return {
        "schema_id": "native_tool.compatibility_scope.v1",
        "provider_id": route.provider.provider_id,
        "provider_plugin_id": route.provider.provider_plugin_id,
        "capability_name": "model.infer",
        "manifest_digest": route.activation.manifest_digest,
        "runtime_artifact_revision": route.activation.runtime_artifact_revision,
        "contract_id": route.contract.contract_id,
        "contract_digest": route.contract.contract_digest,
        "connection_id": record.connection_id,
        "connection_revision": revision,
        "connection_binding_digest": connection_binding_digest(record),
        "default_selection_digest": scoped_authority_scope_digest(
            {"event_id": events[0].id, "sequence": events[0].sequence}
        ),
        "template_digest": model_check_template_digest(route.contract.contract_id),
    }


def native_tool_check_scope(route, model_id):
    # Reuse contract validation for byte and identifier bounds.
    synthetic_request(route["capability_name"], model_id, route["contract_id"])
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
