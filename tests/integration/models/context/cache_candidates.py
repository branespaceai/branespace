"""Summary-candidate scenarios shared by the existing native journal fixtures."""

import json
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.models.context import readback
from branespace.app.services.models.context.journal import ContextJournal
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_UNIT_RECORDED,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible


def summary_membership_and_growth(case):
    selected, summary = case._publish_summary()
    _, _, summary_sources = readback.read_generation(selected, read_source=case.read_source)
    inherited = case.begin()
    inherited.publish(
        (summary,),
        (),
        case.measurement,
        budget=case.budget,
        validate_source=case.validate,
        require_authority=lambda session, **_: session.require_coherent_read(),
        summary_sources=summary_sources,
    )
    ordinary = []
    for _ in range(12):
        journal = case.begin()
        journal.publish(
            (case.original,),
            (),
            case.measurement,
            budget=case.budget,
            validate_source=case.validate,
            require_authority=lambda session, **_: session.require_coherent_read(),
        )
        ordinary.append(journal.operation_id)
    values = dict(
        conversation_id=case.conversation,
        model_target=case.target,
        compaction_provider_id="compaction.provider",
        compaction_revision=None,
        profile_revision="profile-r1",
    )
    with case.provider.session(readonly=True) as session, session.read_snapshot():
        optimized = type(session.events).__module__.split(".")[2] in {
            "sqlite",
            "oracle",
            "postgresql",
            "mysql",
            "sqlserver",
        }
        read = session.conversations.read_context_operation_candidates
        all_candidates = read(**values)
        candidates = read(**values, prefer_summary_candidates=True)
        case.assertEqual(len(all_candidates), 14)
        case.assertEqual(
            [event.payload["operation_id"] for event in candidates],
            [inherited.operation_id, selected.operation_id]
            if optimized
            else [event.payload["operation_id"] for event in all_candidates],
        )
        (publication,) = session.events.list_events_by_type(
            event_types=(CONTEXT_GENERATION_PUBLISHED,), operation_id=inherited.operation_id
        )
        case.assertEqual(publication.payload["summary_count"], 0)
        for value in (1, None, "true"):
            with case.assertRaises(ValueError):
                read(**values, prefer_summary_candidates=value)
    legacy_and_modern_candidates(case, all_candidates[0], publication, values)
    with patch.object(
        readback, "_read_generation_in_session", wraps=readback._read_generation_in_session
    ) as reads:
        case.assertEqual(case._reusable_summary()[0], (summary,))
        case.assertEqual(reads.call_count, 1 if optimized else 13)


def legacy_and_modern_candidates(case, start, publication, selectors):
    """Candidate metadata distinguishes old full units from modern change records."""

    class RolledBack(Exception):
        pass

    with case.assertRaises(RolledBack), case.provider.session() as session, session.transaction():
        expected, omitted = set(), set()
        for changes, source, candidate in (
            ({}, publication.source, False),
            ({"record": {}}, publication.source, True),
            ({"record": {}, "has_summary_units": None}, publication.source, True),
            ({"record": {}, "has_summary_units": "false"}, publication.source, True),
            ({"record": {}, "has_summary_units": True}, publication.source, True),
            ({}, "foreign.source", True),
        ):
            operation_id = str(uuid4())
            session.events.append(
                event_type=start.event_type,
                actor_id=start.actor_id,
                source=start.source,
                payload=dict(start.payload) | {"operation_id": operation_id},
            )
            payload = {
                key: value
                for key, value in publication.payload.items()
                if key not in {"record", "has_summary_units"}
            }
            payload.update(changes, operation_id=operation_id, generation_id=str(uuid4()))
            session.events.append(
                event_type=publication.event_type,
                actor_id=publication.actor_id,
                source=source,
                payload=payload,
            )
            (expected if candidate else omitted).add(operation_id)
        found = {
            event.payload["operation_id"]
            for event in session.conversations.read_context_operation_candidates(
                **selectors, prefer_summary_candidates=True
            )
        }
        case.assertTrue(expected <= found)
        case.assertFalse(omitted & found)
        # A legacy summary is still selected through its unit evidence.
        for operation_id in omitted:
            session.events.append(
                event_type=CONTEXT_UNIT_RECORDED,
                source=publication.source,
                actor_id=publication.actor_id,
                payload=dict(operation_id=operation_id, summary_id="old-summary"),
            )
        found = {
            event.payload["operation_id"]
            for event in session.conversations.read_context_operation_candidates(
                **selectors, prefer_summary_candidates=True
            )
        }
        case.assertTrue(omitted <= found)
        raise RolledBack


def summary_selector_preserves_absence(case):
    journal = case.begin()
    journal.publish(
        (case.original,),
        (),
        case.measurement,
        budget=case.budget,
        validate_source=case.validate,
        require_authority=lambda session, **_: session.require_coherent_read(),
    )
    with patch.object(
        readback, "_read_generation_in_session", side_effect=AssertionError("no summary")
    ):
        with case.provider.session(readonly=True) as session:
            optimized = type(session.events).__module__.split(".")[2] in {
                "sqlite",
                "oracle",
                "postgresql",
                "mysql",
                "sqlserver",
            }
        if optimized:
            case.assertEqual(case._reusable_summary(), ((case.original,), {}))
    # Late malformed summary evidence must enter the candidate set and reach
    # canonical validation, even when the earlier generation was plain.
    with case.provider.session(readonly=True) as session, session.read_snapshot():
        (publication,) = session.events.list_events_by_type(
            event_types=(CONTEXT_GENERATION_PUBLISHED,), operation_id=journal.operation_id
        )
    # Old unit records remain readable. A late unit mixed into a modern record
    # is conflicting canonical evidence and must remain a summary candidate.
    from types import SimpleNamespace

    row = dict(publication.payload["record"]["added"][0])
    unit = SimpleNamespace(
        event_type=CONTEXT_UNIT_RECORDED,
        source=publication.source,
        actor_id=publication.actor_id,
        created_at=publication.created_at,
        payload={
            **row,
            "generation_id": publication.payload["generation_id"],
            "operation_id": journal.operation_id,
        },
    )
    if optimized:
        duplicate_summary_members(case, journal, unit)
    for summary_id in (17, "", None):
        payload = dict(unit.payload) | {"summary_id": summary_id}
        if summary_id is None:
            del payload["summary_id"]
        with case.provider.session() as session, session.transaction():
            session.events.append(
                event_type=unit.event_type,
                source=unit.source,
                actor_id=unit.actor_id,
                payload=payload,
            )
        with case.assertRaises(ContextBudgetError):
            case._reusable_summary()


def duplicate_summary_members(case, journal, unit):
    """Duplicate keys must stay candidates in both parser orderings."""

    class RolledBack(Exception):
        pass

    original = dict(unit.payload)
    for field, values in (
        ("summary_id", (None, "fixture.summary")),
        ("operation_id", ("foreign-operation", journal.operation_id)),
    ):
        for ordered in (values, values[::-1]):
            payload = original | (
                {"summary_id": "fixture.summary"} if field == "operation_id" else {}
            )
            pairs = [(key, value) for key, value in payload.items() if key != field]
            pairs.extend((field, value) for value in ordered)
            text = (
                "{"
                + ",".join(
                    json.dumps(key) + ":" + json.dumps(to_json_compatible(value))
                    for key, value in pairs
                )
                + "}"
            )
            rejected_identity = False
            # Append deliberately ambiguous fixture evidence, then roll it back.
            # Existing canonical events and append-only protection stay intact.
            with (
                case.assertRaises(RolledBack),
                case.provider.session() as session,
                session.transaction(),
            ):
                dialect = type(session.events).__module__.split(".")[2]
                sql = (
                    "INSERT INTO events (id,event_type,actor_id,source,payload_json,created_at) "
                    "VALUES (:event_id,:kind,:actor,:source,:body,:created_at)"
                )
                parameters = dict(
                    event_id=str(uuid4()),
                    kind=unit.event_type,
                    actor=unit.actor_id,
                    source=unit.source,
                    body=text,
                    created_at=unit.created_at,
                )
                if dialect == "sqlite":
                    session._connection.execute(sql, parameters)
                else:
                    if dialect != "oracle":
                        for name in parameters:
                            sql = sql.replace(":" + name, "%(" + name + ")s")
                    if dialect == "sqlserver":
                        sql = sql.replace("INTO events", "INTO [__core__].events")
                    if dialect == "postgresql":
                        session._connection.execute(sql, parameters).close()
                    else:
                        try:
                            import_module(
                                f"branespace.data_layer.{dialect}.database.statements"
                            ).execute(
                                session._connection,
                                sql,
                                parameters,
                                **({"clob_parameters": ("body",)} if dialect == "oracle" else {}),
                            )
                        except Exception as error:
                            if dialect != "sqlserver" or field != "operation_id":
                                raise
                            import pyodbc

                            # Its persisted identity locator uses the existing
                            # strict scalar decoder. Two string identities are
                            # rejected before the row can enter the event log.
                            case.assertIsInstance(error, pyodbc.Error)
                            case.assertEqual(error.args[0], "21000")
                            case.assertRegex(error.args[1], r"\(512\)")
                            rejected_identity = True
                            raise RolledBack from error
                candidates = session.conversations.read_context_operation_candidates(
                    conversation_id=case.conversation,
                    model_target=case.target,
                    compaction_provider_id="compaction.provider",
                    compaction_revision=None,
                    profile_revision="profile-r1",
                    prefer_summary_candidates=True,
                )
                case.assertIn(
                    journal.operation_id, [event.payload["operation_id"] for event in candidates]
                )
                raise RolledBack
            if rejected_identity:
                with case.provider.session(readonly=True) as session, session.read_snapshot():
                    case.assertIsNone(session.events.get_event(parameters["event_id"]))


def lookup_work_stays_bounded(case):
    from dataclasses import replace

    from branespace.data_layer.sqlite.transactions.resources import SQLiteConnectionOwner
    from tests.integration.relevance.performance.meter import SQLiteMeter

    _, summary = case._publish_summary()
    meter = SQLiteMeter(progress_interval=10)
    with meter.enabled():
        owner = SQLiteConnectionOwner(case.provider.path)
        case.provider = replace(case.provider, connection_owner=owner)
        try:
            case.assertEqual(case._reusable_summary()[0], (summary,))
            with meter.measure("before"):
                case.assertEqual(case._reusable_summary()[0], (summary,))
            for index in range(64):
                ContextJournal.begin(
                    storage_provider=case.provider,
                    principal=case.principal,
                    conversation_id=case.conversation,
                    actor_id="fixture",
                    require_authority=lambda session, **_: session.require_coherent_read(),
                    model_target=case.target,
                    compaction_provider_id="other.compactor",
                    profile_revision="other-profile",
                    turn_id=f"unrelated-{index}",
                    process_generation="process",
                )
            with meter.measure("after"):
                case.assertEqual(case._reusable_summary()[0], (summary,))
        finally:
            owner.close()
    report = meter.report()
    case.assertTrue(report["valid"])
    case.assertEqual(report["lifecycle"]["live"], 0)
    before, after = report["windows"]

    def reads(window):
        return sum(window["statements"].get(kind, 0) for kind in ("SELECT", "WITH"))

    case.assertEqual(reads(before), reads(after))
    case.assertLessEqual(after["vm_steps_approx"], before["vm_steps_approx"] + 256)
