"""Canonical catalog-operation state. Replay never creates dispatch or credential authority.

The host-owned one-use dispatch marker requires deterministic state independent
of a gateway's claims. Plugins cannot own this admission/settlement rule.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.domain.tools.agent.authority.scopes import McpAuthorityScope
from branespace.kernel.domain.tools.agent.values.json_values import (
    bounded_json_value,
    parse_bounded_json,
    tool_value_digest,
)
from branespace.kernel.domain.tools.agent.values.primitives import (
    AgentToolContractValidationError,
    require_correlation_id,
    require_digest,
)
from branespace.kernel.domain.tools.remote.catalog import (
    MAX_CATALOG_BYTES,
    MCP_CATALOG_FAILURE_CODES,
    McpCatalogReadRequest,
    McpCatalogReadResponse,
)
from branespace.kernel.domain.tools.remote.selection import (
    catalog_inventory,
    require_catalog_inventory,
)

CATALOG_OPERATION_SCHEMA_ID = "agent.tool.catalog_operation.v1"
CATALOG_OPERATION_RELATION = "agent.tool.catalog_operation.causal.v1"
CATALOG_CALLER_PLUGIN_ID = "ai.branespace.core.remote_tool_catalog_caller"
CATALOG_EVENT_SOURCE = "kernel.agent_tools"
CATALOG_EVENTS = tuple(
    "kernel.agent_tool.catalog." + action
    for action in (
        "reserved",
        "dispatch_started",
        "observed",
        "rejected",
    )
)
_FIELDS = frozenset(
    {
        "schema_id",
        "schema_version",
        "operation_id",
        "authority_scope",
        "risk_class",
        "connection_id",
        "connection_revision",
        "grant_event_revision",
        "request_commitment_digest",
        "issued_at_epoch_ms",
        "deadline_epoch_ms",
        "nonce",
        "credential_fences",
    }
)
_BASE = frozenset(
    {"schema_version", "revision", "operation_id", "source_binding_digest", "client_binding_digest"}
)


def _invalid():
    raise AgentToolContractValidationError("catalog_operation_invalid")


def _positive(value):
    if type(value) is not int or not 1 <= value < 2**63:
        _invalid()
    return value


@dataclass(frozen=True, slots=True, repr=False)
class CatalogOperationRecord:
    payload: Mapping[str, Any]

    def __post_init__(self):
        value = bounded_json_value(self.payload, maximum_bytes=16_384)
        if (
            not isinstance(value, Mapping)
            or set(value) != _FIELDS
            or value["schema_id"] != CATALOG_OPERATION_SCHEMA_ID
        ):
            _invalid()
        if type(value["schema_version"]) is not int or value["schema_version"] != 1:
            _invalid()
        require_correlation_id(value["operation_id"])
        require_correlation_id(value["nonce"])
        try:
            validate_connection_id(value["connection_id"])
        except ValueError:
            _invalid()
        for name in (
            "connection_revision",
            "grant_event_revision",
            "issued_at_epoch_ms",
            "deadline_epoch_ms",
        ):
            _positive(value[name])
        if not 1 <= value["deadline_epoch_ms"] - value["issued_at_epoch_ms"] <= 60_000:
            _invalid()
        if value["risk_class"] not in ("high", "critical"):
            _invalid()
        authority = McpAuthorityScope(
            "mcp.catalog.read.authority_scope.v1", value["authority_scope"]
        )
        if (
            value["request_commitment_digest"]
            != McpCatalogReadRequest({"schema_version": 1}).digest
        ):
            _invalid()
        fences = value["credential_fences"]
        if not isinstance(fences, Mapping) or set(fences) != {
            "credential_revision",
            "access_token_release_seal_digest",
            "credential_use_fence_digest",
        }:
            _invalid()
        if authority.payload["authorization_binding_digest"] is None:
            if any(item is not None for item in fences.values()):
                _invalid()
        else:
            _positive(fences["credential_revision"])
            require_digest(fences["access_token_release_seal_digest"])
            require_digest(fences["credential_use_fence_digest"])
        object.__setattr__(self, "payload", value)

    @property
    def digest(self):
        return tool_value_digest(CATALOG_OPERATION_SCHEMA_ID, self.payload)

    @property
    def grant(self):
        authority = McpAuthorityScope(
            "mcp.catalog.read.authority_scope.v1", self.payload["authority_scope"]
        )
        return ScopedPermissionGrant(
            CATALOG_CALLER_PLUGIN_ID,
            "mcp.catalog.read",
            RiskClass(self.payload["risk_class"]),
            authority.schema_id,
            authority.digest,
        )


@dataclass(frozen=True, slots=True, repr=False)
class CatalogOperation:
    record: CatalogOperationRecord
    revision: int
    state: str
    dispatch_fact: Mapping[str, Any] | None = None
    terminal_fact: Mapping[str, Any] | None = None

    def __post_init__(self):
        if type(self.record) is not CatalogOperationRecord or type(self.revision) is not int:
            _invalid()
        shape = (self.revision, self.dispatch_fact is not None, self.terminal_fact is not None)
        allowed = {
            "reserved": ((1, False, False),),
            "dispatch_started": ((2, True, False),),
            "observed": ((3, True, True),),
            "rejected": ((2, False, True), (3, True, True)),
        }
        if type(self.state) is not str or shape not in allowed.get(self.state, ()):
            _invalid()
        for name in ("dispatch_fact", "terminal_fact"):
            fact = getattr(self, name)
            if fact is not None:
                if not isinstance(fact, Mapping):
                    _invalid()
                object.__setattr__(self, name, bounded_json_value(fact, maximum_bytes=32_768))

    @property
    def dispatched(self):
        return self.dispatch_fact is not None


def _base(record, revision):
    if type(record) is not CatalogOperationRecord:
        _invalid()
    scope = record.payload["authority_scope"]
    return {
        "schema_version": 1,
        "revision": revision,
        "operation_id": record.payload["operation_id"],
        "source_binding_digest": scope["remote_source_binding_digest"],
        "client_binding_digest": scope["remote_client_binding_digest"],
    }


def _time_within(record, value):
    _positive(value)
    if not record.payload["issued_at_epoch_ms"] <= value < record.payload["deadline_epoch_ms"]:
        _invalid()


def catalog_reservation_fact(record: CatalogOperationRecord):
    fact = _base(record, 1) | {"record": record.payload, "record_digest": record.digest}
    replay_catalog_event(None, CATALOG_EVENTS[0], fact)
    return fact


def catalog_dispatch_fact(current: CatalogOperation, *, dispatched_at_epoch_ms: int):
    if type(current) is not CatalogOperation:
        _invalid()
    fact = _base(current.record, 2) | {
        "expected_revision": current.revision,
        "record_digest": current.record.digest,
        "dispatched_at_epoch_ms": dispatched_at_epoch_ms,
    }
    fact["dispatch_fence_digest"] = _dispatch_digest(current.record, fact)
    replay_catalog_event(current, CATALOG_EVENTS[1], fact)
    return fact


def catalog_observed_fact(
    current: CatalogOperation,
    *,
    response: McpCatalogReadResponse,
    observed_at_epoch_ms: int,
    response_admission_digest: str | None,
):
    if (
        type(current) is not CatalogOperation
        or type(response) is not McpCatalogReadResponse
        or response.payload["status"] != "succeeded"
    ):
        _invalid()
    fact = _base(current.record, 3) | {
        "schema_version": 2,
        "catalog_digest": response.payload["observed_catalog_digest"],
        "accepted_count": response.payload["tool_count"],
        "rejected_count": 0,
        "observed_at_epoch_ms": observed_at_epoch_ms,
        "expires_at_epoch_ms": observed_at_epoch_ms + 300_000,
        "response_admission_digest": response_admission_digest,
    }
    inventory = catalog_inventory(
        parse_bounded_json(
            response.payload["catalog_canonical_json"],
            maximum_bytes=MAX_CATALOG_BYTES,
            require_canonical=True,
        )
    )
    fact["tool_definition_digests"] = inventory
    fact["tool_inventory_digest"] = tool_value_digest(
        "agent.tool.remote_catalog_inventory.v1", inventory
    )
    replay_catalog_event(current, CATALOG_EVENTS[2], fact)
    return fact


def catalog_rejected_fact(current: CatalogOperation, *, diagnostic_code: str):
    if type(current) is not CatalogOperation:
        _invalid()
    fact = _base(current.record, current.revision + 1) | {"diagnostic_code": diagnostic_code}
    replay_catalog_event(current, CATALOG_EVENTS[3], fact)
    return fact


def _dispatch_digest(record, fact):
    return tool_value_digest(
        "agent.tool.catalog_operation.dispatch_fence.v1",
        {
            "record_digest": record.digest,
            "fact": fact,
        },
    )


def replay_catalog_event(
    current: CatalogOperation | None, event_type: str, payload
) -> CatalogOperation:
    value = bounded_json_value(payload, maximum_bytes=32_768)
    if not isinstance(value, Mapping) or event_type not in CATALOG_EVENTS:
        _invalid()
    if event_type == CATALOG_EVENTS[0]:
        if current is not None or set(value) != _BASE | {"record", "record_digest"}:
            _invalid()
        record = CatalogOperationRecord(value["record"])
        if value["record_digest"] != record.digest or any(
            value[key] != item for key, item in _base(record, 1).items()
        ):
            _invalid()
        if type(value["revision"]) is not int or type(value["schema_version"]) is not int:
            _invalid()
        return CatalogOperation(record, 1, "reserved")
    if type(current) is not CatalogOperation or current.state not in (
        "reserved",
        "dispatch_started",
    ):
        _invalid()
    record = current.record
    expected_base = _base(record, current.revision + 1)
    if event_type == CATALOG_EVENTS[2] and value.get("schema_version") == 2:
        expected_base["schema_version"] = 2
    if any(value.get(key) != item for key, item in expected_base.items()):
        _invalid()
    if type(value["revision"]) is not int or type(value["schema_version"]) is not int:
        _invalid()
    if event_type == CATALOG_EVENTS[1]:
        if current.state != "reserved" or set(value) != _BASE | {
            "expected_revision",
            "record_digest",
            "dispatched_at_epoch_ms",
            "dispatch_fence_digest",
        }:
            _invalid()
        if (
            type(value["expected_revision"]) is not int
            or value["expected_revision"] != 1
            or value["record_digest"] != record.digest
        ):
            _invalid()
        _time_within(record, value["dispatched_at_epoch_ms"])
        fact = {key: item for key, item in value.items() if key != "dispatch_fence_digest"}
        if value["dispatch_fence_digest"] != _dispatch_digest(record, fact):
            _invalid()
        return CatalogOperation(record, 2, "dispatch_started", value)
    if event_type == CATALOG_EVENTS[2]:
        inventory_fields = (
            {"tool_definition_digests", "tool_inventory_digest"}
            if value["schema_version"] == 2
            else set()
        )
        if (
            current.state != "dispatch_started"
            or set(value)
            != _BASE
            | {
                "catalog_digest",
                "accepted_count",
                "rejected_count",
                "observed_at_epoch_ms",
                "expires_at_epoch_ms",
                "response_admission_digest",
            }
            | inventory_fields
        ):
            _invalid()
        require_digest(value["catalog_digest"])
        if (
            type(value["accepted_count"]) is not int
            or not 0 <= value["accepted_count"] <= 128
            or type(value["rejected_count"]) is not int
            or value["rejected_count"] != 0
        ):
            _invalid()
        if inventory_fields:
            require_catalog_inventory(value)
        _time_within(record, value["observed_at_epoch_ms"])
        if (
            value["observed_at_epoch_ms"] < current.dispatch_fact["dispatched_at_epoch_ms"]
            or _positive(value["expires_at_epoch_ms"]) != value["observed_at_epoch_ms"] + 300_000
        ):
            _invalid()
        bearer = record.payload["authority_scope"]["bearer_response_guard_digest"] is not None
        if bearer:
            require_digest(value["response_admission_digest"])
        elif value["response_admission_digest"] is not None:
            _invalid()
        return CatalogOperation(record, 3, "observed", current.dispatch_fact, value)
    if (
        set(value) != _BASE | {"diagnostic_code"}
        or type(value["diagnostic_code"]) is not str
        or value["diagnostic_code"] not in MCP_CATALOG_FAILURE_CODES
    ):
        _invalid()
    return CatalogOperation(record, current.revision + 1, "rejected", current.dispatch_fact, value)
