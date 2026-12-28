from __future__ import annotations

import unittest
from dataclasses import replace
from typing import Any
from unittest.mock import patch

import branespace.app.services.extensions.domain_records.external_authority as external
from branespace.app.services.extensions.domain_records import (
    external_authority_responses as responses,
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
from tests.integration.domain_records.external_authority_fixtures import (
    RECORD_ID,
    SECOND_VERSION_ID,
    SECRET_VALUE,
    _canonical,
    _content_digest,
    _ExternalAuthorityInvocationFixture,
    _record,
    _request,
)


class ExternalDomainRecordAuthorityInvocationTests(_ExternalAuthorityInvocationFixture):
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

    def test_mutation_success_is_correlated_to_document_digest_revision_and_identity(
        self,
    ) -> None:
        document = {"title": "Different title"}
        different = {
            "document_json": _canonical(document),
            "content_digest": _content_digest(self.activated[0].declaration, document),
        }
        cases = (
            ("create", "different_document", different, False),
            ("create", "wrong_digest", {"content_digest": "sha256:" + "f" * 64}, False),
            ("create", "wrong_revision", {"revision": 2}, True),
            ("create", "stable_version_collision", {"version_brane_id": RECORD_ID}, False),
            ("replace", "different_document", different, False),
            ("replace", "wrong_revision", {"revision": 3}, False),
            ("replace", "nonadvancing_sequence", {"changed_sequence": 1}, False),
            ("tombstone", "wrong_revision", {"revision": 2}, False),
        )
        for operation, case, changes, replayed in cases:
            with self.subTest(operation=operation, case=case, replayed=replayed):
                self._assert_uncertain_mutation(operation, changes, replayed=replayed)

    def test_tombstone_requires_exact_pre_read_and_preserves_canonical_version(
        self,
    ) -> None:
        cases = {
            "version": {"version_brane_id": SECOND_VERSION_ID},
            "content": {"content_digest": "sha256:" + "f" * 64},
            "created_sequence": {"created_sequence": 2},
            "created_at": {"created_at": "2026-08-31T00:00:01Z"},
            "document": {"document_json": _canonical({"title": "Alpha title"})},
            "changed_not_advanced": {
                "changed_sequence": 1,
                "changed_at": "2026-08-31T00:00:00Z",
            },
        }
        for case, changes in cases.items():
            with self.subTest(case=case):
                self._assert_uncertain_mutation("tombstone", changes)

    def _assert_uncertain_mutation(
        self, operation: str, changes: dict[str, Any], *, replayed: bool = False
    ) -> None:
        request = _request(operation)
        payload = self._valid_response(request, None)
        payload["record"].update(changes)
        payload["replayed"] = replayed

        def behavior(actual: DomainRecordExternalAuthorityRequest, context: Any) -> Any:
            if actual.operation == "read":
                return self._valid_response(actual, context)
            return payload

        self.behavior = behavior
        before = len(self.handler_calls)
        result = self._invoke(request)

        expected = [_request("read"), request] if operation == "tombstone" else [request]
        self.assertEqual(self.handler_calls[before:], expected)
        self.assertEqual(result.invocation_state, "outcome_unknown")
        self.assertIsNone(result.response)
        self.assertEqual(result.authority_scope_digest, self.scope.digest)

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

    def test_final_authority_revalidation_blocks_drift_before_handler_entry(self) -> None:
        exact_sealer = external.seal_domain_record_external_authority_provider_context

        def seal_then_revoke(**kwargs: Any):
            control = exact_sealer(**kwargs)
            self._set_grant(active=False)
            return control

        with patch.object(
            external,
            "seal_domain_record_external_authority_provider_context",
            side_effect=seal_then_revoke,
        ):
            result = self._invoke(_request("replace"))

        self.assertEqual(result.invocation_state, "authority_denied")
        self.assertEqual(self.handler_calls, [])
        self.assertEqual(self.vault.read_calls, [])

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
