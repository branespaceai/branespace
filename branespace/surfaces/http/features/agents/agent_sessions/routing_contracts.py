"""Inbound contract for durable, pre-execution routing submissions."""

from typing import Protocol


class RoutingSubmissionRejected(RuntimeError):
    pass


class RoutingSubmissionUnavailable(RuntimeError):
    pass


class RoutingSubmissionNotFound(RuntimeError):
    pass


class RoutingSubmissionEndpoint(Protocol):
    def require_surface(self, **surface): ...
    def submit(self, **command): ...
    def read_submission(self, **query): ...
    def cancel(self, **command): ...
    def for_turn(self, **query): ...
