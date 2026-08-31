"""Deterministic local lexical spatial-neighborhood ranking.

The provider performs no I/O and owns no durable state. It receives one bounded,
host-selected focus/candidate snapshot and returns only lexical neighbor pairs.
It is a first-run fallback, not an embedding model or a semantic-equivalence
claim.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Mapping, Sequence

LOCAL_LEXICAL_PLUGIN_ID = "ai.branespace.spatial.local_lexical"
LOCAL_LEXICAL_PROVIDER_ID = "ai.branespace.spatial.local_lexical.default"
LOCAL_LEXICAL_RECORD_PROVIDER_ID = "ai.branespace.spatial.local_lexical.semantic_record"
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
    normalized = unicodedata.normalize("NFKC", text).casefold()
    tokens: set[str] = set()
    current: list[str] = []
    for character in normalized:
        if character.isalnum():
            current.append(character)
            continue
        if current:
            token = "".join(current)
            if token not in _STOPWORDS:
                tokens.add(token)
            current.clear()
    if current:
        token = "".join(current)
        if token not in _STOPWORDS:
            tokens.add(token)
    return frozenset(tokens)


def register(context) -> None:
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
