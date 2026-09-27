from __future__ import annotations

import unittest

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.kernel.domain.capabilities.contract_instances import (
    validate_capability_contract_instance,
)
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
)
from branespace.plugin_api.contracts.relevance.query_v1 import (
    RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID,
    RelevanceQueryContractValidationError,
    RelevanceQueryResponse,
)

from ._query_v1_test_support import _BUDGET, _PLUGIN_ROOT, _response


class RelevanceScoreMetricTests(unittest.TestCase):
    def test_cosine_declaration_preserves_original_score_and_boundary_values(self):
        discovery = discover_source_plugins([_PLUGIN_ROOT])
        catalog = DeclaredCapabilityContractCatalog.from_source_records(discovery.records)
        package = next(
            p
            for p in catalog.packages()
            if p.declared_steward_plugin_id == RELEVANCE_QUERY_CONTRACT_STEWARD_PLUGIN_ID
        )
        for value in ("-1", "0", "0.64", "1", "0.99999999999999999999999999999999999999999999999"):
            with self.subTest(value=value):
                payload = _response()
                payload["claims"][0]["score"].update(value=value, metric="cosine_similarity")
                validate_capability_contract_instance(
                    package.response_schema, payload, budget=_BUDGET
                )
                parsed = RelevanceQueryResponse.from_payload(payload)
                self.assertEqual(dict(parsed.claims[0]["score"]), payload["claims"][0]["score"])
                self.assertEqual(parsed.claims[0]["rank"], payload["claims"][0]["rank"])

    def test_cosine_declaration_rejects_exact_out_of_bounds_and_noncanonical_values(self):
        for value in (
            "-1.00000000000000000000000000001",
            "1.00000000000000000000000000001",
            "2",
            "NaN",
            "Infinity",
            "1e-1",
            "-0",
            "0.640",
            "01",
            0.64,
        ):
            with self.subTest(value=value):
                payload = _response()
                payload["claims"][0]["score"].update(value=value, metric="cosine_similarity")
                with self.assertRaises(RelevanceQueryContractValidationError):
                    RelevanceQueryResponse.from_payload(payload)

    def test_absence_stays_opaque_and_unknown_metric_is_not_guessed(self):
        payload = _response()
        payload["claims"][0]["score"]["value"] = "42"
        opaque = RelevanceQueryResponse.from_payload(payload)
        self.assertNotIn("metric", opaque.claims[0]["score"])
        for metric in ("cosine", "probability", "", None, True):
            with self.subTest(metric=metric):
                payload["claims"][0]["score"]["metric"] = metric
                with self.assertRaises(RelevanceQueryContractValidationError):
                    RelevanceQueryResponse.from_payload(payload)
        del payload["claims"][0]["score"]
        self.assertNotIn("score", RelevanceQueryResponse.from_payload(payload).claims[0])
