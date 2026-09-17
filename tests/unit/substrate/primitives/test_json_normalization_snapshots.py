from __future__ import annotations

import unittest
from collections.abc import Mapping
from types import MappingProxyType

from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    JsonValueValidationError,
    to_json_compatible,
)


class JsonNormalizationSnapshotTests(unittest.TestCase):
    def test_exact_proxy_still_reads_its_custom_backing_once(self):
        class Source(Mapping):
            calls = 0

            def __getitem__(self, key):
                raise AssertionError("must use the single items snapshot")

            def __iter__(self):
                raise AssertionError("must use the single items snapshot")

            def __len__(self):
                raise AssertionError("must not inspect caller length")

            def items(self):
                self.calls += 1
                if self.calls != 1:
                    raise AssertionError("source reread")
                return iter((("items", [1, True, None, "value"]),))

        source = Source()
        self.assertEqual(
            to_json_compatible(MappingProxyType(source)),
            {"items": [1, True, None, "value"]},
        )
        self.assertEqual(source.calls, 1)

    def test_custom_containers_retain_mapping_precedence_and_items_semantics(self):
        class CustomDict(dict):
            def items(self):
                return iter((("custom", 2),))

        class MappingList(list):
            def items(self):
                return iter((("mapped", 3),))

        Mapping.register(MappingList)
        self.assertEqual(to_json_compatible(CustomDict(stored=1)), {"custom": 2})
        self.assertEqual(to_json_compatible(MappingList([4])), {"mapped": 3})

    def test_scalar_dispatch_does_not_invoke_metaclass_equality(self):
        class EqualityTrap(type):
            def __eq__(self, other):
                raise AssertionError("type classification must use identity")

            __hash__ = type.__hash__

        class CustomString(str, metaclass=EqualityTrap):
            def __str__(self):
                return "substituted"

        value = to_json_compatible(CustomString("original"))
        self.assertIs(type(value), str)
        self.assertEqual(value, "original")

    def test_public_containers_are_resnapshotted_after_mutation(self):
        values = FrozenJsonArray(iter([1]))
        backing = {"array": values, "shared": [2]}
        proxy = MappingProxyType(backing)
        first = to_json_compatible(proxy)
        values._values = (3,)
        backing["shared"].append(4)
        second = to_json_compatible(proxy)
        self.assertEqual(first, {"array": [1], "shared": [2]})
        self.assertEqual(second, {"array": [3], "shared": [2, 4]})
        backing["cycle"] = proxy
        with self.assertRaisesRegex(JsonValueValidationError, "cyclic"):
            to_json_compatible(proxy)


if __name__ == "__main__":
    unittest.main()
