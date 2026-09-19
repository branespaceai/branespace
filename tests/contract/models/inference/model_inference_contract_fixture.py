"""Shared package discovery and independent schema/runtime comparison assertions."""

from __future__ import annotations

import unittest
from collections.abc import Callable, Iterable
from copy import deepcopy
from typing import Any

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CapabilityContractInstanceValidationError,
)
from branespace.kernel.domain.models.model_inference import (
    ModelInferenceContractValidationError,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from tests.support.models.inference_contract_vectors import (
    GENEROUS_VALIDATION_BUDGET,
    DifferentialCase,
)
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS

CORE_MODELS_PLUGIN_ID = "ai.branespace.core.models"


class _ModelInferenceContractCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.discovery = discover_source_plugins(PLUGIN_SOURCE_ROOTS)
        cls.catalog = DeclaredCapabilityContractCatalog.from_source_records(cls.discovery.records)
        cls.package = next(
            package
            for package in cls.catalog.packages()
            if package.declared_steward_plugin_id == CORE_MODELS_PLUGIN_ID
            and package.contract_id == "model.infer.v1"
        )
        cls.contextual_package = next(
            package
            for package in cls.catalog.packages()
            if package.declared_steward_plugin_id == CORE_MODELS_PLUGIN_ID
            and package.contract_id == "model.infer.contextual.v1"
        )

    def _assert_differential_cases(
        self,
        *,
        schema: Any,
        validator: Callable[[Any], Any],
        cases: Iterable[DifferentialCase],
    ) -> None:
        for case in cases:
            with self.subTest(case=case.name):
                model_accepted = self._model_validator_accepts(validator, case.payload)
                package_accepted = self._package_schema_accepts(schema, case.payload)
                self.assertEqual(
                    model_accepted,
                    case.accepted,
                    f"{case.name}: model validator acceptance differed from expectation",
                )
                self.assertEqual(
                    package_accepted,
                    case.accepted,
                    f"{case.name}: package schema acceptance differed from expectation",
                )
                self.assertEqual(
                    package_accepted,
                    model_accepted,
                    f"{case.name}: package schema and model validator diverged",
                )

    def _model_validator_accepts(
        self,
        validator: Callable[[Any], Any],
        payload: Any,
    ) -> bool:
        try:
            validator(deepcopy(payload))
        except ModelInferenceContractValidationError:
            return False
        return True

    def _package_schema_accepts(self, schema: Any, payload: Any) -> bool:
        try:
            validate_capability_contract_instance(
                schema,
                deepcopy(payload),
                budget=GENEROUS_VALIDATION_BUDGET,
            )
        except CapabilityContractInstanceValidationError:
            return False
        return True
