"""Closed public-client onboarding facts and its dedicated effect package."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace

from branespace.kernel.domain.capabilities.contract_declarations import (
    parse_capability_contract_packages,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray

from .._discovery.metadata import OAuthPublicMetadataDocument, _validate_document
from .._protocol.effects import OAUTH_STEWARD_PLUGIN_ID, _package, _Request, _Response
from .._protocol.endpoints import canonical_oauth_endpoint, canonical_oauth_issuer
from .._protocol.registration import _callback, _scopes
from .._protocol.values import bounded_value, digest, identity, record, text, value_digest

SETUP_SCHEMA = "connection.authorization.oauth.client_setup.v1"
SETUP_EVENT = "connection.authorization.oauth.client_setup.revised"
SETUP_SOURCE = OAUTH_STEWARD_PLUGIN_ID
SETUP_PROOF = "connection.authorization.oauth.client_setup.presenter_proof.v1"
SETUP_SCOPE = "connection.authorization.oauth.client_setup.scope.v1"
_base = _package("client.setup", "oauth_client_setup", "client_setup", "critical", "")
_document = dict(_base.package)
_document["semantic_profile"] = dict(
    _document["semantic_profile"],
    document=(
        "# OAuth public-client setup\n\n"
        "One fixed first-party provider performs bounded MCP challenge and RFC 8414/OIDC "
        "discovery, a public Client ID Metadata Document GET or an RFC 7591 native-client "
        "POST for one event-backed setup operation. Two signed operator reviews separately "
        "authorize discovery and exact client identity metadata; manual public IDs use no POST. "
        "Multiple issuers require an explicit choice and never share client registrations. "
        "The one-shot policy, live source/runtime and durable dispatch precede I/O. "
        "No generic invocation, credentials, redirects, reactive replay, or private endpoints. "
        "Only bounded independently validated public fields leave private response custody. "
        "An unresolved registration remains uncertain without automatic retry."
    ),
)
OAUTH_CLIENT_SETUP = replace(
    _base,
    package=bounded_value(_document),
    contract_digest=capability_contract_digest(
        steward_plugin_id=OAUTH_STEWARD_PLUGIN_ID,
        package=parse_capability_contract_packages([_document])[0],
    ),
)


class OAuthClientSetupRequest(_Request):
    __slots__ = ()
    PACKAGE = OAUTH_CLIENT_SETUP


class OAuthClientSetupResponse(_Response):
    __slots__ = ()
    PACKAGE = OAUTH_CLIENT_SETUP


_PARENTS = {
    "connection_id",
    "connection_revision",
    "connection_digest",
    "source_id",
    "source_revision",
    "source_content_digest",
    "source_relation_digest",
    "endpoint",
    "callback_uri",
    "authorization_profile_id",
    "authorization_profile_digest",
    "activated_manifest_digest",
    "runtime_artifact_revision",
    "registration_slot_revision",
}
_FIELDS = {
    "schema_id",
    "id",
    "revision",
    "parents",
    "state",
    "presenter_session_id",
    "host_generation_id",
    "issued_at_epoch_ms",
    "deadline_epoch_ms",
    "nonce",
    "metadata",
    "effects",
    "registration_id",
    "reason",
    "proof_digest",
}
_TRANSITIONS = {
    "metadata_review": {"reading_metadata", "declined", "failed_no_effect"},
    "reading_metadata": {
        "reading_metadata",
        "issuer_selection",
        "client_configuration",
        "registration_review",
        "failed_no_effect",
    },
    "issuer_selection": {"reading_metadata", "declined", "failed_no_effect"},
    "client_configuration": {"registration_review", "declined", "failed_no_effect"},
    "registration_review": {"registering", "declined", "failed_no_effect"},
    "registering": {"registering", "ready", "outcome_unknown", "failed_no_effect"},
    "ready": set(),
    "declined": set(),
    "failed_no_effect": set(),
    "outcome_unknown": set(),
}


def _metadata(value):
    required = {
        "issuer",
        "resource",
        "authorization_endpoint",
        "token_endpoint",
        "registration_endpoint",
        "scopes",
    }
    optional = {
        "client_metadata_document_supported",
        "supports_refresh",
        "offline_access_supported",
        "discovery_document",
    }
    if not isinstance(value, Mapping) or not required <= set(value) <= required | optional:
        raise ValueError("client_setup_invalid")
    if canonical_oauth_issuer(value["issuer"]) != value["issuer"]:
        raise ValueError("client_setup_invalid")
    for name in ("resource", "authorization_endpoint", "token_endpoint", "registration_endpoint"):
        if name == "registration_endpoint" and value[name] is None:
            continue
        if canonical_oauth_endpoint(value[name]) != value[name]:
            raise ValueError("client_setup_invalid")
    _scopes(value["scopes"])
    for name in optional - {"discovery_document"}:
        if name in value and type(value[name]) is not bool:
            raise ValueError("client_setup_invalid")
    if "discovery_document" in value:
        document = OAuthPublicMetadataDocument(value["discovery_document"])
        if (
            document.payload["metadata_role"] != "authorization_server"
            or document.payload["public_document"]["issuer"] != value["issuer"]
        ):
            raise ValueError("client_setup_invalid")


def _result(role, value):
    if value is None:
        if role == "registration":
            raise ValueError("client_setup_invalid")
    elif role == "protected_resource":
        public = {k: v for k, v in value.items() if k != "discovery_document"}
        _validate_document(public, role)
        if "discovery_document" in value:
            document = OAuthPublicMetadataDocument(value["discovery_document"])
            if (
                document.payload["metadata_role"] != role
                or document.payload["public_document"] != public
            ):
                raise ValueError("client_setup_invalid")
    elif role == "authorization_server":
        _metadata(value)
    else:
        if not isinstance(value, Mapping) or not {"client_id"} <= set(value) <= {
            "client_id",
            "scopes",
        }:
            raise ValueError("client_setup_invalid")
        text(value["client_id"], 1024)
        if any(not 33 <= ord(c) <= 126 for c in value["client_id"]):
            raise ValueError("client_setup_invalid")
        if "scopes" in value:
            _scopes(value["scopes"])


def _selection(value):
    fields = {"issuer", "method", "client_id", "metadata_uri", "scopes"}
    if isinstance(value, Mapping) and "adapter" in value:
        fields.add("adapter")
        ref = record(
            value["adapter"],
            {
                "adapter_id",
                "descriptor_digest",
                "activated_manifest_digest",
                "runtime_artifact_revision",
            },
        )
        text(ref["adapter_id"], 255)
        for key in ("descriptor_digest", "activated_manifest_digest", "runtime_artifact_revision"):
            digest(ref[key])
        if value.get("method") != "dynamic":
            raise ValueError("client_setup_invalid")
    record(value, fields)
    if value["issuer"] is not None and canonical_oauth_issuer(value["issuer"]) != value["issuer"]:
        raise ValueError("client_setup_invalid")
    if value["method"] not in (None, "dynamic", "metadata_document", "manual"):
        raise ValueError("client_setup_invalid")
    if canonical_oauth_endpoint(value["metadata_uri"]) != value["metadata_uri"]:
        raise ValueError("client_setup_invalid")
    if value["client_id"] is not None:
        text(value["client_id"], 1024)
        if any(not 33 <= ord(c) <= 126 for c in value["client_id"]):
            raise ValueError("client_setup_invalid")
    _scopes(value["scopes"])


@dataclass(frozen=True, slots=True, repr=False)
class OAuthClientSetup:
    payload: object

    def __post_init__(self):
        v = bounded_value(self.payload, maximum_bytes=65_536)
        if not isinstance(v, Mapping) or not _FIELDS <= set(v) <= _FIELDS | {"selection"}:
            raise ValueError("client_setup_invalid")
        selection = v.get("selection")
        if selection is not None:
            _selection(selection)
        if v["schema_id"] != SETUP_SCHEMA or v["state"] not in _TRANSITIONS:
            raise ValueError("client_setup_invalid")
        for k in ("id", "presenter_session_id", "host_generation_id"):
            identity(v[k])
        for k in ("revision", "issued_at_epoch_ms", "deadline_epoch_ms"):
            if type(v[k]) is not int or not 0 < v[k] < 2**63:
                raise ValueError("client_setup_invalid")
        if not 0 < v["deadline_epoch_ms"] - v["issued_at_epoch_ms"] <= 120_000:
            raise ValueError("client_setup_invalid")
        if not re.fullmatch(r"[0-9a-f]{64}", v["nonce"]):
            raise ValueError("client_setup_invalid")
        p = record(v["parents"], _PARENTS)
        validate_connection_id(p["connection_id"])
        identity(p["source_id"])
        for k in ("source_revision", "connection_revision"):
            if type(p[k]) is not int or p[k] < 1:
                raise ValueError("client_setup_invalid")
        if type(p["registration_slot_revision"]) is not int or p["registration_slot_revision"] < 0:
            raise ValueError("client_setup_invalid")
        for k in (
            "connection_digest",
            "source_content_digest",
            "source_relation_digest",
            "authorization_profile_digest",
            "activated_manifest_digest",
            "runtime_artifact_revision",
        ):
            digest(p[k])
        text(p["authorization_profile_id"], 255)
        if canonical_oauth_endpoint(p["endpoint"]) != p["endpoint"]:
            raise ValueError("client_setup_invalid")
        _callback(p["callback_uri"])
        if v["registration_id"] is not None:
            identity(v["registration_id"])
        if (v["state"] == "ready") != (v["registration_id"] is not None):
            raise ValueError("client_setup_invalid")
        if v["reason"] not in (
            None,
            "declined",
            "expired",
            "source_changed",
            "unsupported_metadata",
            "client_metadata_unavailable",
            "network_unavailable",
            "registration_unconfirmed",
        ):
            raise ValueError("client_setup_invalid")
        if v["proof_digest"] is not None:
            digest(v["proof_digest"])
        if not isinstance(v["effects"], (list, FrozenJsonArray)):
            raise ValueError("client_setup_invalid")
        if len(v["effects"]) > 3:
            raise ValueError("client_setup_invalid")
        roles = (
            {"protected_resource"},
            {"authorization_server"},
            {"registration", "client_metadata"},
        )
        for i, e in enumerate(v["effects"]):
            record(e, {"id", "role", "uri", "state", "request", "public_result"})
            identity(e["id"])
            request = OAuthClientSetupRequest(e["request"])
            if (
                request.payload["operation_id"] != v["id"]
                or canonical_oauth_endpoint(e["uri"]) != e["uri"]
                or e["role"] not in roles[i]
                or e["state"] not in ("dispatched", "succeeded")
                or i < len(v["effects"]) - 1
                and (e["state"] != "succeeded" or e["public_result"] is None)
            ):
                raise ValueError("client_setup_invalid")
            if e["state"] == "dispatched":
                if e["public_result"] is not None:
                    raise ValueError("client_setup_invalid")
            else:
                _result(e["role"], e["public_result"])
        if len({e["id"] for e in v["effects"]}) != len(v["effects"]):
            raise ValueError("client_setup_invalid")
        if v["metadata"] is not None:
            _metadata(v["metadata"])
            if len(v["effects"]) < 2 or v["effects"][1]["public_result"] != v["metadata"]:
                raise ValueError("client_setup_invalid")
        if (
            v["state"]
            in (
                "client_configuration",
                "registration_review",
                "registering",
                "ready",
                "outcome_unknown",
            )
            and v["metadata"] is None
        ):
            raise ValueError("client_setup_invalid")
        if (
            v["state"] in ("metadata_review", "reading_metadata", "issuer_selection")
            and v["metadata"] is not None
        ):
            raise ValueError("client_setup_invalid")
        if v["state"] == "metadata_review" and (v["effects"] or v["proof_digest"] is not None):
            raise ValueError("client_setup_invalid")
        if (
            v["state"]
            in ("reading_metadata", "issuer_selection", "registering", "ready", "outcome_unknown")
            and v["proof_digest"] is None
        ):
            raise ValueError("client_setup_invalid")
        if v["state"] in ("registration_review", "client_configuration") and (
            len(v["effects"]) != 2 or v["proof_digest"] is not None
        ):
            raise ValueError("client_setup_invalid")
        if v["state"] in ("ready", "outcome_unknown") and len(v["effects"]) != (
            2 if selection and selection["method"] == "manual" else 3
        ):
            raise ValueError("client_setup_invalid")
        if v["state"] == "ready" and v["effects"][-1]["state"] != "succeeded":
            raise ValueError("client_setup_invalid")
        if (
            v["state"] in ("reading_metadata", "declined", "failed_no_effect")
            and len(v["effects"]) > 2
            and v["effects"][-1]["role"] == "registration"
        ):
            raise ValueError("client_setup_invalid")
        object.__setattr__(self, "payload", bounded_value(v, maximum_bytes=65_536))

    @property
    def digest(self):
        return value_digest(SETUP_SCHEMA, self.payload)

    def transition(self, state, **updates):
        if state not in _TRANSITIONS[self.payload["state"]]:
            raise ValueError("client_setup_transition_invalid")
        successor = OAuthClientSetup(
            {**self.payload, **updates, "state": state, "revision": self.payload["revision"] + 1}
        )
        self.require_successor(successor)
        return successor

    def require_successor(self, successor):
        a, b = self.payload, successor.payload
        if (
            b["state"] not in _TRANSITIONS[a["state"]]
            or b["revision"] != a["revision"] + 1
            or any(
                a[k] != b[k]
                for k in ("id", "parents", "presenter_session_id", "host_generation_id")
            )
        ):
            raise ValueError("client_setup_transition_invalid")
        preparing_review = (
            a["state"] == "reading_metadata"
            and b["state"] in ("registration_review", "client_configuration")
        ) or (a["state"] == "client_configuration" and b["state"] == "registration_review")
        choosing = a["state"] == "issuer_selection" and b["state"] == "reading_metadata"
        if a.get("selection") != b.get("selection") and not preparing_review and not choosing:
            raise ValueError("client_setup_transition_invalid")
        approving = a["state"] in ("metadata_review", "registration_review") and b["state"] in (
            "reading_metadata",
            "registering",
            "declined",
        )
        if not preparing_review and any(
            a[k] != b[k] for k in ("metadata", "nonce", "issued_at_epoch_ms", "deadline_epoch_ms")
        ):
            raise ValueError("client_setup_transition_invalid")
        if not preparing_review and not approving and a["proof_digest"] != b["proof_digest"]:
            raise ValueError("client_setup_transition_invalid")
        if approving and b["proof_digest"] is None:
            raise ValueError("client_setup_transition_invalid")
        before, after = a["effects"], b["effects"]
        if before != after:
            if a["state"] != b["state"] or b["state"] not in ("reading_metadata", "registering"):
                raise ValueError("client_setup_transition_invalid")
            if len(after) == len(before) + 1:
                if list(after[:-1]) != list(before) or after[-1]["state"] != "dispatched":
                    raise ValueError("client_setup_transition_invalid")
            elif len(after) == len(before) and after:
                if (
                    list(after[:-1]) != list(before[:-1])
                    or before[-1]["state"] != "dispatched"
                    or after[-1]["state"] != "succeeded"
                    or any(before[-1][k] != after[-1][k] for k in ("id", "role", "uri", "request"))
                ):
                    raise ValueError("client_setup_transition_invalid")
            else:
                raise ValueError("client_setup_transition_invalid")

    @property
    def display_text(self):
        p, m = self.payload["parents"], self.payload["metadata"]
        if self.payload["state"] == "metadata_review":
            return (
                f"Read public OAuth metadata for {p['endpoint']} and its advertised authorization server. "
                "No account credentials are sent. This does not sign in or run tools."
            )
        if self.payload["state"] == "registration_review" and m:
            choice = self.payload.get("selection") or {"method": "dynamic", "scopes": m["scopes"]}
            if choice["method"] == "metadata_document":
                action = (
                    f"Read and validate Branespace’s public client metadata at {choice['metadata_uri']}. "
                    "No client registration POST is sent."
                )
            elif choice["method"] == "manual":
                action = f"Use the operator-provided public client ID: {choice['client_id']}."
            else:
                action = f"Register Branespace as a public native OAuth client at {m['registration_endpoint']}."
            if choice.get("adapter"):
                action += "\nMetadata adapter: " + choice["adapter"]["adapter_id"]
            return (
                action + "\n"
                f"Issuer: {m['issuer']}\nResource: {m['resource']}\nCallback: {p['callback_uri']}\n"
                "Authentication: none (public client); PKCE S256. Application type: native.\n"
                "Requested scopes: "
                f"{' '.join(choice['scopes']) or '(none named; review permissions at the provider)'}.\n"
                "Account sign-in and tool permissions remain separate."
            )
        return ""

    @property
    def rendering_digest(self):
        return value_digest(SETUP_SCHEMA + ".review", {"display_text": self.display_text})


@dataclass(frozen=True, slots=True, repr=False)
class OAuthClientSetupProof:
    payload: object

    def __post_init__(self):
        v = record(
            bounded_value(self.payload, maximum_bytes=16_384),
            {
                "schema_id",
                "operation_id",
                "record_digest",
                "rendering_digest",
                "presenter_session_id",
                "host_generation_id",
                "shell_origin",
                "decision",
                "nonce",
                "issued_at_epoch_ms",
                "expires_at_epoch_ms",
                "mac",
            },
        )
        if v["schema_id"] != SETUP_PROOF or v["decision"] not in ("approve", "deny"):
            raise ValueError("client_setup_proof_invalid")
        for k in ("operation_id", "presenter_session_id", "host_generation_id"):
            identity(v[k])
        digest(v["record_digest"])
        digest(v["rendering_digest"])
        text(v["shell_origin"], 255)
        if not re.fullmatch(r"[0-9a-f]{64}", v["nonce"]) or not re.fullmatch(
            r"hmac-sha256:[0-9a-f]{64}", v["mac"]
        ):
            raise ValueError("client_setup_proof_invalid")
        if (
            any(type(v[k]) is not int for k in ("issued_at_epoch_ms", "expires_at_epoch_ms"))
            or not 0 < v["expires_at_epoch_ms"] - v["issued_at_epoch_ms"] <= 120_000
        ):
            raise ValueError("client_setup_proof_invalid")
        object.__setattr__(self, "payload", bounded_value(v))

    def mac_preimage(self):
        return (SETUP_PROOF + "\0").encode() + canonical_json_bytes(
            {k: v for k, v in self.payload.items() if k != "mac"}
        )

    @property
    def digest(self):
        return value_digest(SETUP_PROOF, self.payload)
