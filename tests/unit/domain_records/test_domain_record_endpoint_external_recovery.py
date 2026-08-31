from __future__ import annotations

import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.server.features.domain_records.composition import (
    AppDomainRecordEndpoint,
)
from branespace.app.services.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.domain_records.external_authority import (
    ExternalDomainRecordInvocationResult,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
    DomainRecordExternalAuthorityResponse,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from branespace.surfaces.http.features.domain_records.contracts import (
    DomainRecordEndpointInvalid,
    DomainRecordEndpointOutcomeUnknown,
    DomainRecordEndpointUnavailable,
)

_PLUGIN_ID = "ai.example.records"
_RECORD_TYPE_ID = "example.record.v1"
_DECLARATION_DIGEST = "sha256:" + "a" * 64
_ACTION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
_REQUEST_DIGEST = "sha256:" + "b" * 64
_AUTHORITY_SCOPE_DIGEST = "sha256:" + "d" * 64


class DomainRecordEndpointExternalRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.endpoint = AppDomainRecordEndpoint(
            app_home=Path("/example/home"),
            plugin_source_roots=(Path("/example/plugins"),),
            mounted_runtime=SimpleNamespace(),
            vault=SimpleNamespace(),
        )
        self.activated = SimpleNamespace(
            declaring_plugin_id=_PLUGIN_ID,
            declaration=SimpleNamespace(),
        )

    def test_external_inspection_dispatches_exact_read_only_action_once(self) -> None:
        response = DomainRecordExternalAuthorityResponse.from_payload(
            {
                "schema_version": 1,
                "operation": "inspect_action",
                "corpus_revision": 7,
                "provider_trace": {
                    "provider_id": "ai.example.records.external",
                    "provider_plugin_id": _PLUGIN_ID,
                    "request_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
                    "response_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
                },
                "action_id": _ACTION_ID,
                "request_digest": _REQUEST_DIGEST,
                "inspection_state": "missing",
            }
        )
        invocation = ExternalDomainRecordInvocationResult(
            invocation_state="succeeded",
            invocation_reason="External domain-record operation succeeded.",
            response=response,
            authority_scope_digest=_AUTHORITY_SCOPE_DIGEST,
        )
        with (
            patch(
                "branespace.app.server.features.domain_records.composition."
                "list_activated_domain_record_types",
                return_value=(self.activated,),
            ),
            patch(
                "branespace.app.server.features.domain_records.composition."
                "resolve_domain_record_authority",
                return_value=_external_authority(),
            ),
            patch(
                "branespace.app.server.features.domain_records.composition."
                "invoke_external_domain_record",
                return_value=invocation,
            ) as invoke,
        ):
            result = self.endpoint.inspect_action(
                declaring_plugin_id=_PLUGIN_ID,
                action_id=_ACTION_ID,
                request_digest=_REQUEST_DIGEST,
                authority_scope_digest=_AUTHORITY_SCOPE_DIGEST,
            )

        self.assertEqual(result.authority_kind, "external_provider")
        self.assertEqual(result.inspection_state, "missing")
        self.assertEqual(result.corpus_revision, 7)
        self.assertEqual(result.authority_scope_digest, _AUTHORITY_SCOPE_DIGEST)
        invoke.assert_called_once()
        self.assertEqual(
            invoke.call_args.kwargs["expected_authority_scope_digest"],
            _AUTHORITY_SCOPE_DIGEST,
        )
        dispatched = invoke.call_args.kwargs["request"]
        self.assertEqual(
            dispatched.payload,
            {
                "schema_version": 1,
                "operation": "inspect_action",
                "action_id": _ACTION_ID,
                "request_digest": _REQUEST_DIGEST,
            },
        )
        self.assertNotIn("authority_scope_digest", dispatched.payload)

    def test_local_authority_fails_closed_without_dispatch(self) -> None:
        with (
            patch(
                "branespace.app.server.features.domain_records.composition."
                "list_activated_domain_record_types",
                return_value=(self.activated,),
            ),
            patch(
                "branespace.app.server.features.domain_records.composition."
                "resolve_domain_record_authority",
                return_value=_local_authority(),
            ),
            patch(
                "branespace.app.server.features.domain_records.composition."
                "invoke_external_domain_record",
            ) as invoke,
            self.assertRaises(DomainRecordEndpointUnavailable),
        ):
            self.endpoint.inspect_action(
                declaring_plugin_id=_PLUGIN_ID,
                action_id=_ACTION_ID,
                request_digest=_REQUEST_DIGEST,
                authority_scope_digest=_AUTHORITY_SCOPE_DIGEST,
            )

        invoke.assert_not_called()

    def test_external_inspection_fails_closed_on_unbound_success_result(self) -> None:
        response = DomainRecordExternalAuthorityResponse.from_payload(
            {
                "schema_version": 1,
                "operation": "inspect_action",
                "corpus_revision": 7,
                "provider_trace": {
                    "provider_id": "ai.example.records.external",
                    "provider_plugin_id": _PLUGIN_ID,
                    "request_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
                    "response_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
                },
                "action_id": _ACTION_ID,
                "request_digest": _REQUEST_DIGEST,
                "inspection_state": "missing",
            }
        )
        invocation = ExternalDomainRecordInvocationResult(
            invocation_state="succeeded",
            invocation_reason="External domain-record operation succeeded.",
            response=response,
            authority_scope_digest="sha256:" + "e" * 64,
        )
        with (
            patch(
                "branespace.app.server.features.domain_records.composition."
                "list_activated_domain_record_types",
                return_value=(self.activated,),
            ),
            patch(
                "branespace.app.server.features.domain_records.composition."
                "resolve_domain_record_authority",
                return_value=_external_authority(),
            ),
            patch(
                "branespace.app.server.features.domain_records.composition."
                "invoke_external_domain_record",
                return_value=invocation,
            ),
            self.assertRaises(DomainRecordEndpointUnavailable),
        ):
            self.endpoint.inspect_action(
                declaring_plugin_id=_PLUGIN_ID,
                action_id=_ACTION_ID,
                request_digest=_REQUEST_DIGEST,
                authority_scope_digest=_AUTHORITY_SCOPE_DIGEST,
            )

    def test_invalid_correlation_is_rejected_before_catalog_or_dispatch(self) -> None:
        with (
            patch(
                "branespace.app.server.features.domain_records.composition."
                "list_activated_domain_record_types",
            ) as catalog,
            patch(
                "branespace.app.server.features.domain_records.composition."
                "invoke_external_domain_record",
            ) as invoke,
            self.assertRaises(DomainRecordEndpointInvalid),
        ):
            self.endpoint.inspect_action(
                declaring_plugin_id=_PLUGIN_ID,
                action_id="not-an-action",
                request_digest=_REQUEST_DIGEST,
                authority_scope_digest=_AUTHORITY_SCOPE_DIGEST,
            )

        catalog.assert_not_called()
        invoke.assert_not_called()

    def test_external_outcome_unknown_retains_exact_inspection_correlation(self) -> None:
        invocation = ExternalDomainRecordInvocationResult(
            invocation_state="outcome_unknown",
            invocation_reason="External domain-record mutation outcome is unknown.",
            authority_scope_digest=_AUTHORITY_SCOPE_DIGEST,
        )
        with (
            patch(
                "branespace.app.server.features.domain_records.composition."
                "resolve_activated_domain_record_type",
                return_value=self.activated,
            ),
            patch(
                "branespace.app.server.features.domain_records.composition."
                "resolve_domain_record_authority",
                return_value=_external_authority(),
            ),
            patch(
                "branespace.app.server.features.domain_records.composition."
                "validate_domain_record_document",
                return_value={"title": "Private value"},
            ),
            patch(
                "branespace.app.server.features.domain_records.composition."
                "invoke_external_domain_record",
                return_value=invocation,
            ) as invoke,
            self.assertRaises(DomainRecordEndpointOutcomeUnknown) as raised,
        ):
            self.endpoint.create(
                authority_scope="local-node:test",
                idempotency_key=_ACTION_ID,
                declaring_plugin_id=_PLUGIN_ID,
                record_type_id=_RECORD_TYPE_ID,
                declaration_digest=_DECLARATION_DIGEST,
                action_id=_ACTION_ID,
                document={"title": "Private value"},
            )

        error = raised.exception
        self.assertTrue(error.has_recovery_correlation)
        self.assertEqual(error.declaring_plugin_id, _PLUGIN_ID)
        self.assertEqual(error.action_id, _ACTION_ID)
        self.assertEqual(error.authority_scope_digest, _AUTHORITY_SCOPE_DIGEST)
        dispatched = invoke.call_args.kwargs["request"]
        self.assertEqual(error.request_digest, dispatched.payload["request_digest"])
        self.assertNotEqual(error.request_digest, _REQUEST_DIGEST)


def _external_authority() -> ResolvedDomainRecordAuthority:
    return ResolvedDomainRecordAuthority(
        mode=DomainRecordAuthorityModeDeclaration(
            id="remote",
            kind=DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
            provider_id="ai.example.records.external",
            connection_type_id="ai.example.records.database",
        ),
        settings_revision=str(uuid.uuid4()),
    )


def _local_authority() -> ResolvedDomainRecordAuthority:
    return ResolvedDomainRecordAuthority(
        mode=DomainRecordAuthorityModeDeclaration(
            id="local",
            kind=DomainRecordAuthorityKind.CORE_LOCAL,
        ),
        settings_revision=None,
    )


if __name__ == "__main__":
    unittest.main()
