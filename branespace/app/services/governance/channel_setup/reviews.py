"""Bounded detached review facts, never live Profile or effect custody."""

import secrets
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields, is_dataclass
from threading import Lock

from branespace.kernel.domain.substrate.json_values import freeze_json_like


class ChannelSetupUnavailable(RuntimeError):
    pass


class ChannelSetupConflict(ChannelSetupUnavailable):
    pass


def value(item):
    if is_dataclass(item):
        return {field.name: value(getattr(item, field.name)) for field in fields(item)}
    if isinstance(item, Mapping):
        return {key: value(child) for key, child in item.items()}
    if isinstance(item, Sequence) and not isinstance(item, str | bytes | bytearray):
        return [value(child) for child in item]
    return item


@dataclass(frozen=True, slots=True, repr=False)
class Review:
    operation: str
    plugin_id: str
    route_id: str | None
    presenter: str
    runtime_revision: str
    payload: Mapping
    facts: Mapping
    deadline: float


class Reviews:
    def __init__(self, *, clock=time.monotonic):
        self._clock, self._lock, self._reviews = clock, Lock(), {}

    def issue(
        self,
        *,
        operation,
        plugin_id,
        route_id,
        presenter,
        runtime_revision,
        payload,
        facts,
        title,
        items,
    ):
        with self._lock:
            self._reviews = {
                key: item for key, item in self._reviews.items() if item.deadline > self._clock()
            }
            if len(self._reviews) >= 16:
                raise ChannelSetupUnavailable("channel_setup_review_capacity")
            token = secrets.token_urlsafe(32)
            self._reviews[token] = Review(
                operation,
                plugin_id,
                route_id,
                presenter,
                runtime_revision,
                freeze_json_like(payload),
                freeze_json_like(facts),
                self._clock() + 60,
            )
        return {
            "status": "review_required",
            "message": "Review and confirm this local action.",
            "review": {"review_id": token, "title": title, "items": items, "expires_seconds": 60},
        }

    def take(self, token, presenter):
        with self._lock:
            review = self._reviews.get(token)
            if review is None or review.presenter != presenter or review.deadline <= self._clock():
                raise ChannelSetupConflict("channel_setup_review_expired")
            del self._reviews[token]
            return review

    def close(self):
        with self._lock:
            self._reviews.clear()
