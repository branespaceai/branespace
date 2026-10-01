"""Content-free observations of relevance invocation failure and caller deadlines."""

import logging
import math
import time
from contextlib import suppress
from threading import Lock
from uuid import UUID

from ..maintenance.diagnostics import failure_evidence

_LOGGER = logging.getLogger(__name__)
_DEADLINE_STAGES = frozenset({"before_invocation", "caller_wait", "provider_scope"})
_QUERY_PHASES = frozenset(
    {
        "admission",
        "provider_setup",
        "provider_admission",
        "provider_handler",
        "provider_database",
        "model_embedding",
        "response_validation",
        "query_authority",
    }
)


class _RelevanceQueryTimings:
    """Bounded operation-local observations, never authority or outcome evidence."""

    def __init__(self, *, clock=time.monotonic):
        self._clock = clock
        self._lock = Lock()
        self._started = clock()
        self._phase = "admission"
        self._phase_started = self._started
        self._last_phase = "admission"
        self._active = []
        self._counts = {"query_authority": 0, "provider_database": 0}
        self._seconds = {"query_authority": 0.0, "provider_database": 0.0}

    def set_phase(self, phase):
        with suppress(BaseException):
            if phase not in _QUERY_PHASES:
                return
            now = self._clock()
            with self._lock:
                self._phase, self._phase_started = phase, now

    def begin(self, phase):
        if phase not in _QUERY_PHASES:
            return None
        now, token = self._clock(), object()
        with self._lock:
            if len(self._active) >= 16:
                return None
            self._active.append((token, phase, now))
            if phase in self._counts:
                self._counts[phase] += 1

        def finish():
            with suppress(BaseException):
                ended = self._clock()
                with self._lock:
                    active = next((item for item in self._active if item[0] is token), None)
                    if active is None:
                        return
                    self._active.remove(active)
                    self._last_phase = phase
                    if phase in self._seconds:
                        self._seconds[phase] += max(0.0, ended - now)

        return finish

    def invoke(self, phase, callback, *args, **kwargs):
        finish = None
        with suppress(BaseException):
            finish = self.begin(phase)
        try:
            return callback(*args, **kwargs)
        finally:
            with suppress(BaseException):
                if finish is not None:
                    finish()

    def observe_database(self):
        return self.begin("provider_database")

    def fields(self):
        now = self._clock()
        with self._lock:
            phase, started = (
                self._active[-1][1:] if self._active else (self._phase, self._phase_started)
            )
            seconds = dict(self._seconds)
            for _, active_phase, since in self._active:
                if active_phase in seconds:
                    seconds[active_phase] += max(0.0, now - since)
            return (
                f" active_phase={phase} last_phase={self._last_phase}"
                f" elapsed_seconds={max(0.0, now - self._started):.6g}"
                f" phase_seconds={max(0.0, now - started):.6g}"
                f" query_authority_checks={self._counts['query_authority']}"
                f" query_authority_inclusive_seconds={seconds['query_authority']:.6g}"
                f" provider_database_transactions={self._counts['provider_database']}"
                f" provider_database_inclusive_seconds={seconds['provider_database']:.6g}"
            )


def _timing_fields(timings):
    if type(timings) is _RelevanceQueryTimings:
        with suppress(BaseException):
            return timings.fields()
    return ""


def _operation_identity(value) -> str:
    if type(value) is str and len(value) == 36:
        with suppress(ValueError):
            if str(UUID(value)) == value:
                return value
    return "unavailable"


def report_query_provider_failure(operation_id, error: Exception, *, timings=None) -> None:
    """Observe the original exception before the capability membrane sanitizes it."""
    with suppress(Exception):
        families, sites, database_errors = failure_evidence(error)
        _LOGGER.warning(
            "relevance_query_provider_failure operation=%s stage=provider_scope "
            "exception_families=%s host_sites=%s database_errors=%s%s",
            _operation_identity(operation_id),
            families,
            sites,
            database_errors,
            _timing_fields(timings),
        )


def report_query_deadline(operation_id, *, stage: str, wait_seconds=None, timings=None) -> None:
    """A wait ending does not prove cancellation, completion, or safe replay."""
    with suppress(Exception):
        if type(stage) is not str or stage not in _DEADLINE_STAGES:
            return
        budget = "unavailable"
        if type(wait_seconds) in {float, int}:
            value = float(wait_seconds)
            if math.isfinite(value) and value >= 0:
                budget = format(value, ".6g")
        _LOGGER.warning(
            "relevance_query_deadline operation=%s stage=%s wait_budget_seconds=%s%s",
            _operation_identity(operation_id),
            stage,
            budget,
            _timing_fields(timings),
        )
