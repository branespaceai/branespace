from __future__ import annotations

import hashlib
import tempfile
import unittest
from contextlib import ExitStack
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.extensions.domain_records.external_authority as external
import branespace.app.services.governance.connections.lifecycle.contract_resolution as resolution
from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.extensions.domain_records.catalog import ActivatedDomainRecordType
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadResult,
    PluginRuntimeLoadState,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.facets.domain_record_facets import (
    DomainRecordExternalAuthorityDescriptor,
)
from branespace.app.services.governance.connections.lifecycle.dtos import (
    ConnectionDefaultResolutionResult,
    ConnectionRecordResult,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.external_authority import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
    DomainRecordExternalAuthorityRequest,
)
from branespace.kernel.domain.domain_records.external_authority_provider_context import (
    DomainRecordExternalAuthorityProviderContextUnavailableError,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
    DomainRecordAuthorityDeclaration,
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
    domain_record_authority_declaration_digest,
)
from branespace.kernel.domain.extensions.domain_records import (
    DomainRecordDisplayDeclaration,
    DomainRecordTypeDeclaration,
    domain_record_declaration_digest,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrantRecord,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
    ActivePluginDescriptor,
)

PLUGIN_ID = "fixture.external_records"
PROVIDER_ID = "fixture.external_records.provider"
CONNECTION_TYPE_ID = "fixture.external_records.database"
MODE_ID = "remote"
PLUGIN_VERSION = "1.0.0"
MANIFEST_DIGEST = "sha256:" + "1" * 64
RUNTIME_REVISION = "sha256:" + "2" * 64
CONNECTION_TYPE_DIGEST = "sha256:" + "3" * 64
SETTINGS_REVISION = "settings-revision-7"
REQUEST_DIGEST = "sha256:" + "4" * 64
CONTENT_DIGEST = (
    "sha256:"
    + hashlib.sha256(
        canonical_json_bytes(
            {
                "record_schema_id": "fixture.alpha.schema.v1",
                "value": {"title": "Alpha title"},
            }
        )
    ).hexdigest()
)
ACTION_ID = "00000000-0000-4000-8000-000000000001"
RECORD_ID = "00000000-0000-4000-8000-000000000002"
VERSION_ID = "00000000-0000-4000-8000-000000000003"
SECOND_RECORD_ID = "00000000-0000-4000-8000-000000000004"
SECOND_VERSION_ID = "00000000-0000-4000-8000-000000000005"
SECRET_REF = "fixture:remote_api_key"
SECRET_VALUE = "fixture-remote-secret-value"


class _RecordingVault:
    def __init__(self) -> None:
        self.has_calls: list[SecretRef] = []
        self.read_calls: list[SecretRef] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        self.has_calls.append(secret_ref)
        return str(secret_ref) == SECRET_REF

    def read_secret(self, secret_ref: SecretRef) -> SecretValue:
        self.read_calls.append(secret_ref)
        if str(secret_ref) != SECRET_REF:
            raise RuntimeError("missing")
        return SecretValue(SECRET_VALUE)

    def store_secret(self, *_args: object) -> None:
        raise AssertionError("provider context cannot write secrets")

    def update_secret(self, *_args: object) -> None:
        raise AssertionError("provider context cannot write secrets")

    def delete_secret(self, *_args: object) -> None:
        raise AssertionError("provider context cannot write secrets")


class ExternalDomainRecordAuthorityInvocationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary.cleanup)
        root = Path(self._temporary.name)
        self.app_home = root / "home"
        self.source_root = root / "plugins"
        self.app_home.mkdir()
        self.source_root.mkdir()
        self.declarations = (_declaration("alpha"), _declaration("beta"))
        self.authority = _authority()
        authority_digest = domain_record_authority_declaration_digest(
            PLUGIN_ID,
            self.authority,
            self.declarations,
        )
        self.activated = tuple(
            ActivatedDomainRecordType(
                declaring_plugin_id=PLUGIN_ID,
                declaration_digest=domain_record_declaration_digest(PLUGIN_ID, declaration),
                declaration=declaration,
                presentations=(),
                plugin_version=PLUGIN_VERSION,
                manifest_digest=MANIFEST_DIGEST,
                runtime_artifact_revision=RUNTIME_REVISION,
                authority=self.authority,
                authority_digest=authority_digest,
            )
            for declaration in self.declarations
        )
        self.connection_type = resolution.ResolvedConnectionType(
            plugin_id=PLUGIN_ID,
            connection_type_id=CONNECTION_TYPE_ID,
            digest=CONNECTION_TYPE_DIGEST,
            settings_schema={
                "type": "object",
                "properties": {"endpoint": {"type": "string"}},
                "required": ["endpoint"],
                "additionalProperties": False,
            },
            required_secret_names=frozenset({"api_key"}),
            allowed_secret_names=frozenset({"api_key"}),
        )
        self.connection = ConnectionRecordResult(
            connection_id="conn_" + "1" * 32,
            display_name="Fixture remote records",
            connection_type_id=CONNECTION_TYPE_ID,
            declaring_plugin_id=PLUGIN_ID,
            connection_type_digest=CONNECTION_TYPE_DIGEST,
            status="active",
            settings={"endpoint": "https://records.invalid"},
            secret_refs={"api_key": SECRET_REF},
            created_at="2026-08-31T00:00:00Z",
            updated_at="2026-08-31T00:00:01Z",
            disabled_at=None,
            deleted_at=None,
        )
        self.default_connection = ConnectionDefaultResolutionResult(
            app_home=self.app_home,
            connection_type_id=CONNECTION_TYPE_ID,
            default_connection_id=self.connection.connection_id,
            available=True,
            reason=None,
            connection=self.connection,
        )
        self.vault = _RecordingVault()
        self.handler_calls: list[DomainRecordExternalAuthorityRequest] = []
        self.retained_context: Any | None = None
        self.behavior = self._valid_response
        self.runtime = self._mounted_runtime()

        self._patches = ExitStack()
        self.addCleanup(self._patches.close)
        self._patches.enter_context(
            patch.object(
                external,
                "list_activated_domain_record_types",
                return_value=self.activated,
            )
        )
        self._patches.enter_context(
            patch.object(
                external,
                "resolve_activated_connection_type",
                return_value=self.connection_type,
            )
        )
        self._patches.enter_context(
            patch.object(
                external,
                "resolve_global_default_connection",
                return_value=self.default_connection,
            )
        )
        self._patches.enter_context(
            patch.object(
                external,
                "resolve_domain_record_authority",
                return_value=ResolvedDomainRecordAuthority(
                    mode=self.authority.mode(MODE_ID),  # type: ignore[arg-type]
                    settings_revision=SETTINGS_REVISION,
                ),
            )
        )
        inspection = self._inspect(settings_revision=SETTINGS_REVISION)
        self.assertTrue(inspection.ready)
        self.assertIsNotNone(inspection.scope)
        self.scope = inspection.scope
        self._grant_patch = self._patches.enter_context(
            patch.object(
                external,
                "read_scoped_permission_grant_snapshot",
                side_effect=self._grant_snapshot,
            )
        )

    def test_inspection_is_callback_free_and_checks_only_secret_presence(self) -> None:
        self.vault.has_calls.clear()
        self.vault.read_calls.clear()

        inspection = self._inspect(settings_revision=SETTINGS_REVISION)

        self.assertTrue(inspection.ready)
        self.assertEqual(inspection.blocker_codes, ())
        self.assertEqual(inspection.scope, self.scope)
        self.assertGreaterEqual(len(self.vault.has_calls), 1)
        self.assertEqual(self.vault.read_calls, [])
        self.assertEqual(self.handler_calls, [])

    def test_invocation_result_scope_digest_exists_only_for_dispatched_states(self) -> None:
        with self.assertRaises(ValueError):
            external.ExternalDomainRecordInvocationResult(
                invocation_state="outcome_unknown",
                invocation_reason="unknown",
            )
        with self.assertRaises(ValueError):
            external.ExternalDomainRecordInvocationResult(
                invocation_state="unavailable",
                invocation_reason="unavailable",
                authority_scope_digest=self.scope.digest,
            )

    def test_all_seven_operations_route_and_return_core_projections(self) -> None:
        operations = (
            "query",
            "read",
            "semantic_snapshot",
            "create",
            "replace",
            "tombstone",
            "inspect_action",
        )

        for operation in operations:
            with self.subTest(operation=operation):
                before = len(self.handler_calls)
                result = self._invoke(
                    _request(operation),
                    expected_authority_scope_digest=(
                        self.scope.digest if operation == "inspect_action" else None
                    ),
                )

                self.assertEqual(result.invocation_state, "succeeded")
                expected_dispatches = 2 if operation == "tombstone" else 1
                self.assertEqual(len(self.handler_calls), before + expected_dispatches)
                self.assertEqual(result.authority_scope_digest, self.scope.digest)
                self.assertIsNotNone(result.response)
                if result.projections:
                    projection = result.projections[0]
                    if projection.lifecycle_state == "active":
                        self.assertEqual(projection.label, "Alpha title")
                        self.assertEqual(projection.semantic_text, "Alpha title")
                    else:
                        self.assertIsNone(projection.document)
                        self.assertIsNone(projection.label)
                        self.assertIsNone(projection.semantic_text)
                    expected_revision = 2 if operation == "replace" else 1
                    self.assertEqual(projection.revision, expected_revision)
                    self.assertEqual(projection.version_brane_id, VERSION_ID)
                    self.assertEqual(projection.content_digest, CONTENT_DIGEST)
                if operation == "semantic_snapshot":
                    self.assertNotIn("cursor", result.response.payload)

    def test_context_contains_only_exact_binding_and_is_revoked_after_return(self) -> None:
        def behavior(request: DomainRecordExternalAuthorityRequest, context: Any) -> Any:
            self.retained_context = context
            self.assertEqual(context.connection_settings, self.connection.settings)
            self.assertEqual(
                context.authority_coordinate["connection_binding_digest"],
                self.scope.payload["connection_binding_digest"],
            )
            self.assertFalse(hasattr(context, "connection_id"))
            self.assertFalse(hasattr(context, "secret_refs"))
            self.assertFalse(hasattr(context, "vault"))
            self.assertEqual(context.require_secret("api_key"), SECRET_VALUE)
            return self._valid_response(request, context)

        self.behavior = behavior
        result = self._invoke(_request("read"))

        self.assertEqual(result.invocation_state, "succeeded")
        self.assertEqual(len(self.vault.read_calls), 1)
        with self.assertRaises(DomainRecordExternalAuthorityProviderContextUnavailableError):
            self.retained_context.require_secret("api_key")
        with self.assertRaises(DomainRecordExternalAuthorityProviderContextUnavailableError):
            _ = self.retained_context.authority_coordinate

    def test_exact_active_same_plugin_grant_is_required(self) -> None:
        self._grant_patch.side_effect = lambda *_args, **_kwargs: (None,)

        result = self._invoke(_request("read"))

        self.assertEqual(result.invocation_state, "authority_denied")
        self.assertIsNone(result.authority_scope_digest)
        self.assertEqual(self.handler_calls, [])
        self.assertNotIn(SECRET_VALUE, result.invocation_reason)

    def test_inspect_action_requires_exact_host_only_authority_scope_digest(self) -> None:
        exact = self._invoke(
            _request("inspect_action"),
            expected_authority_scope_digest=self.scope.digest,
        )

        self.assertEqual(exact.invocation_state, "succeeded")
        self.assertEqual(exact.authority_scope_digest, self.scope.digest)
        self.assertNotIn("authority_scope_digest", self.handler_calls[-1].payload)

        self.handler_calls.clear()
        invalid_values: tuple[Any, ...] = (
            None,
            "not-a-digest",
            "sha256:" + "f" * 64,
            object(),
        )
        for expected in invalid_values:
            with self.subTest(expected=expected):
                result = self._invoke(
                    _request("inspect_action"),
                    expected_authority_scope_digest=expected,
                )

                self.assertEqual(result.invocation_state, "unavailable")
                self.assertIsNone(result.authority_scope_digest)
                self.assertEqual(self.handler_calls, [])
                self.assertEqual(self.vault.read_calls, [])

        non_inspection = self._invoke(
            _request("read"),
            expected_authority_scope_digest=self.scope.digest,
        )
        self.assertEqual(non_inspection.invocation_state, "unavailable")
        self.assertIsNone(non_inspection.authority_scope_digest)
        self.assertEqual(self.handler_calls, [])
        self.assertEqual(self.vault.read_calls, [])

    def test_plugin_local_selection_denies_before_external_connection_or_provider(self) -> None:
        self.vault.has_calls.clear()
        self.vault.read_calls.clear()
        selected = ResolvedDomainRecordAuthority(
            mode=DomainRecordAuthorityModeDeclaration(
                id="plugin.local",
                kind=DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER,
                provider_id="fixture.plugin_local_provider",
            ),
            settings_revision=None,
        )

        with (
            patch.object(
                external,
                "resolve_domain_record_authority",
                return_value=selected,
            ),
            patch.object(external, "resolve_activated_connection_type") as resolve_connection,
            patch.object(external, "resolve_global_default_connection") as resolve_default,
        ):
            result = self._invoke(_request("query"))

        self.assertEqual(result.invocation_state, "authority_denied")
        self.assertIsNone(result.authority_scope_digest)
        resolve_connection.assert_not_called()
        resolve_default.assert_not_called()
        self.assertEqual(self.vault.has_calls, [])
        self.assertEqual(self.vault.read_calls, [])
        self.assertEqual(self.handler_calls, [])

    def test_inspect_action_rejects_switched_or_drifting_authority_scope(self) -> None:
        original_scope = self.scope
        switched_revision = "settings-revision-8"
        switched_inspection = self._inspect(settings_revision=switched_revision)
        self.assertTrue(switched_inspection.ready)
        self.assertIsNotNone(switched_inspection.scope)
        switched_scope = switched_inspection.scope

        with patch.object(
            external,
            "resolve_domain_record_authority",
            return_value=ResolvedDomainRecordAuthority(
                mode=self.authority.mode(MODE_ID),  # type: ignore[arg-type]
                settings_revision=switched_revision,
            ),
        ):
            self.scope = switched_scope
            stale = self._invoke(
                _request("inspect_action"),
                expected_authority_scope_digest=original_scope.digest,
            )
            current = self._invoke(
                _request("inspect_action"),
                expected_authority_scope_digest=switched_scope.digest,
            )

        self.assertEqual(stale.invocation_state, "unavailable")
        self.assertIsNone(stale.authority_scope_digest)
        self.assertEqual(current.invocation_state, "succeeded")
        self.assertEqual(current.authority_scope_digest, switched_scope.digest)
        self.assertEqual(len(self.handler_calls), 1)
        self.assertEqual(self.vault.read_calls, [])

        self.handler_calls.clear()
        self.scope = original_scope
        drifted = False
        exact_sealer = external.seal_domain_record_external_authority_provider_context

        def resolve_authority(**_kwargs: Any) -> ResolvedDomainRecordAuthority:
            return ResolvedDomainRecordAuthority(
                mode=self.authority.mode(MODE_ID),  # type: ignore[arg-type]
                settings_revision=(switched_revision if drifted else SETTINGS_REVISION),
            )

        def seal_then_drift(**kwargs: Any):
            nonlocal drifted
            control = exact_sealer(**kwargs)
            drifted = True
            return control

        with (
            patch.object(
                external,
                "resolve_domain_record_authority",
                side_effect=resolve_authority,
            ),
            patch.object(
                external,
                "seal_domain_record_external_authority_provider_context",
                side_effect=seal_then_drift,
            ),
        ):
            drift = self._invoke(
                _request("inspect_action"),
                expected_authority_scope_digest=original_scope.digest,
            )

        self.assertNotEqual(drift.invocation_state, "succeeded")
        self.assertIsNone(drift.authority_scope_digest)
        self.assertEqual(self.handler_calls, [])
        self.assertEqual(self.vault.read_calls, [])

    def test_missing_specialized_descriptor_blocks_before_dispatch(self) -> None:
        runtime = mount_plugin_runtime(
            home=self.app_home,
            loading_result=replace(
                self.runtime.loading_result,
                domain_record_external_authorities=(),
            ),
            source_roots=(self.source_root,),
        )

        inspection = self._inspect(mounted_runtime=runtime)

        self.assertFalse(inspection.ready)
        self.assertEqual(inspection.blocker_codes, ("runtime_descriptor",))
        self.assertEqual(self.handler_calls, [])
        self.assertEqual(self.vault.read_calls, [])

    def test_invalid_request_document_is_rejected_before_dispatch(self) -> None:
        request = _request("create", document={"title": "Alpha title", "extra": True})

        result = self._invoke(request)

        self.assertEqual(result.invocation_state, "request_invalid")
        self.assertEqual(self.handler_calls, [])

    def test_provider_failure_or_invalid_document_after_mutation_is_unknown_once(self) -> None:
        cases = ("raise", "invalid_document")
        for case in cases:
            with self.subTest(case=case):
                before = len(self.handler_calls)
                if case == "raise":
                    self.behavior = lambda _request, _context: (_ for _ in ()).throw(
                        RuntimeError("private provider failure")
                    )
                else:
                    self.behavior = self._schema_invalid_response

                result = self._invoke(_request("replace"))

                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertEqual(len(self.handler_calls), before + 1)
                self.assertIsNone(result.response)
                self.assertEqual(result.authority_scope_digest, self.scope.digest)
                self.assertNotIn("private", result.invocation_reason)

    def test_mutation_success_is_correlated_to_document_digest_revision_and_identity(
        self,
    ) -> None:
        def altered_response(
            request: DomainRecordExternalAuthorityRequest,
            context: Any,
            *,
            case: str,
        ) -> dict[str, Any]:
            payload = self._valid_response(request, context)
            record = payload["record"]
            if case == "different_document":
                different = {"title": "Different title"}
                record["document_json"] = _canonical(different)
                record["content_digest"] = _content_digest(
                    self.activated[0].declaration,
                    different,
                )
            elif case == "wrong_digest":
                record["content_digest"] = "sha256:" + "f" * 64
            elif case == "wrong_revision":
                record["revision"] += 1
            elif case == "stable_version_collision":
                record["version_brane_id"] = record["record_id"]
            elif case == "nonadvancing_sequence":
                record["changed_sequence"] = record["created_sequence"]
            else:
                raise AssertionError(case)
            return payload

        cases = (
            ("create", "different_document", False),
            ("create", "wrong_digest", False),
            ("create", "wrong_revision", True),
            ("create", "stable_version_collision", False),
            ("replace", "different_document", False),
            ("replace", "wrong_revision", False),
            ("replace", "nonadvancing_sequence", False),
            ("tombstone", "wrong_revision", False),
        )
        for operation, case, replayed in cases:
            with self.subTest(operation=operation, case=case, replayed=replayed):
                before = len(self.handler_calls)

                def behavior(
                    request: DomainRecordExternalAuthorityRequest,
                    context: Any,
                    *,
                    selected_case: str = case,
                    is_replayed: bool = replayed,
                    selected_operation: str = operation,
                ) -> dict[str, Any]:
                    if selected_operation == "tombstone" and request.operation == "read":
                        return self._valid_response(request, context)
                    payload = altered_response(
                        request,
                        context,
                        case=selected_case,
                    )
                    payload["replayed"] = is_replayed
                    return payload

                self.behavior = behavior
                result = self._invoke(_request(operation))

                self.assertEqual(result.invocation_state, "outcome_unknown")
                expected_dispatches = 2 if operation == "tombstone" else 1
                self.assertEqual(len(self.handler_calls), before + expected_dispatches)
                self.assertIsNone(result.response)
                self.assertEqual(result.authority_scope_digest, self.scope.digest)

    def test_tombstone_requires_exact_pre_read_and_preserves_canonical_version(
        self,
    ) -> None:
        def behavior(
            request: DomainRecordExternalAuthorityRequest,
            context: Any,
            *,
            case: str,
        ) -> dict[str, Any]:
            payload = self._valid_response(request, context)
            if request.operation == "read":
                return payload
            record = payload["record"]
            if case == "version":
                record["version_brane_id"] = SECOND_VERSION_ID
            elif case == "content":
                record["content_digest"] = "sha256:" + "f" * 64
            elif case == "created_sequence":
                record["created_sequence"] = 2
            elif case == "created_at":
                record["created_at"] = "2026-08-31T00:00:01Z"
            elif case == "document":
                record["document_json"] = _canonical({"title": "Alpha title"})
            elif case == "changed_not_advanced":
                record["changed_sequence"] = 1
                record["changed_at"] = "2026-08-31T00:00:00Z"
            else:
                raise AssertionError(case)
            return payload

        for case in (
            "version",
            "content",
            "created_sequence",
            "created_at",
            "document",
            "changed_not_advanced",
        ):
            with self.subTest(case=case):
                before = len(self.handler_calls)
                self.behavior = lambda request, context, selected=case: behavior(
                    request,
                    context,
                    case=selected,
                )

                result = self._invoke(_request("tombstone"))

                self.assertEqual(result.invocation_state, "outcome_unknown")
                self.assertEqual(result.authority_scope_digest, self.scope.digest)
                self.assertEqual(len(self.handler_calls), before + 2)
                self.assertEqual(
                    tuple(call.operation for call in self.handler_calls[-2:]),
                    ("read", "tombstone"),
                )

    def test_tombstone_pre_read_revision_mismatch_fails_before_mutation(self) -> None:
        def behavior(request: DomainRecordExternalAuthorityRequest, context: Any) -> Any:
            if request.operation != "read":
                raise AssertionError("tombstone must not dispatch after a stale pre-read")
            payload = self._valid_response(request, context)
            payload["record"]["revision"] = 2
            return payload

        self.behavior = behavior
        result = self._invoke(_request("tombstone"))

        self.assertEqual(result.invocation_state, "unavailable")
        self.assertIsNone(result.authority_scope_digest)
        self.assertEqual(tuple(call.operation for call in self.handler_calls), ("read",))

    def test_tombstone_replay_and_provider_cas_conflict_remain_typed(self) -> None:
        def replay_behavior(
            request: DomainRecordExternalAuthorityRequest,
            context: Any,
        ) -> Any:
            payload = self._valid_response(request, context)
            if request.operation == "read":
                payload["record"] = _record(
                    self.activated[0],
                    tombstoned=True,
                    changed_sequence=2,
                )
            else:
                payload["replayed"] = True
            return payload

        self.behavior = replay_behavior
        replay = self._invoke(_request("tombstone"))

        self.assertEqual(replay.invocation_state, "succeeded")
        self.assertTrue(replay.response.payload["replayed"])
        self.assertEqual(
            tuple(call.operation for call in self.handler_calls), ("read", "tombstone")
        )

        self.handler_calls.clear()

        def conflict_behavior(
            request: DomainRecordExternalAuthorityRequest,
            context: Any,
        ) -> Any:
            payload = self._valid_response(request, context)
            if request.operation == "tombstone":
                payload["result_state"] = "revision_conflict"
                payload.pop("record")
            return payload

        self.behavior = conflict_behavior
        conflict = self._invoke(_request("tombstone"))

        self.assertEqual(conflict.invocation_state, "succeeded")
        self.assertEqual(conflict.response.payload["result_state"], "revision_conflict")
        self.assertEqual(conflict.projections, ())
        self.assertEqual(
            tuple(call.operation for call in self.handler_calls), ("read", "tombstone")
        )

    def test_tombstone_revalidates_after_pre_read_and_tracks_mutation_dispatch(self) -> None:
        drifted = False

        def grant_snapshot(_database_path: Path, *, grants: Any):
            if drifted:
                return (None,)
            return self._grant_snapshot(_database_path, grants=grants)

        def drift_after_read(
            request: DomainRecordExternalAuthorityRequest,
            context: Any,
        ) -> Any:
            nonlocal drifted
            payload = self._valid_response(request, context)
            if request.operation == "read":
                drifted = True
            return payload

        self._grant_patch.side_effect = grant_snapshot
        self.behavior = drift_after_read
        denied = self._invoke(_request("tombstone"))

        self.assertEqual(denied.invocation_state, "authority_denied")
        self.assertIsNone(denied.authority_scope_digest)
        self.assertEqual(tuple(call.operation for call in self.handler_calls), ("read",))

        self.handler_calls.clear()
        drifted = False
        self._grant_patch.side_effect = self._grant_snapshot

        def fail_mutation(
            request: DomainRecordExternalAuthorityRequest,
            context: Any,
        ) -> Any:
            if request.operation == "read":
                return self._valid_response(request, context)
            raise RuntimeError("private tombstone failure")

        self.behavior = fail_mutation
        unknown = self._invoke(_request("tombstone"))

        self.assertEqual(unknown.invocation_state, "outcome_unknown")
        self.assertEqual(unknown.authority_scope_digest, self.scope.digest)
        self.assertEqual(
            tuple(call.operation for call in self.handler_calls), ("read", "tombstone")
        )

    def test_final_authority_revalidation_blocks_drift_before_handler_entry(self) -> None:
        exact_sealer = external.seal_domain_record_external_authority_provider_context
        drifted = False

        def seal_then_revoke(**kwargs: Any):
            nonlocal drifted
            control = exact_sealer(**kwargs)
            drifted = True
            return control

        def grant_snapshot(_database_path: Path, *, grants: Any):
            if drifted:
                return (None,)
            return self._grant_snapshot(_database_path, grants=grants)

        self._grant_patch.side_effect = grant_snapshot
        with patch.object(
            external,
            "seal_domain_record_external_authority_provider_context",
            side_effect=seal_then_revoke,
        ):
            result = self._invoke(_request("replace"))

        self.assertEqual(result.invocation_state, "authority_denied")
        self.assertEqual(self.handler_calls, [])
        self.assertEqual(self.vault.read_calls, [])

    def test_global_stable_and_version_identity_collisions_are_rejected(self) -> None:
        alpha, beta = self.activated

        def semantic_response(
            request: DomainRecordExternalAuthorityRequest,
            context: Any,
            *,
            case: str,
        ) -> dict[str, Any]:
            payload = self._valid_response(request, context)
            first = _record(alpha)
            second = _record(
                beta,
                record_id=SECOND_RECORD_ID,
                version_brane_id=SECOND_VERSION_ID,
                document={"title": "Beta title"},
            )
            if case == "stable":
                second["record_id"] = first["record_id"]
            elif case == "version":
                second["version_brane_id"] = first["version_brane_id"]
            elif case == "cross_kind":
                second["record_id"] = first["version_brane_id"]
            else:
                raise AssertionError(case)
            payload["records"] = [first, second]
            return payload

        for case in ("stable", "version", "cross_kind"):
            with self.subTest(case=case):
                before = len(self.handler_calls)
                self.behavior = lambda request, context, selected=case: semantic_response(
                    request,
                    context,
                    case=selected,
                )

                result = self._invoke(_request("semantic_snapshot"))

                self.assertEqual(result.invocation_state, "unavailable")
                self.assertEqual(len(self.handler_calls), before + 1)
                self.assertEqual(result.projections, ())

    def test_base_exception_is_unknown_only_after_mutation_handler_entry(self) -> None:
        class ProviderCancellation(BaseException):
            pass

        self.behavior = lambda _request, _context: (_ for _ in ()).throw(ProviderCancellation())
        dispatched = self._invoke(_request("replace"))

        self.assertEqual(dispatched.invocation_state, "outcome_unknown")
        self.assertEqual(dispatched.authority_scope_digest, self.scope.digest)
        self.assertEqual(len(self.handler_calls), 1)

        self.handler_calls.clear()
        self.behavior = self._valid_response
        with patch.object(
            external,
            "_validated_response_projections",
            side_effect=ProviderCancellation(),
        ):
            postdispatch = self._invoke(_request("replace"))

        self.assertEqual(postdispatch.invocation_state, "outcome_unknown")
        self.assertEqual(postdispatch.authority_scope_digest, self.scope.digest)
        self.assertEqual(len(self.handler_calls), 1)

        self.handler_calls.clear()
        with patch.object(
            external,
            "seal_domain_record_external_authority_provider_context",
            side_effect=ProviderCancellation(),
        ):
            predispatch = self._invoke(_request("replace"))

        self.assertEqual(predispatch.invocation_state, "unavailable")
        self.assertIsNone(predispatch.authority_scope_digest)
        self.assertEqual(self.handler_calls, [])

    def test_read_failure_and_malformed_inspection_are_sanitized_without_retry(self) -> None:
        for operation in ("read", "inspect_action"):
            with self.subTest(operation=operation):
                before = len(self.handler_calls)
                self.behavior = lambda _request, _context: {"malformed": True}

                result = self._invoke(
                    _request(operation),
                    expected_authority_scope_digest=(
                        self.scope.digest if operation == "inspect_action" else None
                    ),
                )

                self.assertEqual(result.invocation_state, "unavailable")
                self.assertEqual(len(self.handler_calls), before + 1)
                self.assertIsNone(result.response)
                self.assertIsNone(result.authority_scope_digest)

    def test_query_cursor_is_core_opaque_and_bound_to_scope_declaration_revision(self) -> None:
        self.query_truncated = True
        self.query_provider_cursor = "provider-private-cursor"
        self.query_corpus_revision = 7
        first = self._invoke(_request("query"))
        core_cursor = first.response.payload["cursor"]

        self.assertEqual(first.invocation_state, "succeeded")
        self.assertNotEqual(core_cursor, self.query_provider_cursor)
        self.assertNotIn(self.query_provider_cursor, core_cursor)

        second = self._invoke(_request("query", cursor=core_cursor))
        self.assertEqual(second.invocation_state, "succeeded")
        self.assertEqual(
            self.handler_calls[-1].payload["cursor"],
            self.query_provider_cursor,
        )

        before = len(self.handler_calls)
        tampered = core_cursor[:-1] + ("0" if core_cursor[-1] != "0" else "1")
        self.assertEqual(
            self._invoke(_request("query", cursor=tampered)).invocation_state,
            "request_invalid",
        )
        self.assertEqual(len(self.handler_calls), before)

        beta = self.activated[1]
        self.assertEqual(
            self._invoke(
                _request(
                    "query",
                    cursor=core_cursor,
                    record_type_id=beta.declaration.record_type_id,
                    declaration_digest=beta.declaration_digest,
                )
            ).invocation_state,
            "request_invalid",
        )
        self.assertEqual(len(self.handler_calls), before)

        with self.assertRaises(ValueError):
            external._unseal_core_cursor(
                core_cursor,
                app_home=self.app_home,
                authority_scope_digest="sha256:" + "f" * 64,
                record_type_id=self.activated[0].declaration.record_type_id,
                declaration_digest=self.activated[0].declaration_digest,
            )

        self.query_corpus_revision = 8
        revision_drift = self._invoke(_request("query", cursor=core_cursor))
        self.assertEqual(revision_drift.invocation_state, "unavailable")
        self.assertEqual(len(self.handler_calls), before + 1)

    def _mounted_runtime(self):
        provider = ActiveCapabilityProviderDescriptor(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            risk_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUIRED_RISK_CLASS,
        )
        registry = ActiveCapabilityRegistry.from_descriptors(
            active_plugins=(ActivePluginDescriptor(plugin_id=PLUGIN_ID),),
            providers=(provider,),
        )
        registry.seal()
        sidecar = ProviderContractSidecarResult(
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
            activated_manifest_digest=MANIFEST_DIGEST,
            runtime_artifact_revision=RUNTIME_REVISION,
            steward_plugin_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_STEWARD_PLUGIN_ID,
            contract_id=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_ID,
            contract_digest=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CONTRACT_DIGEST,
        )
        descriptor = DomainRecordExternalAuthorityDescriptor(
            mode_id=MODE_ID,
            provider_id=PROVIDER_ID,
            provider_plugin_id=PLUGIN_ID,
            data_egress_class=DOMAIN_RECORD_EXTERNAL_AUTHORITY_DATA_EGRESS_CLASS,
            connection_type_id=CONNECTION_TYPE_ID,
        )

        def handler(request: DomainRecordExternalAuthorityRequest, context: Any) -> Any:
            self.handler_calls.append(request)
            return self.behavior(request, context)

        load = PluginRuntimeLoadResult(
            plugin_id=PLUGIN_ID,
            state=PluginRuntimeLoadState.LOADED,
            detail="runtime loaded",
            provider_ids=(PROVIDER_ID,),
            provider_handler_ids=(PROVIDER_ID,),
            provider_contract_sidecars=(sidecar,),
            _domain_record_external_authorities=(descriptor,),
        )
        loading = PluginRuntimeLoadingResult(
            plugin_results=(load,),
            active_capabilities=registry,
            activated_manifest_digests=(
                ActivatedPluginManifestDigest(
                    plugin_id=PLUGIN_ID,
                    manifest_digest=MANIFEST_DIGEST,
                    runtime_artifact_revision=RUNTIME_REVISION,
                ),
            ),
            provider_handlers=(
                ProviderHandlerReference(
                    provider_id=PROVIDER_ID,
                    provider_plugin_id=PLUGIN_ID,
                    capability_name=DOMAIN_RECORD_EXTERNAL_AUTHORITY_CAPABILITY_NAME,
                    handler=handler,
                ),
            ),
            provider_contract_sidecars=(sidecar,),
            domain_record_external_authorities=(descriptor,),
        )
        return mount_plugin_runtime(
            home=self.app_home,
            loading_result=loading,
            source_roots=(self.source_root,),
        )

    def _inspect(
        self,
        *,
        settings_revision: str | None = None,
        mounted_runtime: Any | None = None,
    ):
        return external.inspect_external_domain_record_route(
            app_home=self.app_home,
            plugin_source_roots=(self.source_root,),
            mounted_runtime=mounted_runtime or self.runtime,
            declaring_plugin_id=PLUGIN_ID,
            authority_mode_id=MODE_ID,
            settings_revision=settings_revision,
            vault=self.vault,
        )

    def _invoke(
        self,
        request: DomainRecordExternalAuthorityRequest,
        *,
        expected_authority_scope_digest: Any = None,
    ):
        return external.invoke_external_domain_record(
            app_home=self.app_home,
            plugin_source_roots=(self.source_root,),
            mounted_runtime=self.runtime,
            declaring_plugin_id=PLUGIN_ID,
            authority_mode_id=MODE_ID,
            request=request,
            vault=self.vault,
            expected_authority_scope_digest=expected_authority_scope_digest,
        )

    def _grant_snapshot(self, _database_path: Path, *, grants: Any):
        expected = grants[0]
        return (
            ScopedPermissionGrantRecord(
                caller_plugin_id=expected.caller_plugin_id,
                capability_name=expected.capability_name,
                risk_class=expected.risk_class,
                authority_scope_schema_id=expected.authority_scope_schema_id,
                authority_scope=self.scope.payload,
                authority_scope_digest=expected.authority_scope_digest,
                granted_by="local.node.operator",
                granted_at="2026-08-31T00:00:00Z",
            ),
        )

    def _valid_response(
        self,
        request: DomainRecordExternalAuthorityRequest,
        _context: Any,
    ) -> dict[str, Any]:
        payload = _response_common(request.operation)
        declaration = self.activated[0]
        record = _record(declaration)
        if request.operation == "query":
            payload.update(
                record_type_id=request.payload["record_type_id"],
                declaration_digest=request.payload["declaration_digest"],
                records=[record],
                truncated=getattr(self, "query_truncated", False),
            )
            payload["corpus_revision"] = getattr(self, "query_corpus_revision", 7)
            if payload["truncated"]:
                payload["cursor"] = getattr(
                    self,
                    "query_provider_cursor",
                    "provider-cursor",
                )
        elif request.operation == "read":
            payload.update(
                record_type_id=request.payload["record_type_id"],
                declaration_digest=request.payload["declaration_digest"],
                found=True,
                record=record,
            )
        elif request.operation == "semantic_snapshot":
            payload.update(records=[record], truncated=False)
        elif request.operation in {"create", "replace", "tombstone"}:
            state = {
                "create": "created",
                "replace": "updated",
                "tombstone": "tombstoned",
            }[request.operation]
            if request.operation == "replace":
                record = _record(
                    declaration,
                    revision=request.payload["expected_revision"] + 1,
                    changed_sequence=2,
                )
            elif request.operation == "tombstone":
                record = _record(
                    declaration,
                    tombstoned=True,
                    revision=request.payload["expected_revision"],
                    changed_sequence=2,
                )
            payload.update(
                record_type_id=request.payload["record_type_id"],
                declaration_digest=request.payload["declaration_digest"],
                action_id=request.payload["action_id"],
                request_digest=request.payload["request_digest"],
                result_state=state,
                replayed=False,
                record=record,
            )
        else:
            payload.update(
                action_id=request.payload["action_id"],
                request_digest=request.payload["request_digest"],
                inspection_state="completed",
                original_operation="create",
                record_type_id=declaration.declaration.record_type_id,
                declaration_digest=declaration.declaration_digest,
                result_state="created",
                replayed=False,
                record=record,
            )
        return payload

    def _schema_invalid_response(
        self,
        request: DomainRecordExternalAuthorityRequest,
        context: Any,
    ) -> dict[str, Any]:
        payload = self._valid_response(request, context)
        payload["record"]["document_json"] = _canonical({"title": "Alpha title", "extra": True})
        return payload


def _authority() -> DomainRecordAuthorityDeclaration:
    return DomainRecordAuthorityDeclaration(
        selector_setting="/storage_mode",
        default_mode="local",
        modes=(
            DomainRecordAuthorityModeDeclaration(
                id="local",
                kind=DomainRecordAuthorityKind.CORE_LOCAL,
            ),
            DomainRecordAuthorityModeDeclaration(
                id=MODE_ID,
                kind=DomainRecordAuthorityKind.EXTERNAL_PROVIDER,
                provider_id=PROVIDER_ID,
                connection_type_id=CONNECTION_TYPE_ID,
            ),
        ),
    )


def _declaration(name: str) -> DomainRecordTypeDeclaration:
    prefix = f"fixture.{name}"
    return DomainRecordTypeDeclaration(
        record_type_id=f"{prefix}.v1",
        stable_brane_type=prefix,
        version_brane_type=f"{prefix}_version",
        has_version_relation_type=f"{prefix}.has_version",
        version_content_relation_type=f"{prefix}.has_content",
        created_event_type=f"{prefix}.created",
        replaced_event_type=f"{prefix}.replaced",
        tombstoned_event_type=f"{prefix}.tombstoned",
        record_schema_id=f"{prefix}.schema.v1",
        record_schema={
            "type": "object",
            "properties": {"title": {"type": "string", "minLength": 1, "maxLength": 100}},
            "required": ["title"],
            "additionalProperties": False,
        },
        display=DomainRecordDisplayDeclaration(
            label_field="/title",
            summary_fields=(),
        ),
        semantic_fields=("/title",),
    )


def _request(
    operation: str,
    *,
    cursor: str | None = None,
    document: dict[str, Any] | None = None,
    record_type_id: str | None = None,
    declaration_digest: str | None = None,
) -> DomainRecordExternalAuthorityRequest:
    declaration = _declaration("alpha")
    record_type_id = record_type_id or declaration.record_type_id
    declaration_digest = declaration_digest or domain_record_declaration_digest(
        PLUGIN_ID,
        declaration,
    )
    payload: dict[str, Any] = {"schema_version": 1, "operation": operation}
    if operation in {"query", "read", "create", "replace", "tombstone"}:
        payload.update(
            record_type_id=record_type_id,
            declaration_digest=declaration_digest,
        )
    if operation == "query":
        payload["limit"] = 10
        if cursor is not None:
            payload["cursor"] = cursor
    elif operation == "read":
        payload["record_id"] = RECORD_ID
    elif operation == "semantic_snapshot":
        payload["limit"] = 10
    elif operation == "create":
        payload.update(
            action_id=ACTION_ID,
            request_digest=REQUEST_DIGEST,
            document_json=_canonical(document or {"title": "Alpha title"}),
        )
    elif operation == "replace":
        payload.update(
            action_id=ACTION_ID,
            request_digest=REQUEST_DIGEST,
            record_id=RECORD_ID,
            expected_revision=1,
            document_json=_canonical(document or {"title": "Alpha title"}),
        )
    elif operation == "tombstone":
        payload.update(
            action_id=ACTION_ID,
            request_digest=REQUEST_DIGEST,
            record_id=RECORD_ID,
            expected_revision=1,
        )
    else:
        payload.update(action_id=ACTION_ID, request_digest=REQUEST_DIGEST)
    return DomainRecordExternalAuthorityRequest.from_payload(payload)


def _response_common(operation: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "operation": operation,
        "corpus_revision": 7,
        "provider_trace": {
            "provider_id": PROVIDER_ID,
            "provider_plugin_id": PLUGIN_ID,
            "request_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_REQUEST_SCHEMA_ID,
            "response_schema": DOMAIN_RECORD_EXTERNAL_AUTHORITY_RESPONSE_SCHEMA_ID,
        },
    }


def _record(
    activated: ActivatedDomainRecordType,
    *,
    tombstoned: bool = False,
    record_id: str = RECORD_ID,
    revision: int = 1,
    version_brane_id: str = VERSION_ID,
    changed_sequence: int = 1,
    document: dict[str, Any] | None = None,
) -> dict[str, Any]:
    document = document or {"title": "Alpha title"}
    result: dict[str, Any] = {
        "record_type_id": activated.declaration.record_type_id,
        "declaration_digest": activated.declaration_digest,
        "record_id": record_id,
        "revision": revision,
        "version_brane_id": version_brane_id,
        "content_digest": _content_digest(activated.declaration, document),
        "lifecycle_state": "tombstoned" if tombstoned else "active",
        "created_sequence": 1,
        "created_at": "2026-08-31T00:00:00Z",
        "changed_sequence": changed_sequence,
        "changed_at": ("2026-08-31T00:00:00Z" if changed_sequence == 1 else "2026-08-31T00:00:01Z"),
    }
    if not tombstoned:
        result["document_json"] = _canonical(document)
    return result


def _canonical(value: dict[str, Any]) -> str:
    return canonical_json_bytes(value).decode("utf-8")


def _content_digest(
    declaration: DomainRecordTypeDeclaration,
    document: dict[str, Any],
) -> str:
    return (
        "sha256:"
        + hashlib.sha256(
            canonical_json_bytes(
                {
                    "record_schema_id": declaration.record_schema_id,
                    "value": document,
                }
            )
        ).hexdigest()
    )


if __name__ == "__main__":
    unittest.main()
