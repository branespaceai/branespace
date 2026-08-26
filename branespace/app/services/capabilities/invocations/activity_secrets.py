from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from branespace.kernel.domain.substrate.json_values import to_json_compatible

from .results import provider_payload_contains_revealed_secret

_ACTIVITY_UNAVAILABLE_REASON = "provider activity unavailable"
_MAX_ROLLING_SECRET_CHARACTERS = 16 * 1024
_MAX_ROLLING_SECRET_VALUES = 64


class _ProviderActivityRejected(RuntimeError):
    """Content-free provider activity rejection at the invocation membrane."""


class _ProviderActivitySecretGuard:
    """Keep revealed connection secrets out of one operation's activity sink."""

    __slots__ = (
        "_activity_sink",
        "_pending_output_text",
        "_rejected",
        "_revealed_secret_values",
        "_settled",
    )

    def __init__(
        self,
        activity_sink: Callable[[str, Mapping[str, Any]], None] | None,
    ) -> None:
        self._activity_sink = activity_sink
        self._pending_output_text = ""
        self._rejected = False
        self._revealed_secret_values: set[str] = set()
        self._settled = False

    @property
    def activity_sink(self) -> Callable[[str, Mapping[str, Any]], None] | None:
        return None if self._activity_sink is None else self.emit

    @property
    def rejected(self) -> bool:
        return self._rejected

    @property
    def revealed_secret_values(self) -> frozenset[str]:
        return frozenset(self._revealed_secret_values)

    def record_revealed_secret(self, raw_value: str) -> None:
        try:
            if self._settled or self._rejected:
                raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
            if not isinstance(raw_value, str):
                raise TypeError
            value = raw_value if type(raw_value) is str else str.__str__(raw_value)
            if type(value) is not str or not value:
                raise ValueError
            if len(value) > _MAX_ROLLING_SECRET_CHARACTERS or (
                value not in self._revealed_secret_values
                and len(self._revealed_secret_values) >= _MAX_ROLLING_SECRET_VALUES
            ):
                raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
            if value in self._pending_output_text:
                raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
            self._revealed_secret_values.add(value)
        except _ProviderActivityRejected:
            self._reject()
            raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON) from None
        except BaseException:
            self._reject()
            raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON) from None

    def emit(self, kind: str, payload: Mapping[str, Any]) -> None:
        try:
            if self._settled or self._rejected or self._activity_sink is None:
                raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
            snapshot = to_json_compatible(payload)
            if type(kind) is not str or type(snapshot) is not dict:
                raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
            revealed_secret_values = self.revealed_secret_values
            if provider_payload_contains_revealed_secret(
                kind,
                revealed_secret_values=revealed_secret_values,
            ) or provider_payload_contains_revealed_secret(
                snapshot,
                revealed_secret_values=revealed_secret_values,
            ):
                raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
            if kind == "output_text_delta":
                self._emit_output_text_delta(snapshot)
                return
            if self._pending_output_text:
                raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
            self._activity_sink(kind, snapshot)
        except _ProviderActivityRejected:
            self._reject()
            raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON) from None
        except BaseException:
            self._reject()
            raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON) from None

    def complete(self) -> None:
        try:
            if self._rejected:
                raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
            if not self._settled:
                self._flush_pending_output_text()
                self._settled = True
                self._activity_sink = None
        except _ProviderActivityRejected:
            self._reject()
            raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON) from None
        except BaseException:
            self._reject()
            raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON) from None

    def discard(self) -> None:
        self._pending_output_text = ""
        self._settled = True
        self._activity_sink = None

    def _emit_output_text_delta(self, payload: dict[str, Any]) -> None:
        if set(payload) != {"text"} or type(payload.get("text")) is not str:
            raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
        text = self._pending_output_text + payload["text"]
        if provider_payload_contains_revealed_secret(
            text,
            revealed_secret_values=self.revealed_secret_values,
        ):
            raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
        pending_length = _longest_revealed_secret_prefix_suffix(
            text,
            revealed_secret_values=self.revealed_secret_values,
        )
        emitted_text = text[:-pending_length] if pending_length else text
        pending_text = text[-pending_length:] if pending_length else ""
        if emitted_text:
            if self._activity_sink is None:
                raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
            self._activity_sink("output_text_delta", {"text": emitted_text})
        self._pending_output_text = pending_text

    def _flush_pending_output_text(self) -> None:
        if not self._pending_output_text:
            return
        if self._activity_sink is None:
            raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
        pending = self._pending_output_text
        if provider_payload_contains_revealed_secret(
            pending,
            revealed_secret_values=self.revealed_secret_values,
        ):
            raise _ProviderActivityRejected(_ACTIVITY_UNAVAILABLE_REASON)
        self._activity_sink("output_text_delta", {"text": pending})
        self._pending_output_text = ""

    def _reject(self) -> None:
        self._pending_output_text = ""
        self._rejected = True
        self._settled = True
        self._activity_sink = None


def _longest_revealed_secret_prefix_suffix(
    text: str,
    *,
    revealed_secret_values: frozenset[str],
) -> int:
    longest = 0
    for secret in revealed_secret_values:
        candidate_length = min(len(secret) - 1, _MAX_ROLLING_SECRET_CHARACTERS)
        candidate = text[-candidate_length:] if candidate_length else ""
        longest = max(longest, _longest_prefix_suffix(secret, candidate))
    return longest


def _longest_prefix_suffix(secret: str, candidate: str) -> int:
    if not candidate:
        return 0
    failure = [0] * len(secret)
    matched = 0
    for index in range(1, len(secret)):
        while matched and secret[index] != secret[matched]:
            matched = failure[matched - 1]
        if secret[index] == secret[matched]:
            matched += 1
        failure[index] = matched

    matched = 0
    for character in candidate:
        while matched and character != secret[matched]:
            matched = failure[matched - 1]
        if character == secret[matched]:
            matched += 1
        if matched == len(secret):
            matched = failure[matched - 1]
    return matched
