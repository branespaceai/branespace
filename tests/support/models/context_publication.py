"""Portable publication checks across real selected storage implementations."""

from contextlib import contextmanager
from dataclasses import replace
from unittest.mock import patch

from branespace.app.services.models.context import readback
from branespace.data_layer.common.agent_custody.context_journal import (
    publication,
)
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.ports.models.context_journal import (
    ContextPublicationCommand,
    ContextPublicationRequest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)


@contextmanager
def lose_commit_acknowledgement(provider):
    from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError

    with provider.session(readonly=True) as session:
        manager = type(session.transactions)
    transaction = manager.transaction
    commits = []

    @contextmanager
    def lose_ack(owner, *args, **kwargs):
        with transaction(owner, *args, **kwargs) as scope:
            yield scope
        commits.append("COMMIT")
        raise TransactionCommitOutcomeUnknownError(
            "Fixture lost the native commit acknowledgement."
        )

    with patch.object(manager, "transaction", lose_ack):
        yield commits


def _command(case, journal):
    request = ContextPublicationRequest(
        case.principal, case.conversation, journal.operation_id, journal.actor_id
    )
    return ContextPublicationCommand(
        request, (), (), (), (), case.measurement, case.budget.commitment
    )


def reject_corrupt_generation(case, changes):
    """Publish malformed fixture evidence without rewriting a retained event."""
    from branespace.data_layer.common.agent_custody.context_journal import publication

    first = case.begin()
    first.publish(
        (case.original,),
        (),
        case.measurement,
        budget=case.budget,
        validate_source=case.validate,
        require_authority=lambda session, **_: None,
    )
    journal = case.begin()
    original = publication.publication_record

    def changed(*args):
        value = original(*args)
        case.assertFalse(value["checkpoint"])
        return value | changes

    with patch.object(publication, "publication_record", changed):
        journal.publish(
            (case.original,),
            (),
            case.measurement,
            budget=case.budget,
            validate_source=case.validate,
            require_authority=lambda session, **_: None,
        )
    with case.assertRaises(ContextBudgetError):
        readback.read_generation(journal, read_source=case.read_source)


def unit_batches_preserve_lineage_and_atomic_failure(case):
    units = tuple(replace(case.original, handle=f"unit-{index}") for index in range(130))
    journal = case.begin()
    result = journal.publish(
        units,
        (),
        case.measurement,
        budget=case.budget,
        validate_source=case.validate,
        require_authority=lambda session, **_: session.require_coherent_read(),
    )
    case.assertEqual(
        readback.read_generation(journal, read_source=case.read_source),
        (result.generation_id, units, {}),
    )
    denied = case.begin()
    before, append, calls = denied.read_status(), publication.append_context_events, []

    def fail_after_written_generation(phase, dialect, actor, facts):
        facts = tuple(facts)
        result = append(phase, dialect, actor, facts)
        if any(kind == "kernel.context.generation.published" for kind, _, _ in facts):
            calls.append(None)
            raise RuntimeError("synthetic generation write failure")
        return result

    with (
        patch.object(publication, "append_context_events", fail_after_written_generation),
        case.assertRaises(RuntimeError),
    ):
        denied.publish(
            units,
            (),
            case.measurement,
            budget=case.budget,
            validate_source=case.validate,
            require_authority=lambda session, **_: session.require_coherent_read(),
        )
    case.assertEqual(calls, [None])
    case.assertEqual(denied.read_status(), before)
    case.assertIsNone(readback.read_generation(denied, read_source=case.read_source))


def caller_metadata_mutation_is_rejected(case):
    journal = case.begin()
    original = case.original.sources

    def changed(session, scope, source):
        case.validate(session, scope, source)
        object.__setattr__(case.original, "sources", (replace(source, end=source.end - 1),))

    try:
        with case.assertRaises(ContextBudgetError):
            journal.publish(
                (case.original,),
                (),
                case.measurement,
                budget=case.budget,
                validate_source=changed,
                require_authority=lambda session, **_: session.require_coherent_read(),
            )
    finally:
        object.__setattr__(case.original, "sources", original)
    case.assertIsNone(readback.read_generation(journal, read_source=case.read_source))


def callback_input_mutation_is_rejected(case):
    journal = case.begin()

    def changed(session, scope, source):
        object.__setattr__(source, "end", source.end - 1)

    with case.assertRaises(ContextBudgetError):
        journal.publish(
            (case.original,),
            (),
            case.measurement,
            budget=case.budget,
            validate_source=changed,
            require_authority=lambda session, **_: session.require_coherent_read(),
        )
    case.assertEqual(journal.read_status().phase, "measuring")
    case.assertIsNone(readback.read_generation(journal, read_source=case.read_source))


def original_acquisition_is_required(case):
    for mode in ("missing", "wrong_owner", "repeated"):
        journal = case.begin()
        command = _command(case, journal)
        with (
            case.assertRaises(TransactionScopeError),
            case.provider.phase_session() as owner,
            owner.admitted_transaction() as (session, scope, _),
        ):
            if mode != "missing":
                session.prepare_context_publication(command.request, scope=scope)
            if mode == "wrong_owner":
                command = replace(
                    command, request=replace(command.request, conversation_id=case.message)
                )
            if mode == "repeated":
                session.apply_context_publication(command, scope=scope)
            with case.assertRaises(TransactionScopeError):
                session.apply_context_publication(command, scope=scope)
        case.assertEqual(journal.read_status().phase, "measuring")
        case.assertIsNone(readback.read_generation(journal, read_source=case.read_source))


def assert_model_disclosure_reads_scoped_grants_context_and_admission_together(case, *, root):
    owner, context = case.context_request()
    selected = replace(
        context.authority, scoped_grants=context.authority.scoped_grants[:1], include_identity=False
    )
    provider = owner.storage_provider
    expected = provider.context_currentness_facts(context)
    case.assertTrue(selected.scoped_grants)
    meter = PortableDriverCalls(root=root)
    with meter.enabled(), meter.measure("disclosure"):
        grants, current = provider.model_disclosure_facts(selected, context)
    case.assertEqual(current, expected)
    case.assertEqual(grants.scoped_grants, expected.authority.scoped_grants[:1])
    case.assertEqual(grants.runtime_changes, expected.authority.runtime_changes)
    case.assertIsNone(grants.identity)
    case.assertEqual(grants.request, selected)
    if case.dialect in ("sqlite", "postgresql"):
        case.assertEqual(meter.report()["windows"]["disclosure"]["product"]["execute"], 1)
    case.revoke_model()
    after, current = provider.model_disclosure_facts(selected, context)
    case.assertEqual(after.scoped_grants, current.authority.scoped_grants[:1])
    case.assertNotEqual(current.authority.scoped_grants, expected.authority.scoped_grants)
