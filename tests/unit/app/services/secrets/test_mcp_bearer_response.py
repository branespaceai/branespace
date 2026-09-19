from __future__ import annotations

import base64
import copy
import pickle
import unittest
from threading import Thread
from unittest.mock import Mock

from branespace.app.services.governance.secrets.mcp_bearer_response import McpBearerResponseCustody
from branespace.kernel.domain.governance.credential_response_policy import (
    CredentialReflectionBlocked,
    CredentialResponseUnavailable,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from tests.support.secrets.recording_vault import RecordingReadWriteVault

PRIVATE = "fixture-user:fixture-grant:fictional-operation-affine-credential"
DIGEST = "sha256:" + "1" * 64


class McpBearerResponseCustodyTests(unittest.TestCase):
    def test_typed_admission_commits_its_resource_dispatch_and_cannot_substitute_mcp(self):
        results = []
        for resource in (None, DIGEST, "sha256:" + "2" * 64):
            custody, vault, _, _ = self.make(
                credential_revision=1,
                credential_use_fence_digest=DIGEST,
                access_token_release_seal_digest=DIGEST,
                protected_resource_dispatch_digest=resource,
            )
            custody.release_oauth_access_token()
            raw = custody.admit_raw(b"safe wire")
            results.append(custody.admit_normalized(b"safe normalized", raw_admission=raw))
            self.assertEqual(len(vault.read_refs), 1)
        self.assertEqual(len(set(results)), 3)
        with self.assertRaises(CredentialResponseUnavailable):
            self.make(protected_resource_dispatch_digest=DIGEST)

    def test_typed_raw_and_normalized_reflection_invalidates_before_any_admission(self):
        for stage in ("raw", "normalized"):
            custody, _, _, invalidated = self.make(
                credential_revision=1,
                credential_use_fence_digest=DIGEST,
                access_token_release_seal_digest=DIGEST,
                protected_resource_dispatch_digest=DIGEST,
            )
            custody.release_oauth_access_token()
            with self.subTest(stage=stage), self.assertRaises(CredentialReflectionBlocked):
                if stage == "raw":
                    custody.admit_raw(PRIVATE.encode())
                else:
                    raw = custody.admit_raw(b"safe raw")
                    custody.admit_normalized(base64.b64encode(PRIVATE.encode()), raw_admission=raw)
            invalidated.assert_called_once()
            with self.assertRaises(CredentialResponseUnavailable):
                custody.admit_raw(b"replacement")

    def test_oauth_revision_selects_one_accessor_and_binds_response_admission(self):
        admissions = []
        for revision in (1, 2):
            custody, vault, _, _ = self.make(
                credential_revision=revision,
                credential_use_fence_digest=DIGEST,
                access_token_release_seal_digest=DIGEST,
            )
            self.assertEqual(custody.release_oauth_access_token(), PRIVATE)
            raw = custody.admit_raw(b"safe")
            admissions.append(custody.admit_normalized(b"safe", raw_admission=raw))
            self.assertEqual(len(vault.read_refs), 1)
            with self.assertRaises(CredentialResponseUnavailable):
                custody.release_oauth_access_token()
        self.assertNotEqual(*admissions)
        for revision, accessor in ((None, "oauth"), (1, "static")):
            custody, vault, _, _ = self.make(
                credential_revision=revision,
                **(
                    {}
                    if revision is None
                    else dict(
                        credential_use_fence_digest=DIGEST, access_token_release_seal_digest=DIGEST
                    )
                ),
            )
            with self.assertRaises(CredentialResponseUnavailable):
                custody.release_oauth_access_token() if accessor == "oauth" else custody.release_static_bearer(
                    "bearer_token"
                )
            self.assertEqual(vault.read_refs, [])

    def test_normalized_catalog_budget_is_independent_of_the_smaller_wire_budget(self):
        from branespace.app.services.governance.secrets.mcp_bearer_response import (
            MCP_NORMALIZED_RESPONSE_LIMIT,
        )

        custody, _, _, _ = self.make(normalized_limit=MCP_NORMALIZED_RESPONSE_LIMIT)
        custody.release_static_bearer("bearer_token")
        raw = custody.admit_raw(b"safe bounded wire response")
        self.assertRegex(
            custody.admit_normalized(b"x" * 1_048_577, raw_admission=raw), r"^sha256:[0-9a-f]{64}$"
        )

    def make(self, **changes):
        vault = RecordingReadWriteVault()
        ref = SecretRef("os", "fixture.bearer_token")
        vault.store_secret(ref, SecretValue(PRIVATE))
        current, invalidate = Mock(return_value=None), Mock(return_value=None)
        custody = McpBearerResponseCustody(
            **(
                dict(
                    operation_id="7db2d3e4-aaaa-4abc-9def-123456789012",
                    source_binding_digest=DIGEST,
                    recipient_acceptance_digest=DIGEST,
                    dispatch_fence_digest=DIGEST,
                    normalized_limit=128,
                    require_current=current,
                    read_bearer=lambda: vault.read_secret(ref),
                    invalidate_recipient=invalidate,
                )
                | changes
            )
        )
        self.addCleanup(custody.close)
        return custody, vault, current, invalidate

    def test_exact_vault_read_waits_for_acknowledged_marker_and_is_not_repeated(self):
        custody, vault, current, _ = self.make()
        self.assertEqual(vault.read_refs, [])
        current.side_effect = RuntimeError(PRIVATE)
        with self.assertRaises(CredentialResponseUnavailable) as error:
            custody.release_static_bearer("bearer_token")
        self.assertEqual(str(error.exception), "credential_response_unavailable")
        current.side_effect = None
        with self.assertRaises(CredentialResponseUnavailable):
            custody.release_static_bearer("bearer_token")
        self.assertEqual(vault.read_refs, [])
        custody, vault, _, _ = self.make()
        self.assertEqual(custody.release_static_bearer("bearer_token"), PRIVATE)
        with self.assertRaises(CredentialResponseUnavailable):
            custody.release_static_bearer("bearer_token")
        self.assertEqual(vault.read_refs, ["os:fixture.bearer_token"])

    def test_raw_admission_alone_cannot_release_or_substitute_the_final_commitment(self):
        custody, _, _, invalidated = self.make()
        custody.release_static_bearer("bearer_token")
        raw = custody.admit_raw(b"safe raw response")
        self.assertNotIn(PRIVATE, repr(custody) + repr(raw))
        for value in (custody, raw):
            for encode in (copy.copy, copy.deepcopy, pickle.dumps):
                with (
                    self.subTest(encode=encode.__name__),
                    self.assertRaises(CredentialResponseUnavailable),
                ):
                    encode(value)
        commitment = custody.admit_normalized(b'{"text":"safe"}', raw_admission=raw)
        self.assertRegex(commitment, r"^sha256:[0-9a-f]{64}$")
        with self.assertRaises(CredentialResponseUnavailable):
            custody.admit_normalized(b'{"text":"safe"}', raw_admission=raw)
        invalidated.assert_not_called()
        self.assertIsNone(custody._private)
        self.assertIsNone(custody._raw_digest)

    def test_foreign_handle_and_second_raw_response_permanently_close_the_operation(self):
        for misuse in ("foreign", "duplicate"):
            with self.subTest(misuse=misuse):
                custody, _, _, _ = self.make()
                custody.release_static_bearer("bearer_token")
                raw = custody.admit_raw(b"safe raw response")
                with self.assertRaises(CredentialResponseUnavailable):
                    if misuse == "foreign":
                        custody.admit_normalized(b"safe", raw_admission=object())
                    else:
                        custody.admit_raw(b"replacement")
                with self.assertRaises(CredentialResponseUnavailable):
                    custody.admit_normalized(b"safe", raw_admission=raw)

    def test_raw_or_normalized_reflection_invalidates_before_return_and_erases_custody(self):
        for stage in ("raw", "normalized"):
            for reflected in (PRIVATE.encode(), base64.b64encode(PRIVATE.encode())):
                with self.subTest(stage=stage, encoding=len(reflected)):
                    custody, _, _, invalidated = self.make()
                    custody.release_static_bearer("bearer_token")
                    raw = custody.admit_raw(b"safe") if stage == "normalized" else None
                    with self.assertRaises(CredentialReflectionBlocked) as error:
                        if stage == "raw":
                            custody.admit_raw(reflected)
                        else:
                            custody.admit_normalized(reflected, raw_admission=raw)
                    self.assertEqual(str(error.exception), "credential_reflection_blocked")
                    invalidated.assert_called_once_with()
                    self.assertTrue(custody.reflection_blocked)
                    self.assertIsNone(custody._private)
                    self.assertIsNone(custody._raw_digest)
                    with self.assertRaises(CredentialResponseUnavailable):
                        custody.admit_raw(b"later safe response")

    def test_invalidation_failure_cannot_release_even_when_the_provider_returns_success(self):
        custody, _, _, invalidate = self.make()
        invalidate.side_effect = RuntimeError(PRIVATE)
        custody.release_static_bearer("bearer_token")
        with self.assertRaises(CredentialResponseUnavailable) as error:
            custody.admit_raw(PRIVATE.encode())
        self.assertEqual(str(error.exception), "credential_response_unavailable")
        self.assertTrue(custody.reflection_blocked)
        with self.assertRaises(CredentialResponseUnavailable):
            custody.admit_normalized(b"success", raw_admission=object())
        self.assertIsNone(custody._private)

    def test_currentness_loss_during_vault_read_or_each_admission_releases_nothing(self):
        for stage in ("read", "raw", "normalized"):
            custody, vault, current, invalidate = self.make()
            if stage != "read":
                custody.release_static_bearer("bearer_token")
            raw = custody.admit_raw(b"safe") if stage == "normalized" else None
            current.side_effect = [None, RuntimeError(PRIVATE)]
            with self.subTest(stage=stage), self.assertRaises(CredentialResponseUnavailable):
                if stage == "read":
                    custody.release_static_bearer("bearer_token")
                elif stage == "raw":
                    custody.admit_raw(b"safe")
                else:
                    custody.admit_normalized(b"safe", raw_admission=raw)
            self.assertEqual(len(vault.read_refs), 1)
            invalidate.assert_not_called()
            self.assertIsNone(custody._private)

    def test_cross_thread_and_closed_custody_cannot_read_a_secret(self):
        custody, vault, current, _ = self.make()
        failures = []

        def foreign():
            try:
                custody.release_static_bearer("bearer_token")
            except Exception as error:
                failures.append(str(error))

        thread = Thread(target=foreign)
        thread.start()
        thread.join(timeout=1)
        self.assertFalse(thread.is_alive())
        self.assertEqual(failures, ["credential_response_unavailable"])
        self.assertEqual(vault.read_refs, [])
        current.assert_not_called()
        custody.close()
        with self.assertRaises(CredentialResponseUnavailable):
            custody.release_static_bearer("bearer_token")

    def test_malformed_credentials_requirements_and_response_bounds_fail_without_reflection_claim(
        self,
    ):
        for name in ("other", None, ["bearer_token"]):
            custody, vault, _, _ = self.make()
            with self.subTest(name=name), self.assertRaises(CredentialResponseUnavailable):
                custody.release_static_bearer(name)
            self.assertEqual(vault.read_refs, [])
        for value in ("line\nbreak", "contains space", "a" * 8193):
            custody, _, _, _ = self.make(read_bearer=lambda value=value: SecretValue(value))
            with self.assertRaises(CredentialResponseUnavailable):
                custody.release_static_bearer("bearer_token")
        for response in ("text", bytearray(b"bytes"), b"x" * 129, b"&#xD800;"):
            custody, _, _, invalidated = self.make()
            custody.release_static_bearer("bearer_token")
            raw = custody.admit_raw(b"safe")
            with self.assertRaises(CredentialResponseUnavailable):
                custody.admit_normalized(response, raw_admission=raw)
            self.assertFalse(custody.reflection_blocked)
            invalidated.assert_not_called()

    def test_commitment_binds_operation_recipient_dispatch_and_both_admitted_byte_sequences(self):
        def admit(**changes):
            raw_bytes = changes.pop("raw_bytes", b"raw")
            normalized = changes.pop("normalized", b"normalized")
            custody, _, _, _ = self.make(**changes)
            custody.release_static_bearer("bearer_token")
            raw = custody.admit_raw(raw_bytes)
            return custody.admit_normalized(normalized, raw_admission=raw)

        expected = admit()
        self.assertEqual(admit(), expected)
        for changes in (
            {"operation_id": "7db2d3e4-bbbb-4abc-9def-123456789012"},
            {"source_binding_digest": "sha256:" + "2" * 64},
            {"recipient_acceptance_digest": "sha256:" + "2" * 64},
            {"dispatch_fence_digest": "sha256:" + "2" * 64},
            {"raw_bytes": b"different raw"},
            {"normalized": b"different normalized"},
        ):
            with self.subTest(fields=list(changes)):
                self.assertNotEqual(admit(**changes), expected)
