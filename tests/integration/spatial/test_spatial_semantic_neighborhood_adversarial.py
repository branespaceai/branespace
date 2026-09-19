from __future__ import annotations

import ast
import importlib.util
import inspect
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from threading import Event
from time import monotonic
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.server.features.spatial_semantic_neighborhoods import (
    AppSpatialSemanticNeighborhoodEndpoint,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.loading.dtos import ActivatedPluginManifestDigest
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
    inspect_capability_invocation_preflight,
)
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.relevance.spatial_neighborhoods import (
    SpatialSemanticNeighborhoodQuery,
    SpatialSemanticNeighborhoodService,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.data_layer.sqlite.database.manager import initialize_database
from branespace.data_layer.sqlite.relevance.spatial_neighborhoods import (
    SpatialSemanticCandidateRecord,
    SpatialSemanticCandidateSnapshot,
    SpatialSemanticCandidateStore,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.http_command_authority import (
    LocalHttpCommandAuthorityDecision,
)
from branespace.kernel.domain.spatial.semantic_neighborhood_rank import (
    MAX_SPATIAL_CANDIDATE_TEXT_BYTES,
    MAX_SPATIAL_CONTENT_OBJECT_BYTES,
    MAX_SPATIAL_FOCUS_TEXT_BYTES,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CONTRACT_STEWARD_PLUGIN_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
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
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text,
)
from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
    StatusState,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from branespace.surfaces.http.application.services import HttpServices
from tests.support.http.fakes import StaticStatusService
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT

LOCAL_LEXICAL_FIXTURE_DIRECTORY = CONFORMANCE_PLUGIN_SOURCE_ROOT / "spatial.local_lexical"
LOCAL_LEXICAL_RUNTIME_PATH = LOCAL_LEXICAL_FIXTURE_DIRECTORY / "local_lexical_provider.py"
CORE_PLUGIN_SOURCE_ROOT = Path(__file__).resolve().parents[3] / "plugins"
SPATIAL_QUERY_PATH = "/api/v1/spatial-semantic-neighborhoods/query"
AUTHORIZATION = {"Authorization": "Bearer spatial-test"}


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


class SpatialSemanticNeighborhoodProjectionAdversarialTests(unittest.TestCase):
    def test_candidate_store_excludes_self_archived_and_noncompleted_sessions(self) -> None:
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        try:
            _create_candidate_store_schema(connection)
            focus_session_id = _id(1)
            active_session_id = _id(2)
            archived_session_id = _id(3)
            _insert_session(connection, focus_session_id, archived=False, sequence=1)
            _insert_session(connection, active_session_id, archived=False, sequence=2)
            _insert_session(connection, archived_session_id, archived=True, sequence=3)
            _insert_candidate_turn(
                connection,
                session_id=focus_session_id,
                identity=10,
                state="completed",
            )
            _insert_candidate_turn(
                connection,
                session_id=active_session_id,
                identity=20,
                state="completed",
            )
            _insert_candidate_turn(
                connection,
                session_id=active_session_id,
                identity=30,
                state="failed",
            )
            _insert_candidate_turn(
                connection,
                session_id=archived_session_id,
                identity=40,
                state="completed",
            )

            snapshot = SpatialSemanticCandidateStore(connection).read_snapshot(
                focus_session_id=focus_session_id,
                focus_turn_id=None,
            )
        finally:
            connection.close()

        self.assertIsNotNone(snapshot)
        assert snapshot is not None
        self.assertEqual(
            tuple(record.session_id for record in snapshot.candidate_records),
            (active_session_id,),
        )
        self.assertEqual(snapshot.candidate_records[0].turn_id, _id(20))

    def test_host_orders_equal_scores_by_stable_canonical_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            later_session_id = _id(4)
            earlier_session_id = _id(3)
            later = _stored_record(
                app_home,
                identity=40,
                session_id=later_session_id,
                submitted_text="Shared graph semantics",
                output_text="Later answer",
            )
            earlier = _stored_record(
                app_home,
                identity=30,
                session_id=earlier_session_id,
                submitted_text="Shared graph semantics",
                output_text="Earlier answer",
            )
            response_relations = (
                (
                    focus_record.submitted_message_id,
                    later_session_id,
                    later.submitted_message_id,
                    500_000,
                ),
                (
                    focus_record.submitted_message_id,
                    earlier_session_id,
                    earlier.submitted_message_id,
                    500_000,
                ),
            )
            service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_returning(*response_relations),
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(later, earlier),
            )
            query = SpatialSemanticNeighborhoodQuery(
                focus_session_id=focus_session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            with patch.object(service, "_read_snapshot", return_value=snapshot):
                first = service.query(query)
                second = service.query(query)

        expected = (
            earlier.submitted_message_id,
            later.submitted_message_id,
        )
        self.assertEqual(
            tuple(edge.target_brane_id for edge in first.edges),
            expected,
        )
        self.assertEqual(first, second)

    def test_host_fails_closed_on_provider_forged_unknown_target(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="Shared graph semantics",
                output_text="Candidate answer",
            )
            service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_returning(
                    (
                        focus_record.submitted_message_id,
                        candidate.session_id,
                        _id(999),
                        1_000_000,
                    )
                ),
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )

            with patch.object(service, "_read_snapshot", return_value=snapshot):
                result = service.query(
                    SpatialSemanticNeighborhoodQuery(
                        focus_session_id=focus_session_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    )
                )

        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "provider_response_invalid")
        self.assertEqual(result.edges, ())
        self.assertTrue(all(node.is_focus for node in result.nodes))

    def test_host_fails_closed_on_missing_or_unexpected_provider_provenance(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="Shared graph semantics",
                output_text="Candidate answer",
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            relation = (
                focus_record.submitted_message_id,
                candidate.session_id,
                candidate.submitted_message_id,
                1_000_000,
            )

            for provider_plugin_id in (None, "ai.example.forged-spatial-provider"):
                with self.subTest(provider_plugin_id=provider_plugin_id):
                    service = _service_with_admitted_test_provider(
                        app_home=app_home,
                        plugin_source_roots=(),
                        provider_invoker=_provider_returning(
                            relation,
                            provider_plugin_id=provider_plugin_id,
                        ),
                    )
                    with patch.object(service, "_read_snapshot", return_value=snapshot):
                        result = service.query(
                            SpatialSemanticNeighborhoodQuery(
                                focus_session_id=focus_session_id,
                                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                            )
                        )

                    self.assertEqual(result.state, "unavailable")
                    self.assertEqual(result.reason_code, "provider_provenance_invalid")
                    self.assertEqual(
                        result.provider.provider_plugin_id,
                        "ai.branespace.spatial.local_lexical",
                    )
                    self.assertEqual(result.edges, ())
                    self.assertTrue(all(node.is_focus for node in result.nodes))

    def test_pre_provider_empty_records_the_exact_selected_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            initialize_database(app_home)
            source_roots = (CORE_PLUGIN_SOURCE_ROOT, CONFORMANCE_PLUGIN_SOURCE_ROOT)
            install_plugin(
                home=app_home,
                plugin_id="ai.branespace.spatial.local_lexical",
                plugin_source_roots=source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            enable_plugin(
                home=app_home,
                plugin_id="ai.branespace.spatial.local_lexical",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            activated = activate_plugin(
                home=app_home,
                plugin_id="ai.branespace.spatial.local_lexical",
                plugin_source_roots=source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertTrue(activated.activated, activated.failure_detail)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Focus",
                output_text="Focus answer",
            )
            invocations: list[object] = []

            def unexpected_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                invocations.append(kwargs)
                raise AssertionError("provider must not run for an empty bounded input")

            service = SpatialSemanticNeighborhoodService(
                app_home=app_home,
                plugin_source_roots=source_roots,
                provider_invoker=unexpected_provider,
            )
            query = SpatialSemanticNeighborhoodQuery(
                focus_session_id=focus_session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            no_focus = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(),
                candidate_records=(),
            )
            no_candidates = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(),
            )

            with patch.object(service, "_read_snapshot", return_value=no_focus):
                empty_focus = service.query(query)
            with patch.object(service, "_read_snapshot", return_value=no_candidates):
                empty_candidates = service.query(query)

        self.assertEqual(invocations, [])
        for result in (empty_focus, empty_candidates):
            with self.subTest(reason_code=result.reason_code):
                self.assertEqual(result.state, "empty")
                self.assertEqual(
                    result.provider.provider_plugin_id,
                    "ai.branespace.spatial.local_lexical",
                )

    def test_pre_provider_empty_fails_closed_without_an_active_provider(self) -> None:
        focus_session_id = _id(1)
        query = SpatialSemanticNeighborhoodQuery(
            focus_session_id=focus_session_id,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        )
        no_focus = SpatialSemanticCandidateSnapshot(
            focus_archived=False,
            focus_title="Focus",
            focus_records=(),
            candidate_records=(),
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            clean_home = root / "clean-home"
            inactive_home = root / "inactive-home"
            initialize_database(inactive_home)

            cases = (
                (
                    "clean home",
                    SpatialSemanticNeighborhoodService(
                        app_home=clean_home,
                        plugin_source_roots=(),
                    ),
                ),
                (
                    "source present but inactive",
                    SpatialSemanticNeighborhoodService(
                        app_home=inactive_home,
                        plugin_source_roots=(
                            CORE_PLUGIN_SOURCE_ROOT,
                            CONFORMANCE_PLUGIN_SOURCE_ROOT,
                        ),
                    ),
                ),
            )
            for case, service in cases:
                with (
                    self.subTest(case=case),
                    patch.object(
                        service,
                        "_read_snapshot",
                        return_value=no_focus,
                    ),
                ):
                    result = service.query(query)

                self.assertEqual(result.state, "unavailable")
                self.assertEqual(result.reason_code, "provider_unavailable")
                self.assertIsNone(result.provider.provider_plugin_id)
                self.assertEqual(result.edges, ())

    def test_early_empty_rejects_generic_route_without_exact_sidecar_artifact_binding(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            source_roots, runtime = _activated_local_lexical_runtime(app_home)
            provider_invocations: list[object] = []
            mismatched_revision = "sha256:" + ("0" * 64)
            malformed_runtimes = (
                (
                    "missing exact provider contract sidecar",
                    replace(runtime, provider_contract_sidecars=()),
                ),
                (
                    "activation artifact no longer matches the exact sidecar",
                    replace(
                        runtime,
                        activated_manifest_digests=tuple(
                            replace(
                                activation,
                                runtime_artifact_revision=mismatched_revision,
                            )
                            if activation.plugin_id
                            == SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID
                            else activation
                            for activation in runtime.activated_manifest_digests
                        ),
                    ),
                ),
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(),
                candidate_records=(),
            )

            def unexpected_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                provider_invocations.append(kwargs)
                raise AssertionError("an unsealed provider route must not be invoked")

            for case, malformed_runtime in malformed_runtimes:
                with self.subTest(case=case):
                    generic = inspect_capability_invocation_preflight(
                        home=app_home,
                        caller_plugin_id=(SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID),
                        capability_name=(SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME),
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                        provider_id=(SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID),
                        plugin_source_roots=source_roots,
                        runtime_loading_result=malformed_runtime,
                    )
                    self.assertEqual(generic.preflight_state, "ready")
                    self.assertTrue(generic.handler_ready)

                    service = SpatialSemanticNeighborhoodService(
                        app_home=app_home,
                        plugin_source_roots=source_roots,
                        runtime_loading_result=malformed_runtime,
                        provider_invoker=unexpected_provider,
                    )
                    with patch.object(service, "_read_snapshot", return_value=snapshot):
                        result = service.query(
                            SpatialSemanticNeighborhoodQuery(
                                focus_session_id=_id(1),
                                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                            )
                        )

                    self.assertEqual(result.state, "unavailable")
                    self.assertEqual(result.reason_code, "provider_unavailable")
                    self.assertEqual(
                        result.provider.provider_plugin_id,
                        SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
                    )
                    self.assertEqual(result.edges, ())

        self.assertEqual(provider_invocations, [])

    def test_mounted_runtime_generation_replacement_during_provider_call_fails_closed(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            source_roots, runtime = _activated_local_lexical_runtime(app_home)
            mounted = mount_plugin_runtime(
                home=app_home,
                loading_result=runtime,
                source_roots=source_roots,
            )
            replacement = replace(runtime)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="Shared graph semantics",
                output_text="Candidate answer",
            )
            relation = (
                focus_record.submitted_message_id,
                candidate.session_id,
                candidate.submitted_message_id,
                1_000_000,
            )
            successful_provider = _provider_returning(relation)
            provider_calls: list[object] = []

            def replacing_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                provider_calls.append(kwargs)
                published = mounted._publish_bounded_onboarding_expansion(
                    expected_loading_result=runtime,
                    candidate_loading_result=replacement,
                )
                self.assertTrue(published)
                return successful_provider(**kwargs)

            service = SpatialSemanticNeighborhoodService(
                app_home=app_home,
                plugin_source_roots=source_roots,
                runtime_loading_result=mounted,
                provider_invoker=replacing_provider,
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            with patch.object(service, "_read_snapshot", return_value=snapshot):
                result = service.query(
                    SpatialSemanticNeighborhoodQuery(
                        focus_session_id=focus_session_id,
                        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                    )
                )

        self.assertEqual(len(provider_calls), 1)
        self.assertIs(provider_calls[0]["runtime_loading_result"], runtime)
        self.assertEqual(result.state, "unavailable")
        self.assertEqual(result.reason_code, "provider_runtime_drifted")
        self.assertEqual(
            result.provider.provider_plugin_id,
            SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
        )
        self.assertEqual(result.edges, ())

    def test_out_of_process_disable_revokes_loaded_route_until_durable_readmission(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            source_roots, runtime = _activated_local_lexical_runtime(app_home)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="John von Neumann architecture",
                output_text="Stored-program semantics",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="von Neumann stored program",
                output_text="Related architecture",
            )
            relation = (
                focus_record.submitted_message_id,
                candidate.session_id,
                candidate.submitted_message_id,
                1_000_000,
            )
            provider_calls: list[object] = []
            successful_provider = _provider_returning(relation)

            def recording_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                provider_calls.append(kwargs)
                return successful_provider(**kwargs)

            service = SpatialSemanticNeighborhoodService(
                app_home=app_home,
                plugin_source_roots=source_roots,
                runtime_loading_result=runtime,
                provider_invoker=recording_provider,
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            query = SpatialSemanticNeighborhoodQuery(
                focus_session_id=focus_session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            with patch.object(service, "_read_snapshot", return_value=snapshot):
                admitted = service.query(query)
                disabled = _run_branespace_cli(
                    "plugins",
                    "disable",
                    "--home",
                    str(app_home),
                    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
                )
                revoked = service.query(query)
                enabled = _run_branespace_cli(
                    "plugins",
                    "enable",
                    "--home",
                    str(app_home),
                    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
                )
                reactivated = _run_branespace_cli(
                    "plugins",
                    "activate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(source_roots[0]),
                    "--plugin-source-root",
                    str(source_roots[1]),
                    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
                )
                readmitted = service.query(query)

        self.assertEqual(admitted.state, "ready")
        self.assertIn("Disabled plugin", disabled.stdout)
        self.assertEqual(revoked.state, "unavailable")
        self.assertEqual(revoked.reason_code, "provider_runtime_drifted")
        self.assertIn("Enabled plugin", enabled.stdout)
        self.assertIn("activated: yes", reactivated.stdout)
        self.assertEqual(readmitted.state, "ready")
        self.assertEqual(len(provider_calls), 2)

    def test_provider_deadline_is_bounded_and_late_result_is_not_published(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="Shared graph semantics",
                output_text="Candidate answer",
            )
            relation = (
                focus_record.submitted_message_id,
                candidate.session_id,
                candidate.submitted_message_id,
                1_000_000,
            )
            release = Event()
            provider_started = Event()
            provider_calls: list[object] = []
            successful_provider = _provider_returning(relation)

            def blocked_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                provider_calls.append(kwargs)
                provider_started.set()
                release.wait(5.0)
                return successful_provider(**kwargs)

            service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=blocked_provider,
                provider_deadline_seconds=0.02,
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            query = SpatialSemanticNeighborhoodQuery(
                focus_session_id=focus_session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )

            try:
                started_at = monotonic()
                with patch.object(service, "_read_snapshot", return_value=snapshot):
                    timed_out = service.query(query)
                    still_settling = service.query(query)
                elapsed = monotonic() - started_at
            finally:
                release.set()

        self.assertTrue(provider_started.is_set())
        self.assertLess(elapsed, 0.5)
        self.assertEqual(len(provider_calls), 1)
        self.assertEqual(timed_out.state, "unavailable")
        self.assertEqual(timed_out.reason_code, "provider_deadline_exceeded")
        self.assertEqual(timed_out.edges, ())
        self.assertEqual(still_settling.state, "unavailable")
        self.assertEqual(still_settling.reason_code, "provider_invocation_in_flight")
        self.assertEqual(still_settling.edges, ())

    def test_post_provider_snapshot_and_content_drift_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Shared graph semantics",
                output_text="Focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text="Shared graph semantics",
                output_text="Candidate answer",
            )
            relation = (
                focus_record.submitted_message_id,
                candidate.session_id,
                candidate.submitted_message_id,
                1_000_000,
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            archived = SpatialSemanticCandidateSnapshot(
                focus_archived=True,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            later_completion = _stored_record(
                app_home,
                identity=30,
                session_id=_id(3),
                submitted_text="A newly completed related turn",
                output_text="A newly completed answer",
            )
            completed = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate, later_completion),
            )
            query = SpatialSemanticNeighborhoodQuery(
                focus_session_id=focus_session_id,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
            archival_service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_returning(relation),
            )
            with patch.object(
                archival_service,
                "_read_snapshot",
                side_effect=(snapshot, snapshot, archived),
            ):
                archival_result = archival_service.query(query)

            completion_service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_returning(relation),
            )
            with patch.object(
                completion_service,
                "_read_snapshot",
                side_effect=(snapshot, snapshot, completed),
            ):
                completion_result = completion_service.query(query)

            content_id = candidate.submitted_content_object_id
            content_path = app_home / "objects" / "sha256" / content_id[:2] / content_id
            successful_provider = _provider_returning(relation)

            def corrupting_provider(**kwargs: object) -> CapabilityProviderInvocationResult:
                result = successful_provider(**kwargs)
                content_path.write_bytes(b"post-provider-content-drift")
                return result

            content_service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=corrupting_provider,
            )
            with patch.object(content_service, "_read_snapshot", return_value=snapshot):
                content_result = content_service.query(query)

        for result in (archival_result, completion_result, content_result):
            with self.subTest(result=result):
                self.assertEqual(result.state, "unavailable")
                self.assertEqual(result.reason_code, "canonical_input_drifted")
                self.assertEqual(
                    result.provider.provider_plugin_id,
                    "ai.branespace.spatial.local_lexical",
                )
                self.assertEqual(result.edges, ())
                self.assertTrue(all(node.is_focus for node in result.nodes))


class SpatialSemanticNeighborhoodHttpAdversarialTests(unittest.TestCase):
    def test_http_fails_closed_for_early_empty_with_inactive_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            initialize_database(app_home)
            endpoint = AppSpatialSemanticNeighborhoodEndpoint(
                app_home=app_home,
                plugin_source_roots=(
                    CORE_PLUGIN_SOURCE_ROOT,
                    CONFORMANCE_PLUGIN_SOURCE_ROOT,
                ),
            )
            no_focus = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(),
                candidate_records=(),
            )
            with patch.object(
                endpoint._service,
                "_read_snapshot",
                return_value=no_focus,
            ):
                response = _spatial_http_client(endpoint).post(
                    SPATIAL_QUERY_PATH,
                    headers=AUTHORIZATION,
                    json={"focus_session_id": _id(1), "max_neighbors": 4},
                )

        self.assertEqual(response.status_code, 503, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(
            response.json(),
            {"detail": "Spatial semantic-neighborhood provider is unavailable."},
        )
        self.assertNotIn("inactive", response.text.casefold())

    def test_http_omitted_focus_turn_ranks_the_bounded_conversation_after_thanks(
        self,
    ) -> None:
        runtime = _load_conformance_provider()
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            earlier_topic = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text="Borland compiler Windows programming",
                output_text="The requested source was created.",
            )
            terminal_social_turn = _stored_record(
                app_home,
                identity=20,
                session_id=focus_session_id,
                submitted_text="Thanks",
                output_text="You're welcome.",
            )
            related = _stored_record(
                app_home,
                identity=30,
                session_id=_id(2),
                submitted_text="Borland compiler Windows programming",
                output_text="Unrelated completion note.",
            )
            provider_payloads: list[object] = []
            service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_invoking_runtime(
                    runtime,
                    payloads=provider_payloads,
                ),
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(earlier_topic, terminal_social_turn),
                candidate_records=(related,),
            )
            endpoint = AppSpatialSemanticNeighborhoodEndpoint(
                app_home=app_home,
                plugin_source_roots=(),
            )
            endpoint._service = service

            with patch.object(service, "_read_snapshot", return_value=snapshot):
                response = _spatial_http_client(endpoint).post(
                    SPATIAL_QUERY_PATH,
                    headers=AUTHORIZATION,
                    json={"focus_session_id": focus_session_id, "max_neighbors": 24},
                )

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["state"], "ready")
        self.assertIsNone(body["focus_turn_id"])
        self.assertEqual(len(provider_payloads), 1)
        provider_payload = provider_payloads[0]
        self.assertIsInstance(provider_payload, Mapping)
        assert isinstance(provider_payload, Mapping)
        self.assertNotIn("focus_turn_id", provider_payload)
        self.assertEqual(
            {item["message_id"] for item in provider_payload["focus_items"]},
            {
                earlier_topic.submitted_message_id,
                earlier_topic.output_message_id,
                terminal_social_turn.submitted_message_id,
                terminal_social_turn.output_message_id,
            },
        )
        self.assertEqual(len(body["edges"]), 1)
        self.assertEqual(body["edges"][0]["source_brane_id"], earlier_topic.submitted_message_id)
        self.assertEqual(body["edges"][0]["target_brane_id"], related.submitted_message_id)

    def test_http_projection_is_no_store_bounded_and_contains_no_private_spatial_data(
        self,
    ) -> None:
        runtime = _load_conformance_provider()
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir)
            focus_session_id = _id(1)
            focus_raw_tail = "FOCUS_RAW_FULL_CORPUS_SENTINEL"
            candidate_raw_tail = "CANDIDATE_RAW_FULL_CORPUS_SENTINEL"
            focus_record = _stored_record(
                app_home,
                identity=10,
                session_id=focus_session_id,
                submitted_text=("shared semantic neighborhood " + "f" * 600 + focus_raw_tail),
                output_text="shared semantic neighborhood focus answer",
            )
            candidate = _stored_record(
                app_home,
                identity=20,
                session_id=_id(2),
                submitted_text=("shared semantic neighborhood " + "c" * 600 + candidate_raw_tail),
                output_text="shared semantic neighborhood candidate answer",
            )
            provider_payloads: list[object] = []
            service = _service_with_admitted_test_provider(
                app_home=app_home,
                plugin_source_roots=(),
                provider_invoker=_provider_invoking_runtime(
                    runtime,
                    payloads=provider_payloads,
                ),
            )
            snapshot = SpatialSemanticCandidateSnapshot(
                focus_archived=False,
                focus_title="Focus",
                focus_records=(focus_record,),
                candidate_records=(candidate,),
            )
            endpoint = AppSpatialSemanticNeighborhoodEndpoint(
                app_home=app_home,
                plugin_source_roots=(),
            )
            endpoint._service = service
            client = _spatial_http_client(endpoint)

            with patch.object(service, "_read_snapshot", return_value=snapshot):
                response = client.post(
                    SPATIAL_QUERY_PATH,
                    headers=AUTHORIZATION,
                    json={
                        "focus_session_id": focus_session_id,
                        "max_neighbors": 4,
                    },
                )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.headers["cache-control"], "no-store")
        body = response.json()
        self.assertEqual(
            set(body),
            {
                "schema_id",
                "state",
                "focus_session_id",
                "focus_turn_id",
                "source_watermark",
                "provider_id",
                "provider_plugin_id",
                "provider_capability_name",
                "truncated",
                "nodes",
                "edges",
            },
        )
        self.assertEqual(body["state"], "ready")
        self.assertEqual(body["focus_turn_id"], None)
        self.assertEqual(len(provider_payloads), 1)
        self.assertNotIn("focus_turn_id", provider_payloads[0])
        self.assertTrue(body["nodes"])
        self.assertTrue(body["edges"])
        self.assertTrue(
            all(
                set(node)
                == {
                    "brane_id",
                    "session_id",
                    "turn_id",
                    "role",
                    "title",
                    "summary",
                    "created_at",
                    "source_event_sequence",
                    "is_focus",
                }
                and len(node["summary"]) <= 280
                for node in body["nodes"]
            )
        )
        self.assertTrue(
            all(
                set(edge)
                == {
                    "source_brane_id",
                    "target_brane_id",
                    "kind",
                    "score",
                    "rank",
                }
                and type(edge["score"]) is float
                and 0.0 <= edge["score"] <= 1.0
                for edge in body["edges"]
            )
        )
        serialized = json.dumps(body, sort_keys=True)
        self.assertNotIn(focus_raw_tail, serialized)
        self.assertNotIn(candidate_raw_tail, serialized)
        forbidden_key_fragments = (
            "coordinate",
            "corpus",
            "credential",
            "diagnostic",
            "embedding",
            "lexical_feature",
            "model_prompt",
            "position",
            "private_id",
            "raw_text",
            "secret",
            "vector",
        )
        for key in _all_mapping_keys(body):
            self.assertFalse(
                any(fragment in key.casefold() for fragment in forbidden_key_fragments),
                key,
            )


class _ProviderRequest:
    def __init__(self, payload: object) -> None:
        self.payload = payload


class _AuthorityVerifier:
    def verify(
        self,
        *,
        authorization_header: str | None,
    ) -> LocalHttpCommandAuthorityDecision:
        allowed = authorization_header == AUTHORIZATION["Authorization"]
        return LocalHttpCommandAuthorityDecision(
            allowed=allowed,
            reason="allowed" if allowed else "denied",
            authority_scope="test:spatial" if allowed else None,
        )


class _RegistrationProbe:
    def __init__(self) -> None:
        self.providers: list[dict[str, object]] = []
        self.contracts: list[dict[str, object]] = []

    def provide_capability(self, **kwargs: object) -> None:
        self.providers.append(dict(kwargs))

    def declare_provider_contract(self, **kwargs: object) -> None:
        self.contracts.append(dict(kwargs))


def _load_conformance_provider():
    spec = importlib.util.spec_from_file_location(
        "branespace_conformance_local_lexical_provider",
        LOCAL_LEXICAL_RUNTIME_PATH,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("local lexical conformance provider is unavailable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _provider_item(
    message_identity: int,
    session_identity: int,
    text: str,
) -> dict[str, object]:
    return {
        "message_id": _id(message_identity),
        "session_id": _id(session_identity),
        "text": text,
    }


def _provider_payload(
    *,
    focus_items: tuple[dict[str, object], ...],
    candidate_items: tuple[dict[str, object], ...],
    max_neighbors: int = 24,
    focus_turn_id: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
        "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
        "focus_session_id": _id(900),
        "max_neighbors": max_neighbors,
        "focus_items": list(focus_items),
        "candidate_items": list(candidate_items),
    }
    if focus_turn_id is not None:
        payload["focus_turn_id"] = focus_turn_id
    return payload


def _provider_invoking_runtime(runtime, *, payloads: list[object]):
    def invoke(**kwargs: object) -> CapabilityProviderInvocationResult:
        payloads.append(kwargs["payload"])
        response = runtime.handle_semantic_neighborhood_rank(_ProviderRequest(kwargs["payload"]))
        return _provider_invocation_result(kwargs, response)

    return invoke


def _provider_invocation_result(
    kwargs: dict[str, object],
    response: object,
) -> CapabilityProviderInvocationResult:
    return CapabilityProviderInvocationResult(
        app_home=None,
        command_name="branespace spatial semantic-neighborhood query",
        command_origin=str(kwargs["command_origin"]),
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id=str(kwargs["caller_plugin_id"]),
        capability_name=str(kwargs["capability_name"]),
        requested_provider_id=str(kwargs["provider_id"]),
        invocation_state="succeeded",
        invocation_reason="provider handler returned a JSON object.",
        preparation=None,
        request_envelope=None,
        response_envelope=SimpleNamespace(
            provider_plugin_id="ai.branespace.spatial.local_lexical",
            data=response,
        ),
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
    )


def _spatial_http_client(endpoint: AppSpatialSemanticNeighborhoodEndpoint) -> TestClient:
    status = KernelStatus(
        checks=(StatusCheck(name="database", state=StatusState.PASS, detail="ok"),)
    )
    return TestClient(
        create_asgi_app(
            services=HttpServices(
                status_service=StaticStatusService(status),
                local_http_command_authority_verifier=_AuthorityVerifier(),
                spatial_semantic_neighborhood_endpoint=endpoint,
            )
        )
    )


def _all_mapping_keys(value: object) -> tuple[str, ...]:
    keys: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            keys.append(str(key))
            keys.extend(_all_mapping_keys(child))
    elif isinstance(value, list):
        for child in value:
            keys.extend(_all_mapping_keys(child))
    return tuple(keys)


def _request_payload(
    *,
    focus_session_id: str,
    focus_turn_id: str,
    focus_items: tuple[dict[str, object], ...],
    candidate_items: tuple[dict[str, object], ...] = (),
    max_neighbors: int = 12,
) -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_REQUEST_SCHEMA_ID,
        "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
        "focus_session_id": focus_session_id,
        "focus_turn_id": focus_turn_id,
        "max_neighbors": max_neighbors,
        "focus_items": list(focus_items),
        "candidate_items": list(candidate_items),
    }


def _response_payload(
    *relations: tuple[object, object, object, object],
) -> dict[str, object]:
    return {
        "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_RESPONSE_SCHEMA_ID,
        "schema_version": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_SCHEMA_VERSION,
        "neighbors": [
            {
                "source_message_id": source_id,
                "target_session_id": target_session_id,
                "target_message_id": target_id,
                "score_micros": score_micros,
            }
            for source_id, target_session_id, target_id, score_micros in relations
        ],
    }


def _item(
    identity: int,
    session_id: str,
    _turn_id: str,
    text: str,
) -> dict[str, object]:
    return {
        "message_id": _id(identity),
        "session_id": session_id,
        "text": text,
    }


def _provider_returning(
    *relations: tuple[object, object, object, object],
    provider_plugin_id: str | None = "ai.branespace.spatial.local_lexical",
):
    def invoke(**kwargs: object) -> CapabilityProviderInvocationResult:
        return CapabilityProviderInvocationResult(
            app_home=None,
            command_name="branespace spatial semantic-neighborhood query",
            command_origin=str(kwargs["command_origin"]),
            command_allowed=True,
            command_reason="command origin allowed.",
            caller_plugin_id=str(kwargs["caller_plugin_id"]),
            capability_name=str(kwargs["capability_name"]),
            requested_provider_id=str(kwargs["provider_id"]),
            invocation_state="succeeded",
            invocation_reason="provider handler returned a JSON object.",
            preparation=None,
            request_envelope=None,
            response_envelope=SimpleNamespace(
                provider_plugin_id=provider_plugin_id,
                data=_response_payload(*relations),
            ),
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
        )

    return invoke


def _activated_local_lexical_runtime(
    app_home: Path,
) -> tuple[tuple[Path, ...], PluginRuntimeLoadingResult]:
    source_roots = (CORE_PLUGIN_SOURCE_ROOT, CONFORMANCE_PLUGIN_SOURCE_ROOT)
    initialize_database(app_home)
    install_plugin(
        home=app_home,
        plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
        plugin_source_roots=source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    enable_plugin(
        home=app_home,
        plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    activated = activate_plugin(
        home=app_home,
        plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
        plugin_source_roots=source_roots,
        command_origin=LOCAL_CLI_COMMAND_ORIGIN,
    )
    if not activated.activated:
        raise AssertionError(activated.failure_detail)
    return source_roots, load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=source_roots,
    )


_ADMITTED_TEST_IDENTITY = ActivatedPluginManifestDigest(
    plugin_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID,
    manifest_digest="sha256:" + ("1" * 64),
    runtime_artifact_revision="sha256:" + ("2" * 64),
)
_ADMITTED_TEST_RUNTIME = replace(
    PluginRuntimeLoadingResult.empty(),
    activated_manifest_digests=(_ADMITTED_TEST_IDENTITY,),
)


def _admitted_test_provider_preflight(
    **kwargs: object,
) -> CapabilityInvocationPreflightInspectionResult:
    supplied_runtime = kwargs["runtime_loading_result"]
    runtime = _ADMITTED_TEST_RUNTIME if supplied_runtime is None else supplied_runtime
    if type(runtime) is not PluginRuntimeLoadingResult:
        raise AssertionError("test provider runtime snapshot is unavailable")
    return CapabilityInvocationPreflightInspectionResult(
        app_home=Path(str(kwargs["home"])),
        command_name="kernel.capability_invocations.invoke",
        command_origin=str(kwargs["command_origin"]),
        command_allowed=True,
        command_reason="command origin allowed.",
        caller_plugin_id="ai.branespace.spatial.local_lexical",
        capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
        requested_provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
        preflight_state="ready",
        preflight_reason="provider route is ready.",
        admission_state="ready",
        admission_reason="provider route is ready.",
        database_error=None,
        grant_read_error=None,
        runtime_lifecycle_error=None,
        runtime_activation_error=None,
        runtime_failed_import_count=0,
        runtime_failed_entrypoint_count=0,
        runtime_failed_provider_validation_count=0,
        source_error_count=0,
        source_conflict_count=0,
        route_state="routed",
        route_reason="exact provider selected.",
        provider_count=1,
        provider_omitted_count=0,
        selected_provider_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID,
        selected_provider_plugin_id="ai.branespace.spatial.local_lexical",
        selected_capability_name=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CAPABILITY_NAME,
        selected_risk_class="low",
        permission_allowed=True,
        permission_reason="capability risk does not require a grant.",
        caller_active=True,
        caller_declares_capability=True,
        providers=(),
        provider_handler_count=1,
        selected_provider_handler_registered=True,
        selected_provider_handler_accepts_context=False,
        handler_ready=True,
        runtime_loading_result=runtime,
    )


def _seal_admitted_test_provider_route(**kwargs: object) -> object:
    runtime = kwargs["runtime_snapshot"]
    if type(runtime) is not PluginRuntimeLoadingResult:
        raise AssertionError("test provider runtime route is unavailable")
    return runtime


def _revalidate_admitted_test_provider_route(**kwargs: object) -> None:
    if kwargs["seal"] is not kwargs["runtime_snapshot"]:
        raise AssertionError("test provider runtime route drifted")


def _inspect_admitted_test_provider_lifecycle(**kwargs: object) -> object:
    if kwargs["plugin_id"] != SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_CALLER_PLUGIN_ID:
        return None
    return _ADMITTED_TEST_IDENTITY


def _service_with_admitted_test_provider(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    provider_invoker: object,
    provider_deadline_seconds: float | None = None,
) -> SpatialSemanticNeighborhoodService:
    service_kwargs: dict[str, object] = {}
    if provider_deadline_seconds is not None:
        service_kwargs["provider_deadline_seconds"] = provider_deadline_seconds
    return SpatialSemanticNeighborhoodService(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        provider_invoker=provider_invoker,
        provider_preflight_inspector=_admitted_test_provider_preflight,
        provider_runtime_route_sealer=_seal_admitted_test_provider_route,
        provider_runtime_route_revalidator=_revalidate_admitted_test_provider_route,
        provider_durable_lifecycle_inspector=(_inspect_admitted_test_provider_lifecycle),
        **service_kwargs,
    )


def _run_branespace_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        (sys.executable, "-m", "branespace", *arguments),
        cwd=CORE_PLUGIN_SOURCE_ROOT.parent,
        check=False,
        capture_output=True,
        text=True,
        timeout=15.0,
    )
    if completed.returncode != 0:
        raise AssertionError(
            "out-of-process branespace command failed: "
            f"stdout={completed.stdout!r}, stderr={completed.stderr!r}"
        )
    return completed


def _stored_record(
    app_home: Path,
    *,
    identity: int,
    session_id: str,
    submitted_text: str,
    output_text: str,
) -> SpatialSemanticCandidateRecord:
    object_root = app_home / "objects"
    object_root.mkdir(parents=True, exist_ok=True)
    store = LocalObjectStore(root=object_root)
    submitted = store.put(message_content_bytes_from_text(submitted_text))
    output = store.put(message_content_bytes_from_text(output_text))
    return SpatialSemanticCandidateRecord(
        session_id=session_id,
        session_title=f"Session {identity}",
        session_updated_at="2026-08-24T12:00:00.000Z",
        turn_id=_id(identity),
        submitted_message_id=_id(identity + 1),
        submitted_content_object_id=submitted.object_id.value,
        output_message_id=_id(identity + 2),
        output_content_object_id=output.object_id.value,
        submitted_at="2026-08-24T12:00:00.000Z",
        output_at="2026-08-24T12:00:01.000Z",
        accepted_event_sequence=identity + 1,
        completed_event_sequence=identity + 2,
    )


def _create_candidate_store_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE branes (
            id TEXT PRIMARY KEY,
            brane_type TEXT NOT NULL
        );
        CREATE TABLE conversation_agent_sessions (
            conversation_id TEXT PRIMARY KEY,
            title_override TEXT,
            archived INTEGER NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE conversation_agent_turns (
            turn_id TEXT PRIMARY KEY,
            conversation_id TEXT NOT NULL,
            state TEXT NOT NULL,
            submitted_message_id TEXT NOT NULL,
            submitted_content_object_id TEXT NOT NULL,
            output_message_id TEXT,
            output_content_object_id TEXT,
            created_at TEXT NOT NULL,
            terminal_at TEXT,
            updated_at TEXT NOT NULL,
            accepted_event_sequence INTEGER NOT NULL,
            latest_event_sequence INTEGER NOT NULL
        );
        """
    )


def _insert_session(
    connection: sqlite3.Connection,
    session_id: str,
    *,
    archived: bool,
    sequence: int,
) -> None:
    connection.execute(
        "INSERT INTO branes (id, brane_type) VALUES (?, 'core.conversation')",
        (session_id,),
    )
    connection.execute(
        """
        INSERT INTO conversation_agent_sessions (
            conversation_id, title_override, archived, updated_at
        ) VALUES (?, ?, ?, ?)
        """,
        (
            session_id,
            f"Session {sequence}",
            int(archived),
            f"2026-08-24T12:00:{sequence:02d}.000Z",
        ),
    )


def _insert_candidate_turn(
    connection: sqlite3.Connection,
    *,
    session_id: str,
    identity: int,
    state: str,
) -> None:
    connection.execute(
        """
        INSERT INTO conversation_agent_turns (
            turn_id,
            conversation_id,
            state,
            submitted_message_id,
            submitted_content_object_id,
            output_message_id,
            output_content_object_id,
            created_at,
            terminal_at,
            updated_at,
            accepted_event_sequence,
            latest_event_sequence
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            _id(identity),
            session_id,
            state,
            _id(identity + 1),
            f"{identity:064x}",
            _id(identity + 2),
            f"{identity + 1:064x}",
            "2026-08-24T12:00:00.000Z",
            "2026-08-24T12:00:01.000Z",
            "2026-08-24T12:00:01.000Z",
            identity + 1,
            identity + 2,
        ),
    )


def _id(value: int) -> str:
    return str(uuid.UUID(int=value))


if __name__ == "__main__":
    unittest.main()
