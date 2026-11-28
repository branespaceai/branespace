"""One full native request preparation shared by inference and agent rounds.

The invocation owner supplies already-authorized measurement sessions, an exact
compaction capability invocation, separately admitted summary effects, and its
source renderer. This composition cannot discover or change providers, execute
tools, grant permissions, or recursively compact a summary request.
"""

from contextlib import suppress
from dataclasses import dataclass, replace
from hashlib import sha256

from branespace.kernel.domain.model_context.budgets import (
    ContextBudgetError,
    resolve_context_budget,
)
from branespace.kernel.domain.model_context.compaction import (
    CompactionOutcomeUnknown,
    CompactionPhase,
    DeferredContextMeasurement,
)
from branespace.kernel.domain.model_context.native_request import native_request_bytes
from branespace.kernel.domain.model_context.preparation import ModelContextPreparation
from branespace.kernel.services.capabilities.context_compaction import CompactionOperation

from .journal import ContextPublication


class NativeRequestBudget:
    """Freeze one leaf's facts; apply an explicit output and runtime allocation.

    A requested runtime allocation is derived from the resolved policy. It does
    not turn an unknown capacity into a provider-reported capacity. The provider
    must report the exact allocation it pinned in its native request.
    """

    def __init__(self, measurement, initial_payload):
        self.measurement = measurement
        discovery = getattr(measurement, "discover_facts", None)
        self.facts = (
            measurement.prepare(initial_payload).facts
            if discovery is None
            else discovery(initial_payload)
        )
        self.target = measurement.target
        self.policy = self.budget = None
        self._last_key = self._last_plan = None

    def configure(self, policy, budget):
        if self.policy is not None or budget.target != self.target:
            raise ContextBudgetError("context budget already configured or target changed")
        budget.require_current(self.target, self.facts, policy)
        self.policy, self.budget = policy, budget

    def prepare(self, payload, *, output_tokens=None, require_measured=False):
        if self.budget is None:
            raise ContextBudgetError("context budget unavailable")
        output = self.budget.output_tokens if output_tokens is None else output_tokens
        budget = resolve_context_budget(self.target, self.facts, self.policy, output_tokens=output)
        payload = {
            **payload,
            "generation": {**payload.get("generation", {}), "max_output_tokens": output},
        }
        allocation = None
        if self.facts.requires_runtime_allocation:
            allocation = self.facts.runtime_context_tokens
            if allocation is None:
                allocation = budget.input_token_limit + budget.output_tokens
        key = sha256(native_request_bytes(payload)).digest()
        if key == self._last_key:
            plan = self._last_plan
            # Reusing opaque measurement facts is pure. Every actual provider
            # disclosure and final dispatch still performs its fresh guard.
            self.measurement.require_prepared_identity(plan)
            if self.measurement.target != self.target:
                raise ContextBudgetError("model target changed during context preparation")
            return payload, plan, budget
        if require_measured:
            raise ContextBudgetError("model input changed after context measurement")
        plan = self.measurement.prepare(payload, requested_context_tokens=allocation)
        expected = self.facts
        if allocation is not None:
            # Provider revisions include the pinned allocation. Compare the
            # substantive constraints rather than accepting any revised facts.
            expected = replace(expected, runtime_context_tokens=allocation)
        if replace(plan.facts, revision=expected.revision) != expected:
            invalidate = getattr(self.measurement, "invalidate_discovery", None)
            if invalidate is not None:
                invalidate()
            raise ContextBudgetError("model limits changed during context preparation")
        if self.measurement.target != self.target:
            raise ContextBudgetError("model target changed during context preparation")
        self._last_key, self._last_plan = key, plan
        return payload, plan, budget

    def require_current(self, plan, *, model_guard=None):
        self.measurement.require_dispatch(
            plan,
            **({} if model_guard is None else {"model_guard": model_guard}),
        )
        self._require_target()

    def require_release(self, plan):
        self.measurement.require_release(plan)
        self._require_target()

    def require_identity(self, plan):
        """Validate a retained plan without authorizing a later disclosure."""
        self.measurement.require_prepared_identity(plan)
        self._require_target()

    def _require_target(self):
        if self.measurement.target != self.target:
            raise ContextBudgetError("model target changed before dispatch")


@dataclass(frozen=True, slots=True, repr=False)
class PreparedContextRequest:
    payload: object
    native_request: object
    proof: ModelContextPreparation
    units: tuple
    generation_id: str
    _budget_session: object

    @property
    def reasoning_effort(self):
        return self._budget_session.measurement.reasoning_effort

    def require_dispatch(self, *, model_guard=None):
        self._budget_session.require_current(
            self.native_request,
            **({} if model_guard is None else {"model_guard": model_guard}),
        )
        return self._require_payload_and_budget()

    def require_release(self):
        self._budget_session.require_release(self.native_request)
        return self._require_payload_and_budget()

    def require_identity(self):
        self._budget_session.require_identity(self.native_request)
        return self._require_payload_and_budget()

    def connection_validator(self, authority_guard, *, fallback):
        """Join this request's exact record check to its disclosure authority.

        Only the original measurement owner transfers its guard. Other supplied
        validators retain their independent checks and conservative path.
        """
        from branespace.app.services.governance.connection_context.queries import (
            _ConnectionValidationAuthority,
            _same_authority_guard,
        )

        from .measurement import ModelMeasurementSession

        budget = self._budget_session
        if (
            type(budget) is not NativeRequestBudget
            or type(budget.measurement) is not ModelMeasurementSession
            or not _same_authority_guard(fallback, budget.measurement.validate_connection)
        ):
            return fallback
        self.require_identity()
        return _ConnectionValidationAuthority(
            authority_guard, budget.measurement._connection_record
        )

    def _require_payload_and_budget(self):
        self.native_request.require_core_request(self.payload)
        self.proof.require_dispatch(
            native_request=native_request_bytes(self.native_request.native_request),
            target=self._budget_session.target,
            facts=self._budget_session.facts,
            policy=self._budget_session.policy,
        )
        return True


def prepare_context_request(
    *,
    units,
    render,
    model_budget,
    summary_budget,
    summary_request,
    invoke_summary,
    invoke_compactor,
    journal,
    plugin_settings,
    require_current,
    validate_source,
    require_authority,
    progress_sink=None,
    summary_sources=None,
    requested_output_tokens=None,
    summary_factory=None,
    mode="compact",
    recent_token_limit=None,
    measurement_render=None,
):
    """Return only a durably published and natively measured generation.

    render handles explicit source groups; it must keep current instructions,
    tool definitions, pending exchanges, media and the current request intact.
    Those protected inputs participate in every complete request measurement.
    """
    publication = None
    rendered_selection, rendered_payload = None, None

    def render_selection(selected):
        nonlocal rendered_selection, rendered_payload
        selection = tuple(selected)
        if selection != rendered_selection:
            rendered_payload = (measurement_render or render)(selection)
            rendered_selection = selection
        return rendered_payload

    def configure(policy, budget):
        model_budget.configure(policy, budget)

    def require_summary():
        nonlocal summary_budget, invoke_summary
        if summary_budget is None:
            if summary_factory is None:
                raise ContextBudgetError("summary inference is not authorized for this strategy")
            summary_budget, invoke_summary = summary_factory()
        if summary_budget.policy is None:
            policy = model_budget.policy
            summary_budget.configure(
                policy, resolve_context_budget(summary_budget.target, summary_budget.facts, policy)
            )
        return summary_budget

    def measure(selected):
        # Source references retain their private access checks. Native request
        # preparation owns fresh authority immediately before provider disclosure
        # and before accepting the result. A retained plan needs no disclosure.
        source_bytes = sum(unit.text_bytes for unit in selected)
        if source_bytes > model_budget.policy.preparation_source_bytes:
            return DeferredContextMeasurement(source_bytes)
        return model_budget.prepare(render_selection(selected))[1].measurement

    def summary_plan(selected, instructions, output):
        # This runs only inside the operation's guarded summary callback.
        return require_summary().prepare(
            summary_request(selected, instructions, output), output_tokens=output
        )

    def summary_fits(selected, instructions, output):
        if sum(unit.text_bytes for unit in selected) > model_budget.policy.preparation_source_bytes:
            return False
        _, plan, budget = summary_plan(selected, instructions, output)
        return plan.measurement.fits(budget)

    def summarize(selected, instructions, output):
        payload, plan, budget = summary_plan(selected, instructions, output)
        if not plan.measurement.fits(budget):
            raise ContextBudgetError("source_unit_exceeds_summary_budget")
        summary_budget.require_current(plan)
        # The bound child owner journals and authorizes this one generation.
        # It must preserve an uncertain result and must never retry it here.
        result = invoke_summary(payload, plan, summary_budget.require_current, selected)
        if getattr(result, "state", None) == "outcome_unknown":
            raise CompactionOutcomeUnknown("summary outcome unknown")
        if type(result) is not str or not result.strip():
            raise ContextBudgetError("summary_failed")
        return result

    def progress(value):
        if value.phase is CompactionPhase.COMPLETED:
            # Publication already committed this exact terminal fact. Reporting
            # its receipt needs no new transaction or current authority decision.
            if type(publication) is not ContextPublication or replace(
                publication.completion, revision=None
            ) != replace(value, revision=None):
                raise ContextBudgetError("context completion differs from publication")
            recorded = publication.completion
        else:
            try:
                recorded = journal.record_progress(value)
            except Exception as error:
                if value.phase in {
                    CompactionPhase.MEASURING,
                    CompactionPhase.COMPACTING,
                    CompactionPhase.SELECTING,
                }:
                    operation.refuse_progress(value.phase, error)
                raise
        if progress_sink is not None:
            # The journal owns this status even if the live activity observer disconnects.
            with suppress(Exception):
                progress_sink(recorded)

    def publish(selected, derivations, measurement):
        nonlocal publication
        publication = journal.publish(
            selected,
            derivations,
            measurement,
            budget=operation.budget,
            validate_source=validate_source,
            require_authority=require_authority,
            summary_sources=summary_sources,
            omitted_sources=operation.omitted_sources,
        )

    operation = CompactionOperation(
        operation_id=journal.operation_id,
        units=units,
        budget=None,
        summary_output_limit=None,
        measure=measure,
        summary_fits=summary_fits,
        summarize=summarize,
        require_current=require_current,
        progress=progress,
        publish=publish,
        target=model_budget.target,
        facts=model_budget.facts,
        plugin_settings=plugin_settings,
        requested_output_tokens=requested_output_tokens,
        policy_configured=configure,
        mode=mode,
        recent_token_limit=recent_token_limit,
    )
    selected = operation.run(invoke_compactor)
    # The actual request reopens every stored source body, including a second
    # model call after a tool exchange. Measurement only owns its earlier bytes.
    actual = render(tuple(selected))
    payload, plan, budget = model_budget.prepare(actual, require_measured=True)
    result = PreparedContextRequest(
        payload,
        plan,
        ModelContextPreparation(budget, plan.measurement),
        selected,
        publication.generation_id,
        model_budget,
    )
    result.require_identity()
    return result
