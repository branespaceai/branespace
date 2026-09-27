from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

import branespace.app.services.extensions.domain_records.external_authority as external
from branespace.app.services.extensions.domain_records import (
    external_authority_admission as admission,
)
from branespace.app.services.extensions.domain_records import (
    external_authority_responses as responses,
)
from branespace.app.services.extensions.domain_records.authority import (
    ResolvedDomainRecordAuthority,
)
from branespace.app.services.extensions.runtime import (
    mount_plugin_runtime,
)
from branespace.kernel.domain.domain_records.external_authority import (
    DomainRecordExternalAuthorityRequest,
)
from branespace.kernel.domain.domain_records.external_authority_provider_context import (
    DomainRecordExternalAuthorityProviderContextUnavailableError,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
    DomainRecordAuthorityModeDeclaration,
)
from tests.integration.domain_records.external_authority_fixtures import (
    CONTENT_DIGEST,
    MODE_ID,
    SECOND_RECORD_ID,
    SECOND_VERSION_ID,
    SECRET_VALUE,
    SETTINGS_REVISION,
    VERSION_ID,
    _canonical,
    _content_digest,
    _ExternalAuthorityInvocationFixture,
    _record,
    _request,
)


class ExternalDomainRecordAuthorityInvocationTests(_ExternalAuthorityInvocationFixture):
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
            _request("semantic_snapshot"),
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
                admission,
                "resolve_domain_record_authority",
                return_value=selected,
            ),
            patch.object(admission, "resolve_activated_connection_type") as resolve_connection,
            patch.object(admission, "resolve_global_default_connection") as resolve_default,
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
            admission,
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
                admission,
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
            responses._unseal_core_cursor(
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


if __name__ == "__main__":
    unittest.main()
