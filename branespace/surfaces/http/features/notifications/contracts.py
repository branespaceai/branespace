from typing import Protocol


class NotificationCenterUnavailable(Exception):
    """The requested local projection could not be read completely."""


class NotificationCenterInvalidRequest(Exception):
    """The cursor or attention command is invalid."""


class NotificationCenterNotFound(Exception):
    """The exact notification does not exist."""


class NotificationCenterEndpoint(Protocol):
    def notifications(self, *, limit: int, before: str | None, include_dismissed: bool) -> dict: ...

    def attention(self, *, notification_id: str, action: str) -> dict: ...

    def background_work(self, *, limit: int, cursor: str | None) -> dict: ...
