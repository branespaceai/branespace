from __future__ import annotations

import base64
import unittest

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from branespace.app.services.governance.local_access.browser_bindings.cryptography import (
    BrowserBindingProofInvalidError,
    canonical_p256_spki,
    decode_canonical_base64url,
    encode_canonical_base64url,
    verify_p256_p1363_signature,
)
from branespace.app.services.governance.local_access.browser_bindings.signing import (
    SIGNING_FRAME_MAGIC,
    build_signing_frame,
)


class LocalShellBrowserBindingCryptographyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.private_key = ec.generate_private_key(ec.SECP256R1())
        self.public_spki = self.private_key.public_key().public_bytes(
            serialization.Encoding.DER,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )

    def test_canonical_p256_spki_and_p1363_signature_round_trip(self) -> None:
        signing_input = b"opaque Core signing bytes"
        der_signature = self.private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der_signature)
        p1363 = r.to_bytes(32, "big") + s.to_bytes(32, "big")
        spki_text = encode_canonical_base64url(self.public_spki)
        signature_text = encode_canonical_base64url(p1363)

        self.assertEqual(len(self.public_spki), 91)
        self.assertEqual(canonical_p256_spki(spki_text), self.public_spki)
        verify_p256_p1363_signature(
            public_spki_base64url=spki_text,
            signing_input=signing_input,
            signature_base64url=signature_text,
        )

    def test_noncanonical_encoding_curve_scalar_and_signature_fail_closed(self) -> None:
        spki_text = encode_canonical_base64url(self.public_spki)
        invalid = (
            spki_text + "=",
            base64.b64encode(self.public_spki).decode("ascii"),
            encode_canonical_base64url(self.public_spki + b"x"),
            encode_canonical_base64url(
                ec.generate_private_key(ec.SECP384R1())
                .public_key()
                .public_bytes(
                    serialization.Encoding.DER,
                    serialization.PublicFormat.SubjectPublicKeyInfo,
                )
            ),
        )
        for candidate in invalid:
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(BrowserBindingProofInvalidError),
            ):
                canonical_p256_spki(candidate)

        for signature in (b"\x00" * 64, b"\x01" * 63, b"\xff" * 64):
            with (
                self.subTest(signature=signature),
                self.assertRaises(BrowserBindingProofInvalidError),
            ):
                verify_p256_p1363_signature(
                    public_spki_base64url=spki_text,
                    signing_input=b"message",
                    signature_base64url=encode_canonical_base64url(signature),
                )

    def test_signing_frame_is_binary_length_delimited_and_deterministic(self) -> None:
        fields = (
            ("schema", b"shell.browser_binding.signing_input.v2"),
            ("operation", b"renewal"),
            ("nonce", bytes(range(32))),
        )

        frame = build_signing_frame(fields)

        self.assertTrue(frame.startswith(SIGNING_FRAME_MAGIC + b"\x00\x02\x00\x03"))
        self.assertEqual(frame, build_signing_frame(fields))
        self.assertEqual(
            decode_canonical_base64url(encode_canonical_base64url(frame)),
            frame,
        )
        with self.assertRaises(ValueError):
            build_signing_frame((fields[0], fields[0]))


if __name__ == "__main__":
    unittest.main()
