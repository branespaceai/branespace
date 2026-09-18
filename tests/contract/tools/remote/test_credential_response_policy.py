from __future__ import annotations

import base64
import unittest

from branespace.kernel.domain.governance.credential_response_policy import (
    CredentialReflectionBlocked,
    CredentialResponseUnavailable,
    require_unreflected_credential_response,
)


def escape_json_bytes(value):
    return b"".join(f"\\u00{byte:02X}".encode() for byte in value)


def escape_percent_bytes(value):
    return b"".join(f"%{byte:02x}".encode() for byte in value)


def escape_html_ascii(value):
    return b"".join(f"&#x{byte:x};".encode() for byte in value)


class CredentialResponsePolicyTests(unittest.TestCase):
    def test_exact_and_all_fixed_wrappers_are_checked_in_each_independent_decode(self):
        private = b"fictional-private-credential\xfb\xff!"
        patterns = (
            private,
            base64.b64encode(private),
            base64.b64encode(private).rstrip(b"="),
            base64.urlsafe_b64encode(private),
            base64.urlsafe_b64encode(private).rstrip(b"="),
            private.hex().encode(),
            private.hex().upper().encode(),
        )
        for ordinal, pattern in enumerate(patterns):
            transforms = (lambda value: value, escape_json_bytes, escape_percent_bytes)
            if pattern.isascii():
                transforms += (escape_html_ascii,)
            for transform in transforms:
                response = b"prefix:" + transform(pattern) + b":suffix"
                with (
                    self.subTest(ordinal=ordinal, transform=transform.__name__),
                    self.assertRaises(CredentialReflectionBlocked) as error,
                ):
                    require_unreflected_credential_response(
                        private_value=private, response=response, maximum_bytes=4096
                    )
                self.assertEqual(error.exception.args, ("credential_reflection_blocked",))

    def test_html_numeric_entities_encode_unicode_scalars_and_accept_leading_zeros(self):
        private = "é😀".encode()
        for response in (
            b"&#233;&#128512;",
            b"&#xE9;&#X1f600;",
            b"&#0000233;&#x0001F600;",
            b"&#" + b"0" * 5000 + b"233;&#128512;",
        ):
            with self.subTest(size=len(response)), self.assertRaises(CredentialReflectionBlocked):
                require_unreflected_credential_response(
                    private_value=private, response=response, maximum_bytes=8192
                )

    def test_types_and_private_and_response_bounds_are_checked_before_decoding(self):
        valid = {
            "private_value": b"fixture-secret",
            "response": b"safe response",
            "maximum_bytes": 1024,
        }
        for change in (
            {"private_value": b""},
            {"private_value": b"a" * 8193},
            {"private_value": "secret"},
            {"private_value": bytearray(b"secret")},
            {"response": "text"},
            {"response": memoryview(b"bytes")},
            {"maximum_bytes": True},
            {"maximum_bytes": 0},
            {"maximum_bytes": 1.0},
            {"response": b"a" * 1025},
        ):
            with (
                self.subTest(fields=list(change)),
                self.assertRaises(CredentialResponseUnavailable) as error,
            ):
                require_unreflected_credential_response(**(valid | change))
            self.assertEqual(error.exception.args, ("credential_response_unavailable",))

    def test_invalid_complete_numeric_entities_fail_without_a_private_diagnostic(self):
        for entity in (b"&#1114112;", b"&#xD800;", b"&#X110000;", b"&#" + b"9" * 10000 + b";"):
            with (
                self.subTest(size=len(entity)),
                self.assertRaises(CredentialResponseUnavailable) as error,
            ):
                require_unreflected_credential_response(
                    private_value=b"fixture-private", response=entity, maximum_bytes=16384
                )
            self.assertEqual(str(error.exception), "credential_response_unavailable")

    def test_incomplete_nonmatching_and_named_escapes_remain_literal(self):
        for value in (rb"\u1234 \u00 \u00XY", b"50% growth %xy %a", b"&#; &#x; &#xzz; &#12 &amp;"):
            self.assertIsNone(
                require_unreflected_credential_response(
                    private_value=b"fixture-private", response=value, maximum_bytes=128
                )
            )

    def test_decoder_passes_never_recurse_or_compose_and_success_is_not_an_admission_handle(self):
        private = b"fictional-private-credential-0123456789"
        for value in (
            escape_json_bytes(escape_percent_bytes(private)),
            escape_percent_bytes(escape_json_bytes(private)),
            escape_percent_bytes(escape_percent_bytes(private)),
            escape_json_bytes(escape_json_bytes(private)),
        ):
            self.assertIsNone(
                require_unreflected_credential_response(
                    private_value=private, response=value, maximum_bytes=8192
                )
            )

    def test_normalized_candidate_requires_an_independent_check(self):
        private = b"fictional-private-credential-0123456789"
        self.assertIsNone(
            require_unreflected_credential_response(
                private_value=private, response=b'{"text":"safe raw response"}', maximum_bytes=128
            )
        )
        with self.assertRaises(CredentialReflectionBlocked):
            require_unreflected_credential_response(
                private_value=private,
                response=b'{"result_text":"' + private + b'"}',
                maximum_bytes=128,
            )

    def test_inclusive_byte_limits_and_matches_at_the_end_of_a_full_response(self):
        private = b"fixture-private-credential"
        limit = 1_048_576
        self.assertIsNone(
            require_unreflected_credential_response(
                private_value=b"k" * 8192, response=b"." * limit, maximum_bytes=limit
            )
        )
        with self.assertRaises(CredentialReflectionBlocked):
            require_unreflected_credential_response(
                private_value=private,
                response=b"." * (limit - len(private)) + private,
                maximum_bytes=limit,
            )
