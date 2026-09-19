"""Private callback input boundary; no credentials or protocol values in responses."""

from typing import Protocol


class OAuthEndpointPresenterUnavailable(RuntimeError):
    """A setup request was denied before any review or effect was admitted."""


class OAuthCallbackEndpoint(Protocol):
    def consume_callback(self, *, query: bytes, scheme: str, authority: bytes) -> None: ...

    def inspect_authorization(self, *, connection_id: str) -> dict: ...

    def authorization_setup(
        self, *, action: str, connection_id: str, values: dict, shell_origin: str
    ) -> dict: ...

    def authorization_action(self, *, action: str, connection_id: str, values: dict) -> dict: ...
