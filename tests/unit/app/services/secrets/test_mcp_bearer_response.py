from __future__ import annotations

import copy
import pickle
import unittest
from threading import Thread
from unittest.mock import Mock

from branespace.app.services.governance.secrets.mcp_bearer_response import McpBearerResponseCustody
from branespace.kernel.domain.governance.credential_response_policy import (
    CredentialResponseUnavailable,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from tests.support.secrets.recording_vault import RecordingReadWriteVault

PRIVATE = "fixture-user:fixture-grant:fictional-operation-affine-credential"
DIGEST = "sha256:" + "1" * 64
MCP_OAUTH_FIELDS = dict(
    credential_revision=1,
    credential_use_fence_digest=DIGEST,
    access_token_release_seal_digest=DIGEST,
)
TYPED_OAUTH_FIELDS = dict(**MCP_OAUTH_FIELDS, protected_resource_dispatch_digest=DIGEST)


class McpBearerResponseCustodyTests(unittest.TestCase):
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

    def typed_custody(self):
        from branespace.app.services.governance.secrets.mcp_bearer_response import (
            typed_response_binding,
        )

        fields = dict(
            operation_id="7db2d3e4-aaaa-4abc-9def-123456789012",
            source_binding_digest=DIGEST,
            recipient_acceptance_digest=DIGEST,
            dispatch_fence_digest=DIGEST,
            **TYPED_OAUTH_FIELDS,
        )
        custody, vault, current, invalidate = self.make(require_local=lambda: None, **fields)
        return custody, vault, current, invalidate, typed_response_binding(**fields)

    def test_prepared_normalized_response_is_pure_and_consumed_once_by_exact_binding(self):
        custody, _, current, invalidate, binding = self.typed_custody()
        custody.release_oauth_access_token()
        raw = custody.admit_raw(b"safe wire bytes")
        current.side_effect = AssertionError("pure preparation reacquired authority")
        prepared = custody.prepare_normalized(b"safe normalized bytes", raw_admission=raw)
        self.assertFalse(prepared.reflection_blocked)
        self.assertIsNone(custody._private)
        invalidate.assert_not_called()
        for encode in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(CredentialResponseUnavailable):
                encode(prepared)
        self.assertRegex(prepared.consume(expected_binding=binding), r"^sha256:[0-9a-f]{64}$")
        with self.assertRaises(CredentialResponseUnavailable):
            prepared.consume(expected_binding=binding)

    def test_prepared_response_refuses_changed_binding_closed_owner_foreign_raw_and_thread(self):
        from concurrent.futures import ThreadPoolExecutor

        for field in (
            "operation_id",
            "source_binding_digest",
            "recipient_confidentiality_acceptance_digest",
            "dispatch_fence_digest",
            "credential_revision",
            "credential_use_fence_digest",
            "access_token_release_seal_digest",
            "protected_resource_dispatch_digest",
        ):
            with self.subTest(field=field):
                custody, _, _, _, binding = self.typed_custody()
                custody.release_oauth_access_token()
                raw = custody.admit_raw(b"safe")
                prepared = custody.prepare_normalized(b"safe", raw_admission=raw)
                with self.assertRaises(CredentialResponseUnavailable):
                    prepared.consume(expected_binding=binding | {field: None})
                with self.assertRaises(CredentialResponseUnavailable):
                    prepared.consume(expected_binding=binding)
        for misuse in ("closed", "thread", "foreign raw"):
            with self.subTest(misuse=misuse):
                custody, _, _, _, binding = self.typed_custody()
                custody.release_oauth_access_token()
                raw = custody.admit_raw(b"safe")
                if misuse == "foreign raw":
                    with self.assertRaises(CredentialResponseUnavailable):
                        custody.prepare_normalized(b"safe", raw_admission=object())
                    continue
                prepared = custody.prepare_normalized(b"safe", raw_admission=raw)
                if misuse == "closed":
                    custody.close()
                    with self.assertRaises(CredentialResponseUnavailable):
                        prepared.consume(expected_binding=binding)
                else:
                    with ThreadPoolExecutor(max_workers=1) as executor:
                        future = executor.submit(prepared.consume, expected_binding=binding)
                        with self.assertRaises(CredentialResponseUnavailable):
                            future.result()

    def test_local_scan_guard_cannot_be_selected_for_static_or_oauth_mcp_custody(self):
        for changes in ({}, MCP_OAUTH_FIELDS):
            with (
                self.subTest(fields=tuple(changes)),
                self.assertRaises(CredentialResponseUnavailable),
            ):
                self.make(require_local=lambda: None, **changes)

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
