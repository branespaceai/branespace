"""Sealed transport for the finite standard discovery sequence, without credentials."""

from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.plugin_api.runtime.connection_authorization_v1.discovery import (
    MCP_DISCOVERY_BODY,
    discover_metadata,
)

from .oauth_metadata_http import PUBLIC_METADATA_POLICY, OAuthMetadataHttpTransport

PUBLIC_RESOURCE_PROBE_POLICY = freeze_json_like(
    {
        **PUBLIC_METADATA_POLICY,
        "method": "POST",
        "response_statuses": [200, 400, 401, 403, 404, 405],
        "maximum_request_bytes": len(MCP_DISCOVERY_BODY),
        "request_headers": {
            **PUBLIC_METADATA_POLICY["request_headers"],
            "Content-Type": "application/json",
            "Content-Length": "exact_fixed_probe_length",
            "MCP-Protocol-Version": "2026-07-28",
        },
    }
)


class _ProbeTransport(OAuthMetadataHttpTransport):
    _policy = PUBLIC_RESOURCE_PROBE_POLICY
    _capture_challenge = True

    def probe_once(self):
        return self._send_once(body=MCP_DISCOVERY_BODY)


class OAuthMetadataDiscoveryTransport:
    """The caller seals the identifier and endpoint; no plugin-selected wire URL."""

    def __init__(
        self,
        *,
        request,
        metadata_role,
        identifier,
        endpoint,
        resolver,
        require_authorized_dispatch,
        request_type=None,
    ):
        self.request, self.role, self.identifier, self.endpoint = (
            request,
            metadata_role,
            identifier,
            endpoint,
        )
        self.resolver, self.admitted = resolver, require_authorized_dispatch
        self.request_type = request_type or type(request)
        self.attempted = False

    def get_once(self):
        if self.attempted:
            raise ValueError("oauth_discovery_already_attempted")
        self.attempted = True

        def exchange(method, uri, body):
            parent = _ProbeTransport if method == "POST" else OAuthMetadataHttpTransport

            # Request type admission is fixed by the owning dedicated capability.
            class Wire(parent):
                _request_types = (self.request_type,)

            def current(request, destination):
                if request != self.request or destination != uri:
                    raise ValueError("oauth_discovery_dispatch_invalid")
                self.admitted(request, destination)

            wire = Wire(
                request=self.request,
                source_uri=uri,
                resolver=self.resolver,
                require_authorized_dispatch=current,
            )
            if method == "POST":
                if (
                    uri != self.endpoint
                    or body != MCP_DISCOVERY_BODY
                    or self.role != "protected_resource"
                ):
                    raise ValueError("oauth_discovery_dispatch_invalid")
                return wire.probe_once()
            status, received = wire.get_once()
            return status, received, None

        return discover_metadata(
            metadata_role=self.role,
            identifier=self.identifier,
            endpoint=self.endpoint,
            exchange=exchange,
        )
