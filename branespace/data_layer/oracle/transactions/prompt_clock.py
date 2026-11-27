"""One fresh native writer check for the protected clock read at admission."""

from branespace.data_layer.common.transactions.fact_readers import fixed_fact_program
from branespace.data_layer.common.transactions.observations import (
    _PROMPT_INTERVAL_HANDOFF_METHODS,
    clock_components,
    fixed_writer_reads_excluded,
)
from branespace.data_layer.common.transactions.phase import StorageObservationPhase
from branespace.data_layer.oracle.transactions.unit_of_work import (
    _CALLBACK_WITNESS,
    _NATIVE_WITNESS,
    _WRITER_PROFILE,
    OracleUnitOfWork,
)


def entry_prompt_versions(session, phase, interval, changes, dependencies):
    """Return named dependency versions, or leave the ordinary reader in charge.

    The selected writer already holds the changed-row lock. Only its original
    admission contains the clock. A fresh native transaction, step, principal,
    role and maintenance-lock check must still match that cut on every call.
    No witness is lent to another call or across a callback.
    """
    unit = session.transactions
    if type(unit) is not OracleUnitOfWork or type(phase) is not StorageObservationPhase:
        return None
    scope = unit._scope
    if (
        scope is None
        or phase.session is not session
        or phase.scope is not scope
        or phase._entry_visit is not phase.observation
        or phase._accepted != phase._initial
        or phase._write_epoch
        or phase._repository_write_depth
        or interval.depth
        or unit._prompt_write_interval is not interval
        or not fixed_writer_reads_excluded(session)
    ):
        return None
    if (
        getattr(phase, "_entry_writer_check", None) != (phase._observe, unit._callback_witness)
        or unit._callback_witness != _CALLBACK_WITNESS.__get__(unit)
        or unit._native_witness != _NATIVE_WITNESS.__get__(unit)
        or unit._writer_change_tracking != _WRITER_PROFILE.__get__(unit)
        or any(
            getattr(interval, name) != method.__get__(interval)
            for name, method in _PROMPT_INTERVAL_HANDOFF_METHODS
        )
    ):
        return None
    components = clock_components(session, dialect="oracle")
    entry = phase.observation.visit_clock
    if (
        interval.components is not components
        or entry is None
        or entry[0] != components.clock
        or not fixed_fact_program(components)
        or not unit._writer_change_tracking()
    ):
        return None
    if phase.read_checkpoint(scope) != phase._initial:
        return None
    witness = interval._witness()
    if witness != phase._initial[1] or witness != interval.last:
        return None
    if not interval.safe:
        return {}
    clock = entry[1][:2]  # Namespace and protected revision under the writer lock.
    writer = getattr(unit, "_prompt_writer_token", None)
    preserved = interval.before, interval.preserved
    versions = {}
    for dependency in dependencies:
        version = changes.prompt_dependency_version(
            clock, dependency, writer=writer, interval=preserved
        )
        if version is not None:
            versions[dependency] = version
    return versions
