"""Closed, engine-independent facts for one explicitly approved native-tool check."""

from collections.abc import Mapping

from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.domain.tools.agent.declarations.facets import model_tool_package_digest
from branespace.kernel.domain.tools.agent.values.json_values import bounded_text
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
    require_identifier,
)
from branespace.kernel.domain.tools.capabilities.image_generation_v2 import (
    IMAGE_GENERATE_CONTRACT_DIGEST,
    IMAGE_GENERATE_CONTRACT_ID,
)
from branespace.kernel.domain.tools.capabilities.model_compatibility_check import (
    model_check_template_digest,
)
from branespace.kernel.domain.tools.capabilities.web_search import (
    WEB_SEARCH_CONTRACT_DIGEST,
    WEB_SEARCH_CONTRACT_ID,
)

NATIVE_TOOL_CHECK_SOURCE = "kernel.native_tool_check"
NATIVE_TOOL_CHECK_DISPATCHED_EVENT = NATIVE_TOOL_CHECK_SOURCE + ".dispatched"
NATIVE_TOOL_CHECK_SETTLED_EVENT = NATIVE_TOOL_CHECK_SOURCE + ".settled"
NATIVE_TOOL_CHECK_ACTOR_ID = "local.node.operator"
NATIVE_TOOL_CHECK_BRANE_TYPE = "native_tool.compatibility_check.v1"
_SCOPE_SCHEMA = "native_tool.compatibility_scope.v1"
_SCOPE_FIELDS = frozenset(
    (
        "schema_id",
        "provider_id",
        "provider_plugin_id",
        "capability_name",
        "model_id",
        "manifest_digest",
        "runtime_artifact_revision",
        "contract_id",
        "contract_digest",
        "connection_id",
        "connection_revision",
        "connection_binding_digest",
        "template_digest",
        "route_digest",
    )
)
_RECORD_FIELDS = frozenset(("operation_id", "scope", "scope_digest", "state"))
NATIVE_TOOL_CHECK_TERMINAL_STATES = frozenset(
    ("supported", "not_confirmed", "outcome_unknown", "unavailable", "access_denied")
)
_CONTRACTS = {
    "image.generate": (IMAGE_GENERATE_CONTRACT_ID, IMAGE_GENERATE_CONTRACT_DIGEST),
    "web.search": (WEB_SEARCH_CONTRACT_ID, WEB_SEARCH_CONTRACT_DIGEST),
}
MAX_SUPPORTED_NATIVE_TOOL_MODELS = 256


class NativeToolCheckUnavailable(RuntimeError):
    """Content-free invalid or conflicting check lineage; never dispatch authority."""


def _invalid():
    return NativeToolCheckUnavailable("native_tool_check_unavailable")


def validate_native_tool_check_scope(value):
    try:
        if not isinstance(value, Mapping):
            raise ValueError
        model_check = value.get("capability_name") == "model.infer"
        if set(value) != (
            _SCOPE_FIELDS | {"default_selection_digest"} if model_check else _SCOPE_FIELDS
        ):
            raise ValueError
        result = dict(value)
        if result["schema_id"] != _SCOPE_SCHEMA:
            raise ValueError
        for name in ("provider_id", "provider_plugin_id", "capability_name", "contract_id"):
            require_identifier(result[name])
        if model_check:
            require_digest(result["default_selection_digest"])
            if (
                model_tool_package_digest(result["contract_id"]) != result["contract_digest"]
                or not result["contract_digest"]
                or result["connection_id"] is None
                or "*" in result["model_id"]
                or result["template_digest"] != model_check_template_digest(result["contract_id"])
            ):
                raise ValueError
        elif _CONTRACTS.get(result["capability_name"]) != (
            result["contract_id"],
            result["contract_digest"],
        ):
            raise ValueError
        model = bounded_text(result["model_id"], 255, minimum=1)
        if model != model.strip() or any(ord(character) < 32 for character in model):
            raise ValueError
        for name in (
            "manifest_digest",
            "runtime_artifact_revision",
            "contract_digest",
            "template_digest",
            "route_digest",
        ):
            require_digest(result[name])
        connection = tuple(
            result[name]
            for name in ("connection_id", "connection_revision", "connection_binding_digest")
        )
        if connection != (None, None, None):
            validate_connection_id(connection[0])
            if type(connection[1]) is not int or not 1 <= connection[1] < 2**63:
                raise ValueError
            require_digest(connection[2])
        route = {
            key: item for key, item in result.items() if key not in {"model_id", "route_digest"}
        }
        if result["route_digest"] != scoped_authority_scope_digest(route):
            raise ValueError
        return result
    except TypeError, ValueError:
        raise _invalid() from None


def validate_native_tool_check_record(value, operation_id):
    try:
        if not isinstance(value, Mapping) or set(value) != _RECORD_FIELDS:
            raise ValueError
        if require_correlation_id(value["operation_id"]) != operation_id:
            raise ValueError
        scope = validate_native_tool_check_scope(value["scope"])
        if (
            require_digest(value["scope_digest"]) != scoped_authority_scope_digest(scope)
            or value["state"] not in NATIVE_TOOL_CHECK_TERMINAL_STATES
        ):
            raise ValueError
        return {**value, "scope": scope}
    except TypeError, ValueError:
        raise _invalid() from None
