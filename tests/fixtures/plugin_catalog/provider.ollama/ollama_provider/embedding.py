"""Model-metadata-sized, lossless text partitioning and document-vector pooling.

Ollama exposes context capacity, not tokenization. The versioned recipe uses a
conservative Unicode byte budget, leaves room for model framing, and keeps the
server's truncation disabled. It is not an exact tokenizer or a retry strategy.
"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass

RECIPE = "ollama.embedding.utf8_chunks_weighted_l2.v1"
FRAMING_ALLOWANCE = 32


def context_length(show_response) -> int:
    info = show_response.get("model_info")
    if type(info) is not dict:
        raise ValueError("embedding context metadata is unavailable")
    architecture = info.get("general.architecture")
    limit = info.get(f"{architecture}.context_length")
    if type(architecture) is not str or type(limit) is not int or not 64 <= limit < 2**31:
        raise ValueError("embedding context metadata is unavailable")
    return limit


def preprocessing_id(limit: int) -> str:
    return f"{RECIPE}.ctx{limit}"


def preprocessing_limit(identity: str) -> int:
    prefix = RECIPE + ".ctx"
    if type(identity) is not str or not identity.startswith(prefix):
        raise ValueError("embedding preprocessing is unavailable")
    raw = identity[len(prefix) :]
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
        raise ValueError("embedding preprocessing is unavailable")
    limit = int(raw)
    if not 64 <= limit < 2**31 or str(limit) != raw:
        raise ValueError("embedding preprocessing is unavailable")
    return limit


@dataclass(frozen=True, slots=True)
class TextChunk:
    input_index: int
    text: str
    weight: int


def partition(texts: tuple[str, ...], *, limit: int) -> tuple[TextChunk, ...]:
    budget = limit - FRAMING_ALLOWANCE
    chunks = []
    for index, text in enumerate(texts):
        start, size = 0, 0
        for position, character in enumerate(text):
            # Compatibility normalization/case folding can expand a character.
            # Account for that expansion without changing any submitted text.
            cost = max(
                len(character.encode("utf-8")),
                len(unicodedata.normalize("NFKC", character).casefold().encode("utf-8")),
            )
            if cost > budget:
                raise ValueError("embedding text cannot fit the model budget")
            if size + cost > budget:
                chunks.append(TextChunk(index, text[start:position], size))
                start, size = position, 0
            size += cost
        if start < len(text):
            chunks.append(TextChunk(index, text[start:], size))
    return tuple(chunks)


class VectorPool:
    """One bounded accumulator per original input; no chunk vector is discarded."""

    def __init__(self, count: int, dimensions: int) -> None:
        self._sums = [[0.0] * dimensions for _ in range(count)]
        self._counts = [0] * count
        self._single = [None] * count

    def add(self, chunk: TextChunk, vector: tuple[float, ...]) -> None:
        index = chunk.input_index
        self._counts[index] += 1
        self._single[index] = vector
        self._sums[index] = [
            math.fsum((previous, chunk.weight * value))
            for previous, value in zip(self._sums[index], vector, strict=True)
        ]

    def finish(self) -> list[list[float]]:
        result = []
        for index, values in enumerate(self._sums):
            if self._counts[index] == 0:
                raise ValueError("embedding input has no vector")
            if self._counts[index] == 1:
                result.append(list(self._single[index]))
                continue
            norm = math.sqrt(math.fsum(value * value for value in values))
            if not math.isfinite(norm) or norm <= 0:
                raise ValueError("pooled embedding is undefined")
            result.append([value / norm for value in values])
        return result
