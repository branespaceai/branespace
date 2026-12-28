"""Portable publication checks across real selected storage implementations."""

from contextlib import contextmanager
from dataclasses import replace
from importlib import import_module
from unittest.mock import patch

from branespace.app.services.models.context import readback
from branespace.data_layer.common.agent_custody.context_journal import (
    publication,
    publication_graph,
)
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import ContextUnit, SummaryDerivation
from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STATUS
from branespace.kernel.ports.models.context_journal import (
    ContextPublicationCommand,
    ContextPublicationRequest,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.function_tools.storage.test_currentness_facts import (
    CurrentnessFactsContract,
)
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


def check_opaque_writer_cleanup(case):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from branespace.app.services.models.context.journal import _journal_transaction
    from branespace.kernel.ports.substrate.transactions import (
        TransactionCommitOutcomeUnknownError,
        TransactionCommittedCleanupError,
    )

    def opaque_provider(mode, session, scope):
        @contextmanager
        def transaction():
            yield session, scope
            if mode == "commit unknown":
                raise TransactionCommitOutcomeUnknownError("Fixture lost commit acknowledgement.")

        @contextmanager
        def phase_session(**options):
            yield SimpleNamespace(admitted_transaction=transaction)
            if mode == "exit raised":
                raise RuntimeError("Fixture lost cleanup acknowledgement.")
            if mode.startswith("legacy"):
                session._fact_cleanup_receipt = SimpleNamespace(
                    confirmed={"legacy confirmed": True, "legacy unconfirmed": False}.get(mode)
                )

        return SimpleNamespace(phase_session=phase_session)

    for mode, failure in (
        ("opaque", None),
        ("exit raised", TransactionCommittedCleanupError),
        ("commit unknown", TransactionCommitOutcomeUnknownError),
        ("legacy confirmed", None),
        ("legacy unconfirmed", TransactionCommittedCleanupError),
        ("legacy unknown", TransactionCommittedCleanupError),
    ):
        with case.subTest(mode=mode):
            session, scope = SimpleNamespace(), object()
            provider = opaque_provider(mode, session, scope)
            calls = []
            with (
                nullcontext() if failure is None else case.assertRaises(failure),
                _journal_transaction(provider, admitted=True) as entry,
            ):
                calls.append(entry)
            case.assertEqual(calls, [(session, scope)])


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
        with (
            patch.object(publication_graph, "write_links", failed),
            case.assertRaises(RuntimeError),
        ):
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


def assert_cold_model_and_context_facts_use_fixed_acquisition(case):
    from branespace.data_layer.common.transactions.phase import DeferredStorageSession

    model_request = CurrentnessFactsContract.request_facts(case)
    owner, context_request = case.context_request()
    provider = owner.storage_provider
    with patch.object(
        DeferredStorageSession,
        "admitted_read",
        side_effect=AssertionError("generic callback read owner"),
    ):
        model = provider.function_tool_currentness_facts(model_request)
        context = provider.context_currentness_facts(context_request)
    case.assertEqual(model.profile, case.profile.record)
    case.assertEqual(model.grants[0].record.status.value, "active")
    case.assertEqual(owner.require_closed_facts(context), case.profile.record)


def assert_conversation_sources_return_claim_graph_and_exact_bytes_in_one_acquisition(
    case, *, root
):
    from branespace.kernel.domain.substrate.message_content import (
        message_content_payload_from_bytes,
    )
    from branespace.kernel.ports.models.currentness import ConversationContextRead
    from tests.integration.extensions.authorization.costs.portable_driver_calls import (
        PortableDriverCalls,
    )

    owner, sources, _, _ = case.prompt_source_fixture()
    provider = owner.storage_provider
    with provider.phase_session(readonly=True) as phase, phase.admitted_read() as (_, history):
        request = ConversationContextRead(history, owner.principal, owner.currentness_selector())
    # The first closed resource read also opens its read-only transport.
    case.assertIsNot(provider.conversation_source_read_facts(request, sources), NotImplemented)
    meter = PortableDriverCalls(root=root)
    with meter.enabled(), meter.measure("material"):
        result = provider.conversation_source_read_facts(request, sources)
    case.assertIsNot(result, NotImplemented)
    case.assertEqual(owner.require_read_facts(request, result.conversation), owner.profile_record)
    case.assertEqual(
        tuple(graph.message.id for graph in result.graphs), tuple(s.source_id for s in sources)
    )
    case.assertEqual(
        tuple(
            message_content_payload_from_bytes(body)["blocks"][0]["text"]
            for body in result.contents
        ),
        ("first source", "second source"),
    )
    if case.dialect == "sqlite":
        case.assertEqual(meter.report()["windows"]["material"]["product"]["execute"], 1)
    case.assertIs(
        provider.conversation_source_read_facts(
            request, (replace(sources[0], source_revision=sources[1].source_revision),)
        ),
        NotImplemented,
    )
