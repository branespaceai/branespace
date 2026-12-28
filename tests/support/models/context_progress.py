"""Portable real-store checks for the fixed Context progress command."""

from contextlib import contextmanager
from dataclasses import asdict, replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.models.context.journal import ContextJournal, _brane
from branespace.kernel.domain.governance.identity import PrincipalScope, ResourceAuthorityError
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import CompactionProgress
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_EVENT_SOURCE,
    CONTEXT_OPERATION_STATUS,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.models.context_journal import ContextProgressCommand
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)


def fixed_owner_and_transitions(case):
    journal = case.begin()
    compacting = CompactionProgress(journal.operation_id, "compacting", input_tokens=100)
    terminal = CompactionProgress(journal.operation_id, "cancelled", reason="cancelled")
    # Fixture and later readback are outside the call. A progress update may not
    # reopen general admission before acquiring its own writer.
    with patch.object(type(case.provider), "session", side_effect=AssertionError("raw session")):
        written = journal.record_progress(compacting)
        case.assertEqual(replace(written, revision=None), compacting)
        with case.assertRaises(ContextBudgetError):
            journal.record_progress(CompactionProgress(journal.operation_id, "measuring"))
        with case.assertRaises(ContextBudgetError):
            journal.record_progress(CompactionProgress(journal.operation_id, "completed"))
        completed = journal.record_progress(terminal)
        case.assertEqual(journal.record_progress(terminal), completed)
        with case.assertRaises(ContextBudgetError):
            journal.record_progress(compacting)
    case.assertEqual(journal.read_status(), completed)
    with case.provider.session(readonly=True) as session, session.read_snapshot():
        events = session.events.list_events_by_type(
            event_types=(CONTEXT_OPERATION_STATUS,),
            operation_id=journal.operation_id,
        )
    case.assertEqual(len(events), 3)


def ownership_and_binding(case):
    journal = case.begin()
    before = journal.read_status()
    progress = CompactionProgress(journal.operation_id, "compacting")
    with case.provider.session() as session, session.transactions.transaction() as scope:
        other_conversation = _brane(session, scope, case.principal, "core.conversation", None)
    for principal, conversation in (
        (PrincipalScope(str(uuid4()), str(uuid4())), case.conversation),
        (case.principal, case.message),
        (case.principal, other_conversation),
        (case.principal, str(uuid4())),
    ):
        wrong = ContextJournal(
            storage_provider=case.provider,
            principal=principal,
            conversation_id=conversation,
            operation_id=journal.operation_id,
            actor_id=None,
        )
        with case.assertRaises(ResourceAuthorityError):
            wrong.record_progress(progress)
    case.assertEqual(journal.read_status(), before)


def append_failure_rolls_back(case):
    journal = case.begin()
    before = journal.read_status()
    with case.provider.session(readonly=True) as session:
        event_type = type(session.events)
    append = event_type.append_in_current_transaction

    def broken(store, **values):
        append(store, **values)
        raise RuntimeError("synthetic progress append failure")

    with (
        patch.object(event_type, "append_in_current_transaction", broken),
        case.assertRaises(RuntimeError),
    ):
        journal.record_progress(CompactionProgress(journal.operation_id, "compacting"))
    case.assertEqual(journal.read_status(), before)


def acquisition_mutation_rolls_back(case):
    journal = case.begin()
    before = journal.read_status()
    with case.provider.session(readonly=True) as session:
        event_type = type(session.events)
    read = event_type.list_events_by_type

    def mutating(store, **values):
        payload = asdict(CompactionProgress(journal.operation_id, "compacting"))
        store.append(
            event_type=CONTEXT_OPERATION_STATUS,
            actor_id=None,
            source=CONTEXT_EVENT_SOURCE,
            payload={key: value for key, value in payload.items() if value is not None},
        )
        return read(store, **values)

    with (
        patch.object(event_type, "list_events_by_type", mutating),
        case.assertRaises(TransactionScopeError),
    ):
        journal.record_progress(CompactionProgress(journal.operation_id, "compacting"))
    case.assertEqual(journal.read_status(), before)


def cleanup_preserves_committed_outcome(case):
    from tests.support.models.context_publication import lose_commit_acknowledgement

    journal = case.begin()
    provider_type = type(case.provider)
    open_phase = provider_type.phase_session
    for failure in ("exception", "native_cleanup", "unconfirmed", "missing"):
        with case.subTest(failure=failure):
            progress = CompactionProgress(journal.operation_id, "compacting", input_tokens=123)

            @contextmanager
            def failed_cleanup(provider, *, _failure=failure, **values):
                with open_phase(provider, **values) as owner:
                    yield owner
                if _failure == "exception":
                    raise RuntimeError("synthetic progress cleanup failure")
                if _failure == "native_cleanup":
                    raise TransactionOutcomeUnknownError("Native phase cleanup unconfirmed.")
                owner._session._fact_cleanup_receipt = (
                    None if _failure == "missing" else SimpleNamespace(confirmed=False)
                )

            with (
                patch.object(provider_type, "phase_session", failed_cleanup),
                case.assertRaises(TransactionCommittedCleanupError),
            ):
                journal.record_progress(progress)
            case.assertEqual(replace(journal.read_status(), revision=None), progress)

    progress = replace(progress, input_tokens=124)
    with (
        lose_commit_acknowledgement(case.provider) as commits,
        case.assertRaises(TransactionCommitOutcomeUnknownError),
    ):
        journal.record_progress(progress)
    case.assertEqual(commits, ["COMMIT"])
    case.assertEqual(replace(journal.read_status(), revision=None), progress)


def caller_values_rejected_before_native_entry(case):
    journal = case.begin()
    progress = CompactionProgress(journal.operation_id, "compacting")
    command = ContextProgressCommand(case.principal, case.conversation, None, progress)
    object.__setattr__(progress, "input_tokens", SimpleNamespace(value=1))
    with (
        patch.object(
            type(case.provider), "phase_session", side_effect=AssertionError("native entry")
        ),
        case.assertRaises(ContextBudgetError),
    ):
        case.provider.record_context_progress(command)


def history_pin_is_not_rebased(case):
    journal = case.begin()
    with case.provider.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
    command = ContextProgressCommand(
        case.principal,
        case.conversation,
        None,
        CompactionProgress(journal.operation_id, "compacting"),
    )
    before = journal.read_status()
    foreign = replace(history, anchor_id=str(uuid4()), anchor_digest="b" * 64)
    with case.assertRaises(CoreStorageUnavailable):
        case.provider.record_context_progress(command, expected_history=foreign)
    case.assertEqual(journal.read_status(), before)
    result = case.provider.record_context_progress(command, expected_history=history)
    case.assertEqual(journal.read_status(), result)


def fixed_set_statement_budget(case):
    from pathlib import Path

    from branespace.data_layer.common.agent_custody.context_journal import progress
    from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
        SQLiteConversationStorageProvider,
    )
    from tests.integration.extensions.authorization.costs.portable_driver_calls import (
        PortableDriverCalls,
    )

    journal = case.begin()
    meter = PortableDriverCalls(root=Path(__file__).resolve().parents[3])
    ordinary_progress = CompactionProgress(journal.operation_id, "compacting", input_tokens=10)
    fixed_progress = CompactionProgress(journal.operation_id, "compacting", input_tokens=20)
    with (
        meter.enabled(),
        meter.measure("ordinary"),
        patch.object(progress, "read_progress_events", return_value=NotImplemented),
    ):
        ordinary_result = journal.record_progress(ordinary_progress)
    with meter.enabled(), meter.measure("fixed"):
        fixed_result = journal.record_progress(fixed_progress)
    case.assertEqual(replace(ordinary_result, revision=None), ordinary_progress)
    case.assertEqual(replace(fixed_result, revision=None), fixed_progress)
    case.assertEqual(journal.read_status(), fixed_result)
    report = meter.report()
    case.assertTrue(report["valid"])
    acquisitions = {"ordinary": 0, "fixed": 0}
    progress_read = (
        "branespace/data_layer/common/agent_custody/context_journal/progress_reads.py",
        "read_progress_events",
    )
    direct = ("branespace/data_layer/common/agent_custody/graph_sets/read.py", "_rows")
    admitted = [
        ("branespace/data_layer/common/transactions/query_parts/__init__.py", "admitted_records"),
        ("branespace/data_layer/common/transactions/admission/__init__.py", "writer_entry_records"),
    ]
    for call in report["calls"]:
        if call["method"] != "execute" or call["driver_internal"] or call["fixture"]:
            continue
        # The progress reader can select its facts directly or in the writer's
        # admission statement. The decoder's later authority reads are separate.
        sites = [(path, name) for path, _, name in (site.rsplit(":", 2) for site in call["sites"])]
        if progress_read not in sites:
            continue
        producers = sites[: sites.index(progress_read)]
        if producers[-1:] == [direct] or producers[-2:] == admitted:
            acquisitions[call["window"]] += 1
    case.assertEqual(acquisitions, {"ordinary": 0, "fixed": 1})
    if type(case.provider) is SQLiteConversationStorageProvider:
        ordinary = report["windows"]["ordinary"]["product"]["execute"]
        fixed = report["windows"]["fixed"]["product"]["execute"]
        case.assertGreaterEqual(ordinary - fixed, 8)
        case.assertLessEqual(fixed, 14)


def fixed_set_rejects_changed_relation(case):
    from branespace.app.services.models.context.journal import _link
    from branespace.kernel.domain.model_context.persistence import CONVERSATION_CONTEXT_OPERATION

    journal = case.begin()
    before = journal.read_status()
    with case.provider.session() as session, session.transaction() as scope:
        _link(
            session,
            scope,
            CONVERSATION_CONTEXT_OPERATION,
            None,
            ("wrong-role", "brane", case.conversation),
            ("operation", "brane", journal.operation_id),
        )
    with case.assertRaises(ResourceAuthorityError):
        journal.record_progress(CompactionProgress(journal.operation_id, "compacting"))
    with case.provider.session(readonly=True) as session, session.read_snapshot():
        events = session.events.list_events_by_type(
            event_types=(CONTEXT_OPERATION_STATUS,), operation_id=journal.operation_id
        )
    from branespace.kernel.domain.model_context.persistence import context_operation_status

    case.assertEqual(context_operation_status(events, journal.operation_id), before)


def fixed_set_supplied_ownership_reader_is_not_bypassed(case):
    journal = case.begin()
    with case.provider.session(readonly=True) as session:
        ownership_type = type(session.ownership)
    with (
        patch.object(
            ownership_type, "get_owned", side_effect=ResourceAuthorityError("supplied owner")
        ) as read,
        case.assertRaisesRegex(ResourceAuthorityError, "supplied owner"),
    ):
        journal.record_progress(CompactionProgress(journal.operation_id, "compacting"))
    case.assertEqual(read.call_count, 1)


def fixed_set_keeps_foreign_status_rejection(case):
    journal = case.begin()
    payload = asdict(CompactionProgress(journal.operation_id, "compacting"))
    payload = {key: value for key, value in payload.items() if value is not None}
    with case.provider.session() as session, session.transaction():
        session.events.append(
            event_type=CONTEXT_OPERATION_STATUS,
            actor_id=None,
            source="another.operation",
            payload=payload,
        )
    with case.assertRaisesRegex(ContextBudgetError, "status evidence invalid"):
        journal.record_progress(CompactionProgress(journal.operation_id, "compacting"))


def fixed_set_overflow_keeps_unbounded_status_validation(case):
    journal = case.begin()
    payload = {
        key: value
        for key, value in asdict(CompactionProgress(journal.operation_id, "compacting")).items()
        if value is not None
    }
    with case.provider.session() as session, session.transaction():
        for _ in range(260):
            session.events.append(
                event_type=CONTEXT_OPERATION_STATUS,
                actor_id=None,
                source=CONTEXT_EVENT_SOURCE,
                payload=payload,
            )
        session.events.append(
            event_type=CONTEXT_OPERATION_STATUS,
            actor_id=None,
            source="another.operation",
            payload=payload,
        )
    with case.assertRaisesRegex(ContextBudgetError, "status evidence invalid"):
        journal.record_progress(CompactionProgress(journal.operation_id, "compacting"))
