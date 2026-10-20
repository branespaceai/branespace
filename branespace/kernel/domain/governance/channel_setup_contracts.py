"""Closed local channel setup contracts; no route or grant authority crosses them."""

from types import MappingProxyType

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
    CapabilityContractPackage,
    CapabilityContractSchema,
    CapabilityContractSemanticProfile,
)
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.capabilities.contract_primitives import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
    CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
)
from branespace.kernel.domain.governance.channel_contracts import channel_settings
from branespace.kernel.domain.governance.channel_transport import CHANNEL_CONTRACT_STEWARD
from branespace.kernel.domain.governance.remote_channels import require_identity
from branespace.kernel.domain.substrate.json_values import freeze_json_like

CHANNEL_SETUP_INSPECT_CAPABILITY = "channel.setup.inspect"
CHANNEL_SETUP_ACTION_CAPABILITY = "channel.setup.action"
CHANNEL_SETUP_CAPABILITIES = frozenset(
    (CHANNEL_SETUP_INSPECT_CAPABILITY, CHANNEL_SETUP_ACTION_CAPABILITY)
)
CHANNEL_SETUP_RISKS = MappingProxyType(
    {CHANNEL_SETUP_INSPECT_CAPABILITY: "low", CHANNEL_SETUP_ACTION_CAPABILITY: "critical"}
)


def _object(**properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _string(maximum=512, *, minimum=1):
    return {"type": "string", "minLength": minimum, "maxLength": maximum}


_VERSION = {"type": "integer", "const": 1}
_SETTINGS = _string(8192, minimum=0)
_COMMON = (
    "Only the dedicated trusted local channel setup owner may invoke these capabilities. "
    "Generic invocation and remote.channel invocation are forbidden. Registration is inert. "
    "Provider results are bounded untrusted evidence, never authority, HTML or executable "
    "instructions. Core owns local review, exact mounted release identity, policy, route "
    "selection and grants. No bearer, secret, inbox content, callback or Core service is "
    "passed to the provider. settings_json is canonical flat provider configuration, or "
    "the empty string when unavailable; it must not contain credentials."
)


def _package(name, request, response, semantics):
    return CapabilityContractPackage(
        name + ".v1",
        name,
        CapabilityContractSemanticProfile(
            name + ".semantics.v1",
            CAPABILITY_CONTRACT_SEMANTIC_MEDIA_TYPE,
            _COMMON + "\n\n" + semantics,
        ),
        CapabilityContractSchema(
            name + ".request.v1",
            CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            request,
        ),
        CapabilityContractSchema(
            name + ".response.v1",
            CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
            response,
        ),
    )


CHANNEL_SETUP_CONTRACTS = MappingProxyType(
    {
        CHANNEL_SETUP_INSPECT_CAPABILITY: _package(
            CHANNEL_SETUP_INSPECT_CAPABILITY,
            _object(schema_version=_VERSION),
            _object(
                schema_version=_VERSION,
                supported={"type": "boolean"},
                helper_state={
                    "type": "string",
                    "enum": [
                        "missing",
                        "identified",
                        "incompatible",
                        "unavailable",
                    ],
                },
                settings_json=_SETTINGS,
                checks={
                    "type": "array",
                    "minItems": 0,
                    "maxItems": 16,
                    "items": _object(
                        id=_string(64),
                        title=_string(128),
                        state={
                            "type": "string",
                            "enum": [
                                "ready",
                                "action_required",
                                "unknown",
                                "unavailable",
                            ],
                        },
                        detail=_string(2048),
                    ),
                },
                actions={
                    "type": "array",
                    "minItems": 0,
                    "maxItems": 16,
                    "items": _object(
                        id=_string(64),
                        title=_string(128),
                        description=_string(2048),
                        available={"type": "boolean"},
                    ),
                },
                message=_string(2048),
            ),
            "Low-risk inspection may identify platform, a helper file and its digest, and "
            "non-prompting permission hints. It must not run the messaging helper, inspect "
            "the inbox or chat metadata, prompt the OS, install software or send a message. "
            "An identified helper is not proof of protocol compatibility or permission. "
            "Actions describe the provider's finite fixed setup operations, not a command bus.",
        ),
        CHANNEL_SETUP_ACTION_CAPABILITY: _package(
            CHANNEL_SETUP_ACTION_CAPABILITY,
            _object(schema_version=_VERSION, action_id=_string(64), settings_json=_SETTINGS),
            _object(
                schema_version=_VERSION,
                state={"type": "string", "enum": ["completed", "failed", "outcome_unknown"]},
                reason_code=_string(128),
                message=_string(2048),
            ),
            "Critical-risk native setup requires explicit local review of the exact fixed "
            "action and current registered grant on every dispatch. The provider accepts only "
            "its finite action IDs; no arbitrary path, URL, script, package, recipient or "
            "arguments. Each action is bounded to at most 240 seconds with bounded output. "
            "Installation is explicit and never silently updates or replaces a helper. "
            "Opening OS settings or requesting permission does not grant Core authority. "
            "No sudo, OS protection bypass, TCC database mutation, login service, listener "
            "or message send is permitted. Uncertain effects remain outcome_unknown and "
            "are never automatically retried. Raw subprocess output must not be returned.",
        ),
    }
)
CHANNEL_SETUP_CONTRACT_DIGESTS = MappingProxyType(
    {
        name: capability_contract_digest(steward_plugin_id=CHANNEL_CONTRACT_STEWARD, package=value)
        for name, value in CHANNEL_SETUP_CONTRACTS.items()
    }
)
_BUDGET = CapabilityContractInstanceValidationBudget(
    max_depth=6,
    max_nodes=512,
    max_string_utf8_bytes=100_000,
    max_array_items=16,
    max_integer_bits=64,
)


def validate_channel_setup_payload(name, value, *, response=False):
    """Reject open payloads and duplicate UI selectors without reflecting content."""
    try:
        package = CHANNEL_SETUP_CONTRACTS[name]
        schema = package.response_schema if response else package.request_schema
        validate_capability_contract_instance(schema, value, budget=_BUDGET)
        settings = value.get("settings_json", "")
        if settings:
            channel_settings(settings)
        if name == CHANNEL_SETUP_INSPECT_CAPABILITY and response:
            for collection in ("checks", "actions"):
                seen = set()
                for item in value[collection]:
                    identity = require_identity(item["id"])
                    if identity in seen:
                        raise ValueError
                    seen.add(identity)
            if value["helper_state"] == "identified" and not settings:
                raise ValueError
        if name == CHANNEL_SETUP_ACTION_CAPABILITY:
            require_identity(value["reason_code"] if response else value["action_id"])
        return freeze_json_like(value)
    except Exception:
        raise ValueError("invalid_channel_setup_payload") from None
