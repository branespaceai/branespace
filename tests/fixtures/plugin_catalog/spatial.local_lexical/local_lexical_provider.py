"""Deterministic local lexical spatial-neighborhood ranking.

The provider performs no I/O and owns no durable state. It receives one bounded,
host-selected focus/candidate snapshot and returns only lexical neighbor pairs.
It is a first-run fallback, not an embedding model or a semantic-equivalence
claim.
"""

from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Mapping, Sequence

LOCAL_LEXICAL_PLUGIN_ID = "ai.branespace.spatial.local_lexical"
LOCAL_LEXICAL_PROVIDER_ID = "ai.branespace.spatial.local_lexical.default"
SEMANTIC_NEIGHBORHOOD_CAPABILITY_NAME = "spatial.semantic_neighborhood.rank"
SEMANTIC_NEIGHBORHOOD_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.spatial_semantics"
SEMANTIC_NEIGHBORHOOD_CONTRACT_ID = "spatial.semantic_neighborhood.rank.v1"
SEMANTIC_NEIGHBORHOOD_CONTRACT_DIGEST = (
    "sha256:6c19f983f53e37e8e3eccd887934496244e28afc905fded1b413d2e56a5f4056"
)
SEMANTIC_NEIGHBORHOOD_REQUEST_SCHEMA_ID = "spatial.semantic_neighborhood.rank.request.v1"
SEMANTIC_NEIGHBORHOOD_RESPONSE_SCHEMA_ID = "spatial.semantic_neighborhood.rank.response.v1"

_MAX_FOCUS_ITEMS = 16
_MAX_CANDIDATE_ITEMS = 256
_MAX_CANDIDATE_SESSIONS = 64
_MAX_NEIGHBORS = 24
_MAX_SCORE_MICROS = 1_000_000
_MAX_TEXT_BYTES = 32 * 1024
_MAX_FOCUS_TEXT_BYTES = 64 * 1024
_MAX_CANDIDATE_TEXT_BYTES = 512 * 1024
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


class LocalLexicalProviderError(RuntimeError):
    """Fixed, content-free provider failure."""


def handle_semantic_neighborhood_rank(request):
    """Return a fresh, globally bounded lexical neighborhood."""

    try:
        payload = object.__getattribute__(request, "payload")
        max_neighbors, focus_items, candidate_items = _validated_payload(payload)
        neighbors = _rank_neighbors(
            focus_items=focus_items,
            candidate_items=candidate_items,
            max_neighbors=max_neighbors,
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


def _validated_payload(
    payload: object,
) -> tuple[int, tuple[dict[str, object], ...], tuple[dict[str, object], ...]]:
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
    return max_neighbors, focus_items, candidate_items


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


def _canonical_uuid(value: object) -> str:
    if type(value) is not str or value != value.strip():
        raise LocalLexicalProviderError(_INVALID_REQUEST)
    try:
        parsed = uuid.UUID(value)
    except AttributeError, ValueError:
        raise LocalLexicalProviderError(_INVALID_REQUEST) from None
    if str(parsed) != value:
        raise LocalLexicalProviderError(_INVALID_REQUEST)
    return value


def _bounded_text(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or any(0xD800 <= ord(character) <= 0xDFFF for character in value)
        or len(value.encode("utf-8")) > _MAX_TEXT_BYTES
    ):
        raise LocalLexicalProviderError(_INVALID_REQUEST)
    return value


def _rank_neighbors(
    *,
    focus_items: tuple[dict[str, object], ...],
    candidate_items: tuple[dict[str, object], ...],
    max_neighbors: int,
) -> list[dict[str, object]]:
    focus_tokens = tuple(_lexical_tokens(str(item["text"])) for item in focus_items)
    candidate_tokens = tuple(_lexical_tokens(str(item["text"])) for item in candidate_items)
    scored: list[tuple[int, str, str, str, int]] = []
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
        ) in scored[:max_neighbors]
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
