"""Operation-scoped custody for a registered context compaction provider.

Both inference and agent rounds use this service. The selected plugin owns its
strategy; caller-supplied ports own authorized native measurement, model effects,
and durable publication. There is no model/provider discovery or fallback here.
Measurement callbacks admit disclosure and validate returned facts locally. This
service owns local compaction custody, not a second model-admission wrapper.
"""

from collections.abc import Callable, Mapping
from contextlib import contextmanager, suppress
from threading import get_ident
from uuid import uuid4

from branespace.kernel.domain.model_context.budgets import (
    ContextBudgetError,
    ContextBudgetPolicy,
    ResolvedContextBudget,
    resolve_context_budget,
)
from branespace.kernel.domain.model_context.compaction import (
    CompactionCancelled,
    CompactionOutcomeUnknown,
    CompactionPhase,
    CompactionProgress,
    ContextSourceSpan,
    ContextUnit,
    DeferredContextMeasurement,
    InitialContextProgressBusy,
    SummaryDerivation,
    canonical_coverage,
)
from branespace.kernel.domain.model_context.preparation import (
    ModelRequestMeasurement,
    TokenCountKind,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like, to_json_compatible
from branespace.kernel.ports.models.context_journal import ContextProgressAdmissionBusy
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionError,
    TransactionOutcomeUnknownError,
)

_UNCERTAIN_OUTCOMES = (
    CompactionOutcomeUnknown,
    TransactionOutcomeUnknownError,
    TransactionCommittedCleanupError,
)


class CompactionOperation:
    def __init__(
        self,
        *,
        operation_id: str,
        units: tuple[ContextUnit, ...],
        budget: ResolvedContextBudget | None,
        summary_output_limit: int | None,
        measure: Callable,
        summary_fits: Callable,
        summarize: Callable,
        require_current: Callable[[], bool],
        progress: Callable[[CompactionProgress], None],
        publish: Callable,
        target=None,
        facts=None,
        plugin_settings=None,
        requested_output_tokens=None,
        policy_configured=None,
        mode="compact",
        recent_token_limit=None,
    ):
        if (
            type(units) is not tuple
            or any(type(unit) is not ContextUnit for unit in units)
            or len({unit.handle for unit in units}) != len(units)
            or (
                summary_output_limit is not None
                and (type(summary_output_limit) is not int or summary_output_limit <= 0)
            )
        ):
            raise ContextBudgetError("invalid compaction operation")
        self.operation_id, self.budget = operation_id, budget
        if mode not in {"compact", "recent"} or (
            mode == "recent" and (type(recent_token_limit) is not int or recent_token_limit < 1)
        ):
            raise ContextBudgetError("invalid context strategy")
        self.mode, self.recent_token_limit = mode, recent_token_limit
        self.omitted_sources = ()
        self._target, self._facts = target, facts
        self._requested_output_tokens = requested_output_tokens
        self._policy_configured = policy_configured
        self.plugin_settings = freeze_json_like(to_json_compatible(plugin_settings or {}))
        self.summary_output_limit = summary_output_limit
        self._units = {unit.handle: unit for unit in units}
        self._original = units
        self._coverage = canonical_coverage(span for unit in units for span in unit.sources)
        self._live = tuple(unit.handle for unit in units)
        self._measure, self._summary_fits, self._summarize = measure, summary_fits, summarize
        self._require_current, self._progress, self._publish = require_current, progress, publish
        self._active, self._started, self._in_effect = True, False, False
        self._thread = get_ident()
        self._initial_measurement = None
        self._summaries = []
        self._effect_failure = None
        self._progress_failure_reason = None
        self._request_failure_reason = None

    def run(self, invoke_provider: Callable) -> tuple[ContextUnit, ...]:
        """invoke_provider must dispatch the exact admitted capability binding."""
        try:
            request = (
                self._prepare_request() if self.budget is not None else {"units": list(self._live)}
            )
            # Preparation can invoke measurement/progress callbacks. This owner
            # checks the actual provider boundary after those callbacks.
            # Returned handles are data; later effects admit themselves.
            self._guard()
            result = invoke_provider(request, self)
            self._require_live()
            if not isinstance(result, Mapping) or set(result) != {"units"}:
                raise ContextBudgetError("invalid_compaction_result")
            if self.budget is None or self._initial_measurement is None:
                raise ContextBudgetError("context_budget_unavailable")
            initial = self._initial_measurement
            handles = result["units"]
            # A custom Mapping can execute code. No extracted value grants
            # authority: measurement and publication each admit their own use.
            self._require_live()
            final = self._resolved_units(handles)
            self._validate_final(final)
            measured = self._measure_units(final)
            if not measured.fits(self.budget):
                raise ContextBudgetError("protected_context_exceeds_budget")
            # Native measurement owns disclosure and result validation. Publication
            # independently checks authority in its owner transaction: a partial
            # summary never becomes current merely because its model completed.
            self._publish(final, tuple(self._summaries), measured)
            # publish includes the durable terminal fact. A lost live observer
            # after commit cannot relabel a committed generation as failed.
            with suppress(Exception):
                self._report_progress(
                    CompactionProgress(
                        self.operation_id,
                        CompactionPhase.COMPLETED,
                        input_tokens=initial.input_tokens,
                        prepared_tokens=measured.input_tokens,
                        count_kind=measured.kind,
                    )
                )
            return final
        except Exception as error:
            if self._effect_failure is not None and not isinstance(error, _UNCERTAIN_OUTCOMES):
                error = self._effect_failure
            phase, reason = CompactionPhase.FAILED, "provider_failed"
            if isinstance(error, _UNCERTAIN_OUTCOMES):
                phase, reason = CompactionPhase.OUTCOME_UNKNOWN, "outcome_unknown"
            elif self._progress_failure_reason is not None and error is self._effect_failure:
                reason = self._progress_failure_reason
            elif isinstance(error, CompactionCancelled):
                phase, reason = CompactionPhase.CANCELLED, "cancelled"
            elif type(error) is ContextBudgetError and str(error) in {
                "context_budget_unavailable",
                "protected_context_exceeds_budget",
                "source_unit_exceeds_summary_budget",
                "summary_did_not_reduce_context",
                "summary_failed",
                "authority_changed",
                "invalid_compaction_result",
            }:
                reason = str(error)
            elif self.owns_request_failure(error):
                reason = self._request_failure_reason
            if (
                isinstance(error, InitialContextProgressBusy)
                and self._progress_failure_reason is None
            ):
                # Other host callbacks can raise or rethrow the same public type.
                # Only this operation's journal refusal grants the storage-busy classification.
                error = ContextBudgetError(reason)
            # Failure reporting must not manufacture successful preparation.
            with suppress(Exception):
                self._report_progress(
                    CompactionProgress(
                        self.operation_id,
                        phase,
                        reason=reason,
                    )
                )
            raise error
        finally:
            self._active = False
            self._units.clear()
            self._summaries.clear()
            self._original = ()
            self._measure = self._summary_fits = self._summarize = None
            self._require_current = self._publish = self._progress = None
            self._policy_configured = None
            self._effect_failure = None
            self._progress_failure_reason = None
            self._request_failure_reason = None

    def configure_policy(self, policy):
        self._require_live()
        if self.budget is not None or type(policy) is not ContextBudgetPolicy:
            raise ContextBudgetError("compaction policy already configured or invalid")
        self.budget = resolve_context_budget(
            self._target,
            self._facts,
            policy,
            output_tokens=self._requested_output_tokens,
        )
        if self._policy_configured is not None:
            self._policy_configured(policy, self.budget)
        if self.summary_output_limit is None:
            self.summary_output_limit = self.budget.output_tokens
        return self._prepare_request()

    def _prepare_request(self):
        # A recent-history strategy selects locally before any remote counter
        # sees historical content. Protected input still gets a native budget.
        initial = self._count(()) if self.mode == "recent" else self._count(self._live)
        self._initial_measurement = initial
        self._report_progress(
            CompactionProgress(
                self.operation_id,
                CompactionPhase.MEASURING,
                input_tokens=initial.input_tokens,
                count_kind=initial.kind,
            )
        )
        limit = self.budget.usable_input_tokens(
            estimated=initial.kind is not TokenCountKind.MEASURED
        )
        return {
            "units": list(self._live),
            "input_limit_tokens": limit,
            "target_input_tokens": min(limit, self.budget.compact_to_tokens),
            "mode": self.mode,
            "recent_token_limit": self.recent_token_limit,
        }

    def _require_live(self):
        if not self._active or get_ident() != self._thread or self._in_effect:
            raise ContextBudgetError("compaction callback unavailable")
        if self._effect_failure is not None:
            raise self._effect_failure

    def _guard(self):
        self._require_live()
        if self._require_current() is not True:
            raise ContextBudgetError("authority_changed")

    def _resolve(self, handles):
        self._guard()
        return self._resolved_units(handles)

    def _resolved_units(self, handles):
        """Pure handle validation within the caller's checked boundary."""
        self._require_live()
        if (
            type(handles) not in (tuple, list)
            or any(type(handle) is not str or handle not in self._live for handle in handles)
            or len(set(handles)) != len(handles)
        ):
            raise ContextBudgetError("invalid compaction handles")
        live_positions = {handle: index for index, handle in enumerate(self._live)}
        positions = tuple(live_positions[handle] for handle in handles)
        if positions != tuple(sorted(positions)):
            raise ContextBudgetError("compaction handles reordered")
        return tuple(self._units[handle] for handle in handles)

    def _count(self, handles):
        units = self._resolved_units(handles)
        return self._measure_units(units)

    def owns_request_failure(self, error):
        """The operation retains the exact measurement error or declared budget refusal."""
        return self._request_failure_reason is not None and error is self._effect_failure

    def _report_progress(self, value):
        self._in_effect = True
        try:
            self._progress(value)
        finally:
            self._in_effect = False

    def refuse_progress(self, phase, cause):
        """Only the host journal supplies this evidence for an active progress write."""
        busy = type(cause) is ContextProgressAdmissionBusy
        self._progress_failure_reason = "storage_busy" if busy else "context_progress_unavailable"
        if isinstance(cause, _UNCERTAIN_OUTCOMES):
            self._effect_failure = cause
            raise cause
        if busy and phase is CompactionPhase.MEASURING:
            self._effect_failure = InitialContextProgressBusy()
        else:
            self._effect_failure = ContextBudgetError(self._progress_failure_reason)
        raise self._effect_failure from None

    def require_progress(self, *, outer_error=None, during_cleanup=False):
        if self._progress_failure_reason is not None:
            if isinstance(outer_error, _UNCERTAIN_OUTCOMES):
                raise outer_error
            if not during_cleanup:
                raise self._effect_failure

    @contextmanager
    def _measuring(self):
        self._in_effect = True
        try:
            yield
        except Exception as cause:
            self._request_failure_reason = "context_budget_unavailable"
            if isinstance(cause, (ContextBudgetError, TransactionError)):
                self._effect_failure = cause
                raise
            self._effect_failure = ContextBudgetError("context_budget_unavailable")
            raise self._effect_failure from cause
        finally:
            self._in_effect = False

    def _measure_units(self, units):
        """The measurement port owns disclosure and result validation, including misses.

        A retained measurement is already known data. Requiring model authority
        here would reacquire it even when the port performs no provider call.
        Private source access and eventual publication/dispatch keep their owners.
        """
        self._require_live()
        with self._measuring():
            measured = self._measure(units)
            if type(measured) not in (ModelRequestMeasurement, DeferredContextMeasurement):
                raise ContextBudgetError("invalid model request measurement")
        self._require_live()
        return measured

    def measure(self, handles):
        return self._count(handles).input_tokens

    def request_size(self, handles):
        # This is the same source-byte metric before and after native counting
        # becomes available. It does not claim a native serialized byte count.
        return sum(unit.text_bytes for unit in self._resolve(handles))

    def started(self):
        self._guard()
        if not self._started:
            self._started = True
            self._report_progress(
                CompactionProgress(
                    self.operation_id,
                    CompactionPhase.SELECTING
                    if self.mode == "recent"
                    else CompactionPhase.COMPACTING,
                    input_tokens=self._initial_measurement.input_tokens,
                    count_kind=self._initial_measurement.kind,
                )
            )

    def fail(self, reason):
        """A provider can report a closed failure, never erase it by catching it."""
        self._guard()
        if reason not in {
            "context_budget_unavailable",
            "protected_context_exceeds_budget",
            "source_unit_exceeds_summary_budget",
            "summary_did_not_reduce_context",
            "summary_failed",
            "invalid_compaction_result",
        }:
            reason = "invalid_compaction_result"
        self._effect_failure = ContextBudgetError(reason)
        if reason == "protected_context_exceeds_budget":
            self._request_failure_reason = reason
        raise self._effect_failure

    def is_compactable(self, handle):
        return self._resolve((handle,))[0].compactable

    def summary_fits(self, handles, *, instructions, max_output_tokens):
        units = self._summary_units(handles, max_output_tokens)
        return self._summary_fits_units(units, instructions, max_output_tokens)

    def _summary_fits_units(self, units, instructions, max_output_tokens):
        """Measure already-admitted units; keep the post-callback authority check."""
        if type(instructions) is not str or not instructions:
            raise ContextBudgetError("invalid summary instructions")
        with self._measuring():
            fits = self._summary_fits(units, instructions, max_output_tokens)
            if type(fits) is not bool:
                raise ContextBudgetError("invalid summary measurement")
        self._guard()
        return fits

    def summarize(self, handles, *, instructions, max_output_tokens):
        units = self._summary_units(handles, max_output_tokens)
        if not self._started or not self._summary_fits_units(
            units, instructions, max_output_tokens
        ):
            raise ContextBudgetError("summary request exceeds its own model budget")
        self._in_effect = True
        try:
            text = self._summarize(units, instructions, max_output_tokens)
        except Exception as error:
            # A plugin may catch a callback error. It cannot use that to retry a
            # failed/uncertain summary or publish the original handles as success.
            self._effect_failure = error
            raise
        finally:
            self._in_effect = False
        self._guard()
        if type(text) is not str or not text.strip():
            raise ContextBudgetError("summary_failed")
        summary = ContextUnit(
            uuid4().hex,
            text,
            "summary",
            canonical_coverage(span for unit in units for span in unit.sources),
            True,
            False,
        )
        self._replace(handles, (summary,))
        self._summaries.append(SummaryDerivation(summary, units))
        return summary.handle

    def split(self, handle):
        unit = self._resolve((handle,))[0]
        if (
            not self._started
            or not unit.splittable
            or len(unit.sources) != 1
            or unit.text_characters < 2
        ):
            raise ContextBudgetError("source_unit_exceeds_summary_budget")
        source = unit.sources[0]
        if source.end - source.start != unit.text_characters:
            raise ContextBudgetError("source_unit_exceeds_summary_budget")
        middle = unit.text_characters // 2
        pieces = tuple(
            ContextUnit(
                uuid4().hex,
                unit.slice_text(start, end),
                unit.role,
                (
                    ContextSourceSpan(
                        source.source_id,
                        source.source_revision,
                        source.start + start,
                        source.start + end,
                    ),
                ),
                True,
                True,
            )
            for start, end in ((0, middle), (middle, unit.text_characters))
        )
        self._replace((handle,), pieces)
        return tuple(piece.handle for piece in pieces)

    def is_splittable(self, handle):
        unit = self._resolve((handle,))[0]
        return unit.splittable and len(unit.sources) == 1 and unit.text_characters > 1

    def omit_prefix(self, handles):
        units = self._resolve(handles)
        if (
            self.mode != "recent"
            or not units
            or tuple(handles) != self._live[: len(units)]
            or any(not unit.compactable for unit in units)
        ):
            raise ContextBudgetError("invalid_compaction_result")
        self.omitted_sources = canonical_coverage(
            (*self.omitted_sources, *(span for unit in units for span in unit.sources))
        )
        self._live = self._live[len(units) :]
        return self._live

    def _summary_units(self, handles, output_tokens):
        if self.mode == "recent":
            raise ContextBudgetError("summary inference is not authorized for recent history")
        units = self._resolve(handles)
        if (
            not units
            or any(not unit.compactable for unit in units)
            or type(output_tokens) is not int
            or not 0 < output_tokens <= self.summary_output_limit
        ):
            raise ContextBudgetError("invalid summary selection")
        positions = tuple(self._live.index(handle) for handle in handles)
        if positions != tuple(range(positions[0], positions[0] + len(positions))):
            raise ContextBudgetError("summary sources must be contiguous")
        return units

    def _replace(self, handles, replacement):
        start = self._live.index(handles[0])
        self._live = (
            self._live[:start]
            + tuple(unit.handle for unit in replacement)
            + self._live[start + len(handles) :]
        )
        self._units.update((unit.handle, unit) for unit in replacement)

    def _validate_final(self, final):
        coverage = canonical_coverage(
            (*self.omitted_sources, *(span for unit in final for span in unit.sources))
        )
        if coverage != self._coverage:
            raise ContextBudgetError("invalid_compaction_result")
        original_protected = tuple(unit for unit in self._original if not unit.compactable)
        final_protected = tuple(unit for unit in final if not unit.compactable)
        if final_protected != original_protected:
            raise ContextBudgetError("invalid_compaction_result")
