from __future__ import annotations

import ast
import inspect
import json
import unittest
from unittest.mock import patch

from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CANDIDATE_TEXT_BYTES,
    MAX_SPATIAL_CONTENT_OBJECT_BYTES,
    MAX_SPATIAL_FOCUS_TEXT_BYTES,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
    SpatialSemanticNeighborhoodContractValidationError,
    SpatialSemanticNeighborhoodRankRequest,
    SpatialSemanticNeighborhoodRankResponse,
    validate_rank_response_for_request,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
)
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
)
from branespace.kernel.domain.spatial.semantic_record_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
)
from tests.integration.spatial.spatial_adversarial_fixtures import (
    LOCAL_LEXICAL_FIXTURE_DIRECTORY,
    LOCAL_LEXICAL_RUNTIME_PATH,
    _id,
    _item,
    _load_conformance_provider,
    _provider_item,
    _provider_payload,
    _ProviderRequest,
    _RegistrationProbe,
    _request_payload,
    _response_payload,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT


class SpatialSemanticNeighborhoodContractAdversarialTests(unittest.TestCase):
    def test_request_accepts_exact_text_bounds_and_rejects_one_byte_over(self) -> None:
        focus_session_id = _id(1)
        focus_turn_id = _id(2)
        candidate_session_id = _id(3)
        candidate_turn_id = _id(4)
        exact_item = "x" * MAX_SPATIAL_CONTENT_OBJECT_BYTES

        SpatialSemanticNeighborhoodRankRequest.from_payload(
            _request_payload(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                focus_items=(
                    _item(10, focus_session_id, focus_turn_id, exact_item),
                    _item(11, focus_session_id, focus_turn_id, exact_item),
                ),
                candidate_items=tuple(
                    _item(
                        100 + index,
                        candidate_session_id,
                        candidate_turn_id,
                        exact_item,
                    )
                    for index in range(
                        MAX_SPATIAL_CANDIDATE_TEXT_BYTES // MAX_SPATIAL_CONTENT_OBJECT_BYTES
                    )
                ),
            )
        )

        with (
            self.subTest(bound="individual object"),
            self.assertRaises(SpatialSemanticNeighborhoodContractValidationError),
        ):
            SpatialSemanticNeighborhoodRankRequest.from_payload(
                _request_payload(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    focus_items=(
                        _item(
                            20,
                            focus_session_id,
                            focus_turn_id,
                            "x" * (MAX_SPATIAL_CONTENT_OBJECT_BYTES + 1),
                        ),
                    ),
                )
            )

        with self.subTest(bound="focus aggregate"):
            self.assertEqual(
                MAX_SPATIAL_FOCUS_TEXT_BYTES,
                2 * MAX_SPATIAL_CONTENT_OBJECT_BYTES,
            )
            with self.assertRaises(SpatialSemanticNeighborhoodContractValidationError):
                SpatialSemanticNeighborhoodRankRequest.from_payload(
                    _request_payload(
                        focus_session_id=focus_session_id,
                        focus_turn_id=focus_turn_id,
                        focus_items=(
                            _item(30, focus_session_id, focus_turn_id, exact_item),
                            _item(31, focus_session_id, focus_turn_id, exact_item),
                            _item(32, focus_session_id, focus_turn_id, "x"),
                        ),
                    )
                )

        with self.subTest(bound="candidate aggregate"):
            exact_candidate_count = (
                MAX_SPATIAL_CANDIDATE_TEXT_BYTES // MAX_SPATIAL_CONTENT_OBJECT_BYTES
            )
            with self.assertRaises(SpatialSemanticNeighborhoodContractValidationError):
                SpatialSemanticNeighborhoodRankRequest.from_payload(
                    _request_payload(
                        focus_session_id=focus_session_id,
                        focus_turn_id=focus_turn_id,
                        focus_items=(_item(40, focus_session_id, focus_turn_id, "focus"),),
                        candidate_items=tuple(
                            _item(
                                200 + index,
                                candidate_session_id,
                                candidate_turn_id,
                                exact_item,
                            )
                            for index in range(exact_candidate_count)
                        )
                        + (
                            _item(
                                300,
                                candidate_session_id,
                                candidate_turn_id,
                                "x",
                            ),
                        ),
                    )
                )

    def test_request_rejects_duplicate_and_self_session_message_identities(self) -> None:
        focus_session_id = _id(1)
        focus_turn_id = _id(2)
        duplicate = _item(10, focus_session_id, focus_turn_id, "focus")

        with (
            self.subTest(case="duplicate focus message"),
            self.assertRaises(SpatialSemanticNeighborhoodContractValidationError),
        ):
            SpatialSemanticNeighborhoodRankRequest.from_payload(
                _request_payload(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    focus_items=(duplicate, duplicate),
                )
            )

        with self.subTest(case="duplicate candidate message"):
            candidate = _item(20, _id(3), _id(4), "candidate")
            with self.assertRaises(SpatialSemanticNeighborhoodContractValidationError):
                SpatialSemanticNeighborhoodRankRequest.from_payload(
                    _request_payload(
                        focus_session_id=focus_session_id,
                        focus_turn_id=focus_turn_id,
                        focus_items=(duplicate,),
                        candidate_items=(candidate, candidate),
                    )
                )

        with (
            self.subTest(case="same-session candidate"),
            self.assertRaises(SpatialSemanticNeighborhoodContractValidationError),
        ):
            SpatialSemanticNeighborhoodRankRequest.from_payload(
                _request_payload(
                    focus_session_id=focus_session_id,
                    focus_turn_id=focus_turn_id,
                    focus_items=(duplicate,),
                    candidate_items=(_item(30, focus_session_id, _id(5), "candidate"),),
                )
            )

    def test_response_rejects_unknown_forged_duplicate_and_self_node_ids(self) -> None:
        focus_session_id = _id(1)
        focus_turn_id = _id(2)
        focus = _item(10, focus_session_id, focus_turn_id, "shared topic")
        candidate = _item(20, _id(3), _id(4), "shared topic")
        request = SpatialSemanticNeighborhoodRankRequest.from_payload(
            _request_payload(
                focus_session_id=focus_session_id,
                focus_turn_id=focus_turn_id,
                focus_items=(focus,),
                candidate_items=(candidate,),
            )
        )

        for case, source_id, target_session_id, target_id in (
            (
                "unknown source",
                _id(900),
                candidate["session_id"],
                candidate["message_id"],
            ),
            (
                "unknown target",
                focus["message_id"],
                candidate["session_id"],
                _id(901),
            ),
            (
                "forged target session",
                focus["message_id"],
                _id(902),
                candidate["message_id"],
            ),
        ):
            with self.subTest(case=case):
                response = SpatialSemanticNeighborhoodRankResponse.from_payload(
                    _response_payload((source_id, target_session_id, target_id, 500_000))
                )
                with self.assertRaises(SpatialSemanticNeighborhoodContractValidationError):
                    validate_rank_response_for_request(request, response)

        with (
            self.subTest(case="duplicate relation"),
            self.assertRaises(SpatialSemanticNeighborhoodContractValidationError),
        ):
            SpatialSemanticNeighborhoodRankResponse.from_payload(
                _response_payload(
                    (
                        focus["message_id"],
                        candidate["session_id"],
                        candidate["message_id"],
                        500_000,
                    ),
                    (
                        focus["message_id"],
                        candidate["session_id"],
                        candidate["message_id"],
                        400_000,
                    ),
                )
            )

        with (
            self.subTest(case="self relation"),
            self.assertRaises(SpatialSemanticNeighborhoodContractValidationError),
        ):
            SpatialSemanticNeighborhoodRankResponse.from_payload(
                _response_payload(
                    (
                        focus["message_id"],
                        focus["session_id"],
                        focus["message_id"],
                        500_000,
                    ),
                )
            )


class LocalLexicalProviderAdversarialTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.runtime = _load_conformance_provider()

    def test_exact_turn_equal_score_ties_and_global_cap_are_stable_across_input_order(
        self,
    ) -> None:
        focus = (
            _provider_item(1, 900, "shared graph topic"),
            _provider_item(2, 900, "shared graph topic"),
        )
        candidates = (
            _provider_item(12, 902, "shared graph topic"),
            _provider_item(11, 901, "shared graph topic"),
        )

        first = self.runtime.handle_semantic_neighborhood_rank(
            _ProviderRequest(
                _provider_payload(
                    focus_items=focus,
                    candidate_items=candidates,
                    max_neighbors=3,
                    focus_turn_id=_id(1_000),
                )
            )
        )
        second = self.runtime.handle_semantic_neighborhood_rank(
            _ProviderRequest(
                _provider_payload(
                    focus_items=tuple(reversed(focus)),
                    candidate_items=tuple(reversed(candidates)),
                    max_neighbors=3,
                    focus_turn_id=_id(1_000),
                )
            )
        )

        self.assertEqual(first, second)
        self.assertEqual(
            [
                (neighbor["source_message_id"], neighbor["target_message_id"])
                for neighbor in first["neighbors"]
            ],
            [
                (_id(1), _id(11)),
                (_id(2), _id(11)),
                (_id(1), _id(12)),
            ],
        )

    def test_unicode_case_and_punctuation_normalize_to_the_same_lexical_terms(self) -> None:
        response = self.runtime.handle_semantic_neighborhood_rank(
            _ProviderRequest(
                _provider_payload(
                    focus_items=(_provider_item(1, 900, "ＣＡＦÉ—Graph!!!"),),
                    candidate_items=(
                        _provider_item(11, 901, "cafe\u0301, GRAPH"),
                        _provider_item(12, 902, "unrelated recipe"),
                    ),
                )
            )
        )

        self.assertEqual(
            response["neighbors"],
            [
                {
                    "source_message_id": _id(1),
                    "target_session_id": _id(901),
                    "target_message_id": _id(11),
                    "score_micros": 1_000_000,
                }
            ],
        )

    def test_stopword_only_and_no_overlap_inputs_return_empty_results(self) -> None:
        cases = (
            (
                "stopword-only",
                "the and or but",
                "THE, and; or: but!",
            ),
            (
                "no-overlap",
                "orbital mechanics",
                "apricot pastry",
            ),
        )
        for case, focus_text, candidate_text in cases:
            with self.subTest(case=case):
                response = self.runtime.handle_semantic_neighborhood_rank(
                    _ProviderRequest(
                        _provider_payload(
                            focus_items=(_provider_item(1, 900, focus_text),),
                            candidate_items=(_provider_item(11, 901, candidate_text),),
                        )
                    )
                )
                self.assertEqual(response["neighbors"], [])

    def test_provider_rejects_object_and_aggregate_overflow_duplicate_and_self_session(
        self,
    ) -> None:
        exact_item = "x" * MAX_SPATIAL_CONTENT_OBJECT_BYTES
        valid = _provider_payload(
            focus_items=(_provider_item(1, 900, "focus"),),
            candidate_items=(),
        )
        duplicate = _provider_item(11, 901, "candidate")
        invalid = (
            {
                **valid,
                "focus_items": (
                    _provider_item(
                        1,
                        900,
                        "x" * (MAX_SPATIAL_CONTENT_OBJECT_BYTES + 1),
                    ),
                ),
            },
            {
                **valid,
                "focus_items": (
                    _provider_item(1, 900, exact_item),
                    _provider_item(2, 900, exact_item),
                    _provider_item(3, 900, "x"),
                ),
            },
            {
                **valid,
                "candidate_items": tuple(
                    _provider_item(20 + index, 901, exact_item)
                    for index in range(
                        MAX_SPATIAL_CANDIDATE_TEXT_BYTES // MAX_SPATIAL_CONTENT_OBJECT_BYTES
                    )
                )
                + (_provider_item(99, 901, "x"),),
            },
            {**valid, "candidate_items": (duplicate, duplicate)},
            {
                **valid,
                "candidate_items": (_provider_item(12, 900, "candidate"),),
            },
        )

        for payload in invalid:
            with (
                self.subTest(invalid_shape=tuple(payload)),
                self.assertRaises(self.runtime.LocalLexicalProviderError),
            ):
                self.runtime.handle_semantic_neighborhood_rank(_ProviderRequest(payload))

    def test_provider_is_contextless_and_performs_no_network_model_secret_or_file_io(
        self,
    ) -> None:
        source = LOCAL_LEXICAL_RUNTIME_PATH.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported_roots = {
            alias.name.split(".", maxsplit=1)[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.Import)
            for alias in node.names
        } | {
            (node.module or "").split(".", maxsplit=1)[0]
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
        }
        self.assertEqual(
            imported_roots,
            {
                "__future__",
                "branespace",
                "collections",
                "hashlib",
                "re",
                "threading",
                "time",
                "unicodedata",
                "uuid",
            },
        )
        self.assertEqual(
            tuple(inspect.signature(self.runtime.handle_semantic_neighborhood_rank).parameters),
            ("request",),
        )
        sentinel = "PRIVATE_SECRET_MODEL_CORPUS_SENTINEL"
        payload = _provider_payload(
            focus_items=(_provider_item(1, 900, f"shared {sentinel}"),),
            candidate_items=(_provider_item(11, 901, f"shared {sentinel}"),),
        )
        forbidden = AssertionError("local lexical provider attempted external access")
        with (
            patch("builtins.open", side_effect=forbidden),
            patch("os.getenv", side_effect=forbidden),
            patch("socket.create_connection", side_effect=forbidden),
            patch("subprocess.run", side_effect=forbidden),
            patch("urllib.request.urlopen", side_effect=forbidden),
        ):
            response = self.runtime.handle_semantic_neighborhood_rank(_ProviderRequest(payload))

        self.assertEqual(len(response["neighbors"]), 1)
        self.assertNotIn(sentinel, json.dumps(response, sort_keys=True))

    def test_registration_pins_four_low_risk_contextless_providers_and_exact_contracts(
        self,
    ) -> None:
        registration = _RegistrationProbe()

        self.runtime.register(registration)

        self.assertEqual(
            registration.providers[:2],
            [
                {
                    "provider_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
                    "capability_name": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
                    "risk_class": "low",
                    "handler": self.runtime.handle_semantic_neighborhood_rank,
                },
                {
                    "provider_id": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID),
                    "capability_name": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CAPABILITY_NAME),
                    "risk_class": "low",
                    "handler": self.runtime.handle_semantic_record_neighborhood_rank,
                },
            ],
        )
        self.assertEqual(
            [
                {key: value for key, value in provider.items() if key != "handler"}
                for provider in registration.providers[2:]
            ],
            [
                {
                    "provider_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
                    "capability_name": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME,
                    "risk_class": "low",
                },
                {
                    "provider_id": (
                        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID
                    ),
                    "capability_name": (
                        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CAPABILITY_NAME
                    ),
                    "risk_class": "low",
                },
            ],
        )
        self.assertEqual(
            [provider["handler"].__self__._lane for provider in registration.providers[2:]],
            ["message", "record"],
        )
        self.assertEqual(
            registration.contracts,
            [
                {
                    "provider_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
                    "steward_plugin_id": (
                        SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID
                    ),
                    "contract_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_ID,
                    "contract_digest": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
                },
                {
                    "provider_id": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID),
                    "steward_plugin_id": (
                        SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID
                    ),
                    "contract_id": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_ID),
                    "contract_digest": (SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_CONTRACT_DIGEST),
                },
                {
                    "provider_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID,
                    "steward_plugin_id": (
                        SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID
                    ),
                    "contract_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
                    "contract_digest": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
                },
                {
                    "provider_id": (
                        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID
                    ),
                    "steward_plugin_id": (
                        SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID
                    ),
                    "contract_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
                    "contract_digest": (
                        SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST
                    ),
                },
            ],
        )

    def test_conformance_provider_is_not_a_product_plugin_source(self) -> None:
        product_catalog = CONFORMANCE_PLUGIN_SOURCE_ROOT.parents[2] / "plugins"
        manifest = json.loads(
            (LOCAL_LEXICAL_FIXTURE_DIRECTORY / "plugin.json").read_text(encoding="utf-8")
        )

        self.assertTrue(LOCAL_LEXICAL_RUNTIME_PATH.is_file())
        self.assertTrue(LOCAL_LEXICAL_RUNTIME_PATH.is_relative_to(CONFORMANCE_PLUGIN_SOURCE_ROOT))
        self.assertEqual(manifest["version"], "0.3.0")
        self.assertFalse((product_catalog / "spatial.local_lexical").exists())


if __name__ == "__main__":
    unittest.main()
