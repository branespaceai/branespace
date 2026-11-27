from __future__ import annotations

import unittest
from collections.abc import Mapping
from copy import deepcopy
from types import MappingProxyType
from typing import get_type_hints
from unittest.mock import patch

from branespace.kernel.domain.substrate.json_values import (
    FrozenJsonArray,
    JsonValueValidationError,
    detached_value,
    freeze_json_like,
    owned_json_unchanged,
    owned_json_witness,
    to_json_compatible,
)


class JsonNormalizationSnapshotTests(unittest.TestCase):
    def test_type_inspection_and_copy_preserve_private_witnesses(self):
        value = freeze_json_like({"items": [1]})
        witness = owned_json_witness(value)
        get_type_hints(FrozenJsonArray)
        self.assertEqual(deepcopy(value["items"]), [1])
        self.assertTrue(owned_json_unchanged(witness, value))
        self.assertIsNotNone(owned_json_witness(value))
        with patch.object(FrozenJsonArray, "extra_reader", object(), create=True):
            self.assertFalse(owned_json_unchanged(witness, value))
            self.assertIsNone(owned_json_witness(value))
        self.assertTrue(owned_json_unchanged(witness, value))

    def test_owned_witness_survives_private_detachment_without_aliasing_source(self):
        value = freeze_json_like({"items": [{"value": 1}]})
        witness = owned_json_witness(value)
        copied, proof = detached_value((value, witness))
        self.assertTrue(owned_json_unchanged(witness, value))
        self.assertTrue(owned_json_unchanged(proof, copied))
        copied["items"]._values = ()
        self.assertFalse(owned_json_unchanged(proof, copied))
        self.assertTrue(owned_json_unchanged(witness, value))
        del value["items"]._values
        self.assertFalse(owned_json_unchanged(witness, value))

    def test_equal_replacement_does_not_acquire_private_backing_ownership(self):
        value = freeze_json_like({"items": [{"value": 1}]})
        witness = owned_json_witness(value)
        external = {"value": 1}
        value["items"]._values = (MappingProxyType(external),)
        self.assertFalse(owned_json_unchanged(witness, value))
        external["value"] = 2
        self.assertFalse(owned_json_unchanged(witness, value))

    def test_proxy_callback_cannot_change_scalar_binding_behind_owned_witness(self):
        value = freeze_json_like({"items": [{"value": 1}]})
        witness = owned_json_witness(value)

        class ChangeBinding:
            def __eq__(self, backing):
                backing["value"] = 2
                return False

        _ = value["items"][0] == ChangeBinding()
        self.assertEqual(value["items"][0]["value"], 2)
        self.assertFalse(owned_json_unchanged(witness, value))

    def test_substituted_array_reader_cannot_claim_equality_with_original(self):
        value = freeze_json_like({"items": [1]})
        witness = owned_json_witness(value)

        class Reader:
            def __eq__(self, _other):
                raise AssertionError("reader pins compare identity")

        with patch.object(FrozenJsonArray, "__iter__", Reader()):
            self.assertFalse(owned_json_unchanged(witness, value))
            self.assertIsNone(owned_json_witness(value))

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
