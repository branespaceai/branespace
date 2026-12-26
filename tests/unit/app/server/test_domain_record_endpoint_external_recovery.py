from __future__ import annotations

import unittest
import uuid
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.server.features.extensions.domain_records import composition
from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.extensions.domain_records.dtos import (
    DomainRecordDisplayResult,
    DomainRecordReadResult,
)
from branespace.app.services.extensions.domain_records.external_authority import (
    ExternalDomainRecordInvocationResult,
    ExternalDomainRecordProjection,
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
from branespace.surfaces.http.features.extensions.domain_records.contracts import (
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
        self.endpoint = composition.AppDomainRecordEndpoint(
            app_home=Path("/example/home"),
            plugin_source_roots=(Path("/example/plugins"),),
            mounted_runtime=SimpleNamespace(),
            vault=SimpleNamespace(),
        )
        self.addCleanup(self.endpoint.close)
        # This projection-only fixture mocks authority/catalogue/dispatch; selected
        # storage is exercised by the paired-engine HTTP integration contract.
        self.enterContext(
            patch.object(
                self.endpoint,
                "_storage",
                return_value=SimpleNamespace(snapshot=lambda: nullcontext(None)),
            )
        )
        self.activated = SimpleNamespace(
            declaring_plugin_id=_PLUGIN_ID,
            declaration=SimpleNamespace(),
        )

    def _inspect_action(self, action_id: str = _ACTION_ID):
        return self.endpoint.inspect_action(
            declaring_plugin_id=_PLUGIN_ID,
            action_id=action_id,
            request_digest=_REQUEST_DIGEST,
            authority_scope_digest=_AUTHORITY_SCOPE_DIGEST,
        )

    def _read(self):
        return self.endpoint.read(
            declaring_plugin_id=_PLUGIN_ID,
            record_type_id=_RECORD_TYPE_ID,
            declaration_digest=_DECLARATION_DIGEST,
            record_id=_ACTION_ID,
        )

    def _create(self):
        return self.endpoint.create(
            authority_scope="local-node:test",
            idempotency_key=_ACTION_ID,
            declaring_plugin_id=_PLUGIN_ID,
            record_type_id=_RECORD_TYPE_ID,
            declaration_digest=_DECLARATION_DIGEST,
            action_id=_ACTION_ID,
            document={"title": "Private value"},
        )

    def test_external_inspection_dispatches_exact_read_only_action_once(self) -> None:
        invocation = _inspection_result(_AUTHORITY_SCOPE_DIGEST)
        with (
            patch.object(
                composition, "list_activated_domain_record_types", return_value=(self.activated,)
            ),
            patch.object(
                composition, "resolve_domain_record_authority", return_value=_external_authority()
            ),
            patch.object(
                composition, "invoke_external_domain_record", return_value=invocation
            ) as invoke,
        ):
            result = self._inspect_action()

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

    def test_external_read_projects_the_provider_validated_version_brane(self) -> None:
        version_brane_id = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
        record = {
            "record_type_id": _RECORD_TYPE_ID,
            "declaration_digest": _DECLARATION_DIGEST,
            "record_id": _ACTION_ID,
            "revision": 3,
            "version_brane_id": version_brane_id,
            "content_digest": "sha256:" + "c" * 64,
            "lifecycle_state": "active",
            "created_sequence": 1,
            "created_at": "2026-09-04T10:00:00Z",
            "changed_sequence": 3,
            "changed_at": "2026-09-04T11:00:00Z",
            "document_json": '{"title":"Current"}',
        }
        response = DomainRecordExternalAuthorityResponse.from_payload(
            {
                "schema_version": 1,
                "operation": "read",
                "corpus_revision": 7,
                "provider_trace": {
                    "provider_id": "ai.example.records.external",
                    "provider_plugin_id": _PLUGIN_ID,
                    "request_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
                    "response_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
                },
                "record_type_id": _RECORD_TYPE_ID,
                "declaration_digest": _DECLARATION_DIGEST,
                "found": True,
                "record": record,
            }
        )
        projection = ExternalDomainRecordProjection(
            record_type_id=_RECORD_TYPE_ID,
            declaration_digest=_DECLARATION_DIGEST,
            record_id=_ACTION_ID,
            lifecycle_state="active",
            revision=3,
            version_brane_id=version_brane_id,
            content_digest="sha256:" + "c" * 64,
            created_sequence=1,
            created_at="2026-09-04T10:00:00Z",
            changed_sequence=3,
            changed_at="2026-09-04T11:00:00Z",
            document={"title": "Current"},
            label="Current",
            summary="",
            semantic_text="Current",
        )
        invocation = ExternalDomainRecordInvocationResult(
            invocation_state="succeeded",
            invocation_reason="External domain-record operation succeeded.",
            response=response,
            authority_scope_digest=_AUTHORITY_SCOPE_DIGEST,
            projections=(projection,),
        )
        with (
            patch.object(
                composition, "resolve_activated_domain_record_type", return_value=self.activated
            ),
            patch.object(
                composition, "resolve_domain_record_authority", return_value=_external_authority()
            ),
            patch.object(composition, "invoke_external_domain_record", return_value=invocation),
        ):
            result = self._read()

        self.assertEqual(result.version_brane_id, version_brane_id)
        self.assertEqual(result.record.revision, 3)

    def test_local_read_projects_the_graph_validated_current_version_brane(self) -> None:
        version_brane_id = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
        canonical = DomainRecordReadResult(
            record=DomainRecordDisplayResult(
                declaring_plugin_id=_PLUGIN_ID,
                record_type_id=_RECORD_TYPE_ID,
                declaration_digest=_DECLARATION_DIGEST,
                record_id=_ACTION_ID,
                revision=4,
                lifecycle_state="active",
                label="Current",
                summary="",
                created_event_sequence=1,
                created_at="2026-09-04T10:00:00Z",
                changed_event_sequence=4,
                changed_at="2026-09-04T12:00:00Z",
            ),
            version_brane_id=version_brane_id,
            document={"title": "Current"},
            corpus_revision=8,
        )
        with (
            patch.object(
                composition, "resolve_activated_domain_record_type", return_value=self.activated
            ),
            patch.object(
                composition, "resolve_domain_record_authority", return_value=_local_authority()
            ),
            patch.object(composition, "read_domain_record", return_value=canonical),
        ):
            result = self._read()

        self.assertEqual(result.version_brane_id, version_brane_id)
        self.assertEqual(result.record.revision, 4)

    def test_local_authority_fails_closed_without_dispatch(self) -> None:
        with (
            patch.object(
                composition, "list_activated_domain_record_types", return_value=(self.activated,)
            ),
            patch.object(
                composition, "resolve_domain_record_authority", return_value=_local_authority()
            ),
            patch.object(composition, "invoke_external_domain_record") as invoke,
            self.assertRaises(DomainRecordEndpointUnavailable),
        ):
            self._inspect_action()

        invoke.assert_not_called()

    def test_plugin_local_crud_fails_before_core_or_external_callbacks(self) -> None:
        plugin_local = _plugin_local_authority()
        operations = (
            (
                "query",
                lambda: self.endpoint.query(
                    declaring_plugin_id=_PLUGIN_ID,
                    record_type_id=_RECORD_TYPE_ID,
                    declaration_digest=_DECLARATION_DIGEST,
                    limit=10,
                    cursor=None,
                ),
            ),
            ("read", self._read),
            ("create", self._create),
            (
                "replace",
                lambda: self.endpoint.replace(
                    authority_scope="local-node:test",
                    idempotency_key=_ACTION_ID,
                    declaring_plugin_id=_PLUGIN_ID,
                    record_type_id=_RECORD_TYPE_ID,
                    declaration_digest=_DECLARATION_DIGEST,
                    action_id=_ACTION_ID,
                    record_id=_ACTION_ID,
                    expected_revision=1,
                    document={"title": "Private value"},
                ),
            ),
            (
                "tombstone",
                lambda: self.endpoint.tombstone(
                    authority_scope="local-node:test",
                    idempotency_key=_ACTION_ID,
                    declaring_plugin_id=_PLUGIN_ID,
                    record_type_id=_RECORD_TYPE_ID,
                    declaration_digest=_DECLARATION_DIGEST,
                    action_id=_ACTION_ID,
                    record_id=_ACTION_ID,
                    expected_revision=1,
                ),
            ),
            ("inspect_action", self._inspect_action),
        )
        with (
            patch.object(
                composition, "resolve_activated_domain_record_type", return_value=self.activated
            ),
            patch.object(
                composition, "list_activated_domain_record_types", return_value=(self.activated,)
            ),
            patch.object(composition, "resolve_domain_record_authority", return_value=plugin_local),
            patch.object(composition, "query_domain_records") as query_local,
            patch.object(composition, "read_domain_record") as read_local,
            patch.object(composition, "create_domain_record") as create_local,
            patch.object(composition, "replace_domain_record") as replace_local,
            patch.object(composition, "tombstone_domain_record") as tombstone_local,
            patch.object(composition, "invoke_external_domain_record") as invoke_external,
            patch.object(composition, "validate_domain_record_document") as validate_document,
        ):
            for name, operation in operations:
                with (
                    self.subTest(operation=name),
                    self.assertRaisesRegex(
                        DomainRecordEndpointUnavailable,
                        "domain-record authority is unavailable|action inspection is unavailable",
                    ),
                ):
                    operation()

        query_local.assert_not_called()
        read_local.assert_not_called()
        create_local.assert_not_called()
        replace_local.assert_not_called()
        tombstone_local.assert_not_called()
        invoke_external.assert_not_called()
        validate_document.assert_not_called()

    def test_external_inspection_fails_closed_on_unbound_success_result(self) -> None:
        invocation = _inspection_result("sha256:" + "e" * 64)
        with (
            patch.object(
                composition, "list_activated_domain_record_types", return_value=(self.activated,)
            ),
            patch.object(
                composition, "resolve_domain_record_authority", return_value=_external_authority()
            ),
            patch.object(composition, "invoke_external_domain_record", return_value=invocation),
            self.assertRaises(DomainRecordEndpointUnavailable),
        ):
            self._inspect_action()

    def test_invalid_correlation_is_rejected_before_catalog_or_dispatch(self) -> None:
        with (
            patch.object(composition, "list_activated_domain_record_types") as catalog,
            patch.object(composition, "invoke_external_domain_record") as invoke,
            self.assertRaises(DomainRecordEndpointInvalid),
        ):
            self._inspect_action(action_id="not-an-action")

        catalog.assert_not_called()
        invoke.assert_not_called()

    def test_external_outcome_unknown_retains_exact_inspection_correlation(self) -> None:
        invocation = ExternalDomainRecordInvocationResult(
            invocation_state="outcome_unknown",
            invocation_reason="External domain-record mutation outcome is unknown.",
            authority_scope_digest=_AUTHORITY_SCOPE_DIGEST,
        )
        with (
            patch.object(
                composition, "resolve_activated_domain_record_type", return_value=self.activated
            ),
            patch.object(
                composition, "resolve_domain_record_authority", return_value=_external_authority()
            ),
            patch.object(
                composition,
                "validate_domain_record_document",
                return_value={"title": "Private value"},
            ),
            patch.object(
                composition, "invoke_external_domain_record", return_value=invocation
            ) as invoke,
            self.assertRaises(DomainRecordEndpointOutcomeUnknown) as raised,
        ):
            self._create()

        error = raised.exception
        self.assertTrue(error.has_recovery_correlation)
        self.assertEqual(error.declaring_plugin_id, _PLUGIN_ID)
        self.assertEqual(error.action_id, _ACTION_ID)
        self.assertEqual(error.authority_scope_digest, _AUTHORITY_SCOPE_DIGEST)
        dispatched = invoke.call_args.kwargs["request"]
        self.assertEqual(error.request_digest, dispatched.payload["request_digest"])
        self.assertNotEqual(error.request_digest, _REQUEST_DIGEST)


def _inspection_result(authority_scope_digest: str) -> ExternalDomainRecordInvocationResult:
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
    return ExternalDomainRecordInvocationResult(
        invocation_state="succeeded",
        invocation_reason="External domain-record operation succeeded.",
        response=response,
        authority_scope_digest=authority_scope_digest,
    )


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


def _plugin_local_authority() -> ResolvedDomainRecordAuthority:
    return ResolvedDomainRecordAuthority(
        mode=DomainRecordAuthorityModeDeclaration(
            id="plugin.local",
            kind=DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
            provider_id="ai.example.records.plugin_local",
        ),
        settings_revision=None,
    )


if __name__ == "__main__":
    unittest.main()
