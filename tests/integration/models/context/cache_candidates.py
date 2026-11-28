"""Summary-candidate scenarios shared by the existing native journal fixtures."""

import json
from importlib import import_module
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.models.context import readback
from branespace.app.services.models.context.journal import ContextJournal, _brane, _link
from branespace.app.services.models.context.readback import read_generation
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.model_context.budgets import ContextBudgetError
from branespace.kernel.domain.model_context.compaction import (
    ContextSourceSpan,
    ContextUnit,
    SummaryDerivation,
)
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


class SummaryCandidateContract:
    def test_summary_cache_skips_raw_bodies_and_keeps_inherited_summaries(self):
        from unittest.mock import Mock

        raw = self.begin()
        raw.publish(
            (self.original,),
            (),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: None,
        )
        read = Mock(side_effect=self.read_source)
        self.assertIsNone(read_generation(raw, read_source=read, summaries_only=True))
        read.assert_not_called()
        first = self.begin()
        summary = ContextUnit("summary", "Facts.", "summary", (self.source,), True, False)
        publication = first.publish(
            (summary,),
            (SummaryDerivation(summary, (self.original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: None,
        )
        summaries = publication.summaries
        inherited = self.begin()
        inherited.publish(
            (summary,),
            (),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: None,
            summary_sources=summaries,
        )
        self.assertEqual(
            read_generation(inherited, read_source=read, summaries_only=True)[1], (summary,)
        )
        read.assert_called()

    def test_reusable_generation_keeps_source_reads_in_one_selected_snapshot(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.app.services.models.context import readback
        from branespace.app.services.models.context.cache import reusable_context

        journal = self.begin()
        summary = ContextUnit("summary", "Facts.", "summary", (self.source,), True, False)
        journal.publish(
            (summary,),
            (SummaryDerivation(summary, (self.original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: None,
        )
        sessions, sources = [], []

        def require_owner(session):
            session.require_coherent_read()
            sessions.append(session)

        def read_source(session, source):
            self.assertIs(session, sessions[0])
            sources.append(source)
            return self.read_source(session, source)

        owner = SimpleNamespace(
            storage_provider=self.provider,
            principal=self.principal,
            conversation_id=self.conversation,
            require_current=lambda: None,
            require_in_session=require_owner,
            read_source=read_source,
        )
        with (
            patch.object(readback, "_summary_text", wraps=readback._summary_text) as summary_reads,
        ):
            units, summaries = reusable_context(
                owner,
                (self.original,),
                target=self.target,
                compactor=SimpleNamespace(
                    provider_id="compaction.provider",
                    configuration_revision=None,
                    require_in_session=lambda session, **_: owner.require_in_session(session),
                ),
                profile_revision="profile-r1",
            )
        self.assertEqual(units, (summary,))
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sources, [self.source])
        self.assertIn(summary.handle, summaries)
        self.assertEqual(summary_reads.call_count, 1)
        self.assertIs(summary_reads.call_args.args[0], sessions[0])

    def _reusable_summary(self):
        from types import SimpleNamespace

        from branespace.app.services.models.context.cache import reusable_context

        owner = SimpleNamespace(
            storage_provider=self.provider,
            principal=self.principal,
            conversation_id=self.conversation,
            require_current=lambda: None,
            require_in_session=lambda session: session.require_coherent_read(),
            read_source=self.read_source,
        )
        return reusable_context(
            owner,
            (self.original,),
            target=self.target,
            compactor=SimpleNamespace(
                provider_id="compaction.provider",
                configuration_revision=None,
                require_in_session=lambda session, **_: owner.require_in_session(session),
            ),
            profile_revision="profile-r1",
        )

    def _publish_summary(self):
        journal = self.begin()
        summary = ContextUnit("summary", "Facts.", "summary", (self.source,), True, False)
        journal.publish(
            (summary,),
            (SummaryDerivation(summary, (self.original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=self.validate,
            require_authority=lambda session, **_: None,
        )
        return journal, summary

    def test_candidate_lookup_excludes_unrelated_corrupt_graph_but_rejects_matching_graph(self):

        from branespace.kernel.domain.model_context.persistence import (
            CONVERSATION_CONTEXT_OPERATION,
        )

        selected, summary = self._publish_summary()
        other = ContextJournal.begin(
            storage_provider=self.provider,
            principal=self.principal,
            conversation_id=self.conversation,
            actor_id="fixture",
            require_authority=lambda session, **_: session.require_coherent_read(),
            model_target=self.target,
            compaction_provider_id="other.compactor",
            profile_revision="profile-r1",
            turn_id="other",
            process_generation="process",
        )
        with self.provider.session() as session, session.transaction() as scope:
            _link(
                session,
                scope,
                CONVERSATION_CONTEXT_OPERATION,
                None,
                ("wrong-role", "brane", self.conversation),
                ("operation", "brane", other.operation_id),
            )
        self.assertEqual(self._reusable_summary()[0], (summary,))
        with self.provider.session() as session, session.transaction() as scope:
            _link(
                session,
                scope,
                CONVERSATION_CONTEXT_OPERATION,
                None,
                ("wrong-role", "brane", self.conversation),
                ("operation", "brane", selected.operation_id),
            )
        with self.assertRaises(ResourceAuthorityError):
            self._reusable_summary()

    def test_matching_wrong_source_is_returned_and_rejected(self):
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STARTED

        selected, _ = self._publish_summary()
        with self.provider.session() as session, session.transaction():
            original = session.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STARTED,),
                operation_id=selected.operation_id,
            )[0]
            session.events.append(
                event_type=CONTEXT_OPERATION_STARTED,
                actor_id="fixture",
                source="other.source",
                payload=dict(original.payload) | {"operation_id": str(uuid4())},
            )
        with self.assertRaises(ContextBudgetError):
            self._reusable_summary()

    def test_matching_candidate_missing_nullable_field_is_not_filtered_out(self):
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STARTED

        selected, _ = self._publish_summary()
        with self.provider.session() as session, session.transaction():
            original = session.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STARTED,),
                operation_id=selected.operation_id,
            )[0]
            payload = dict(original.payload) | {"operation_id": str(uuid4())}
            del payload["compaction_revision"]
            malformed = session.events.append(
                event_type=CONTEXT_OPERATION_STARTED,
                actor_id="fixture",
                source=original.source,
                payload=payload,
            )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            candidates = session.conversations.read_context_operation_candidates(
                conversation_id=self.conversation,
                model_target=self.target,
                compaction_provider_id="compaction.provider",
                compaction_revision=None,
                profile_revision="profile-r1",
                limit=1,
            )
            self.assertEqual(candidates, (malformed,))
        with self.assertRaises(ContextBudgetError):
            self._reusable_summary()

    def test_duplicate_start_with_other_binding_cannot_hide_outside_candidate_page(self):
        from branespace.kernel.domain.model_context.budgets import ContextBudgetError
        from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STARTED

        selected, _ = self._publish_summary()
        with self.provider.session() as session, session.transaction():
            original = session.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STARTED,),
                operation_id=selected.operation_id,
            )[0]
            session.events.append(
                event_type=CONTEXT_OPERATION_STARTED,
                actor_id="fixture",
                source=original.source,
                payload=dict(original.payload) | {"profile_revision": "other-profile"},
            )
        with self.assertRaises(ContextBudgetError):
            self._reusable_summary()

    def test_context_candidate_cursor_and_exact_nullable_bindings(self):
        from dataclasses import replace

        first, second = self.begin(), self.begin()
        values = dict(
            conversation_id=self.conversation,
            model_target=self.target,
            compaction_provider_id="compaction.provider",
            compaction_revision=None,
            profile_revision="profile-r1",
            limit=1,
        )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            read = session.conversations.read_context_operation_candidates
            page = read(**values)
            self.assertEqual(
                [event.payload["operation_id"] for event in page], [second.operation_id]
            )
            older = read(**values, before_sequence=page[0].sequence)
            self.assertEqual(
                [event.payload["operation_id"] for event in older], [first.operation_id]
            )
            self.assertEqual(read(**(values | {"compaction_revision": "different"})), ())
            self.assertEqual(
                read(**(values | {"model_target": replace(self.target, connection_id=None)})), ()
            )
            for invalid in (0, True, -1, 2**63):
                with self.subTest(cursor=invalid), self.assertRaises(ValueError):
                    read(**values, before_sequence=invalid)
            for invalid in (0, True, 101):
                with self.subTest(limit=invalid), self.assertRaises(ValueError):
                    read(**(values | {"limit": invalid}))

    def test_candidate_coordinates_preserve_long_unicode_and_null_values(self):
        from dataclasses import asdict, replace

        from branespace.kernel.domain.model_context.persistence import CONTEXT_OPERATION_STARTED

        selected = self.begin()
        long_value = "fixture-" + "雪🧭" * 2200 + "-end"
        target = replace(
            self.target,
            provider_id=long_value + "provider",
            connection_id=long_value + "connection",
            model_id=long_value + "model",
            revision=long_value + "revision",
        )
        values = dict(
            conversation_id=self.conversation,
            model_target=target,
            compaction_provider_id=long_value + "compactor",
            compaction_revision=long_value + "configuration",
            profile_revision=long_value + "profile",
        )
        with self.provider.session() as session, session.transaction():
            original = session.events.list_events_by_type(
                event_types=(CONTEXT_OPERATION_STARTED,),
                operation_id=selected.operation_id,
            )[0]
            records = []
            for nullable in (False, True):
                payload = dict(original.payload) | {
                    "operation_id": str(uuid4()),
                    "model_target": asdict(
                        replace(target, connection_id=None) if nullable else target
                    ),
                    "compaction_provider_id": values["compaction_provider_id"],
                    "compaction_revision": None if nullable else values["compaction_revision"],
                    "profile_revision": values["profile_revision"],
                }
                records.append(
                    session.events.append(
                        event_type=CONTEXT_OPERATION_STARTED,
                        source=original.source,
                        actor_id="fixture",
                        payload=payload,
                    )
                )
        with self.provider.session(readonly=True) as session, session.read_snapshot():
            read = session.conversations.read_context_operation_candidates
            self.assertEqual(read(**values), (records[0],))
            self.assertEqual(
                read(
                    **(
                        values
                        | {
                            "model_target": replace(target, connection_id=None),
                            "compaction_revision": None,
                        }
                    )
                ),
                (records[1],),
            )
            self.assertEqual(
                read(**(values | {"profile_revision": long_value + "profile-other"})), ()
            )
            self.assertEqual(
                read(**(values | {"model_target": replace(target, model_id=long_value + "other")})),
                (),
            )

    def test_candidate_paging_keeps_older_compatible_coverage(self):
        from unittest.mock import patch

        _, selected = self._publish_summary()
        newer = self.begin()
        with self.provider.session() as session, session.transaction() as scope:
            other_message = _brane(session, scope, self.principal, "core.message", None)
        other_source = ContextSourceSpan(
            other_message, self.source.source_revision, 0, len(self.text)
        )
        original = ContextUnit("other", self.text, "user", (other_source,), True, True)
        summary = ContextUnit(
            "other-summary", "Other facts.", "summary", (other_source,), True, False
        )
        newer.publish(
            (summary,),
            (SummaryDerivation(summary, (original,)),),
            self.measurement,
            budget=self.budget,
            validate_source=lambda session, scope, _: session.require_participants(scope),
            require_authority=lambda session, **_: None,
        )
        with self.provider.session(readonly=True) as session:
            metadata_type = type(session.conversations)
        read = metadata_type.read_context_operation_candidates
        cursors = []

        def page(store, **values):
            cursors.append(values.get("before_sequence"))
            return read(store, **(values | {"limit": 1}))

        def source(session, span):
            session.require_coherent_read()
            self.assertIn(span, (self.source, other_source))
            return self.text

        with (
            patch.object(metadata_type, "read_context_operation_candidates", page),
            patch.object(self, "read_source", source),
        ):
            self.assertEqual(self._reusable_summary()[0], (selected,))
        self.assertEqual(len(cursors), 2)
        self.assertIsNone(cursors[0])
        self.assertGreater(cursors[1], 0)

    def _publish_candidate(self, units, derivations=()):
        self.begin().publish(
            units,
            derivations,
            self.measurement,
            budget=self.budget,
            validate_source=lambda session, scope, _: session.require_participants(scope),
            require_authority=lambda session, **_: None,
        )

    def test_metadata_incompatible_summaries_skip_source_and_summary_body_reads(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.app.services.models.context.cache import reusable_context

        _, selected = self._publish_summary()
        with self.provider.session() as session, session.transaction() as scope:
            other_message = _brane(session, scope, self.principal, "core.message", None)
            third_message = _brane(session, scope, self.principal, "core.message", None)

        split_span = ContextSourceSpan(
            self.message, self.source.source_revision, 0, len(self.text) // 2
        )
        split_original = ContextUnit(
            "split", self.text[: split_span.end], "user", (split_span,), True, True
        )
        split_summary = ContextUnit(
            "split-summary", "Split facts.", "summary", (split_span,), True, False
        )
        self._publish_candidate(
            (split_summary,), (SummaryDerivation(split_summary, (split_original,)),)
        )

        other_source = ContextSourceSpan(
            other_message, self.source.source_revision, 0, len(self.text)
        )
        other_original = ContextUnit("other", self.text, "user", (other_source,), True, True)
        other_summary = ContextUnit(
            "other-summary", "Other facts.", "summary", (other_source,), True, False
        )
        self._publish_candidate(
            (other_summary,), (SummaryDerivation(other_summary, (other_original,)),)
        )

        read_spans = []

        def tracked_read_source(session, span):
            session.require_coherent_read()
            read_spans.append(span)
            return self.text[span.start : span.end]

        owner = SimpleNamespace(
            storage_provider=self.provider,
            principal=self.principal,
            conversation_id=self.conversation,
            require_current=lambda: None,
            require_in_session=lambda session: session.require_coherent_read(),
            read_source=tracked_read_source,
        )
        compactor = SimpleNamespace(
            provider_id="compaction.provider",
            configuration_revision=None,
            _selection=object(),
            require_in_session=lambda session, **_: owner.require_in_session(session),
        )
        with (
            patch.object(readback, "_summary_text", wraps=readback._summary_text) as summary_texts,
            patch.object(
                readback, "_require_summary_coverage", wraps=readback._require_summary_coverage
            ) as summary_covs,
        ):
            units, summaries = reusable_context(
                owner,
                (self.original,),
                target=self.target,
                compactor=compactor,
                profile_revision="profile-r1",
            )
        self.assertEqual(units, (selected,))
        self.assertIn(selected.handle, summaries)
        self.assertEqual(read_spans, [self.source])
        self.assertEqual(summary_texts.call_count, 1)
        self.assertEqual(summary_covs.call_count, 1)

        third_source = ContextSourceSpan(
            third_message, self.source.source_revision, 0, len(self.text)
        )
        third_unit = ContextUnit("third", self.text, "user", (third_source,), True, True)
        read_spans.clear()
        with (
            patch.object(readback, "_summary_text", wraps=readback._summary_text) as summary_texts,
            patch.object(
                readback, "_require_summary_coverage", wraps=readback._require_summary_coverage
            ) as summary_covs,
        ):
            units, summaries = reusable_context(
                owner,
                (third_unit,),
                target=self.target,
                compactor=compactor,
                profile_revision="profile-r1",
            )
        self.assertEqual((units, summaries), ((third_unit,), {}))
        self.assertEqual(read_spans, [])
        self.assertEqual(summary_texts.call_count, 0)
        self.assertEqual(summary_covs.call_count, 0)

    def test_early_coverage_rejection_still_rejects_corrupt_candidates(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from branespace.app.services.models.context.cache import reusable_context
        from branespace.data_layer.common.agent_custody.context_journal import publication

        _, selected = self._publish_summary()
        with (
            patch.object(readback, "_summary_text", return_value="Tampered summary text."),
            self.assertRaisesRegex(ContextBudgetError, "does not match its publication"),
        ):
            self._reusable_summary()

        with self.provider.session() as session, session.transaction() as scope:
            tail_message = _brane(session, scope, self.principal, "core.message", None)
            other_message = _brane(session, scope, self.principal, "core.message", None)
        tail_source = ContextSourceSpan(
            tail_message, self.source.source_revision, 0, len(self.text)
        )
        tail_unit = ContextUnit("tail", self.text, "user", (tail_source,), True, True)
        self._publish_candidate(
            (selected, tail_unit), (SummaryDerivation(selected, (self.original,)),)
        )

        def tampered_tail_source(session, span):
            session.require_coherent_read()
            return "Corrupted tail body." if span == tail_source else self.text

        owner = SimpleNamespace(
            storage_provider=self.provider,
            principal=self.principal,
            conversation_id=self.conversation,
            require_current=lambda: None,
            require_in_session=lambda session: session.require_coherent_read(),
            read_source=tampered_tail_source,
        )
        compactor = SimpleNamespace(
            provider_id="compaction.provider",
            configuration_revision=None,
            _selection=object(),
            require_in_session=lambda session, **_: owner.require_in_session(session),
        )
        with self.assertRaisesRegex(ContextBudgetError, "does not match its publication"):
            reusable_context(
                owner,
                (self.original, tail_unit),
                target=self.target,
                compactor=compactor,
                profile_revision="profile-r1",
            )

        other_source = ContextSourceSpan(
            other_message, self.source.source_revision, 0, len(self.text)
        )
        other_original = ContextUnit("other", self.text, "user", (other_source,), True, True)
        other_summary = ContextUnit(
            "other-summary", "Other facts.", "summary", (other_source,), True, False
        )
        original_record = publication.publication_record
        with patch.object(
            publication,
            "publication_record",
            lambda *args: original_record(*args) | {"digest": "sha256:" + "0" * 64},
        ):
            self._publish_candidate(
                (other_summary,), (SummaryDerivation(other_summary, (other_original,)),)
            )
        with self.assertRaises(ContextBudgetError):
            self._reusable_summary()

    def test_legacy_incompatible_summary_with_malformed_digest_is_rejected(self):
        from branespace.app.services.models.context.journal import _append
        from branespace.kernel.domain.model_context.persistence import (
            CONTEXT_GENERATION_BRANE,
            CONTEXT_SUMMARY_BRANE,
            GENERATION_UNIT,
            OPERATION_CONTEXT_GENERATION,
        )

        self._publish_summary()
        legacy = self.begin()
        with self.provider.session() as session, session.transaction() as scope:
            other_message = _brane(session, scope, self.principal, "core.message", None)
            summary_id = _brane(
                session, scope, self.principal, CONTEXT_SUMMARY_BRANE, "compaction.provider"
            )
            generation_id = _brane(
                session, scope, self.principal, CONTEXT_GENERATION_BRANE, "compaction.provider"
            )
            _link(
                session,
                scope,
                OPERATION_CONTEXT_GENERATION,
                "compaction.provider",
                ("operation", "brane", legacy.operation_id),
                ("generation", "brane", generation_id),
            )
            unit_event = _append(
                session,
                scope,
                CONTEXT_UNIT_RECORDED,
                "compaction.provider",
                {
                    "operation_id": legacy.operation_id,
                    "generation_id": generation_id,
                    "position": 0,
                    "source_position": 0,
                    "handle": "legacy-bad-digest",
                    "role": "summary",
                    "compactable": True,
                    "splittable": False,
                    "content_digest": "not-a-sha256-digest",
                    "summary_id": summary_id,
                    "source_id": other_message,
                    "source_revision": self.source.source_revision,
                    "start": 0,
                    "end": len(self.text),
                },
            )
            _link(
                session,
                scope,
                GENERATION_UNIT,
                "compaction.provider",
                ("generation", "brane", generation_id),
                ("unit", "brane", summary_id),
                ("position", "event", unit_event.id),
            )
            _append(
                session,
                scope,
                CONTEXT_GENERATION_PUBLISHED,
                "compaction.provider",
                {
                    "operation_id": legacy.operation_id,
                    "generation_id": generation_id,
                    "unit_count": 1,
                    "summary_count": 1,
                },
            )
        with self.assertRaises(ContextBudgetError):
            self._reusable_summary()
