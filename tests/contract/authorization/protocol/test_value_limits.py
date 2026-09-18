"""Exact OAuth value limits against canonical bytes and malformed input."""

from __future__ import annotations

import unittest
from collections.abc import Mapping
from random import Random

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
)


class OAuthValueLimitTests(unittest.TestCase):
    def assert_encoding_limit(self, value):
        encoded = canonical_json_bytes(value)
        with self.assertRaisesRegex(OAuthContractValidationError, "oauth_json_limit"):
            bounded_value(value, maximum_bytes=len(encoded) - 1)
        for maximum in (len(encoded), len(encoded) + 1):
            result = bounded_value(value, maximum_bytes=maximum)
            self.assertEqual(canonical_json_bytes(result), encoded)

    def test_limits_match_canonical_scalars_escaping_and_container_punctuation(self):
        values = [
            None,
            True,
            False,
            -(1 << 63),
            (1 << 63) - 1,
            -1,
            0,
            10,
            "",
            '"',
            "\\",
            "\\n",
            "\n",
            '\\"\n',
            "".join(map(chr, range(32))),
            "\x7f\u0080\u07ff\u0800\uffff\U00010000\U0010ffff",
            "\u2028\u2029é😀",
            {},
            [],
            [None],
            {"": None},
            {"b": [], "a": {}, "\n": "\x00"},
            [{"z": ["\n", "\\", '"'], "a": {"x": "😀"}}],
        ]
        for index, value in enumerate(values):
            with self.subTest(index=index):
                self.assert_encoding_limit(value)

    def test_limits_match_canonical_bytes_for_nested_values(self):
        random = Random(159160)
        alphabet = 'ab"\\\n\x00\té\u2028😀'

        def tree(depth=0):
            choice = random.randrange(6 if depth < 4 else 4)
            if choice == 0:
                return None
            if choice == 1:
                return bool(random.randrange(2))
            if choice == 2:
                return random.randrange(-(1 << 63), 1 << 63)
            if choice == 3:
                return "".join(random.choice(alphabet) for _ in range(random.randrange(15)))
            if choice == 4:
                return [tree(depth + 1) for _ in range(random.randrange(5))]
            return {
                str(i) + random.choice(alphabet): tree(depth + 1)
                for i in range(random.randrange(5))
            }

        for index in range(100):
            with self.subTest(index=index):
                self.assert_encoding_limit(tree())

    def test_invalid_input_precedes_the_final_expanded_byte_limit(self):
        for value, maximum, reason in (
            (["\n", object()], 7, "oauth_json_invalid"),
            ({"\ud800": object()}, 7, "oauth_json_invalid"),
            ({"\ud800": None}, 131072, "oauth_text_invalid"),
            (["x" * 10, object()], 7, "oauth_text_invalid"),
            (["1234", "5678", object()], 7, "oauth_json_limit"),
            ({1: object()}, 7, "oauth_json_invalid"),
        ):
            with (
                self.subTest(reason=reason),
                self.assertRaisesRegex(OAuthContractValidationError, reason),
            ):
                bounded_value(value, maximum_bytes=maximum)

    def test_raw_and_escaped_size_limits_remain_distinct(self):
        for value in ("a" * 131072, "\x00" * 22000, "😀" * 32768, '"' * 70000):
            with (
                self.subTest(length=len(value)),
                self.assertRaisesRegex(OAuthContractValidationError, "oauth_json_limit"),
            ):
                bounded_value(value)

    def test_depth_nodes_and_signed_integer_bounds(self):
        value = None
        for _ in range(15):
            value = [value]
        self.assertEqual(bounded_value(value), value)
        self.assertEqual(len(bounded_value([None] * 4095)), 4095)
        self.assertEqual(len(bounded_value({str(i): None for i in range(2047)})), 2047)
        for excessive in ([value], [None] * 4096, {str(i): None for i in range(2048)}):
            with self.assertRaisesRegex(OAuthContractValidationError, "oauth_json_limit"):
                bounded_value(excessive)
        for value in (1 << 63, -(1 << 63) - 1):
            with self.assertRaisesRegex(OAuthContractValidationError, "oauth_json_invalid"):
                bounded_value(value)

    def test_custom_mapping_protocol_and_returned_ownership_are_preserved(self):
        class ItemsOnly(Mapping):
            def items(self):
                return iter((("a", [None, "\n"]), ("b", False)))

            def __getitem__(self, key):
                raise AssertionError("unexpected getitem")

            def __iter__(self):
                raise AssertionError("unexpected iteration")

            def __len__(self):
                raise AssertionError("unexpected length")

        result = bounded_value(ItemsOnly())
        self.assertEqual(result, {"a": [None, "\n"], "b": False})
        original = {"a": [None]}
        owned = bounded_value(original)
        original["a"].append(True)
        self.assertEqual(owned, {"a": [None]})
        with self.assertRaises(TypeError):
            owned["a"] = []
