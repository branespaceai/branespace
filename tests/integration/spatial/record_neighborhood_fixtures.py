"""Synthetic record declarations and ranking responses for both query versions."""

from __future__ import annotations

import uuid
from dataclasses import replace
from pathlib import Path

from branespace.app.services.extensions.domain_records import ActivatedDomainRecordType
from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.loading.dtos import ActivatedPluginManifestDigest
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordDisplayDeclaration,
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
)

_DECLARING_PLUGIN_ID = "example.neutral_records"
_RECORD_TYPE_ID = "example.neutral_record.v1"


def _provider_runtime(plugin_id: str):
    identity = ActivatedPluginManifestDigest(
        plugin_id=plugin_id,
        manifest_digest="sha256:" + "1" * 64,
        runtime_artifact_revision="sha256:" + "2" * 64,
    )
    return identity, replace(
        PluginRuntimeLoadingResult.empty(),
        activated_manifest_digests=(identity,),
    )


def _activated_declaration() -> ActivatedDomainRecordType:
    declaration = DomainRecordTypeDeclaration(
        record_type_id=_RECORD_TYPE_ID,
        stable_brane_type="example.neutral_record",
        version_brane_type="example.neutral_record_version",
        has_version_relation_type="example.neutral_record.has_version",
        version_content_relation_type="example.neutral_record.has_content",
        created_event_type="example.neutral_record.created",
        replaced_event_type="example.neutral_record.replaced",
        tombstoned_event_type="example.neutral_record.tombstoned",
        record_schema_id="example.neutral_record.schema.v1",
        record_schema={
            "type": "object",
            "properties": {
                "label": {"type": "string", "minLength": 1, "maxLength": 160},
                "summary": {"type": "string", "maxLength": 512},
            },
            "required": ["label", "summary"],
            "additionalProperties": False,
        },
        display=DomainRecordDisplayDeclaration(
            label_field="/label",
            summary_fields=("/summary",),
        ),
        semantic_fields=("/label", "/summary"),
    )
    return ActivatedDomainRecordType(
        declaring_plugin_id=_DECLARING_PLUGIN_ID,
        declaration_digest=domain_record_declaration_digest(_DECLARING_PLUGIN_ID, declaration),
        declaration=declaration,
        presentations=(),
    )


def _rank_preflight(
    kwargs,
    *,
    plugin_id,
    capability_name,
    provider_id,
    runtime,
) -> CapabilityInvocationPreflightInspectionResult:
    return CapabilityInvocationPreflightInspectionResult(
        app_home=Path(str(kwargs["home"])),
        command_name="kernel.capability_invocations.invoke",
        command_origin=str(kwargs["command_origin"]),
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=plugin_id,
        capability_name=capability_name,
        requested_provider_id=provider_id,
        preflight_state="ready",
        preflight_reason="provider route is ready.",
        admission_state="ready",
        admission_reason="provider route is ready.",
        database_error=None,
        grant_read_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=0,
        runtime_failed_entrypoint_count=0,
        runtime_failed_provider_validation_count=0,
        source_error_count=0,
        source_conflict_count=0,
        route_state="routed",
        route_reason="exact provider selected.",
        provider_count=1,
        provider_omitted_count=0,
        selected_provider_id=provider_id,
        selected_provider_plugin_id=plugin_id,
        selected_capability_name=capability_name,
        selected_risk_class="low",
        permission_allowed=True,
        permission_reason="capability risk does not require a grant.",
        caller_active=True,
        caller_declares_capability=True,
        providers=(),
        provider_handler_count=1,
        selected_provider_handler_registered=True,
        selected_provider_handler_accepts_context=False,
        handler_ready=True,
        runtime_loading_result=runtime,
    )


def _provider_result(
    kwargs, *, command_name, response_envelope
) -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=None,
        command_name=command_name,
        command_origin=str(kwargs["command_origin"]),
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=str(kwargs["caller_plugin_id"]),
        capability_name=str(kwargs["capability_name"]),
        requested_provider_id=str(kwargs["provider_id"]),
        invocation_state="succeeded",
        invocation_reason="provider handler returned a JSON object.",
        preparation=None,
        request_envelope=None,
        response_envelope=response_envelope,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


def _record_id(value: int) -> str:
    return f"00000000-0000-4000-8000-{value:012x}"
