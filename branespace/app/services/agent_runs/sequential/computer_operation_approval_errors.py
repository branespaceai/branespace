"""Private sanitized failures for the ADR-123 operation-approval ceremony."""


class SequentialComputerOperationApprovalError(RuntimeError):
    """Base class for sanitized private operation-approval failures."""


class SequentialComputerOperationApprovalDenied(SequentialComputerOperationApprovalError):
    """The exact controlling-terminal presenter denied this operation."""


class SequentialComputerOperationApprovalExpired(SequentialComputerOperationApprovalError):
    """The exact operation approval expired before T1."""


class SequentialComputerOperationDelegationExpired(SequentialComputerOperationApprovalError):
    """The controlling delegation expired before T0 could create approval."""


class SequentialComputerOperationApprovalCancelled(SequentialComputerOperationApprovalError):
    """Cancellation won before operation approval could enter T1."""


class SequentialComputerOperationApprovalUnavailable(SequentialComputerOperationApprovalError):
    """Known pre-T1 currentness or presenter availability was lost."""


class SequentialComputerOperationApprovalOutcomeUnknown(SequentialComputerOperationApprovalError):
    """The approval mutation or its live custody cannot be proven."""


__all__ = (
    "SequentialComputerOperationApprovalCancelled",
    "SequentialComputerOperationApprovalDenied",
    "SequentialComputerOperationDelegationExpired",
    "SequentialComputerOperationApprovalError",
    "SequentialComputerOperationApprovalExpired",
    "SequentialComputerOperationApprovalOutcomeUnknown",
    "SequentialComputerOperationApprovalUnavailable",
)
