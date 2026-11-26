"""Complete original model-claim inputs, retired before the first durable write."""

from contextlib import contextmanager
from inspect import getattr_static
from types import FunctionType, MethodType

from branespace.app.services.agents.runs.function_tools.execution.persistence import (
    _PUBLIC_CURRENTNESS_DISPATCH,
    RunStorage,
    RunStoragePhase,
)
from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
    _InvocationParentRows,
)
from branespace.app.services.agents.tools.authority.binding_observation import (
    _original_dispatch,
    _plain_fields,
    original_profile_configuration,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def capture_claim_inputs(bound):
    """Inspect inert original dispatch before entering a writer or reading facts."""
    from branespace.app.services.agents.runs.function_tools.execution.currentness import (
        _MODEL_CLAIM_DISPATCH as live_dispatch,
    )
    from branespace.app.services.agents.runs.function_tools.execution.currentness import (
        FunctionToolRunCurrentness,
    )
    from branespace.app.services.agents.runs.function_tools.execution.selected_currentness import (
        _PUBLIC_CONTEXT_DISPATCH,
        SelectedFunctionToolCurrentness,
        uses_original_invocation_currentness,
    )
    from branespace.app.services.agents.tools.authority.admission import (
        _MODEL_CLAIM_DISPATCH as admission_dispatch,
    )
    from branespace.app.services.agents.tools.authority.admission import FunctionToolRunAdmission

    from .model import _MODEL_CLAIM_DISPATCH, _BoundFunctionToolModel

    if not _original_dispatch(
        bound, _BoundFunctionToolModel, _MODEL_CLAIM_DISPATCH
    ) or not _plain_fields(bound, ("session", "admission", "_configured_profile", "_storage")):
        return None
    live, admission = bound.session, bound.admission
    if (
        not _original_dispatch(live, FunctionToolRunCurrentness, live_dispatch)
        or not _original_dispatch(admission, FunctionToolRunAdmission, admission_dispatch)
        or not _plain_fields(live, ("_turn", "_computer", "_selected", "_profile", "_storage"))
        or not _plain_fields(
            admission,
            (
                "_read_current_boundary",
                "_read_result_release_boundary",
                "_remote_presenter",
                "_storage",
            ),
        )
        or not _original_dispatch(
            live._selected, SelectedFunctionToolCurrentness, _PUBLIC_CONTEXT_DISPATCH
        )
        or not _plain_fields(live._computer, ())
        or not original_profile_configuration(bound._configured_profile)
        or not uses_original_invocation_currentness(live)
        or live._turn is None
        or live._turn.attachments
        or live._storage is not bound._storage
        or admission._storage is not bound._storage
        or admission._remote_presenter is not None
        or bound.identity.command_origin not in {"local.cli", "local.http"}
    ):
        return None
    implementations = dict(live_dispatch)
    for name in ("read_current_boundary", "read_result_release_boundary"):
        callback = vars(admission)["_" + name]
        if (
            type(callback) is not MethodType
            or callback.__self__ is not live
            or callback.__func__ is not implementations[name]
        ):
            return None
    return bound, live, admission, bound._configured_profile, live._turn


@contextmanager
def owned_claim_inputs(captured, phase):
    """The same native writer owns all inputs; unsupported stores stay ordinary."""
    from branespace.app.runtime.storage.selection import select_claim_inputs

    if captured is None:
        yield None
        return
    current = capture_claim_inputs(captured[0])
    if current is None or any(
        left is not right for left, right in zip(current, captured, strict=True)
    ):
        yield None
        return
    bound, live, admission, _, _ = captured
    native = select_claim_inputs(phase.session, phase.scope)
    if native is None:
        yield None
        return
    rows = _InvocationParentRows(live, phase)
    owner = _ClaimInputs(captured, phase, rows, native)
    native.bind(rows.request)
    selected = phase.session.transactions._storage_phase
    if getattr(selected, "_model_claim_host_inputs", None) is not None:
        raise TransactionScopeError("Model claim inputs cannot be nested.")
    selected._model_claim_host_inputs = owner
    try:
        yield owner
    finally:
        owner.close()
        selected._model_claim_host_inputs = None


class _ClaimInputs:
    def __init__(self, captured, phase, rows, native):
        self.captured, self.phase, self.rows, self.native = captured, phase, rows, native
        self.closed = False

    def require(self):
        if self.closed:
            raise TransactionScopeError("Model claim inputs have retired.")
        current = capture_claim_inputs(self.captured[0])
        if current is None or any(
            left is not right for left, right in zip(current, self.captured, strict=True)
        ):
            raise TransactionScopeError("Model claim dispatch changed after acquisition.")
        fixed = (
            _original_dispatch(self, _ClaimInputs, _CLAIM_INPUT_DISPATCH)
            and _original_dispatch(self.rows, _InvocationParentRows, _PARENT_ROW_DISPATCH)
            and _original_dispatch(self.rows.storage, RunStorage, _PUBLIC_CURRENTNESS_DISPATCH)
            and _original_dispatch(self.phase, RunStoragePhase, _STORAGE_PHASE_DISPATCH)
        )
        self.rows.require_current()
        self.native.require()
        if not fixed:
            # Substituted host/read programs remain callback boundaries.
            self.rows.transactions.require_phase_unchanged(self.rows.scope, self.rows.checkpoint)

    def parents(self, admission):
        self.require()
        if admission is not self.captured[2]:
            raise TransactionScopeError("Model parent facts belong to another admission.")
        facts = self.rows.read()
        if (facts.job.id, facts.run.id) != (admission._job_id, admission._run_id):
            raise TransactionScopeError("Model parent selectors changed.")
        return facts.job, facts.run

    def steering(self, bound):
        self.require()
        if bound is not self.captured[0]:
            raise TransactionScopeError("Model steering belongs to another claim.")
        result = self.native.steering()
        self.require()
        return result

    def retire(self):
        self.require()
        self.rows.transactions.require_phase_unchanged(self.rows.scope, self.rows.checkpoint)
        self.close()

    def close(self):
        if not self.closed:
            self.closed = True
            self.rows.close()
            self.native.close()


def current_claim_inputs(phase):
    selected = getattr_static(phase.session.transactions, "_storage_phase", None)
    value = None if selected is None else getattr_static(selected, "_model_claim_host_inputs", None)
    if value is None:
        return None
    if type(value) is not _ClaimInputs or value.phase is not phase or value.closed:
        raise TransactionScopeError("Model claim inputs lost their exact host phase.")
    value.require()
    return value


_CLAIM_INPUT_DISPATCH = tuple(
    (name, value) for name, value in vars(_ClaimInputs).items() if type(value) is FunctionType
)
_PARENT_ROW_DISPATCH = tuple(
    (name, value)
    for name, value in vars(_InvocationParentRows).items()
    if type(value) is FunctionType
)
_STORAGE_PHASE_DISPATCH = tuple(
    (name, value)
    for name, value in vars(RunStoragePhase).items()
    if type(value) in (FunctionType, staticmethod, classmethod, property)
)
