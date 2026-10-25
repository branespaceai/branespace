"""The shared context compaction capability's closed, content-free wire shape."""

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractPackage,
    CapabilityContractSchema,
    CapabilityContractSemanticProfile,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest

CONTEXT_COMPACT_CAPABILITY = "context.compact"
CONTEXT_COMPACT_STEWARD = "ai.branespace.core.context_assembly"
CONTEXT_COMPACT_CONTRACT = "context.compact.v1"
CONTEXT_COMPACT_REQUEST = "context.compact.request.v1"
CONTEXT_COMPACT_RESPONSE = "context.compact.response.v1"

_HANDLES = {"type": "array", "items": {"type": "string", "minLength": 1}, "minItems": 0}
_SCHEMA = {
    "type": "object",
    "properties": {"units": _HANDLES},
    "required": ["units"],
    "additionalProperties": False,
}
CONTEXT_COMPACT_PACKAGE = CapabilityContractPackage(
    contract_id=CONTEXT_COMPACT_CONTRACT,
    capability_name=CONTEXT_COMPACT_CAPABILITY,
    semantic_profile=CapabilityContractSemanticProfile(
        profile_id="context.compact.semantics.v1",
        media_type="text/markdown;charset=utf-8",
        document=(
            "# context.compact.semantics.v1\n"
            "\n"
            "- A selected plugin chooses reductions over host-issued ordered context handles.\n"
            "- The host binds the exact model, connection, capacity facts, module settings, and authority.\n"
            "- Policy defaults belong to the plugin; known smaller effective model limits prevail.\n"
            "- Every measurement accounts for the complete native request and reserves its output.\n"
            "- Summary inference is a separate authorized, journaled child; it cannot recurse into compaction.\n"
            "- Sources remain canonical. Accepted generations preserve complete ordered source coverage.\n"
            "- Protected input and outstanding tool exchanges cannot be summarized or replayed.\n"
            "- A completed reduction is published atomically in the selected database.\n"
            "- Typed content-free progress is host-owned and independently readable.\n"
            "- Changed authority or model binding invalidates preparation; no implicit reroute or retry.\n"
            "- The exact Profile selects compact or recent mode. Recent mode retains a c"
            "onfigured token suffix using local source size before remote measurement, n"
            "ever summarizes, and records omitted canonical prefix spans. Protected curr"
            "ent intent, instructions and unresolved exchanges remain intact. Final cove"
            "rage includes explicit omissions; no source is silently lost.\n"
            "- Numerical policy changes invalidate preparation and cache currentness wit"
            "hout changing unchanged recipient, retention and source-access consent. Sum"
            "mary evidence identifies its parent Run or routing attempt.\n"
        ),
    ),
    request_schema=CapabilityContractSchema(
        schema_id=CONTEXT_COMPACT_REQUEST,
        schema_language="branespace.closed_json_schema.v1",
        schema=_SCHEMA,
    ),
    response_schema=CapabilityContractSchema(
        schema_id=CONTEXT_COMPACT_RESPONSE,
        schema_language="branespace.closed_json_schema.v1",
        schema=_SCHEMA,
    ),
)
CONTEXT_COMPACT_DIGEST = capability_contract_digest(
    steward_plugin_id=CONTEXT_COMPACT_STEWARD,
    package=CONTEXT_COMPACT_PACKAGE,
)
