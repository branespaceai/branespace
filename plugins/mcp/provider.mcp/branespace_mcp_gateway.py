"""MCP capability handlers. Core supplies every operation's sealed connection."""

from __future__ import annotations

import json
from contextlib import suppress

import branespace_mcp_http as http
import branespace_mcp_wire as wire

from branespace.plugin_api.contracts.agent_tools_v1 import (
    AgentToolArgumentsSchema,
    AgentToolRemoteEndpointProjection,
)
from branespace.plugin_api.contracts.mcp_catalog_read_v1 import (
    MCP_CATALOG_READ_CONTRACT_DIGEST,
    MCP_CATALOG_READ_CONTRACT_ID,
    McpCatalogReadRequest,
    McpCatalogReadResponse,
)
from branespace.plugin_api.contracts.mcp_tool_invoke_v1 import (
    MCP_TOOL_INVOKE_CONTRACT_DIGEST,
    MCP_TOOL_INVOKE_CONTRACT_ID,
    McpToolInvokeRequest,
    McpToolInvokeResponse,
)
from branespace.plugin_api.runtime.remote_connection_context_v1 import RemoteConnectionContextV1
from branespace.plugin_api.runtime.remote_tool_client_v1 import RemoteToolClientRegistrationV1

PLUGIN_ID = "ai.branespace.provider.mcp"
CATALOG_PROVIDER_ID = PLUGIN_ID + ".catalog.v20260728"
INVOKE_PROVIDER_ID = PLUGIN_ID + ".invoke.v20260728"
CLIENT_ID = PLUGIN_ID + ".client.v20260728"


class McpOutcomeUnknown(RuntimeError):
    def __init__(self):
        super().__init__("mcp_outcome_unknown")


class McpRequestUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("mcp_request_unavailable")


class _Operation:
    """One bounded discovery or call; no cache, retained credentials, or fallback."""

    def __init__(self, context, commitment):
        self.context, self.commitment = context, commitment
        self.budget = http.Budget()
        self.projection = context.endpoint_projection
        if type(self.projection) is not AgentToolRemoteEndpointProjection:
            raise McpRequestUnavailable
        self.endpoint = http.prepare_endpoint(self.projection.payload["endpoint"], self.budget)
        self.marker_attempted = False
        self.bearer = None
        # Capture bounded bytes even when the HTTP/MCP parser rejects them.
        self.responses = bytearray()
        self.admission_attempted = False

    def _before_connect(self):
        if not self.marker_attempted:
            # Mark attempted first: even a failed marker call may have committed.
            self.marker_attempted = True
            self.budget.tighten(self.context.mark_dispatch_started(self.commitment))
            authentication = self.projection.payload["authentication_class"]
            if authentication == "static_bearer":
                self.bearer = self.context.require_secret("bearer_token")
            elif authentication == "oauth_bearer":
                self.bearer = self.context.require_oauth_access_token()
        return self.bearer

    def request(self, method, params):
        if self.context.endpoint_projection != self.projection:
            raise McpRequestUnavailable
        request_id, body, headers = wire.request_message(method, params)
        with http.post(
            self.endpoint,
            body,
            headers,
            self.budget,
            self._before_connect,
            observed_raw=self.responses,
        ) as response:
            # A redirect is never followed; HTTP status is not no-effect proof.
            if response.status != 200:
                raise McpOutcomeUnknown
            return wire.read_response(response.body(), response.content_type, request_id)

    def admit_response(self):
        self.budget.remaining()
        if self.context.endpoint_projection != self.projection:
            raise McpRequestUnavailable
        if self.projection.payload["authentication_class"] != "none":
            if self.admission_attempted:
                raise McpOutcomeUnknown
            self.admission_attempted = True
            # Only the host retains this opaque handle and performs the later
            # normalized-response scan. It is never a public response field.
            admitted = self.context.admit_bearer_response(bytes(self.responses))
            if admitted is None:
                raise McpOutcomeUnknown

    def admit_failed_response(self):
        if self.responses and not self.admission_attempted:
            # The host owns reflection fencing. A failed check cannot turn
            # this already failed operation into success or a retry.
            with suppress(Exception):
                self.admit_response()

    def close(self):
        self.bearer = None
        self.responses.clear()


def read_catalog(request, context: RemoteConnectionContextV1):
    operation = None
    try:
        # Ordinary host dispatch supplies an invocation envelope. The frozen
        # package validates only its payload, which defines the request commitment.
        sent = McpCatalogReadRequest(getattr(request, "payload", request))
        operation = _Operation(context, sent.digest)
        definitions, cursors, cursor = [], set(), None
        for _ in range(16):
            result = operation.request("tools/list", {} if cursor is None else {"cursor": cursor})
            page, cursor = wire.catalog_page(result)
            if len(definitions) + len(page) > 128:
                raise wire.WireInvalid
            definitions.extend(page)
            if cursor is None:
                response = McpCatalogReadResponse.from_definitions(definitions)
                operation.admit_response()
                return response.payload
            if cursor in cursors:
                raise wire.WireInvalid
            cursors.add(cursor)
        raise wire.WireInvalid
    except Exception:
        if operation is not None:
            operation.admit_failed_response()
        # The host still owns the catalog operation's actual dispatch state.
        return McpCatalogReadResponse(
            {"schema_version": 1, "status": "failed", "failure_code": "catalog_invalid"}
        ).payload
    finally:
        if operation is not None:
            operation.close()


def invoke(request, context: RemoteConnectionContextV1):
    operation = None
    try:
        sent = McpToolInvokeRequest(getattr(request, "payload", request)).payload
    except Exception:
        raise McpRequestUnavailable from None
    try:
        schema = context.require_arguments_schema()
        if (
            type(schema) is not AgentToolArgumentsSchema
            or schema.digest != sent["arguments_schema_digest"]
            or schema.canonical_json != sent["arguments_schema_canonical_json"]
        ):
            raise McpRequestUnavailable
        schema.parse_arguments(sent["arguments_canonical_json"])
        operation = _Operation(context, sent["request_commitment_digest"])
        result = operation.request(
            "tools/call",
            {
                "name": sent["remote_tool_id"],
                "arguments": json.loads(sent["arguments_canonical_json"]),
            },
        )
        operation.admit_response()
        return wire.invocation_result(result, sent)
    except Exception:
        if operation is not None:
            operation.admit_failed_response()
        if operation is not None and operation.marker_attempted:
            raise McpOutcomeUnknown from None
        return McpToolInvokeResponse(
            {
                "schema_version": 1,
                "status": "failed",
                "failure_code": "provider_unavailable",
                "dispatch_evidence": "proven_no_bytes_sent",
                **{
                    key: sent[key]
                    for key in ("remote_tool_id", "definition_digest", "request_commitment_digest")
                },
            }
        ).payload
    finally:
        if operation is not None:
            operation.close()


def _declare_client(context: RemoteToolClientRegistrationV1):
    context.declare_agent_tool_remote_client(
        declaration={
            "schema_id": "agent.tool.remote_client.v1",
            "schema_version": 1,
            "client_id": CLIENT_ID,
            "catalog_provider_id": CATALOG_PROVIDER_ID,
            "invoke_provider_id": INVOKE_PROVIDER_ID,
            "connection_type_ids": [
                "ai.branespace.integration.mcp.oauth",
                "ai.branespace.integration.mcp.public",
                "ai.branespace.integration.mcp.static_bearer",
            ],
            "transport_class": "streamable_http",
            "catalog_contract_id": MCP_CATALOG_READ_CONTRACT_ID,
            "catalog_contract_digest": MCP_CATALOG_READ_CONTRACT_DIGEST,
            "invoke_contract_id": MCP_TOOL_INVOKE_CONTRACT_ID,
            "invoke_contract_digest": MCP_TOOL_INVOKE_CONTRACT_DIGEST,
        }
    )


def register(context):
    for provider, capability, contract, digest, risk, policy in (
        (
            CATALOG_PROVIDER_ID,
            "mcp.catalog.read",
            MCP_CATALOG_READ_CONTRACT_ID,
            MCP_CATALOG_READ_CONTRACT_DIGEST,
            "high",
            {
                "effect_floor": "read_only",
                "result_limit_class": "bounded_closed_json",
                "settlement_evidence_class": "contract_typed",
                "approval_class": "persistent_exact_source",
                "operation_approval_class": "none",
            },
        ),
        (
            INVOKE_PROVIDER_ID,
            "mcp.tool.invoke",
            MCP_TOOL_INVOKE_CONTRACT_ID,
            MCP_TOOL_INVOKE_CONTRACT_DIGEST,
            "critical",
            {
                "effect_floor": "unclassified_external",
                "result_limit_class": "bounded_text_and_canonical_json",
                "settlement_evidence_class": "unclassified_remote",
                "approval_class": "persistent_exact_tool",
                "operation_approval_class": "per_operation",
            },
        ),
    ):
        context.provide_capability(
            provider_id=provider,
            capability_name=capability,
            risk_class=risk,
            handler=read_catalog if capability == "mcp.catalog.read" else invoke,
        )
        context.declare_provider_contract(
            provider_id=provider,
            steward_plugin_id="ai.branespace.core.tools",
            contract_id=contract,
            contract_digest=digest,
        )
        context.declare_agent_tool_policy(
            declaration={
                "schema_id": "agent.tool.policy.v1",
                "schema_version": 1,
                "provider_id": provider,
                "provider_plugin_id": PLUGIN_ID,
                "capability_name": capability,
                "contract_steward_plugin_id": "ai.branespace.core.tools",
                "contract_id": contract,
                "contract_digest": digest,
                "contract_policy_digest": None,
                "source_class": "remote_mcp",
                "risk_floor": risk,
                "data_egress_floor": "external_provider",
                "result_custody_class": "untrusted_external",
                "retry_class": "pre_dispatch_only",
                "network_policy_class": "remote_mcp_strict",
                **policy,
            }
        )
    _declare_client(context)
