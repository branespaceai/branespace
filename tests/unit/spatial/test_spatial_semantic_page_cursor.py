from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any

from branespace.app.services.relevance.spatial_neighborhoods.pagination import (
    SpatialSemanticPageCursor,
    SpatialSemanticPageCursorError,
    SpatialSemanticPageCursorExpired,
    SpatialSemanticPageCursorInvalid,
    SpatialSemanticPageCursorStale,
    SpatialSemanticPageCursorStore,
    SpatialSemanticPageSnapshot,
    SpatialSemanticProviderCoordinate,
)

_DIGEST_A = "sha256:" + "a" * 64
_DIGEST_B = "sha256:" + "b" * 64
_DIGEST_C = "sha256:" + "c" * 64


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def _provider_coordinate(
    *,
    lane: str = "message",
    runtime_artifact_revision: str = _DIGEST_B,
) -> SpatialSemanticProviderCoordinate:
    return SpatialSemanticProviderCoordinate(
        provider_id="provider",
        provider_plugin_id="plugin",
        plugin_manifest_digest=_DIGEST_A,
        runtime_artifact_revision=runtime_artifact_revision,
        contract_id=(
            "spatial.semantic_neighborhood.rank.v2"
            if lane == "message"
            else "spatial.semantic_record_neighborhood.rank.v2"
        ),
        contract_digest=_DIGEST_C,
    )


def _snapshot(
    *,
    focus_session_id: str = "focus-a",
    lane: str = "message",
    page_size: int = 2,
    result_count: int = 5,
    candidate_snapshot_truncated: bool = False,
) -> SpatialSemanticPageSnapshot:
    return SpatialSemanticPageSnapshot(
        lane=lane,
        app_home=Path("/tmp/branespace-semantic-cursor-test"),
        focus_session_id=focus_session_id,
        focus_turn_id=None,
        conversation_watermark=7,
        candidate_watermark="11",
        provider_coordinate=_provider_coordinate(lane=lane),
        page_size=page_size,
        candidate_snapshot_truncated=candidate_snapshot_truncated,
        results=tuple({"rank": rank} for rank in range(1, result_count + 1)),
    )


def _resolve(
    store: SpatialSemanticPageCursorStore,
    token: str,
    snapshot: SpatialSemanticPageSnapshot,
    **overrides: Any,
) -> SpatialSemanticPageCursor:
    arguments: dict[str, Any] = {
        "caller_coordinate": "caller-a",
        "lane": snapshot.lane,
        "app_home": snapshot.app_home,
        "focus_session_id": snapshot.focus_session_id,
        "focus_turn_id": snapshot.focus_turn_id,
        "conversation_watermark": snapshot.conversation_watermark,
        "candidate_watermark": snapshot.candidate_watermark,
        "provider_coordinate": snapshot.provider_coordinate,
    }
    return store.resolve(token, **(arguments | overrides))


class SpatialSemanticPageCursorStoreTests(unittest.TestCase):
    def test_pages_are_exact_and_replay_is_idempotent(self) -> None:
        store = SpatialSemanticPageCursorStore(key=b"k" * 32)
        snapshot = _snapshot()
        token = store.retain(snapshot, caller_coordinate="caller-a")

        self.assertIsInstance(token, str)
        first = _resolve(store, token, snapshot)
        repeated = _resolve(store, token, snapshot)

        self.assertEqual(first, repeated)
        self.assertEqual(first.offset, 2)
        self.assertEqual(tuple(item["rank"] for item in first.page), (3, 4))
        next_token = store.next_cursor(first)
        self.assertEqual(next_token, store.next_cursor(first))
        self.assertIsInstance(next_token, str)

        last = _resolve(store, next_token, snapshot)
        self.assertEqual(last.offset, 4)
        self.assertEqual(tuple(item["rank"] for item in last.page), (5,))
        self.assertIsNone(store.next_cursor(last))

    def test_foreign_coordinates_fail_without_destroying_the_valid_cursor(self) -> None:
        store = SpatialSemanticPageCursorStore(key=b"k" * 32)
        snapshot = _snapshot()
        token = store.retain(snapshot, caller_coordinate="caller-a")
        self.assertIsInstance(token, str)

        mismatches = (
            {"caller_coordinate": "caller-b"},
            {
                "lane": "record",
                "provider_coordinate": _provider_coordinate(lane="record"),
            },
            {"app_home": Path("/tmp/other")},
            {"focus_session_id": "focus-b"},
            {"focus_turn_id": "turn-a"},
        )
        for mismatch in mismatches:
            with (
                self.subTest(mismatch=mismatch),
                self.assertRaises(SpatialSemanticPageCursorInvalid),
            ):
                _resolve(store, token, snapshot, **mismatch)
            self.assertEqual(_resolve(store, token, snapshot).offset, 2)

    def test_focus_candidate_and_provider_drift_invalidate_the_snapshot(self) -> None:
        mismatches = (
            {"conversation_watermark": 8},
            {"candidate_watermark": "12"},
            {"provider_coordinate": _provider_coordinate(runtime_artifact_revision=_DIGEST_C)},
        )
        for mismatch in mismatches:
            with self.subTest(mismatch=mismatch):
                store = SpatialSemanticPageCursorStore(key=b"k" * 32)
                snapshot = _snapshot()
                token = store.retain(snapshot, caller_coordinate="caller-a")
                self.assertIsInstance(token, str)

                with self.assertRaises(SpatialSemanticPageCursorStale):
                    _resolve(store, token, snapshot, **mismatch)
                with self.assertRaises(SpatialSemanticPageCursorExpired):
                    _resolve(store, token, snapshot)

    def test_tampered_malformed_and_non_ascii_tokens_fail_invalid(self) -> None:
        store = SpatialSemanticPageCursorStore(key=b"k" * 32)
        snapshot = _snapshot()
        token = store.retain(snapshot, caller_coordinate="caller-a")
        self.assertIsInstance(token, str)
        protocol, snapshot_id, offset, mac = token.split(".")
        invalid = (
            token[:-1] + ("0" if token[-1] != "0" else "1"),
            "\N{SNOWMAN}",
            f"\N{SNOWMAN}.{snapshot_id}.{offset}.{mac}",
            f"{protocol}.{snapshot_id}.{offset}.{mac[:-1]}\N{SNOWMAN}",
            "sp2.bad",
        )

        for candidate in invalid:
            with (
                self.subTest(candidate=candidate),
                self.assertRaises(SpatialSemanticPageCursorInvalid),
            ):
                _resolve(store, candidate, snapshot)

    def test_expiry_eviction_and_close_remove_reachability(self) -> None:
        clock = _Clock()
        store = SpatialSemanticPageCursorStore(
            capacity=1,
            ttl_seconds=5,
            clock=clock,
            key=b"k" * 32,
        )
        first_snapshot = _snapshot(focus_session_id="focus-a")
        first = store.retain(first_snapshot, caller_coordinate="caller-a")
        second_snapshot = _snapshot(focus_session_id="focus-b")
        second = store.retain(second_snapshot, caller_coordinate="caller-a")
        self.assertIsInstance(first, str)
        self.assertIsInstance(second, str)

        with self.assertRaises(SpatialSemanticPageCursorExpired):
            _resolve(store, first, first_snapshot)

        resolved = _resolve(store, second, second_snapshot)
        store.close(resolved)
        with self.assertRaises(SpatialSemanticPageCursorExpired):
            _resolve(store, second, second_snapshot)

        third_snapshot = _snapshot(focus_session_id="focus-c")
        third = store.retain(third_snapshot, caller_coordinate="caller-a")
        self.assertIsInstance(third, str)
        clock.now += 5
        with self.assertRaises(SpatialSemanticPageCursorExpired):
            _resolve(store, third, third_snapshot)

    def test_retained_results_are_bounded_and_deeply_frozen(self) -> None:
        mutable_result: dict[str, object] = {
            "rank": 3,
            "display": {"labels": ["before"]},
        }
        snapshot = replace(
            _snapshot(result_count=3),
            results=({"rank": 1}, {"rank": 2}, mutable_result),
        )
        store = SpatialSemanticPageCursorStore(key=b"k" * 32)
        token = store.retain(snapshot, caller_coordinate="caller-a")
        self.assertIsInstance(token, str)

        mutable_result["rank"] = 99
        display = mutable_result["display"]
        self.assertIsInstance(display, dict)
        display["labels"].append("after")  # type: ignore[union-attr]

        resolved = _resolve(store, token, snapshot)
        self.assertEqual(resolved.page[0]["rank"], 3)
        self.assertEqual(
            tuple(resolved.page[0]["display"]["labels"]),  # type: ignore[index]
            ("before",),
        )
        with self.assertRaises(TypeError):
            resolved.page[0]["rank"] = 4  # type: ignore[index]

        with self.assertRaises(ValueError):
            store.retain(
                _snapshot(result_count=257),
                caller_coordinate="caller-a",
            )

        truncated = _snapshot(candidate_snapshot_truncated=True)
        truncated_token = store.retain(truncated, caller_coordinate="caller-a")
        self.assertIsInstance(truncated_token, str)
        self.assertTrue(
            _resolve(store, truncated_token, truncated).snapshot.candidate_snapshot_truncated
        )

    def test_store_derives_progression_and_omits_exhausted_continuations(self) -> None:
        store = SpatialSemanticPageCursorStore(key=b"k" * 32)
        self.assertIsNone(
            store.retain(
                _snapshot(page_size=2, result_count=2),
                caller_coordinate="caller-a",
            )
        )

        snapshot = _snapshot()
        token = store.retain(snapshot, caller_coordinate="caller-a")
        self.assertIsInstance(token, str)
        resolved = _resolve(store, token, snapshot)
        forged = SpatialSemanticPageCursor(
            snapshot_id=resolved.snapshot_id,
            snapshot=resolved.snapshot,
            offset=1,
        )
        with self.assertRaises(SpatialSemanticPageCursorInvalid):
            store.next_cursor(forged)

    def test_configuration_and_contract_coordinates_are_bounded(self) -> None:
        for ttl in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(ttl=ttl), self.assertRaises(ValueError):
                SpatialSemanticPageCursorStore(ttl_seconds=ttl)

        bad_clock_store = SpatialSemanticPageCursorStore(
            clock=lambda: float("nan"),
            key=b"k" * 32,
        )
        with self.assertRaises(SpatialSemanticPageCursorError):
            bad_clock_store.retain(_snapshot(), caller_coordinate="caller-a")

        with self.assertRaises(ValueError):
            SpatialSemanticPageCursorStore(key=b"k" * 32).retain(
                replace(
                    _snapshot(),
                    provider_coordinate=replace(
                        _provider_coordinate(),
                        contract_id="spatial.semantic_record_neighborhood.rank.v2",
                    ),
                ),
                caller_coordinate="caller-a",
            )


if __name__ == "__main__":
    unittest.main()
