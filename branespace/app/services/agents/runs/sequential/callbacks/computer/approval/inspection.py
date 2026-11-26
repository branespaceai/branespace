"""Process-local evidence of the inspected Web computer operation."""

from __future__ import annotations

from typing import NoReturn

from .validation import require_uuid

_INSPECTION_ATTESTATION_GUARD = object()


class _SequentialWebComputerOperationInspectionAttestation:
    __slots__ = (
        "_guard",
        "approval_id",
        "approval_state",
        "challenge_id",
        "delegation_id",
        "invocation_id",
        "job_id",
        "presenter_session_id",
        "prior_effect_or_commit_uncertainty_recorded",
        "run_id",
        "worker_generation_id",
    )

    def __init__(
        self,
        *,
        challenge_id: str,
        invocation_id: str,
        job_id: str,
        run_id: str,
        delegation_id: str,
        approval_id: str | None,
        approval_state: str | None,
        worker_generation_id: str,
        presenter_session_id: str,
        prior_effect_or_commit_uncertainty_recorded: bool,
        _guard: object,
    ) -> None:
        if _guard is not _INSPECTION_ATTESTATION_GUARD:
            raise TypeError("Web computer operation inspection attestation is invalid.")
        for field_name, value in (
            ("_guard", _guard),
            ("challenge_id", challenge_id),
            ("invocation_id", invocation_id),
            ("job_id", job_id),
            ("run_id", run_id),
            ("delegation_id", delegation_id),
            ("approval_id", approval_id),
            ("approval_state", approval_state),
            ("worker_generation_id", worker_generation_id),
            ("presenter_session_id", presenter_session_id),
            (
                "prior_effect_or_commit_uncertainty_recorded",
                prior_effect_or_commit_uncertainty_recorded,
            ),
        ):
            object.__setattr__(self, field_name, value)
        self._revalidate()

    def _revalidate(self) -> _SequentialWebComputerOperationInspectionAttestation:
        if self._guard is not _INSPECTION_ATTESTATION_GUARD:
            raise TypeError("Web computer operation inspection attestation is invalid.")
        for field_name in (
            "challenge_id",
            "invocation_id",
            "job_id",
            "run_id",
            "delegation_id",
            "worker_generation_id",
            "presenter_session_id",
        ):
            require_uuid(field_name, getattr(self, field_name))
        if type(self.prior_effect_or_commit_uncertainty_recorded) is not bool:
            raise TypeError("Web computer operation inspection attestation is invalid.")
        if self.prior_effect_or_commit_uncertainty_recorded:
            if self.approval_id is not None or self.approval_state is not None:
                raise TypeError("Web computer operation inspection attestation is invalid.")
        else:
            require_uuid("approval_id", self.approval_id)
            if self.approval_state not in {"prepared", "approved"}:
                raise TypeError("Web computer operation inspection attestation is invalid.")
        return self

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        raise TypeError("Web computer operation inspection attestation is immutable.")

    def __repr__(self) -> str:
        return "<Web computer operation inspection attestation content-free>"

    def __copy__(self) -> NoReturn:
        raise TypeError("Web computer operation inspection attestation is noncopyable.")

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError("Web computer operation inspection attestation is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("Web computer operation inspection attestation is nonserializable.")

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError("Web computer operation inspection attestation is nonserializable.")
