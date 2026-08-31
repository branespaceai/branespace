"""Deterministic local lexical spatial-neighborhood ranking.

The frozen v1 providers remain one-shot. The additive v2 providers stream focus
through bounded process-local topic sketches and retain no durable state. Every
lane receives only host-selected candidates and returns lexical neighbor pairs.
This is a first-run fallback, not an embedding model or semantic-equivalence
claim.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
import unicodedata
import uuid
from collections import OrderedDict
from collections.abc import Callable, Mapping, Sequence

from branespace.plugin_api.contracts.spatial.semantic_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
    SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
    SpatialSemanticNeighborhoodRankV2Request,
    validate_rank_v2_response_payload,
)
from branespace.plugin_api.contracts.spatial.semantic_record_neighborhood_rank_v2 import (
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
    SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID,
    SpatialSemanticRecordNeighborhoodRankV2Request,
    validate_semantic_record_rank_v2_response_payload,
)

LOCAL_LEXICAL_PLUGIN_ID = "ai.branespace.spatial.local_lexical"
LOCAL_LEXICAL_PROVIDER_ID = "ai.branespace.spatial.local_lexical.default"
LOCAL_LEXICAL_RECORD_PROVIDER_ID = "ai.branespace.spatial.local_lexical.semantic_record"
LOCAL_LEXICAL_V2_PROVIDER_ID = "ai.branespace.spatial.local_lexical.neighborhood_v2"
LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID = "ai.branespace.spatial.local_lexical.semantic_record_v2"
SEMANTIC_NEIGHBORHOOD_CAPABILITY_NAME = "spatial.semantic_neighborhood.rank"
SEMANTIC_NEIGHBORHOOD_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.spatial_semantics"
SEMANTIC_NEIGHBORHOOD_CONTRACT_ID = "spatial.semantic_neighborhood.rank.v1"
SEMANTIC_NEIGHBORHOOD_CONTRACT_DIGEST = (
    "sha256:6c19f983f53e37e8e3eccd887934496244e28afc905fded1b413d2e56a5f4056"
)
SEMANTIC_NEIGHBORHOOD_REQUEST_SCHEMA_ID = "spatial.semantic_neighborhood.rank.request.v1"
SEMANTIC_NEIGHBORHOOD_RESPONSE_SCHEMA_ID = "spatial.semantic_neighborhood.rank.response.v1"
SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY_NAME = "spatial.semantic_record_neighborhood.rank"
SEMANTIC_RECORD_NEIGHBORHOOD_CONTRACT_ID = "spatial.semantic_record_neighborhood.rank.v1"
SEMANTIC_RECORD_NEIGHBORHOOD_CONTRACT_DIGEST = (
    "sha256:6e49fc0ef6f48dc2cefd28743c608392a83eb635366ffbcd9846519f169e3dee"
)
SEMANTIC_RECORD_NEIGHBORHOOD_REQUEST_SCHEMA_ID = (
    "spatial.semantic_record_neighborhood.rank.request.v1"
)
SEMANTIC_RECORD_NEIGHBORHOOD_RESPONSE_SCHEMA_ID = (
    "spatial.semantic_record_neighborhood.rank.response.v1"
)

_MAX_FOCUS_ITEMS = 16
_MAX_CANDIDATE_ITEMS = 256
_MAX_CANDIDATE_SESSIONS = 64
_MAX_NEIGHBORS = 24
_MAX_SCORE_MICROS = 1_000_000
_MAX_TEXT_BYTES = 32 * 1024
_MAX_FOCUS_TEXT_BYTES = 64 * 1024
_MAX_CANDIDATE_TEXT_BYTES = 512 * 1024
_MAX_RECORD_TEXT_BYTES = 2 * 1024
_MAX_V2_RESULTS = 256
_MAX_V2_SNAPSHOTS = 16
_MAX_V2_TOPIC_TOKENS = 4096
_V2_SNAPSHOT_TTL_SECONDS = 300.0
_STOPWORDS = frozenset(
    (
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "but",
        "by",
        "for",
        "from",
        "in",
        "is",
        "it",
        "of",
        "on",
        "or",
        "that",
        "the",
        "this",
        "to",
        "was",
        "were",
        "with",
    )
)
_V2_SOCIAL_NOISE = frozenset(
    (
        "awesome",
        "cheers",
        "done",
        "fine",
        "good",
        "great",
        "hello",
        "hi",
        "mate",
        "nice",
        "ok",
        "okay",
        "perfect",
        "please",
        "problem",
        "sure",
        "ta",
        "thank",
        "thanks",
        "welcome",
        "you",
        "your",
    )
)
_V2_EXCLUDED_TOKENS = _STOPWORDS | _V2_SOCIAL_NOISE
_REQUEST_ALLOWED_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "focus_session_id",
        "focus_turn_id",
        "max_neighbors",
        "focus_items",
        "candidate_items",
    )
)
_REQUEST_REQUIRED_FIELDS = _REQUEST_ALLOWED_FIELDS - {"focus_turn_id"}
_ITEM_FIELDS = frozenset(
    (
        "message_id",
        "session_id",
        "text",
    )
)
_INVALID_REQUEST = "invalid local lexical spatial-neighborhood request"
_INVALID_RECORD_REQUEST = "invalid local lexical semantic-record request"
_VERSIONED_IDENTIFIER = re.compile(r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*\.v(?:[1-9][0-9]*)$")
_RECORD_REQUEST_ALLOWED_FIELDS = frozenset(
    (
        "schema_id",
        "schema_version",
        "focus_session_id",
        "focus_turn_id",
        "max_neighbors",
        "focus_items",
        "record_items",
    )
)
_RECORD_REQUEST_REQUIRED_FIELDS = _RECORD_REQUEST_ALLOWED_FIELDS - {"focus_turn_id"}
_RECORD_FOCUS_ITEM_FIELDS = frozenset(("source_message_id", "text"))
_RECORD_ITEM_FIELDS = frozenset(("record_type_id", "record_id", "revision", "text"))


class LocalLexicalProviderError(RuntimeError):
    """Fixed, content-free provider failure."""


class _TokenEvidence:
    __slots__ = ("source_message_id", "source_weight", "token_key", "weight")

    def __init__(
        self,
        *,
        token_key: bytes,
        weight: int,
        source_message_id: str,
        source_weight: int,
    ) -> None:
        self.token_key = token_key
        self.weight = weight
        self.source_message_id = source_message_id
        self.source_weight = source_weight


class _FocusTopicSketch:
    """Bounded, text-free lexical evidence retained for one v2 query."""

    __slots__ = ("maximum_tokens", "maximum_weight", "retained_count", "slots")

    def __init__(self, *, maximum_tokens: int = _MAX_V2_TOPIC_TOKENS) -> None:
        if maximum_tokens < 1:
            raise ValueError("maximum_tokens must be positive")
        self.maximum_tokens = maximum_tokens
        self.slots: list[_TokenEvidence | None] = [None] * maximum_tokens
        self.retained_count = 0
        self.maximum_weight = 0

    def observe(self, *, source_message_id: str, text: str) -> None:
        message_tokens = _lexical_token_sequence(
            text,
            excluded=_V2_EXCLUDED_TOKENS,
        )
        if not message_tokens:
            return
        source_weight = max(1, _MAX_SCORE_MICROS // len(message_tokens))
        for token in message_tokens:
            token_key = _topic_token_key(token)
            first, second = _topic_slot_indices(token_key, count=self.maximum_tokens)
            choices = (first,) if first == second else (first, second)
            evidence = next(
                (
                    self.slots[index]
                    for index in choices
                    if self.slots[index] is not None and self.slots[index].token_key == token_key
                ),
                None,
            )
            if evidence is not None:
                evidence.weight = min(_MAX_SCORE_MICROS, evidence.weight + source_weight)
                self.maximum_weight = max(self.maximum_weight, evidence.weight)
                if source_weight > evidence.source_weight or (
                    source_weight == evidence.source_weight
                    and source_message_id < evidence.source_message_id
                ):
                    evidence.source_message_id = source_message_id
                    evidence.source_weight = source_weight
                continue

            empty = next((index for index in choices if self.slots[index] is None), None)
            if empty is not None:
                admitted = _TokenEvidence(
                    token_key=token_key,
                    weight=source_weight,
                    source_message_id=source_message_id,
                    source_weight=source_weight,
                )
                self.slots[empty] = admitted
                self.retained_count += 1
                self.maximum_weight = max(self.maximum_weight, admitted.weight)
                continue

            # Deterministic two-choice admission gives every token a fixed
            # two-slot work bound instead of scanning the retained sketch.
            evicted_index = min(
                choices,
                key=lambda index: (
                    self.slots[index].weight,
                    self.slots[index].token_key,
                    index,
                ),
            )
            evicted = self.slots[evicted_index]
            if source_weight < evicted.weight:
                continue
            admitted = _TokenEvidence(
                token_key=token_key,
                weight=source_weight,
                source_message_id=source_message_id,
                source_weight=source_weight,
            )
            self.slots[evicted_index] = admitted
            self.maximum_weight = max(self.maximum_weight, admitted.weight)

    def score(self, target_tokens: frozenset[str]) -> tuple[int, str]:
        if not target_tokens or self.retained_count == 0:
            return 0, ""
        matched: list[tuple[str, _TokenEvidence]] = []
        for token in target_tokens:
            token_key = _topic_token_key(token)
            first, second = _topic_slot_indices(token_key, count=self.maximum_tokens)
            for index in (first,) if first == second else (first, second):
                evidence = self.slots[index]
                if evidence is not None and evidence.token_key == token_key:
                    matched.append((token, evidence))
                    break
        if not matched:
            return 0, ""
        coverage = (len(matched) * _MAX_SCORE_MICROS) // len(target_tokens)
        best = (max(evidence.weight for _, evidence in matched) * _MAX_SCORE_MICROS) // (
            self.maximum_weight
        )
        mean = (sum(evidence.weight for _, evidence in matched) * _MAX_SCORE_MICROS) // (
            self.maximum_weight * len(target_tokens)
        )
        score = min(
            _MAX_SCORE_MICROS,
            ((5 * coverage) + (3 * best) + (2 * mean) + 5) // 10,
        )
        _, source = min(
            matched,
            key=lambda item: (
                -item[1].weight,
                -item[1].source_weight,
                item[1].source_message_id,
                item[0],
            ),
        )
        return score, source.source_message_id

    def release(self) -> None:
        self.slots.clear()
        self.retained_count = 0
        self.maximum_weight = 0


def _topic_token_key(token: str) -> bytes:
    return hashlib.blake2b(
        token.encode("utf-8"),
        digest_size=32,
        person=b"branespace-v2",
    ).digest()


def _topic_slot_indices(token_key: bytes, *, count: int) -> tuple[int, int]:
    first = int.from_bytes(token_key[:8], "big") % count
    second = int.from_bytes(token_key[8:16], "big") % count
    return first, second


class _V2Snapshot:
    __slots__ = (
        "focus_session_id",
        "generation",
        "last_append_ack",
        "last_touched",
        "provider_snapshot_id",
        "rank_fingerprint",
        "rank_neighbors",
        "ready",
        "sketch",
        "snapshot_id",
    )

    def __init__(
        self,
        *,
        snapshot_id: str,
        provider_snapshot_id: str,
        focus_session_id: str,
        generation: int,
        last_touched: float,
    ) -> None:
        self.snapshot_id = snapshot_id
        self.provider_snapshot_id = provider_snapshot_id
        self.focus_session_id = focus_session_id
        self.generation = generation
        self.last_touched = last_touched
        self.sketch = _FocusTopicSketch()
        self.last_append_ack: tuple[int, str, bool] | None = None
        self.ready = False
        self.rank_fingerprint: bytes | None = None
        self.rank_neighbors: tuple[dict[str, object], ...] | None = None


class _V2RankCandidate:
    __slots__ = (
        "diversity_group",
        "identity",
        "score_micros",
        "source_message_id",
        "target_fields",
        "tokens",
    )

    def __init__(
        self,
        *,
        identity: tuple[str, ...],
        diversity_group: str,
        tokens: frozenset[str],
        score_micros: int,
        source_message_id: str,
        target_fields: Mapping[str, object],
    ) -> None:
        self.identity = identity
        self.diversity_group = diversity_group
        self.tokens = tokens
        self.score_micros = score_micros
        self.source_message_id = source_message_id
        self.target_fields = target_fields


class _LocalLexicalV2SnapshotProvider:
    """One bounded v2 state machine that streams focus into a lossy topic sketch.

    Only the latest append acknowledgement is retained for immediate uncertain-
    response replay. Core owns canonical cross-batch enumeration and uniqueness;
    the provider never accumulates a focus-message list, raw text, or batch history;
    only bounded representative source identities remain in the topic sketch.
    """

    def __init__(
        self,
        *,
        lane: str,
        maximum_snapshots: int = _MAX_V2_SNAPSHOTS,
        ttl_seconds: float = _V2_SNAPSHOT_TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        provider_id_factory: Callable[[], str] | None = None,
    ) -> None:
        if lane not in {"message", "record"}:
            raise ValueError("unsupported local lexical v2 lane")
        if maximum_snapshots < 1 or ttl_seconds <= 0:
            raise ValueError("invalid local lexical v2 snapshot bounds")
        self._lane = lane
        self._maximum_snapshots = maximum_snapshots
        self._ttl_seconds = ttl_seconds
        self._clock = clock
        self._provider_id_factory = provider_id_factory or (
            lambda: f"local-lexical-v2:{uuid.uuid4()}"
        )
        self._snapshots: OrderedDict[str, _V2Snapshot] = OrderedDict()
        self._lock = threading.RLock()

    def handle(self, request):
        try:
            payload = object.__getattribute__(request, "payload")
            if self._lane == "message":
                validated = SpatialSemanticNeighborhoodRankV2Request.from_payload(payload).payload
            else:
                validated = SpatialSemanticRecordNeighborhoodRankV2Request.from_payload(
                    payload
                ).payload
            with self._lock:
                response = self._dispatch(validated)
            self._validate_response(response)
            return response
        except LocalLexicalProviderError:
            raise
        except Exception:
            raise LocalLexicalProviderError(self._error) from None

    @property
    def _error(self) -> str:
        return _INVALID_REQUEST if self._lane == "message" else _INVALID_RECORD_REQUEST

    @property
    def _response_schema_id(self) -> str:
        if self._lane == "message":
            return SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID
        return SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_RESPONSE_SCHEMA_ID

    def _validate_response(self, response: Mapping[str, object]) -> None:
        if self._lane == "message":
            validate_rank_v2_response_payload(response)
        else:
            validate_semantic_record_rank_v2_response_payload(response)

    def _dispatch(self, payload: Mapping[str, object]) -> dict[str, object]:
        now = self._clock()
        self._purge_expired(now)
        operation = str(payload["operation"])
        if operation == "open":
            return self._open(payload, now=now)
        snapshot = self._lookup(payload, now=now)
        if operation == "append_focus":
            return self._append_focus(snapshot, payload)
        if operation == "rank":
            return self._rank(snapshot, payload)
        return self._close(snapshot, payload)

    def _open(self, payload: Mapping[str, object], *, now: float) -> dict[str, object]:
        snapshot_id = str(payload["snapshot_id"])
        if snapshot_id in self._snapshots:
            raise LocalLexicalProviderError(self._error)
        while len(self._snapshots) >= self._maximum_snapshots:
            self._snapshots.popitem(last=False)
        provider_snapshot_id = self._provider_id_factory()
        if (
            type(provider_snapshot_id) is not str
            or not provider_snapshot_id
            or provider_snapshot_id != provider_snapshot_id.strip()
            or len(provider_snapshot_id.encode("utf-8")) > 255
            or "\x00" in provider_snapshot_id
        ):
            raise LocalLexicalProviderError(self._error)
        snapshot = _V2Snapshot(
            snapshot_id=snapshot_id,
            provider_snapshot_id=provider_snapshot_id,
            focus_session_id=str(payload["focus_session_id"]),
            generation=0,
            last_touched=now,
        )
        self._snapshots[snapshot_id] = snapshot
        return self._response(
            operation="open",
            snapshot=snapshot,
            snapshot_generation=0,
        )

    def _lookup(self, payload: Mapping[str, object], *, now: float) -> _V2Snapshot:
        snapshot_id = str(payload["snapshot_id"])
        snapshot = self._snapshots.get(snapshot_id)
        if snapshot is None:
            raise LocalLexicalProviderError(self._error)
        if payload["provider_snapshot_id"] != snapshot.provider_snapshot_id:
            del self._snapshots[snapshot_id]
            raise LocalLexicalProviderError(self._error)
        snapshot.last_touched = now
        self._snapshots.move_to_end(snapshot_id)
        return snapshot

    def _append_focus(
        self,
        snapshot: _V2Snapshot,
        payload: Mapping[str, object],
    ) -> dict[str, object]:
        ordinal = int(payload["ordinal"])
        batch_digest = str(payload["batch_digest"])
        final = bool(payload["final"])
        if ordinal <= snapshot.generation:
            if snapshot.last_append_ack != (ordinal, batch_digest, final):
                self._invalidate(snapshot)
                raise LocalLexicalProviderError(self._error)
            return self._response(
                operation="append_focus",
                snapshot=snapshot,
                snapshot_generation=ordinal,
                ordinal=ordinal,
                batch_digest=batch_digest,
                final=final,
            )
        if (
            snapshot.ready
            or payload["snapshot_generation"] != snapshot.generation
            or ordinal != snapshot.generation + 1
        ):
            self._invalidate(snapshot)
            raise LocalLexicalProviderError(self._error)

        focus_items = tuple(payload["focus_items"])
        source_key = "message_id" if self._lane == "message" else "source_message_id"
        source_ids = tuple(str(item[source_key]) for item in focus_items)
        for item, source_id in zip(focus_items, source_ids, strict=True):
            snapshot.sketch.observe(source_message_id=source_id, text=str(item["text"]))
        snapshot.generation = ordinal
        snapshot.last_append_ack = (ordinal, batch_digest, final)
        snapshot.ready = final
        return self._response(
            operation="append_focus",
            snapshot=snapshot,
            snapshot_generation=ordinal,
            ordinal=ordinal,
            batch_digest=batch_digest,
            final=final,
        )

    def _rank(
        self,
        snapshot: _V2Snapshot,
        payload: Mapping[str, object],
    ) -> dict[str, object]:
        if not snapshot.ready or payload["snapshot_generation"] != snapshot.generation:
            self._invalidate(snapshot)
            raise LocalLexicalProviderError(self._error)
        fingerprint = _private_payload_fingerprint(payload)
        if snapshot.rank_fingerprint is not None:
            if fingerprint != snapshot.rank_fingerprint or snapshot.rank_neighbors is None:
                self._invalidate(snapshot)
                raise LocalLexicalProviderError(self._error)
            neighbors = [dict(neighbor) for neighbor in snapshot.rank_neighbors]
        else:
            maximum = int(payload["max_results"])
            if not 1 <= maximum <= _MAX_V2_RESULTS:
                self._invalidate(snapshot)
                raise LocalLexicalProviderError(self._error)
            if self._lane == "message":
                neighbors = _rank_v2_message_candidates(
                    sketch=snapshot.sketch,
                    candidates=tuple(payload["candidate_items"]),
                    maximum=maximum,
                )
            else:
                neighbors = _rank_v2_record_candidates(
                    sketch=snapshot.sketch,
                    candidates=tuple(payload["record_items"]),
                    maximum=maximum,
                )
            snapshot.rank_fingerprint = fingerprint
            snapshot.rank_neighbors = tuple(dict(neighbor) for neighbor in neighbors)
        return self._response(
            operation="rank",
            snapshot=snapshot,
            snapshot_generation=snapshot.generation,
            complete=True,
            neighbors=neighbors,
        )

    def _close(
        self,
        snapshot: _V2Snapshot,
        payload: Mapping[str, object],
    ) -> dict[str, object]:
        if payload["snapshot_generation"] != snapshot.generation:
            self._invalidate(snapshot)
            raise LocalLexicalProviderError(self._error)
        response = self._response(
            operation="close",
            snapshot=snapshot,
            snapshot_generation=snapshot.generation,
            closed=True,
        )
        self._invalidate(snapshot)
        return response

    def _response(
        self,
        *,
        operation: str,
        snapshot: _V2Snapshot,
        snapshot_generation: int,
        **fields: object,
    ) -> dict[str, object]:
        return {
            "schema_id": self._response_schema_id,
            "schema_version": 2,
            "operation": operation,
            "snapshot_id": snapshot.snapshot_id,
            "provider_snapshot_id": snapshot.provider_snapshot_id,
            "snapshot_generation": snapshot_generation,
            **fields,
        }

    def _invalidate(self, snapshot: _V2Snapshot) -> None:
        self._snapshots.pop(snapshot.snapshot_id, None)
        snapshot.last_append_ack = None
        snapshot.sketch.release()
        snapshot.rank_neighbors = None
        snapshot.rank_fingerprint = None

    def _purge_expired(self, now: float) -> None:
        expired = tuple(
            snapshot
            for snapshot in self._snapshots.values()
            if now - snapshot.last_touched >= self._ttl_seconds
        )
        for snapshot in expired:
            self._invalidate(snapshot)


def _rank_v2_message_candidates(
    *,
    sketch: _FocusTopicSketch,
    candidates: tuple[Mapping[str, object], ...],
    maximum: int,
) -> list[dict[str, object]]:
    ranked_candidates: list[_V2RankCandidate] = []
    for candidate in candidates:
        tokens = _v2_lexical_tokens(str(candidate["text"]))
        score, source_message_id = sketch.score(tokens)
        if score == 0 or source_message_id == candidate["message_id"]:
            continue
        target_session_id = str(candidate["session_id"])
        target_message_id = str(candidate["message_id"])
        ranked_candidates.append(
            _V2RankCandidate(
                identity=(target_session_id, target_message_id),
                diversity_group=target_session_id,
                tokens=tokens,
                score_micros=score,
                source_message_id=source_message_id,
                target_fields={
                    "target_session_id": target_session_id,
                    "target_message_id": target_message_id,
                },
            )
        )
    return _diversified_neighbors(ranked_candidates, maximum=maximum)


def _rank_v2_record_candidates(
    *,
    sketch: _FocusTopicSketch,
    candidates: tuple[Mapping[str, object], ...],
    maximum: int,
) -> list[dict[str, object]]:
    ranked_candidates: list[_V2RankCandidate] = []
    for candidate in candidates:
        tokens = _v2_lexical_tokens(str(candidate["text"]))
        score, source_message_id = sketch.score(tokens)
        if score == 0:
            continue
        record_type_id = str(candidate["record_type_id"])
        record_id = str(candidate["record_id"])
        ranked_candidates.append(
            _V2RankCandidate(
                identity=(record_type_id, record_id),
                diversity_group=record_type_id,
                tokens=tokens,
                score_micros=score,
                source_message_id=source_message_id,
                target_fields={
                    "target_record_type_id": record_type_id,
                    "target_record_id": record_id,
                    "target_revision": int(candidate["revision"]),
                },
            )
        )
    return _diversified_neighbors(ranked_candidates, maximum=maximum)


def _diversified_neighbors(
    candidates: list[_V2RankCandidate],
    *,
    maximum: int,
) -> list[dict[str, object]]:
    remaining = list(candidates)
    penalties = {candidate.identity: 0 for candidate in remaining}
    selected: list[_V2RankCandidate] = []
    while remaining and len(selected) < maximum:
        candidate = min(
            remaining,
            key=lambda item: (
                -((4 * item.score_micros) - penalties[item.identity]),
                -item.score_micros,
                item.identity,
            ),
        )
        remaining.remove(candidate)
        selected.append(candidate)
        for other in remaining:
            similarity = _dice_score_micros(candidate.tokens, other.tokens)
            if candidate.diversity_group == other.diversity_group:
                similarity = max(similarity, _MAX_SCORE_MICROS // 4)
            penalties[other.identity] = max(penalties[other.identity], similarity)

    return [
        {
            "rank": rank,
            "source_message_id": candidate.source_message_id,
            **candidate.target_fields,
            "score_micros": candidate.score_micros,
        }
        for rank, candidate in enumerate(selected, start=1)
    ]


def _v2_lexical_tokens(text: str) -> frozenset[str]:
    return frozenset(
        _lexical_token_sequence(
            text,
            excluded=_V2_EXCLUDED_TOKENS,
        )
    )


def _private_payload_fingerprint(payload: Mapping[str, object]) -> bytes:
    digest = hashlib.sha256()
    _update_private_fingerprint(digest, payload)
    return digest.digest()


def _update_private_fingerprint(digest, value: object) -> None:
    if isinstance(value, Mapping):
        digest.update(b"{")
        for key in sorted(value):
            _update_private_fingerprint(digest, key)
            _update_private_fingerprint(digest, value[key])
        digest.update(b"}")
        return
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        digest.update(b"[")
        for item in value:
            _update_private_fingerprint(digest, item)
        digest.update(b"]")
        return
    if type(value) is str:
        encoded = value.encode("utf-8")
        digest.update(b"s")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
        return
    if type(value) is int:
        digest.update(b"i")
        digest.update(str(value).encode("ascii"))
        digest.update(b";")
        return
    if type(value) is bool:
        digest.update(b"t" if value else b"f")
        return
    if value is None:
        digest.update(b"n")
        return
    raise LocalLexicalProviderError(_INVALID_REQUEST)


def handle_semantic_neighborhood_rank(request):
    """Return a fresh, globally bounded lexical neighborhood."""

    try:
        payload = object.__getattribute__(request, "payload")
        max_neighbors, focus_items, candidate_items, aggregate_focus = _validated_payload(payload)
        neighbors = _rank_neighbors(
            focus_items=focus_items,
            candidate_items=candidate_items,
            max_neighbors=max_neighbors,
            aggregate_focus=aggregate_focus,
        )
        return {
            "schema_id": SEMANTIC_NEIGHBORHOOD_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "neighbors": neighbors,
        }
    except LocalLexicalProviderError:
        raise
    except Exception:
        raise LocalLexicalProviderError(_INVALID_REQUEST) from None


def handle_semantic_record_neighborhood_rank(request):
    """Return a fresh, globally bounded lexical domain-record neighborhood."""

    try:
        payload = object.__getattribute__(request, "payload")
        max_neighbors, focus_items, record_items, aggregate_focus = _validated_record_payload(
            payload
        )
        return {
            "schema_id": SEMANTIC_RECORD_NEIGHBORHOOD_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "neighbors": _rank_record_neighbors(
                focus_items=focus_items,
                record_items=record_items,
                max_neighbors=max_neighbors,
                aggregate_focus=aggregate_focus,
            ),
        }
    except LocalLexicalProviderError:
        raise
    except Exception:
        raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST) from None


def _validated_record_payload(
    payload: object,
) -> tuple[
    int,
    tuple[dict[str, object], ...],
    tuple[dict[str, object], ...],
    bool,
]:
    if not isinstance(payload, Mapping):
        raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
    fields = frozenset(payload)
    if not _RECORD_REQUEST_REQUIRED_FIELDS.issubset(fields) or not fields.issubset(
        _RECORD_REQUEST_ALLOWED_FIELDS
    ):
        raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
    if (
        payload["schema_id"] != SEMANTIC_RECORD_NEIGHBORHOOD_REQUEST_SCHEMA_ID
        or type(payload["schema_version"]) is not int
        or payload["schema_version"] != 1
    ):
        raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
    _canonical_uuid(payload["focus_session_id"], error=_INVALID_RECORD_REQUEST)
    if "focus_turn_id" in payload:
        _canonical_uuid(payload["focus_turn_id"], error=_INVALID_RECORD_REQUEST)
    max_neighbors = payload["max_neighbors"]
    if type(max_neighbors) is not int or not 1 <= max_neighbors <= _MAX_NEIGHBORS:
        raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
    focus_items = _validated_record_focus_items(payload["focus_items"])
    record_items = _validated_record_items(payload["record_items"])
    if not focus_items:
        raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
    return max_neighbors, focus_items, record_items, "focus_turn_id" not in payload


def _validated_record_focus_items(value: object) -> tuple[dict[str, object], ...]:
    sequence = _bounded_sequence(
        value,
        maximum_count=_MAX_FOCUS_ITEMS,
        error=_INVALID_RECORD_REQUEST,
    )
    total = 0
    seen: set[str] = set()
    items: list[dict[str, object]] = []
    for item in sequence:
        if not isinstance(item, Mapping) or frozenset(item) != _RECORD_FOCUS_ITEM_FIELDS:
            raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
        source_message_id = _canonical_uuid(
            item["source_message_id"],
            error=_INVALID_RECORD_REQUEST,
        )
        text = _bounded_text(
            item["text"],
            maximum_bytes=_MAX_TEXT_BYTES,
            error=_INVALID_RECORD_REQUEST,
        )
        if source_message_id in seen:
            raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
        seen.add(source_message_id)
        total += len(text.encode("utf-8"))
        if total > _MAX_FOCUS_TEXT_BYTES:
            raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
        items.append({"source_message_id": source_message_id, "text": text})
    return tuple(items)


def _validated_record_items(value: object) -> tuple[dict[str, object], ...]:
    sequence = _bounded_sequence(
        value,
        maximum_count=_MAX_CANDIDATE_ITEMS,
        error=_INVALID_RECORD_REQUEST,
    )
    total = 0
    seen: set[tuple[str, str]] = set()
    items: list[dict[str, object]] = []
    for item in sequence:
        if not isinstance(item, Mapping) or frozenset(item) != _RECORD_ITEM_FIELDS:
            raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
        record_type_id = _record_type_id(item["record_type_id"])
        record_id = _record_uuid(item["record_id"])
        revision = item["revision"]
        if type(revision) is not int or not 1 <= revision < (1 << 63):
            raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
        identity = (record_type_id, record_id)
        if identity in seen:
            raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
        seen.add(identity)
        text = _bounded_text(
            item["text"],
            maximum_bytes=_MAX_RECORD_TEXT_BYTES,
            error=_INVALID_RECORD_REQUEST,
        )
        total += len(text.encode("utf-8"))
        if total > _MAX_CANDIDATE_TEXT_BYTES:
            raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
        items.append(
            {
                "record_type_id": record_type_id,
                "record_id": record_id,
                "revision": revision,
                "text": text,
            }
        )
    return tuple(items)


def _bounded_sequence(
    value: object,
    *,
    maximum_count: int,
    error: str,
) -> Sequence[object]:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, str | bytes | bytearray)
        or len(value) > maximum_count
    ):
        raise LocalLexicalProviderError(error)
    return value


def _record_type_id(value: object) -> str:
    if (
        type(value) is not str
        or value != value.strip()
        or len(value.encode("utf-8", errors="strict")) > 255
        or _VERSIONED_IDENTIFIER.fullmatch(value) is None
    ):
        raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
    return value


def _record_uuid(value: object) -> str:
    record_id = _canonical_uuid(value, error=_INVALID_RECORD_REQUEST)
    if uuid.UUID(record_id).variant != uuid.RFC_4122:
        raise LocalLexicalProviderError(_INVALID_RECORD_REQUEST)
    return record_id


def _validated_payload(
    payload: object,
) -> tuple[
    int,
    tuple[dict[str, object], ...],
    tuple[dict[str, object], ...],
    bool,
]:
    if not isinstance(payload, Mapping):
        raise LocalLexicalProviderError(_INVALID_REQUEST)
    fields = frozenset(payload)
    if not _REQUEST_REQUIRED_FIELDS.issubset(fields) or not fields.issubset(
        _REQUEST_ALLOWED_FIELDS
    ):
        raise LocalLexicalProviderError(_INVALID_REQUEST)
    if (
        payload["schema_id"] != SEMANTIC_NEIGHBORHOOD_REQUEST_SCHEMA_ID
        or type(payload["schema_version"]) is not int
        or payload["schema_version"] != 1
    ):
        raise LocalLexicalProviderError(_INVALID_REQUEST)

    focus_session_id = _canonical_uuid(payload["focus_session_id"])
    if "focus_turn_id" in payload:
        _canonical_uuid(payload["focus_turn_id"])
    max_neighbors = payload["max_neighbors"]
    if type(max_neighbors) is not int or max_neighbors < 1 or max_neighbors > _MAX_NEIGHBORS:
        raise LocalLexicalProviderError(_INVALID_REQUEST)

    focus_items = _validated_items(
        payload["focus_items"],
        maximum_count=_MAX_FOCUS_ITEMS,
        maximum_text_bytes=_MAX_FOCUS_TEXT_BYTES,
    )
    candidate_items = _validated_items(
        payload["candidate_items"],
        maximum_count=_MAX_CANDIDATE_ITEMS,
        maximum_text_bytes=_MAX_CANDIDATE_TEXT_BYTES,
    )
    if not focus_items:
        raise LocalLexicalProviderError(_INVALID_REQUEST)
    if any(item["session_id"] != focus_session_id for item in focus_items):
        raise LocalLexicalProviderError(_INVALID_REQUEST)
    if any(item["session_id"] == focus_session_id for item in candidate_items):
        raise LocalLexicalProviderError(_INVALID_REQUEST)
    candidate_sessions = {str(item["session_id"]) for item in candidate_items}
    if len(candidate_sessions) > _MAX_CANDIDATE_SESSIONS:
        raise LocalLexicalProviderError(_INVALID_REQUEST)
    return max_neighbors, focus_items, candidate_items, "focus_turn_id" not in payload


def _validated_items(
    value: object,
    *,
    maximum_count: int,
    maximum_text_bytes: int,
) -> tuple[dict[str, object], ...]:
    if (
        not isinstance(value, Sequence)
        or isinstance(value, str | bytes | bytearray)
        or len(value) > maximum_count
    ):
        raise LocalLexicalProviderError(_INVALID_REQUEST)

    total_text_bytes = 0
    message_ids: set[str] = set()
    items: list[dict[str, object]] = []
    for item in value:
        if not isinstance(item, Mapping) or frozenset(item) != _ITEM_FIELDS:
            raise LocalLexicalProviderError(_INVALID_REQUEST)
        message_id = _canonical_uuid(item["message_id"])
        session_id = _canonical_uuid(item["session_id"])
        text = _bounded_text(item["text"])
        if message_id in message_ids:
            raise LocalLexicalProviderError(_INVALID_REQUEST)
        message_ids.add(message_id)
        total_text_bytes += len(text.encode("utf-8"))
        if total_text_bytes > maximum_text_bytes:
            raise LocalLexicalProviderError(_INVALID_REQUEST)
        items.append(
            {
                "message_id": message_id,
                "session_id": session_id,
                "text": text,
            }
        )
    return tuple(items)


def _canonical_uuid(value: object, *, error: str = _INVALID_REQUEST) -> str:
    if type(value) is not str or value != value.strip():
        raise LocalLexicalProviderError(error)
    try:
        parsed = uuid.UUID(value)
    except AttributeError, ValueError:
        raise LocalLexicalProviderError(error) from None
    if str(parsed) != value:
        raise LocalLexicalProviderError(error)
    return value


def _bounded_text(
    value: object,
    *,
    maximum_bytes: int = _MAX_TEXT_BYTES,
    error: str = _INVALID_REQUEST,
) -> str:
    if (
        type(value) is not str
        or not value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > maximum_bytes
    ):
        raise LocalLexicalProviderError(error)
    return value


def _rank_neighbors(
    *,
    focus_items: tuple[dict[str, object], ...],
    candidate_items: tuple[dict[str, object], ...],
    max_neighbors: int,
    aggregate_focus: bool,
) -> list[dict[str, object]]:
    focus_tokens = tuple(_lexical_tokens(str(item["text"])) for item in focus_items)
    candidate_tokens = tuple(_lexical_tokens(str(item["text"])) for item in candidate_items)
    scored: list[tuple[int, str, str, str, int]] = []
    if aggregate_focus:
        for target, target_tokens in zip(candidate_items, candidate_tokens, strict=True):
            score_micros, source_message_id = _aggregate_focus_score(
                focus_items=focus_items,
                focus_tokens=focus_tokens,
                target_tokens=target_tokens,
                source_identity="message_id",
            )
            if score_micros == 0:
                continue
            scored.append(
                (
                    -score_micros,
                    str(target["session_id"]),
                    str(target["message_id"]),
                    source_message_id,
                    score_micros,
                )
            )
        scored.sort()
        return _message_neighbors(scored[:max_neighbors])

    for source, source_tokens in zip(focus_items, focus_tokens, strict=True):
        if not source_tokens:
            continue
        for target, target_tokens in zip(candidate_items, candidate_tokens, strict=True):
            if source["message_id"] == target["message_id"]:
                continue
            overlap = len(source_tokens.intersection(target_tokens))
            if not overlap:
                continue
            denominator = len(source_tokens) + len(target_tokens)
            score_micros = min(
                _MAX_SCORE_MICROS,
                ((2 * overlap * _MAX_SCORE_MICROS) + (denominator // 2)) // denominator,
            )
            source_message_id = str(source["message_id"])
            target_message_id = str(target["message_id"])
            scored.append(
                (
                    -score_micros,
                    str(target["session_id"]),
                    target_message_id,
                    source_message_id,
                    score_micros,
                )
            )
    scored.sort()
    return _message_neighbors(scored[:max_neighbors])


def _message_neighbors(
    scored: list[tuple[int, str, str, str, int]],
) -> list[dict[str, object]]:
    return [
        {
            "source_message_id": source_message_id,
            "target_session_id": target_session_id,
            "target_message_id": target_message_id,
            "score_micros": score_micros,
        }
        for (
            _,
            target_session_id,
            target_message_id,
            source_message_id,
            score_micros,
        ) in scored
    ]


def _aggregate_focus_score(
    *,
    focus_items: tuple[dict[str, object], ...],
    focus_tokens: tuple[frozenset[str], ...],
    target_tokens: frozenset[str],
    source_identity: str,
) -> tuple[int, str]:
    """Score one target against the bounded conversation without flattening it.

    A union of every focus token makes a strong older topic progressively weaker
    as unrelated turns are added.  Instead, retain every message as an
    independent lexical observation.  The strongest match carries most of the
    score while the mean of the best three rewards topics that recur across the
    conversation.  A short social turn can therefore contribute, but cannot
    displace an older, materially stronger topic merely because it is newest.

    This is provider-owned ranking policy.  Core still owns the canonical,
    bounded focus and candidate snapshot, and the selected source identity is
    the message that supplied the strongest explanatory match.
    """

    scored_sources = sorted(
        (
            (
                -_dice_score_micros(source_tokens, target_tokens),
                str(source[source_identity]),
            )
            for source, source_tokens in zip(focus_items, focus_tokens, strict=True)
        )
    )
    if not scored_sources:
        return 0, ""
    best_score = -scored_sources[0][0]
    if best_score == 0:
        return 0, scored_sources[0][1]
    top_scores = tuple(-score for score, _ in scored_sources[:3])
    top_mean = (sum(top_scores) + (len(top_scores) // 2)) // len(top_scores)
    combined = ((7 * best_score) + (3 * top_mean) + 5) // 10
    return min(_MAX_SCORE_MICROS, combined), scored_sources[0][1]


def _dice_score_micros(
    source_tokens: frozenset[str],
    target_tokens: frozenset[str],
) -> int:
    overlap = len(source_tokens.intersection(target_tokens))
    if overlap == 0:
        return 0
    denominator = len(source_tokens) + len(target_tokens)
    return min(
        _MAX_SCORE_MICROS,
        ((2 * overlap * _MAX_SCORE_MICROS) + (denominator // 2)) // denominator,
    )


def _rank_record_neighbors(
    *,
    focus_items: tuple[dict[str, object], ...],
    record_items: tuple[dict[str, object], ...],
    max_neighbors: int,
    aggregate_focus: bool,
) -> list[dict[str, object]]:
    focus_tokens = tuple(_lexical_tokens(str(item["text"])) for item in focus_items)
    record_tokens = tuple(_lexical_tokens(str(item["text"])) for item in record_items)
    scored: list[tuple[int, str, str, str, int, int]] = []
    if aggregate_focus:
        for target, target_tokens in zip(record_items, record_tokens, strict=True):
            score_micros, source_message_id = _aggregate_focus_score(
                focus_items=focus_items,
                focus_tokens=focus_tokens,
                target_tokens=target_tokens,
                source_identity="source_message_id",
            )
            if score_micros == 0:
                continue
            scored.append(
                (
                    -score_micros,
                    str(target["record_type_id"]),
                    str(target["record_id"]),
                    source_message_id,
                    int(target["revision"]),
                    score_micros,
                )
            )
        scored.sort()
        return _record_neighbors(scored[:max_neighbors])

    for source, source_tokens in zip(focus_items, focus_tokens, strict=True):
        if not source_tokens:
            continue
        for target, target_tokens in zip(record_items, record_tokens, strict=True):
            overlap = len(source_tokens.intersection(target_tokens))
            if not overlap:
                continue
            denominator = len(source_tokens) + len(target_tokens)
            score_micros = min(
                _MAX_SCORE_MICROS,
                ((2 * overlap * _MAX_SCORE_MICROS) + (denominator // 2)) // denominator,
            )
            scored.append(
                (
                    -score_micros,
                    str(target["record_type_id"]),
                    str(target["record_id"]),
                    str(source["source_message_id"]),
                    int(target["revision"]),
                    score_micros,
                )
            )
    scored.sort()
    return _record_neighbors(scored[:max_neighbors])


def _record_neighbors(
    scored: list[tuple[int, str, str, str, int, int]],
) -> list[dict[str, object]]:
    return [
        {
            "source_message_id": source_message_id,
            "target_record_type_id": record_type_id,
            "target_record_id": record_id,
            "target_revision": revision,
            "score_micros": score_micros,
        }
        for (
            _,
            record_type_id,
            record_id,
            source_message_id,
            revision,
            score_micros,
        ) in scored
    ]


def _lexical_tokens(text: str) -> frozenset[str]:
    return frozenset(_lexical_token_sequence(text, excluded=_STOPWORDS))


def _lexical_token_sequence(text: str, *, excluded: frozenset[str]) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    seen: set[str] = set()
    tokens: list[str] = []
    current: list[str] = []
    for character in normalized:
        if character.isalnum():
            current.append(character)
            continue
        if current:
            token = "".join(current)
            if token not in excluded and token not in seen:
                seen.add(token)
                tokens.append(token)
            current.clear()
    if current:
        token = "".join(current)
        if token not in excluded and token not in seen:
            tokens.append(token)
    return tuple(tokens)


def register(context) -> None:
    message_v2 = _LocalLexicalV2SnapshotProvider(lane="message")
    record_v2 = _LocalLexicalV2SnapshotProvider(lane="record")
    context.provide_capability(
        provider_id=LOCAL_LEXICAL_PROVIDER_ID,
        capability_name=SEMANTIC_NEIGHBORHOOD_CAPABILITY_NAME,
        risk_class="low",
        handler=handle_semantic_neighborhood_rank,
    )
    context.declare_provider_contract(
        provider_id=LOCAL_LEXICAL_PROVIDER_ID,
        steward_plugin_id=SEMANTIC_NEIGHBORHOOD_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=SEMANTIC_NEIGHBORHOOD_CONTRACT_ID,
        contract_digest=SEMANTIC_NEIGHBORHOOD_CONTRACT_DIGEST,
    )
    context.provide_capability(
        provider_id=LOCAL_LEXICAL_RECORD_PROVIDER_ID,
        capability_name=SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY_NAME,
        risk_class="low",
        handler=handle_semantic_record_neighborhood_rank,
    )
    context.declare_provider_contract(
        provider_id=LOCAL_LEXICAL_RECORD_PROVIDER_ID,
        steward_plugin_id=SEMANTIC_NEIGHBORHOOD_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=SEMANTIC_RECORD_NEIGHBORHOOD_CONTRACT_ID,
        contract_digest=SEMANTIC_RECORD_NEIGHBORHOOD_CONTRACT_DIGEST,
    )
    context.provide_capability(
        provider_id=LOCAL_LEXICAL_V2_PROVIDER_ID,
        capability_name=SEMANTIC_NEIGHBORHOOD_CAPABILITY_NAME,
        risk_class="low",
        handler=message_v2.handle,
    )
    context.declare_provider_contract(
        provider_id=LOCAL_LEXICAL_V2_PROVIDER_ID,
        steward_plugin_id=SEMANTIC_NEIGHBORHOOD_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
        contract_digest=SPATIAL_SEMANTIC_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    )
    context.provide_capability(
        provider_id=LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID,
        capability_name=SEMANTIC_RECORD_NEIGHBORHOOD_CAPABILITY_NAME,
        risk_class="low",
        handler=record_v2.handle,
    )
    context.declare_provider_contract(
        provider_id=LOCAL_LEXICAL_RECORD_V2_PROVIDER_ID,
        steward_plugin_id=SEMANTIC_NEIGHBORHOOD_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_ID,
        contract_digest=SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_CONTRACT_DIGEST,
    )
