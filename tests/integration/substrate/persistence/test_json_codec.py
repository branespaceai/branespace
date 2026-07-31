from __future__ import annotations

import unittest

from branespace.data_layer.sqlite.serialization.json_codec import (
    JsonCodecError,
    decode_json,
    encode_canonical_json,
)
from branespace.kernel.domain.substrate.json_values import MAX_JSON_NESTING_DEPTH


class JsonCodecTests(unittest.TestCase):
    def test_decode_rejects_duplicate_object_keys_with_codec_error(self) -> None:
        payload_json = '{"api_key":"raw-secret","api_key":{"$secret_ref":"os:test"}}'

        with self.assertRaisesRegex(JsonCodecError, "valid JSON"):
            decode_json(payload_json)

    def test_decode_rejects_integer_beyond_python_digit_limit_with_codec_error(self) -> None:
        payload_json = '{"n":' + ("9" * 5_000) + "}"

        with self.assertRaisesRegex(JsonCodecError, "valid JSON"):
            decode_json(payload_json)

    def test_decode_rejects_excessive_nesting_with_codec_error(self) -> None:
        depth = MAX_JSON_NESTING_DEPTH + 1
        payload_json = '{"nested":' * depth + "null" + "}" * depth

        with self.assertRaisesRegex(JsonCodecError, "JSON-compatible"):
            decode_json(payload_json)

    def test_encode_rejects_cyclic_mapping_with_codec_error(self) -> None:
        payload: dict[str, object] = {}
        payload["self"] = payload

        with self.assertRaisesRegex(JsonCodecError, "JSON-compatible"):
            encode_canonical_json(payload)


if __name__ == "__main__":
    unittest.main()
