"""Portable publication checks across real selected storage implementations."""

from dataclasses import replace
from importlib import import_module
from unittest.mock import patch

from branespace.app.services.models.context import readback
from branespace.data_layer.agent_custody.context_journal import publication, publication_graph
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import ContextUnit, SummaryDerivation
from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STATUS
from branespace.kernel.ports.models.context_journal import (
    ContextPublicationCommand,
    ContextPublicationRequest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


def _command(case, journal):
    request = ContextPublicationRequest(
        case.principal, case.conversation, journal.operation_id, journal.actor_id
    )
    return ContextPublicationCommand(
        request, (), (), (), (), case.measurement, case.budget.commitment
    )


def reject_corrupt_generation(case, changes):
    """Publish malformed fixture evidence without rewriting a retained event."""
    from branespace.data_layer.agent_custody.context_journal import publication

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


def chained_summaries_use_prepared_graph(case):
    journal = case.begin()
    first = ContextUnit("first", "Original facts.", "summary", (case.source,), True, False)
    second = ContextUnit("second", "Facts.", "summary", (case.source,), True, False)
    with patch.object(
        readback, "require_summary_unit", side_effect=AssertionError("new summary reread")
    ):
        result = journal.publish(
            (second,),
            (SummaryDerivation(first, (case.original,)), SummaryDerivation(second, (first,))),
            case.measurement,
            budget=case.budget,
            validate_source=case.validate,
            require_authority=lambda session, **_: session.require_coherent_read(),
        )
    case.assertEqual(
        readback.read_generation(journal, read_source=case.read_source),
        (result.generation_id, (second,), {"second": result.summaries["second"]}),
    )
    case.assertEqual(journal.read_status(), result.completion)
    case.assertEqual(set(result.summaries), {"first", "second"})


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


def source_mutation_aborts_publication(case):
    for rollback in (False, True):
        journal = case.begin()
        before = journal.read_status()

        def changed(session, scope, source, *, _rollback=rollback):
            dialect = type(session).__module__.split(".")[2]
            connection = session._connection

            def sql(statement):
                if dialect in ("sqlite", "postgresql"):
                    connection.execute(statement).close()
                else:
                    import_module(f"branespace.data_layer.{dialect}.database.statements").execute(
                        connection, statement
                    )

            if _rollback:
                sql(
                    "SAVE TRANSACTION context_callback"
                    if dialect == "sqlserver"
                    else "SAVEPOINT context_callback"
                )
            session.events.append(
                event_type="fixture.context_callback", actor_id=None, source="fixture", payload={}
            )
            if _rollback:
                sql(
                    "ROLLBACK TRANSACTION context_callback"
                    if dialect == "sqlserver"
                    else "ROLLBACK TO context_callback"
                    if dialect == "oracle"
                    else "ROLLBACK TO SAVEPOINT context_callback"
                )
            case.validate(session, scope, source)

        with case.assertRaises(TransactionScopeError):
            journal.publish(
                (case.original,),
                (),
                case.measurement,
                budget=case.budget,
                validate_source=changed,
                require_authority=lambda session, **_: session.require_coherent_read(),
            )
        case.assertEqual(journal.read_status(), before)
        case.assertIsNone(readback.read_generation(journal, read_source=case.read_source))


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


def publication_authority_belongs_to_its_writer(case):
    journal = case.begin()
    order = []

    def authority(session, *, scope):
        session.require_participants(scope)
        order.append("authority")
        statuses = session.events.list_events_by_type(
            event_types=(CONTEXT_OPERATION_STATUS,), operation_id=journal.operation_id
        )
        case.assertEqual(statuses[-1].payload["phase"], "measuring")
        journal._require_owned(session)

    def source(session, scope, span):
        order.append("source")
        case.validate(session, scope, span)

    publication = journal.publish(
        (case.original,),
        (),
        case.measurement,
        budget=case.budget,
        validate_source=source,
        require_authority=authority,
    )
    case.assertEqual(order, ["authority", "source"])
    case.assertEqual(journal.read_status(), publication.completion)

    denied = case.begin()

    def reject(session, *, scope):
        session.require_participants(scope)
        raise RuntimeError("authority denied")

    with case.assertRaisesRegex(RuntimeError, "authority denied"):
        denied.publish(
            (case.original,),
            (),
            case.measurement,
            budget=case.budget,
            validate_source=source,
            require_authority=reject,
        )
    case.assertEqual(denied.read_status().phase, "measuring")
    case.assertIsNone(readback.read_generation(denied, read_source=case.read_source))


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


def caught_projection_failure_cannot_commit(case):
    journal = case.begin()
    command = _command(case, journal)
    links = publication_graph.write_links

    def failed(phase, dialect, values):
        links(phase, dialect, values)
        raise RuntimeError("publication projection failed")

    with (
        case.assertRaises(TransactionScopeError),
        case.provider.phase_session() as owner,
        owner.admitted_transaction() as (session, scope, _),
    ):
        session.prepare_context_publication(command.request, scope=scope)
        with patch.object(publication_graph, "write_links", failed), case.assertRaises(RuntimeError):
            session.apply_context_publication(command, scope=scope)
    case.assertEqual(journal.read_status().phase, "measuring")
    case.assertIsNone(readback.read_generation(journal, read_source=case.read_source))
