"""Exact consent for the bounded input disclosure of a routing Profile."""

from collections.abc import Mapping
from dataclasses import dataclass

from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileRecord
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.models.model_inference_authority import ModelInferenceAuthorityScope
from branespace.kernel.domain.substrate.json_values import freeze_json_like

ROUTING_DISCLOSURE_SCOPE_SCHEMA = "profile.routing.disclosure_authority_scope.v1"
ROUTING_DISCLOSURE_CALLER = "ai.branespace.core.conversations"
_DISCLOSURE = {
    "task": "current_submitted_text",
    "context": "recent_canonical_user_assistant_text",
    "attachments": "media_type_and_size_only",
    "task_max_utf8_bytes": 262144,
    "context_max_utf8_bytes": 65536,
}


@dataclass(frozen=True, slots=True)
class RoutingProfileDisclosureScope:
    payload: Mapping

    @classmethod
    def from_profile(cls, record: RoutingProfileRecord, *, classifier_scope=None):
        if type(record) is not RoutingProfileRecord or record.status.value != "active":
            raise ValueError("Routing consent requires a current Profile.")
        if (
            classifier_scope is not None
            and type(classifier_scope) is not ModelInferenceAuthorityScope
        ):
            raise ValueError("Routing classifier scope is invalid.")
        doc = record.document
        return cls(
            {
                "schema_version": 1,
                "profile": {"profile_id": record.profile_id, "revision": record.revision},
                "router": {
                    "provider_id": doc.router_provider_id,
                    "plugin_id": doc.router_plugin_id,
                    "manifest_digest": doc.router_manifest_digest,
                    "runtime_artifact_revision": doc.router_runtime_artifact_revision,
                    "settings_revision": doc.router_settings_revision,
                },
                "candidate_set_digest": scoped_authority_scope_digest(
                    {
                        "candidates": doc.payload["candidates"],
                        "fallback_alias": doc.fallback_alias,
                    }
                ),
                "classifier_scope": None if classifier_scope is None else classifier_scope.payload,
                "disclosure": dict(_DISCLOSURE),
            }
        )

    def __post_init__(self):
        from branespace.kernel.domain.agents.presets.composition_presets import (
            validate_preset_id,
            validate_preset_revision,
        )
        from branespace.kernel.domain.agents.presets.routing_presets import _digest, _text

        value = self.payload
        if (
            not isinstance(value, Mapping)
            or set(value)
            != {
                "schema_version",
                "profile",
                "router",
                "candidate_set_digest",
                "classifier_scope",
                "disclosure",
            }
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["disclosure"] != _DISCLOSURE
        ):
            raise ValueError("Routing disclosure scope is invalid.")
        profile, router = value["profile"], value["router"]
        if (
            not isinstance(profile, Mapping)
            or set(profile) != {"profile_id", "revision"}
            or not isinstance(router, Mapping)
            or set(router)
            != {
                "provider_id",
                "plugin_id",
                "manifest_digest",
                "runtime_artifact_revision",
                "settings_revision",
            }
        ):
            raise ValueError("Routing disclosure identities are invalid.")
        validate_preset_id(profile["profile_id"])
        validate_preset_revision(profile["revision"])
        for key in ("provider_id", "plugin_id", "runtime_artifact_revision"):
            _text(router[key], 255)
        _digest(router["manifest_digest"])
        _digest(value["candidate_set_digest"])
        if router["settings_revision"] is not None:
            _text(router["settings_revision"], 255)
        if value["classifier_scope"] is not None:
            ModelInferenceAuthorityScope.from_payload(value["classifier_scope"])
        object.__setattr__(self, "payload", freeze_json_like(value))

    @property
    def schema_id(self):
        return ROUTING_DISCLOSURE_SCOPE_SCHEMA

    @property
    def digest(self):
        return scoped_authority_scope_digest(self.payload)
