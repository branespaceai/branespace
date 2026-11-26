"""Reporting-owner checks and projection of exact historical coverage decisions."""

from branespace.data_layer.sqlite.operational_failures.reporting_health import read_reporting_gap
from branespace.kernel.domain.substrate.operational_failures import OperationalFailureConflict
from branespace.kernel.services.status.reporting import ReportingCoverageService, history_digest


def _service(owner):
    return ReportingCoverageService(
        events=owner.session.events,
        branes=owner.session.branes,
        transactions=owner.transactions,
        history=owner.history,
        principal_id=owner.session.local_identity.read().principal_id,
    )


def coverage_view(owner, gap):
    if gap is None:
        return None
    event = _service(owner).acknowledged(gap.identity)
    return {
        "gap_id": gap.identity,
        "history_digest": history_digest(owner.history),
        "acknowledged": event is not None,
        "acknowledged_at": None if event is None else event.created_at,
        "acknowledgement_event_id": None if event is None else event.id,
        "stage": gap.stage,
        "report_digest": gap.report_digest,
        "report_reference": gap.report_reference,
        "diagnostics": list(gap.diagnostics),
    }


def acknowledge_coverage(owner, *, home, gap_id, expected_history_digest, check_current):
    """Only the explicit command audits/reconciles; a status read never writes."""
    if expected_history_digest != history_digest(owner.history):
        raise OperationalFailureConflict("reporting history changed")
    gap = read_reporting_gap(home)
    if gap is None or gap.identity != gap_id:
        raise OperationalFailureConflict("reporting gap changed")
    revision = check_current()
    with owner.transactions.transaction() as scope:
        owner.store.audit()
        if check_current() != revision or read_reporting_gap(home) != gap:
            raise OperationalFailureConflict("reporting changed during audit")
        _service(owner).acknowledge(gap_id, scope=scope)
        if check_current() != revision or read_reporting_gap(home) != gap:
            raise OperationalFailureConflict("reporting changed during acknowledgement")
