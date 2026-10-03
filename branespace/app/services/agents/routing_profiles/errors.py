"""Closed, content-free routing Profile command outcomes."""


class RoutingProfileError(RuntimeError):
    pass


class RoutingProfileConflict(RoutingProfileError):
    pass


class RoutingProfileNotFound(RoutingProfileError):
    pass


class RoutingProfileUnavailable(RoutingProfileError):
    pass


class RoutingProfileOutcomeUnknown(RoutingProfileUnavailable):
    pass
