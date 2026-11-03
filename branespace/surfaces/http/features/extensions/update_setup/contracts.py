from typing import Protocol


class UpdateSetupUnavailable(RuntimeError):
    """Current owner facts could not be safely inspected."""


class UpdateSetupPermissionConflict(RuntimeError):
    """The exact reviewed permission owner changed or this review cannot continue."""


class UpdateSetupPermissionUnavailable(RuntimeError):
    """The permission outcome could not be confirmed; never replay automatically."""


class UpdateSetupEndpoint(Protocol):
    def inspect(self, **query) -> dict: ...
    def review_permissions(self, **query) -> dict: ...
    def authorize_permissions(self, **command) -> dict: ...
