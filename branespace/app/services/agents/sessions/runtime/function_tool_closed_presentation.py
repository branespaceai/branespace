"""Redacted terminal approval projection under exact current parent authority."""


def closed_approval_presentation(
    self,
    *,
    job_id,
    tool_presenter_session_id,
    after_revision,
    wait_ms,
    artifact=False,
    **surface,
):
    """Project closure, never child authority, through the still-current parent."""
    from .function_tool_web import (
        FunctionToolWebApprovalClosure,
        FunctionToolWebTurnUnavailable,
    )

    self._wait_deadline(wait_ms)
    self._require_surface(**surface)
    with self._condition:
        retained = getattr(self, "_approval_closure", None)
        if retained is not None:
            if self._stop.is_set() or (job_id, tool_presenter_session_id) != retained[:2]:
                raise FunctionToolWebTurnUnavailable()
            result = retained[3 if artifact else 2]
        else:
            result = None
        if result is None and (
            self._stop.is_set()
            or self._finished.is_set()
            or self._turn is None
            or self._turn.job_id != job_id
            or self._presenter is None
            or self._tool_session is None
            or self._tool_session.presenter_session_id != tool_presenter_session_id
        ):
            raise FunctionToolWebTurnUnavailable()
        presenter, acquisition, turn = self._presenter, self._artifact_presenter, self._turn
    if result is not None:
        if type(after_revision) is not int or not 0 <= after_revision <= result.revision:
            raise FunctionToolWebTurnUnavailable()
        self._require_surface(**surface)
        return result
    # The presenter minted this content-free proof while the exact child
    # was active. Missing/expired/revoked authority alone is never closure.
    with presenter._condition:
        proof = presenter._closed_receipt
        if proof is None:
            raise FunctionToolWebTurnUnavailable()
        admission = presenter._owner._admission
        if (admission._job_id, admission._run_id) != (job_id, turn.run_id):
            raise FunctionToolWebTurnUnavailable()
        state, revision = "closed", proof.approval_revision
    if artifact:
        revision = 1
        if acquisition is not None:
            with acquisition._condition:
                snapshot = acquisition._snapshot
                state = (
                    "outcome_unknown"
                    if snapshot.state == "outcome_unknown" or acquisition._owner._uncertain
                    else "closed"
                )
                revision = snapshot.approval_revision + int(snapshot.state != state)
    if type(after_revision) is not int or not 0 <= after_revision <= revision:
        raise FunctionToolWebTurnUnavailable()
    self._require_surface(**surface)
    return FunctionToolWebApprovalClosure(
        state, revision, admission._run_id, admission._worker_generation
    )


def retain_approval_closure(self):
    """Retain only proved closure metadata before private presenters are erased."""
    with self._condition:
        if self._stop.is_set() or self._turn is None or self._tool_session is None:
            return
        job_id = self._turn.job_id
        child_id = self._tool_session.presenter_session_id
    try:
        selectors = dict(
            job_id=job_id,
            tool_presenter_session_id=child_id,
            after_revision=0,
            wait_ms=0,
            **self._surface,
        )
        tool = closed_approval_presentation(self, **selectors)
        artifact = closed_approval_presentation(self, artifact=True, **selectors)
    except Exception:
        # No proof, no fallback. Teardown must still release private custody.
        return
    with self._condition:
        if not self._stop.is_set():
            self._approval_closure = (job_id, child_id, tool, artifact)
