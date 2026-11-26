from __future__ import annotations

import gc
import sys
import unittest
from collections import UserDict
from dataclasses import replace
from types import MappingProxyType
from unittest.mock import patch

from branespace.app.runtime.plugins import declared_contract_catalog as memo
from branespace.kernel.domain.capabilities.contract_manifests import capability_contract_digest
from branespace.kernel.domain.substrate.json_values import FrozenJsonArray
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    CapabilityContractCatalogLimitError,
    DeclaredCapabilityContractCatalog,
)
from tests.integration.capabilities.contracts.test_capability_contract_catalog import source_record
from tests.support.capabilities.capability_contract_fixture import (
    valid_package_value,
    valid_reference,
)


def records():
    steward = source_record("ai.branespace.fixture.contracts", contracts=[valid_package_value()])
    reference = valid_reference()
    reference["contract_digest"] = capability_contract_digest(
        steward_plugin_id=steward.manifest.id,
        package=steward.manifest.capabilities.contracts[0],
    )
    provider = source_record(
        "ai.branespace.fixture.provider",
        provides=[
            {"name": "fixture.run", "risk_class": "high", "contract_references": [reference]}
        ],
        requires=["fixture.run"],
        contract_requirements=[{"name": "fixture.run", "accepts": [reference]}],
    )
    return steward, provider


def values(catalog):
    return catalog.packages(), catalog.references(), catalog.diagnostics()


class DeclaredCatalogMemoTests(unittest.TestCase):
    def setUp(self):
        memo._clear()
        self.addCleanup(memo._clear)

    def assert_matches_factory(self, current, **kwargs):
        try:
            expected = DeclaredCapabilityContractCatalog.from_source_records(current, **kwargs)
        except Exception as error:
            with self.assertRaises(type(error)) as caught:
                memo.declared_contract_catalog(current, **kwargs)
            self.assertEqual(str(caught.exception), str(error))
        else:
            self.assertEqual(
                values(memo.declared_contract_catalog(current, **kwargs)), values(expected)
            )

    def test_reuses_exact_content_and_detaches_every_return(self):
        current = records()
        factory = DeclaredCapabilityContractCatalog.from_source_records
        with patch.object(
            DeclaredCapabilityContractCatalog, "from_source_records", wraps=factory
        ) as compile:
            first = memo.declared_contract_catalog(current)
            second = memo.declared_contract_catalog(records())
            self.assertEqual(compile.call_count, 1)
        self.assertEqual(values(first), values(second))
        self.assertIsNot(first, second)
        self.assertIsNot(first.packages()[0], second.packages()[0])
        self.assertIsNot(first.packages()[0].request_schema, second.packages()[0].request_schema)
        self.assertIsNot(first.references()[0], second.references()[0])
        # Even deliberate mutation of returned DTOs/backing dictionaries cannot poison the memo.
        object.__setattr__(first.packages()[0].request_schema["required"], "_values", ("poison",))
        gc.get_referents(first.packages()[0].request_schema)[0]["type"] = "broken"
        object.__setattr__(first.references()[0], "reference_resolved", False)
        second._packages = ()
        self.assert_matches_factory(current)

    def test_array_changes_are_visible_and_subclasses_fall_back(self):
        current = records()
        required = current[0].manifest.capabilities.contracts[0].request_schema.schema["required"]
        self.assertIs(type(required), FrozenJsonArray)
        memo.declared_contract_catalog(current)
        object.__setattr__(required, "_values", ("unknown_field",))
        self.assert_matches_factory(current)
        object.__setattr__(required, "_values", ())
        self.assert_matches_factory(current)

        class ArraySubclass(FrozenJsonArray):
            pass

        for backing in ([], ArraySubclass(iter(()))):
            memo._clear()
            object.__setattr__(required, "_values", backing)
            self.assert_matches_factory(current)
            self.assertEqual(len(memo._memo), 0)

    def test_private_cache_hit_detaches_without_revalidating_schema_trees(self):
        from branespace.kernel.services.extensions.plugins import capability_contract_catalog

        current = records()
        expected = values(memo.declared_contract_catalog(current))
        with patch.object(
            capability_contract_catalog,
            "_freeze_json_object",
            side_effect=AssertionError("already validated private schema"),
        ):
            actual = memo.declared_contract_catalog(current)
        self.assertEqual(values(actual), expected)
        object.__setattr__(actual.packages()[0].request_schema["required"], "_values", ("changed",))
        self.assertEqual(values(memo.declared_contract_catalog(current)), expected)

    def test_content_witness_preserves_scalar_and_container_types(self):
        values = (
            True,
            1,
            "1",
            ("a",),
            ["a"],
            FrozenJsonArray(iter(("a",))),
            {"a": 1},
            MappingProxyType({"a": 1}),
        )
        keys = [memo._snapshot((value,), 4096)[1] for value in values]
        self.assertEqual(len(set(keys)), len(values))

    def test_snapshot_ignores_unconsumed_fields_without_retaining_them(self):
        current = records()
        extra = object()
        object.__setattr__(current[0].manifest, "unused_extra", extra)
        captured, _ = memo._snapshot(current, 4096)
        self.assertFalse(hasattr(captured[0].manifest, "unused_extra"))
        self.assertFalse(hasattr(captured[0].manifest, "settings_schema"))
        self.assert_matches_factory(current)

    def test_snapshot_budgets_reject_before_serializing_large_keys(self):
        with (
            patch.object(memo, "_MAX_ENTRY_BYTES", 256),
            patch.object(memo.json, "dumps") as encode,
        ):
            for value in ("x" * 1000, (2**4000,) * 10):
                with self.subTest(kind=type(value).__name__), self.assertRaises(memo._Uncacheable):
                    memo._snapshot((value,), 4096)
            encode.assert_not_called()

    def test_changed_packages_components_and_schemas_are_recompiled(self):
        current = records()
        package = current[0].manifest.capabilities.contracts[0]
        memo.declared_contract_catalog(current)
        changes = (
            (package, "contract_id", "fixture.run.changed.v1"),
            (package.semantic_profile, "document", "Changed semantics."),
            (package.request_schema, "schema_id", "fixture.run.request.changed.v1"),
            (package.request_schema, "schema", MappingProxyType({"type": "string"})),
            (package.response_schema, "schema_language", "unsupported"),
        )
        for owner, field, value in changes:
            original = getattr(owner, field)
            with self.subTest(field=field, owner=type(owner).__name__):
                try:
                    object.__setattr__(owner, field, value)
                    self.assert_matches_factory(current)
                finally:
                    object.__setattr__(owner, field, original)
        self.assert_matches_factory(current)

    def test_reference_and_provenance_changes_preserve_results(self):
        current = records()
        memo.declared_contract_catalog(current)
        for owner, field, value in (
            (current[0], "source_root", "/other"),
            (current[0], "manifest_path", "/other/plugin.json"),
            (current[0].manifest, "id", "ai.branespace.fixture.changed"),
            (current[1].manifest.capabilities.provides[0], "name", "fixture.changed"),
            (
                current[1].manifest.capabilities.provides[0].contract_references[0],
                "contract_digest",
                "sha256:" + "f" * 64,
            ),
            (current[1].manifest.capabilities.contract_requirements[0], "name", "fixture.changed"),
        ):
            original = getattr(owner, field)
            try:
                object.__setattr__(owner, field, value)
                self.assert_matches_factory(current)
            finally:
                object.__setattr__(owner, field, original)

    def test_conflicts_duplicates_and_budget_failures_match_factory(self):
        first, second = valid_package_value(), valid_package_value()
        second["contract_id"] = "fixture.run.variant.v1"
        second["request_schema"]["schema"] = {"type": "string"}
        current = (source_record("ai.branespace.fixture.contracts", contracts=[first, second]),)
        for limit in (4096, 2, 1, 0):
            self.assert_matches_factory(current, maximum_records=limit)
        self.assert_matches_factory(current + current)
        package = current[0].manifest.capabilities.contracts[0]
        object.__setattr__(current[0].manifest.capabilities, "contracts", (package, package))
        self.assert_matches_factory(current)

    def test_invalid_budget_is_rejected_before_iterator_consumption(self):
        class UnexpectedIteration:
            def __iter__(self):
                raise AssertionError("iterator was consumed before invalid budget")

        for limit in (True, -1, 4097, 1.5, "1", None):
            with self.subTest(limit=limit), self.assertRaises(CapabilityContractCatalogLimitError):
                memo.declared_contract_catalog(UnexpectedIteration(), maximum_records=limit)
        observed = []

        def generated():
            for item in records():
                observed.append(item)
                yield item

        self.assertEqual(memo.declared_contract_catalog(generated()).package_count(), 1)
        self.assertEqual(len(observed), 2)

    def test_unsupported_shapes_and_nonfinite_values_use_original_behavior(self):
        current = records()
        schema = current[0].manifest.capabilities.contracts[0].request_schema
        original = schema.schema
        for value in (
            UserDict(original),
            MappingProxyType(UserDict(original)),
            {"type": "number", "minimum": float("nan")},
            {"type": "number", "minimum": float("inf")},
        ):
            memo._clear()
            object.__setattr__(schema, "schema", value)
            self.assert_matches_factory(current)
            self.assertEqual(len(memo._memo), 0)
        object.__setattr__(schema, "schema", original)

        class StringSubclass(str):
            pass

        object.__setattr__(current[0], "source_root", StringSubclass("/plugins"))
        self.assert_matches_factory(current)
        self.assertEqual(len(memo._memo), 0)

    def test_surrogate_pair_cannot_hit_valid_unicode_entry(self):
        current = records()
        profile = current[0].manifest.capabilities.contracts[0].semantic_profile
        object.__setattr__(profile, "document", "Valid scalar \U0001f600")
        memo.declared_contract_catalog(current)
        entries = len(memo._memo)
        object.__setattr__(profile, "document", "Valid scalar \ud83d\ude00")
        self.assert_matches_factory(current)
        self.assertEqual(len(memo._memo), entries)

    def test_miss_compiles_detached_inputs_and_does_not_publish_drift(self):
        current = records()
        profile = current[0].manifest.capabilities.contracts[0].semantic_profile
        original_text = profile.document
        factory = DeclaredCapabilityContractCatalog.from_source_records
        original_result = factory(current)

        def mutation_during_compile(captured, **kwargs):
            self.assertIsNot(captured[0], current[0])
            self.assertIsNot(
                captured[0].manifest.capabilities.contracts[0].semantic_profile, profile
            )
            object.__setattr__(profile, "document", "Changed during compile.")
            return factory(captured, **kwargs)

        with patch.object(
            DeclaredCapabilityContractCatalog,
            "from_source_records",
            side_effect=mutation_during_compile,
        ):
            self.assertEqual(
                values(memo.declared_contract_catalog(current)), values(original_result)
            )
        self.assertEqual(len(memo._memo), 0)
        object.__setattr__(profile, "document", original_text)
        self.assert_matches_factory(current)

    def test_unchanged_compile_miss_captures_and_encodes_current_inputs_once(self):
        current = records()
        calls = []

        def observe(frame, event, arg):
            if event == "call" and frame.f_code is memo._snapshot.__code__:
                calls.append(True)

        previous = sys.getprofile()
        try:
            sys.setprofile(observe)
            first = memo.declared_contract_catalog(current)
        finally:
            sys.setprofile(previous)
        self.assertEqual(len(calls), 1)
        self.assertEqual(
            values(first), values(DeclaredCapabilityContractCatalog.from_source_records(current))
        )

    def test_mapping_callback_mutation_uses_the_complete_second_snapshot(self):
        current = records()
        schema = current[0].manifest.capabilities.contracts[0].request_schema.schema
        factory = DeclaredCapabilityContractCatalog.from_source_records
        expected = values(factory(current))

        class ChangeType:
            def __ror__(self, backing):
                backing["type"] = "string"
                return {}

        def compile(captured, **kwargs):
            _ = schema | ChangeType()
            return factory(captured, **kwargs)

        calls = []

        def observe(frame, event, arg):
            if event == "call" and frame.f_code is memo._snapshot.__code__:
                calls.append(True)

        previous = sys.getprofile()
        try:
            sys.setprofile(observe)
            with patch.object(
                DeclaredCapabilityContractCatalog, "from_source_records", side_effect=compile
            ):
                actual = memo.declared_contract_catalog(current)
        finally:
            sys.setprofile(previous)
        self.assertEqual(values(actual), expected)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(memo._memo), 0)

    def test_substituted_encoder_cannot_skip_its_second_observation(self):
        current = records()
        original = memo.json.dumps
        calls = []

        def encoding(value, **kwargs):
            result = original(value, **kwargs)
            if type(value) is list and len(value) == 2 and value[0] == 4096:
                calls.append(True)
                return result + " " * len(calls)
            return result

        with patch.object(memo.json, "dumps", side_effect=encoding):
            memo.declared_contract_catalog(current)
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(memo._memo), 0)

    def test_changed_capture_protocol_still_uses_second_snapshot(self):
        current = records()
        factory, original = DeclaredCapabilityContractCatalog.from_source_records, memo._snapshot
        calls = []

        def replacement(*args, **kwargs):
            calls.append(True)
            raise memo._Uncacheable

        def compile(captured, **kwargs):
            memo._snapshot = replacement
            return factory(captured, **kwargs)

        try:
            with patch.object(
                DeclaredCapabilityContractCatalog, "from_source_records", side_effect=compile
            ):
                memo.declared_contract_catalog(current)
        finally:
            memo._snapshot = original
        self.assertEqual(calls, [True])
        self.assertEqual(len(memo._memo), 0)

    def test_aba_edit_during_miss_cannot_poison_captured_content(self):
        current = records()
        profile = current[0].manifest.capabilities.contracts[0].semantic_profile
        original_text = profile.document
        factory = DeclaredCapabilityContractCatalog.from_source_records
        expected = factory(current)

        def temporarily_change_originals(captured, **kwargs):
            object.__setattr__(profile, "document", "Temporary mutation.")
            try:
                return factory(captured, **kwargs)
            finally:
                object.__setattr__(profile, "document", original_text)

        with patch.object(
            DeclaredCapabilityContractCatalog,
            "from_source_records",
            side_effect=temporarily_change_originals,
        ):
            self.assertEqual(values(memo.declared_contract_catalog(current)), values(expected))
        self.assertEqual(len(memo._memo), 1)
        self.assertEqual(values(memo.declared_contract_catalog(current)), values(expected))

    def test_lru_entry_total_size_and_oversize_bounds(self):
        a, b, c = ((replace(records()[0], source_root=path),) for path in ("/a", "/b", "/c"))
        with patch.object(memo, "_MAX_ENTRIES", 2):
            memo.declared_contract_catalog(a)
            memo.declared_contract_catalog(b)
            memo.declared_contract_catalog(a)
            memo.declared_contract_catalog(c)
            self.assertEqual(len(memo._memo), 2)
            self.assertIn(memo._snapshot(a, 4096)[1], memo._memo)
            self.assertNotIn(memo._snapshot(b, 4096)[1], memo._memo)
        memo._clear()
        memo.declared_contract_catalog(a)
        one_size = memo._memo_bytes
        memo._clear()
        with patch.object(memo, "_MAX_TOTAL_BYTES", one_size):
            memo.declared_contract_catalog(a)
            memo.declared_contract_catalog(b)
            self.assertLessEqual(memo._memo_bytes, one_size)
            self.assertLessEqual(len(memo._memo), 1)
        memo._clear()
        with patch.object(memo, "_MAX_ENTRY_BYTES", 32):
            self.assert_matches_factory(a)
            self.assertEqual(len(memo._memo), 0)
            self.assertEqual(memo._memo_bytes, 0)
