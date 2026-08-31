from __future__ import annotations

import importlib.util
import json
import sys
import unittest
import uuid
from pathlib import Path

from branespace.plugin_api.contracts.spatial.semantic_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    spatial_semantic_neighborhood_focus_batch_digest,
)
from branespace.plugin_api.contracts.spatial.semantic_record_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
    spatial_semantic_record_neighborhood_focus_batch_digest,
)


def _load_provider_module():
    runtime_path = Path(__file__).with_name("local_lexical_provider.py")
    spec = importlib.util.spec_from_file_location(
        "branespace_test_local_lexical_provider_v2",
        runtime_path,
    )
    if spec is None or spec.loader is None:
        raise AssertionError("fixture provider module could not be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


PROVIDER = _load_provider_module()


class _Request:
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload


def _uuid(label: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"branespace-test:{label}"))


def _open(
    provider,
    *,
    lane: str,
    snapshot_id: str,
    focus_session_id: str,
) -> dict[str, object]:
    schema_id = (
        SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID
        if lane == "message"
        else SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID
    )
    return provider.handle(
        _Request(
            {
                "schema_id": schema_id,
                "schema_version": 2,
                "operation": "open",
                "snapshot_id": snapshot_id,
                "focus_session_id": focus_session_id,
            }
        )
    )


def _append(
    provider,
    *,
    lane: str,
    snapshot_id: str,
    provider_snapshot_id: str,
    generation: int,
    focus_items: list[dict[str, object]],
    final: bool,
) -> tuple[dict[str, object], dict[str, object]]:
    ordinal = generation + 1
    if lane == "message":
        schema_id = SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID
        batch_digest = spatial_semantic_neighborhood_focus_batch_digest(
            snapshot_id=snapshot_id,
            snapshot_generation=generation,
            ordinal=ordinal,
            focus_items=focus_items,
            final=final,
        )
    else:
        schema_id = SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID
        batch_digest = spatial_semantic_record_neighborhood_focus_batch_digest(
            snapshot_id=snapshot_id,
            snapshot_generation=generation,
            ordinal=ordinal,
            focus_items=focus_items,
            final=final,
        )
    payload: dict[str, object] = {
        "schema_id": schema_id,
        "schema_version": 2,
        "operation": "append_focus",
        "snapshot_id": snapshot_id,
        "provider_snapshot_id": provider_snapshot_id,
        "snapshot_generation": generation,
        "ordinal": ordinal,
        "batch_digest": batch_digest,
        "focus_items": focus_items,
        "final": final,
    }
    return payload, provider.handle(_Request(payload))


class LocalLexicalV2ProviderTests(unittest.TestCase):
    def test_message_lane_accumulates_all_batches_and_downweights_acknowledgements(self) -> None:
        provider = PROVIDER._LocalLexicalV2SnapshotProvider(
            lane="message",
            provider_id_factory=lambda: "message-pin",
        )
        snapshot_id = _uuid("message-snapshot")
        focus_session_id = _uuid("focus-session")
        opened = _open(
            provider,
            lane="message",
            snapshot_id=snapshot_id,
            focus_session_id=focus_session_id,
        )
        pin = str(opened["provider_snapshot_id"])
        first_items = [
            {
                "message_id": _uuid("focus-cpp"),
                "session_id": focus_session_id,
                "text": "Build a Borland C++ application for Windows 98.",
            },
            {
                "message_id": _uuid("focus-astronomy"),
                "session_id": focus_session_id,
                "text": "The Kepler telescope recorded a planetary orbit observation.",
            },
        ]
        first_payload, first_response = _append(
            provider,
            lane="message",
            snapshot_id=snapshot_id,
            provider_snapshot_id=pin,
            generation=0,
            focus_items=first_items,
            final=False,
        )
        self.assertEqual(provider.handle(_Request(first_payload)), first_response)
        _, second_response = _append(
            provider,
            lane="message",
            snapshot_id=snapshot_id,
            provider_snapshot_id=pin,
            generation=1,
            focus_items=[
                {
                    "message_id": _uuid("focus-thanks"),
                    "session_id": focus_session_id,
                    "text": "Thanks mate, perfect.",
                }
            ],
            final=True,
        )
        rank = provider.handle(
            _Request(
                {
                    "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
                    "schema_version": 2,
                    "operation": "rank",
                    "snapshot_id": snapshot_id,
                    "provider_snapshot_id": pin,
                    "snapshot_generation": second_response["snapshot_generation"],
                    "max_results": 256,
                    "candidate_items": [
                        {
                            "message_id": _uuid("candidate-cpp"),
                            "session_id": _uuid("candidate-session-cpp"),
                            "text": "Legacy Borland C++ compiler notes for Windows 98.",
                        },
                        {
                            "message_id": _uuid("candidate-astronomy"),
                            "session_id": _uuid("candidate-session-astronomy"),
                            "text": "Kepler telescope planetary orbit observation notes.",
                        },
                        {
                            "message_id": _uuid("candidate-thanks"),
                            "session_id": _uuid("candidate-session-thanks"),
                            "text": "Thanks, you are welcome mate.",
                        },
                    ],
                }
            )
        )
        neighbors = rank["neighbors"]
        self.assertEqual([neighbor["rank"] for neighbor in neighbors], [1, 2])
        self.assertEqual(
            {neighbor["target_message_id"] for neighbor in neighbors},
            {_uuid("candidate-cpp"), _uuid("candidate-astronomy")},
        )
        self.assertEqual(
            {neighbor["source_message_id"] for neighbor in neighbors},
            {_uuid("focus-cpp"), _uuid("focus-astronomy")},
        )

    def test_record_lane_returns_diversified_contiguous_ranking(self) -> None:
        provider = PROVIDER._LocalLexicalV2SnapshotProvider(
            lane="record",
            provider_id_factory=lambda: "record-pin",
        )
        snapshot_id = _uuid("record-snapshot")
        focus_session_id = _uuid("record-focus-session")
        pin = str(
            _open(
                provider,
                lane="record",
                snapshot_id=snapshot_id,
                focus_session_id=focus_session_id,
            )["provider_snapshot_id"]
        )
        _, appended = _append(
            provider,
            lane="record",
            snapshot_id=snapshot_id,
            provider_snapshot_id=pin,
            generation=0,
            focus_items=[
                {
                    "source_message_id": _uuid("record-focus-astronomy"),
                    "text": "Kepler telescope planetary orbit astronomy observations.",
                },
                {
                    "source_message_id": _uuid("record-focus-cpp"),
                    "text": "Borland C++ application for Windows 98.",
                },
            ],
            final=True,
        )
        rank_payload = {
            "schema_id": SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
            "schema_version": 2,
            "operation": "rank",
            "snapshot_id": snapshot_id,
            "provider_snapshot_id": pin,
            "snapshot_generation": appended["snapshot_generation"],
            "max_results": 256,
            "record_items": [
                {
                    "record_type_id": "example.project.v1",
                    "record_id": _uuid("project-kepler"),
                    "revision": 3,
                    "text": "Kepler planetary orbit project",
                },
                {
                    "record_type_id": "example.document.v1",
                    "record_id": _uuid("document-kepler"),
                    "revision": 7,
                    "text": "Kepler telescope observation notes",
                },
                {
                    "record_type_id": "example.software.v1",
                    "record_id": _uuid("record-cpp"),
                    "revision": 1,
                    "text": "Borland C++ Windows 98",
                },
            ],
        }
        first = provider.handle(_Request(rank_payload))
        replay = provider.handle(_Request(rank_payload))
        self.assertEqual(replay, first)
        self.assertEqual(
            [neighbor["rank"] for neighbor in first["neighbors"]],
            list(range(1, len(first["neighbors"]) + 1)),
        )
        self.assertEqual(len(first["neighbors"]), 3)

    def test_message_lane_can_return_more_than_the_v1_twenty_four_result_ceiling(self) -> None:
        provider = PROVIDER._LocalLexicalV2SnapshotProvider(
            lane="message",
            provider_id_factory=lambda: "wide-pin",
        )
        snapshot_id = _uuid("wide-snapshot")
        focus_session_id = _uuid("wide-focus-session")
        pin = str(
            _open(
                provider,
                lane="message",
                snapshot_id=snapshot_id,
                focus_session_id=focus_session_id,
            )["provider_snapshot_id"]
        )
        _, appended = _append(
            provider,
            lane="message",
            snapshot_id=snapshot_id,
            provider_snapshot_id=pin,
            generation=0,
            focus_items=[
                {
                    "message_id": _uuid("wide-focus-message"),
                    "session_id": focus_session_id,
                    "text": "Compiler language build tools for legacy applications.",
                }
            ],
            final=True,
        )
        candidates = [
            {
                "message_id": _uuid(f"wide-candidate-{index}"),
                "session_id": _uuid(f"wide-candidate-session-{index // 2}"),
                "text": f"Compiler language build tool reference {index}",
            }
            for index in range(30)
        ]
        ranked = provider.handle(
            _Request(
                {
                    "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
                    "schema_version": 2,
                    "operation": "rank",
                    "snapshot_id": snapshot_id,
                    "provider_snapshot_id": pin,
                    "snapshot_generation": appended["snapshot_generation"],
                    "max_results": 256,
                    "candidate_items": candidates,
                }
            )
        )
        self.assertEqual(len(ranked["neighbors"]), 30)
        self.assertEqual(
            [neighbor["rank"] for neighbor in ranked["neighbors"]],
            list(range(1, 31)),
        )

    def test_divergent_append_replay_invalidates_snapshot(self) -> None:
        provider = PROVIDER._LocalLexicalV2SnapshotProvider(
            lane="message",
            provider_id_factory=lambda: "replay-pin",
        )
        snapshot_id = _uuid("replay-snapshot")
        focus_session_id = _uuid("replay-focus-session")
        pin = str(
            _open(
                provider,
                lane="message",
                snapshot_id=snapshot_id,
                focus_session_id=focus_session_id,
            )["provider_snapshot_id"]
        )
        original, _ = _append(
            provider,
            lane="message",
            snapshot_id=snapshot_id,
            provider_snapshot_id=pin,
            generation=0,
            focus_items=[
                {
                    "message_id": _uuid("replay-original"),
                    "session_id": focus_session_id,
                    "text": "Original semantic topic",
                }
            ],
            final=True,
        )
        divergent_items = [
            {
                "message_id": _uuid("replay-divergent"),
                "session_id": focus_session_id,
                "text": "Divergent semantic topic",
            }
        ]
        divergent = dict(original)
        divergent["focus_items"] = divergent_items
        divergent["batch_digest"] = spatial_semantic_neighborhood_focus_batch_digest(
            snapshot_id=snapshot_id,
            snapshot_generation=0,
            ordinal=1,
            focus_items=divergent_items,
            final=True,
        )
        with self.assertRaisesRegex(
            PROVIDER.LocalLexicalProviderError,
            "invalid local lexical spatial-neighborhood request",
        ):
            provider.handle(_Request(divergent))
        with self.assertRaises(PROVIDER.LocalLexicalProviderError):
            provider.handle(_Request(original))

    def test_only_latest_unadvanced_append_replay_is_idempotent(self) -> None:
        provider = PROVIDER._LocalLexicalV2SnapshotProvider(
            lane="message",
            provider_id_factory=lambda: "latest-replay-pin",
        )
        snapshot_id = _uuid("latest-replay-snapshot")
        focus_session_id = _uuid("latest-replay-focus-session")
        pin = str(
            _open(
                provider,
                lane="message",
                snapshot_id=snapshot_id,
                focus_session_id=focus_session_id,
            )["provider_snapshot_id"]
        )
        first_payload, _ = _append(
            provider,
            lane="message",
            snapshot_id=snapshot_id,
            provider_snapshot_id=pin,
            generation=0,
            focus_items=[
                {
                    "message_id": _uuid("latest-replay-first"),
                    "session_id": focus_session_id,
                    "text": "First compiler topic",
                }
            ],
            final=False,
        )
        second_payload, second_response = _append(
            provider,
            lane="message",
            snapshot_id=snapshot_id,
            provider_snapshot_id=pin,
            generation=1,
            focus_items=[
                {
                    "message_id": _uuid("latest-replay-second"),
                    "session_id": focus_session_id,
                    "text": "Second astronomy topic",
                }
            ],
            final=True,
        )
        self.assertEqual(provider.handle(_Request(second_payload)), second_response)
        with self.assertRaises(PROVIDER.LocalLexicalProviderError):
            provider.handle(_Request(first_payload))
        with self.assertRaises(PROVIDER.LocalLexicalProviderError):
            provider.handle(_Request(second_payload))

    def test_snapshot_capacity_and_ttl_are_fail_closed(self) -> None:
        now = [10.0]
        pins = iter(("pin-a", "pin-b"))
        provider = PROVIDER._LocalLexicalV2SnapshotProvider(
            lane="message",
            maximum_snapshots=1,
            ttl_seconds=5.0,
            clock=lambda: now[0],
            provider_id_factory=lambda: next(pins),
        )
        focus_session_id = _uuid("bounded-focus")
        snapshot_a = _uuid("bounded-a")
        pin_a = str(
            _open(
                provider,
                lane="message",
                snapshot_id=snapshot_a,
                focus_session_id=focus_session_id,
            )["provider_snapshot_id"]
        )
        snapshot_b = _uuid("bounded-b")
        pin_b = str(
            _open(
                provider,
                lane="message",
                snapshot_id=snapshot_b,
                focus_session_id=focus_session_id,
            )["provider_snapshot_id"]
        )
        with self.assertRaises(PROVIDER.LocalLexicalProviderError):
            _append(
                provider,
                lane="message",
                snapshot_id=snapshot_a,
                provider_snapshot_id=pin_a,
                generation=0,
                focus_items=[
                    {
                        "message_id": _uuid("bounded-message-a"),
                        "session_id": focus_session_id,
                        "text": "Evicted topic",
                    }
                ],
                final=True,
            )
        now[0] = 15.0
        with self.assertRaises(PROVIDER.LocalLexicalProviderError):
            _append(
                provider,
                lane="message",
                snapshot_id=snapshot_b,
                provider_snapshot_id=pin_b,
                generation=0,
                focus_items=[
                    {
                        "message_id": _uuid("bounded-message-b"),
                        "session_id": focus_session_id,
                        "text": "Expired topic",
                    }
                ],
                final=True,
            )

    def test_streamed_focus_has_no_batch_cutoff_or_growing_ack_history(self) -> None:
        provider = PROVIDER._LocalLexicalV2SnapshotProvider(
            lane="message",
            provider_id_factory=lambda: "stream-pin",
        )
        snapshot_id = _uuid("stream-snapshot")
        focus_session_id = _uuid("stream-focus-session")
        pin = str(
            _open(
                provider,
                lane="message",
                snapshot_id=snapshot_id,
                focus_session_id=focus_session_id,
            )["provider_snapshot_id"]
        )
        generation = 0
        for index in range(1_050):
            _, response = _append(
                provider,
                lane="message",
                snapshot_id=snapshot_id,
                provider_snapshot_id=pin,
                generation=generation,
                focus_items=[
                    {
                        "message_id": _uuid(f"stream-message-{index}"),
                        "session_id": focus_session_id,
                        "text": f"Persistent compiler topic number {index}",
                    }
                ],
                final=index == 1_049,
            )
            generation = int(response["snapshot_generation"])

        snapshot = provider._snapshots[snapshot_id]
        self.assertEqual(snapshot.generation, 1_050)
        self.assertEqual(snapshot.last_append_ack[0], 1_050)
        self.assertLessEqual(snapshot.sketch.retained_count, PROVIDER._MAX_V2_TOPIC_TOKENS)
        self.assertEqual(len(snapshot.sketch.slots), PROVIDER._MAX_V2_TOPIC_TOKENS)
        self.assertFalse(hasattr(snapshot, "batch_acks"))
        self.assertFalse(hasattr(snapshot, "focus_message_ids"))

    def test_legal_high_uniqueness_batch_uses_only_fixed_slot_probes(self) -> None:
        class _NoIterationSlots:
            def __init__(self, values) -> None:
                self._values = values

            def __len__(self) -> int:
                return len(self._values)

            def __getitem__(self, index: int):
                return self._values[index]

            def __setitem__(self, index: int, value) -> None:
                self._values[index] = value

            def __iter__(self):
                raise AssertionError("topic admission scanned the retained slot table")

        provider = PROVIDER._LocalLexicalV2SnapshotProvider(
            lane="message",
            provider_id_factory=lambda: "unique-pin",
        )
        snapshot_id = _uuid("unique-snapshot")
        focus_session_id = _uuid("unique-focus-session")
        pin = str(
            _open(
                provider,
                lane="message",
                snapshot_id=snapshot_id,
                focus_session_id=focus_session_id,
            )["provider_snapshot_id"]
        )
        unique_tokens = tuple(f"u{index:08x}" for index in range(6_000))
        first_text = "astronomy " + " ".join(unique_tokens[:3_000])
        second_text = "astronomy " + " ".join(unique_tokens[3_000:])
        self.assertLessEqual(len(first_text.encode("utf-8")), 32 * 1024)
        self.assertLessEqual(len(second_text.encode("utf-8")), 32 * 1024)
        self.assertLessEqual(
            len(first_text.encode("utf-8")) + len(second_text.encode("utf-8")),
            64 * 1024,
        )
        snapshot = provider._snapshots[snapshot_id]
        snapshot.sketch.slots = _NoIterationSlots(snapshot.sketch.slots)
        _, appended = _append(
            provider,
            lane="message",
            snapshot_id=snapshot_id,
            provider_snapshot_id=pin,
            generation=0,
            focus_items=[
                {
                    "message_id": _uuid("unique-focus-a"),
                    "session_id": focus_session_id,
                    "text": first_text,
                },
                {
                    "message_id": _uuid("unique-focus-b"),
                    "session_id": focus_session_id,
                    "text": second_text,
                },
            ],
            final=True,
        )
        self.assertEqual(appended["snapshot_generation"], 1)
        self.assertLessEqual(snapshot.sketch.retained_count, PROVIDER._MAX_V2_TOPIC_TOKENS)
        self.assertEqual(len(snapshot.sketch.slots), PROVIDER._MAX_V2_TOPIC_TOKENS)
        retained = tuple(
            snapshot.sketch.slots[index]
            for index in range(len(snapshot.sketch.slots))
            if snapshot.sketch.slots[index] is not None
        )
        self.assertEqual(len(retained), snapshot.sketch.retained_count)
        self.assertTrue(all(len(evidence.token_key) == 32 for evidence in retained))
        self.assertTrue(all(not hasattr(evidence, "token") for evidence in retained))
        ranked = provider.handle(
            _Request(
                {
                    "schema_id": SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_REQUEST_SCHEMA_ID,
                    "schema_version": 2,
                    "operation": "rank",
                    "snapshot_id": snapshot_id,
                    "provider_snapshot_id": pin,
                    "snapshot_generation": 1,
                    "max_results": 1,
                    "candidate_items": [
                        {
                            "message_id": _uuid("unique-candidate"),
                            "session_id": _uuid("unique-candidate-session"),
                            "text": "astronomy observation",
                        }
                    ],
                }
            )
        )
        self.assertEqual(len(ranked["neighbors"]), 1)

    def test_registration_and_manifest_keep_v1_and_add_exact_v2_contracts(self) -> None:
        class _Context:
            def __init__(self) -> None:
                self.providers: list[tuple[str, str, object]] = []
                self.contracts: list[tuple[str, str, str]] = []

            def provide_capability(
                self,
                *,
                provider_id: str,
                capability_name: str,
                risk_class: str,
                handler,
            ) -> None:
                self.assert_low(risk_class)
                self.providers.append((provider_id, capability_name, handler))

            def declare_provider_contract(
                self,
                *,
                provider_id: str,
                steward_plugin_id: str,
                contract_id: str,
                contract_digest: str,
            ) -> None:
                if steward_plugin_id != "ai.branespace.core.spatial_semantics":
                    raise AssertionError("unexpected contract steward")
                self.contracts.append((provider_id, contract_id, contract_digest))

            @staticmethod
            def assert_low(value: str) -> None:
                if value != "low":
                    raise AssertionError("unexpected risk class")

        context = _Context()
        PROVIDER.register(context)
        self.assertEqual(
            {provider_id for provider_id, _, _ in context.providers},
            {
                PROVIDER.LOCAL_LEXICAL_PROVIDER_ID,
                PROVIDER.LOCAL_LEXICAL_RECORD_PROVIDER_ID,
                PROVIDER.LOCAL_LEXICAL_V2_PROVIDER_ID,
                PROVIDER.LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID,
            },
        )
        self.assertEqual(
            {contract_id for _, contract_id, _ in context.contracts},
            {
                "spatial.semantic_neighborhood.rank.v1",
                "spatial.semantic_neighborhood.rank.v2",
                "spatial.semantic_record_neighborhood.rank.v1",
                "spatial.semantic_record_neighborhood.rank.v2",
            },
        )

        manifest = json.loads(Path(__file__).with_name("plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], "0.3.0")
        provided_contracts = {
            reference["contract_id"]
            for capability in manifest["capabilities"]["provides"]
            for reference in capability["contract_references"]
        }
        accepted_contracts = {
            reference["contract_id"]
            for capability in manifest["capabilities"]["contract_requirements"]
            for reference in capability["accepts"]
        }
        self.assertEqual(provided_contracts, accepted_contracts)
        self.assertEqual(
            provided_contracts,
            {
                "spatial.semantic_neighborhood.rank.v1",
                "spatial.semantic_neighborhood.rank.v2",
                "spatial.semantic_record_neighborhood.rank.v1",
                "spatial.semantic_record_neighborhood.rank.v2",
            },
        )
        provided_coordinates = {
            reference["contract_id"]: reference["contract_digest"]
            for capability in manifest["capabilities"]["provides"]
            for reference in capability["contract_references"]
        }
        self.assertEqual(
            provided_coordinates["spatial.semantic_neighborhood.rank.v2"],
            PROVIDER.SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
        )
        self.assertEqual(
            provided_coordinates["spatial.semantic_record_neighborhood.rank.v2"],
            PROVIDER.SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
        )


if __name__ == "__main__":
    unittest.main()
