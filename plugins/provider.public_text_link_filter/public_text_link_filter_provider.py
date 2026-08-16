"""Deterministic no-effect lexical HTTP(S) span replacement.

This provider is not a sanitizer and makes no semantic safety, detection,
redaction-completeness, or confidentiality guarantee. It replaces only the
closed lexical spans described by ``PUBLIC_TEXT_LINK_FILTER_URL_SPAN_GRAMMAR``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence

PUBLIC_TEXT_LINK_FILTER_PLUGIN_ID = "ai.branespace.provider.public_text_link_filter"
PUBLIC_TEXT_LINK_FILTER_PROVIDER_ID = "ai.branespace.provider.public_text_link_filter.default"
PUBLIC_TEXT_LINK_FILTER_CAPABILITY_NAME = "agent.run.sequential.response.transform"
PUBLIC_TEXT_LINK_FILTER_CONTRACT_STEWARD_PLUGIN_ID = "ai.branespace.core.agent_runtime"
PUBLIC_TEXT_LINK_FILTER_CONTRACT_ID = "agent.run.sequential.response.transform.public_text.v1"
PUBLIC_TEXT_LINK_FILTER_CONTRACT_DIGEST = (
    "sha256:7ed9728c3260937476d825bd7b03d7756ca33e2e44fd264272e4039a1c0f716b"
)
PUBLIC_TEXT_LINK_FILTER_URL_SPAN_GRAMMAR = (
    "ASCII-case-insensitive http:// or https:// followed by the maximal non-empty "
    "run excluding Unicode whitespace and <, >, double quote, or single quote"
)
PUBLIC_TEXT_LINK_FILTER_REPLACEMENT = "[link removed]"
PUBLIC_TEXT_LINK_FILTER_PROVIDES_SEMANTIC_SAFETY_GUARANTEE = False

_PUBLIC_TEXT_MAX_BLOCKS = 4_096
_PUBLIC_TEXT_MAX_CANONICAL_BYTES = 1_048_576
_PUBLIC_TEXT_FIELDS = frozenset(("schema_version", "blocks"))
_PUBLIC_TEXT_BLOCK_FIELDS = frozenset(("type", "text"))
_HTTP_URL_SPAN = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE | re.ASCII)
_INVALID_REQUEST = "invalid public text link-filter request"


class PublicTextLinkFilterProviderError(RuntimeError):
    """Fixed, content-free provider failure."""


def handle_public_text_link_filter(request):
    """Return one fresh exact public-text generation without mutating the input."""

    try:
        payload = object.__getattribute__(request, "payload")
        texts = _validated_texts(payload)
        response = {
            "schema_version": 1,
            "blocks": [
                {
                    "type": "text",
                    "text": _HTTP_URL_SPAN.sub(
                        PUBLIC_TEXT_LINK_FILTER_REPLACEMENT,
                        text,
                    ),
                }
                for text in texts
            ],
        }
        _require_canonical_size(response)
        return response
    except PublicTextLinkFilterProviderError:
        raise
    except Exception:
        raise PublicTextLinkFilterProviderError(_INVALID_REQUEST) from None


def _validated_texts(payload) -> tuple[str, ...]:
    if not isinstance(payload, Mapping) or frozenset(payload) != _PUBLIC_TEXT_FIELDS:
        raise PublicTextLinkFilterProviderError(_INVALID_REQUEST)
    schema_version = payload["schema_version"]
    blocks = payload["blocks"]
    if (
        type(schema_version) is not int
        or schema_version != 1
        or not isinstance(blocks, Sequence)
        or isinstance(blocks, str | bytes | bytearray)
    ):
        raise PublicTextLinkFilterProviderError(_INVALID_REQUEST)
    if len(blocks) > _PUBLIC_TEXT_MAX_BLOCKS:
        raise PublicTextLinkFilterProviderError(_INVALID_REQUEST)

    texts: list[str] = []
    for block in blocks:
        if (
            not isinstance(block, Mapping)
            or frozenset(block) != _PUBLIC_TEXT_BLOCK_FIELDS
            or type(block["type"]) is not str
            or block["type"] != "text"
            or type(block["text"]) is not str
            or not block["text"]
            or any(0xD800 <= ord(character) <= 0xDFFF for character in block["text"])
        ):
            raise PublicTextLinkFilterProviderError(_INVALID_REQUEST)
        texts.append(block["text"])

    _require_canonical_size(
        {
            "schema_version": schema_version,
            "blocks": [{"type": "text", "text": text} for text in texts],
        }
    )
    return tuple(texts)


def _require_canonical_size(payload: dict[str, object]) -> None:
    try:
        encoded = json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except TypeError, UnicodeEncodeError, ValueError:
        raise PublicTextLinkFilterProviderError(_INVALID_REQUEST) from None
    if len(encoded) > _PUBLIC_TEXT_MAX_CANONICAL_BYTES:
        raise PublicTextLinkFilterProviderError(_INVALID_REQUEST)


def register(context) -> None:
    context.provide_capability(
        provider_id=PUBLIC_TEXT_LINK_FILTER_PROVIDER_ID,
        capability_name=PUBLIC_TEXT_LINK_FILTER_CAPABILITY_NAME,
        risk_class="high",
        handler=handle_public_text_link_filter,
    )
    context.declare_provider_contract(
        provider_id=PUBLIC_TEXT_LINK_FILTER_PROVIDER_ID,
        steward_plugin_id=PUBLIC_TEXT_LINK_FILTER_CONTRACT_STEWARD_PLUGIN_ID,
        contract_id=PUBLIC_TEXT_LINK_FILTER_CONTRACT_ID,
        contract_digest=PUBLIC_TEXT_LINK_FILTER_CONTRACT_DIGEST,
    )
