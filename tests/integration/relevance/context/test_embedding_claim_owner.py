"""Complete selected planning belongs to the actual bound embedding claim."""

import inspect
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.app.services.extensions.management.settings.commands import replace_plugin_settings
from branespace.app.services.models.embedding.bound_operation import _BoundEmbeddingOperation
from branespace.app.services.relevance.maintenance import worker_protocol
from branespace.app.services.relevance.runtime import embedding_handoff
from branespace.data_layer.common.transactions.connections import ConnectionOwner
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)
from tests.integration.relevance.context import test_embedding_source_eligibility
from tests.integration.relevance.runtime.test_selected_worker import VECTOR


class EmbeddingClaimOwnerTests(unittest.TestCase):
    worker = test_embedding_source_eligibility.EmbeddingSourceEligibilityTests.worker
    mutate_and_prove = (
        test_embedding_source_eligibility.EmbeddingSourceEligibilityTests.mutate_and_prove
    )

    def test_one_complete_claim_matches_ordinary_effect_and_removes_sibling_acquisitions(self):
        results = {}
        for owned in (False, True):
            with self.worker() as (case, service, _), self.subTest(owned=owned):
                meter = PortableDriverCalls(root=Path(__file__).resolve().parents[4])
                acquire, claim = ConnectionOwner.lease, worker_protocol.claim_inputs
                validate = embedding_handoff._require_claim_plan
                acquisitions, adopted, phases = [], [], []

                def leased(owner, *args, _acquire=acquire, _acquisitions=acquisitions, **options):
                    _acquisitions.append(options["readonly"])
                    return _acquire(owner, *args, **options)

                def selected(*, _claim=claim, _adopted=adopted, _owned=owned, **options):
                    result = _claim(**options)
                    _adopted.append(result is not None)
                    return result if _owned else None

                def inspected(
                    planner,
                    resolver,
                    record,
                    prepared,
                    request,
                    storage,
                    current,
                    *,
                    _validate=validate,
                    _phases=phases,
                ):
                    phase = storage.source.session.transactions._storage_phase
                    self.assertIsNotNone(storage.scope)
                    self.assertIs(phase.scope, storage.scope)
                    _phases.append(phase)
                    return _validate(planner, resolver, record, prepared, request, storage, current)

                with (
                    patch.object(ConnectionOwner, "lease", leased),
                    patch.object(worker_protocol, "claim_inputs", selected),
                    patch.object(embedding_handoff, "_require_claim_plan", inspected),
                    meter.enabled(),
                    meter.measure("selected.apply"),
                ):
                    attempt = service.run_once()
                self.assertEqual(adopted, [True])
                self.assertEqual(str(attempt.state), "applied", attempt)
                self.assertEqual(len(phases), int(owned))
                self.assertTrue(all(phase._closed for phase in phases))
                effects = case._embedding_facts(attempt.job_id)
                self.assertEqual(effects, ((1, 1, 0), 1, ("completed",), 1))
                self.assertEqual(case.call_log.read_text().splitlines(), ["called"])
                report = meter.report()
                results[str(owned)] = {
                    "acquisitions": len(acquisitions),
                    "executes": report["windows"]["selected.apply"]["product"]["execute"],
                    "effects": effects,
                    "driver_calls": report,
                }
        self.owner_probe = results
        self.assertEqual(results["False"]["effects"], results["True"]["effects"])
        self.assertEqual(results["False"]["acquisitions"] - results["True"]["acquisitions"], 4)
        self.assertLess(results["True"]["executes"], results["False"]["executes"])

    def test_archive_after_handoff_before_claim_acquisition_refuses_without_started(self):
        with self.worker() as (case, service, message_id):
            claim, changed, inspected = _BoundEmbeddingOperation.claim, [], []
            validate = embedding_handoff._require_claim_plan

            def before(operation):
                self.assertIsNotNone(operation.inputs.inspect_claim)
                self.mutate_and_prove(case, message_id, archived=True)
                changed.append(True)
                return claim(operation)

            def inspect(*args):
                inspected.append(True)
                return validate(*args)

            with (
                patch.object(_BoundEmbeddingOperation, "claim", before),
                patch.object(embedding_handoff, "_require_claim_plan", inspect),
            ):
                attempt = service.run_once()
            self.assertEqual(changed, [True])
            self.assertEqual(inspected, [True])
            self.assertEqual(str(attempt.state), "retry")
            self.assertFalse(case.call_log.exists())
            self.assertEqual(
                case._embedding_facts(attempt.job_id), ((0, 0, 0), 0, ("reserved",), 0)
            )

    def test_committed_equal_settings_change_back_before_claim_refuses(self):
        with self.worker() as (case, service, _):
            claim, changed, revisions = _BoundEmbeddingOperation.claim, [], []

            def before(operation):
                self.assertIsNotNone(operation.inputs.inspect_claim)
                previous = case.settings
                revisions.append(previous.revision)
                for _ in range(2):
                    previous = replace_plugin_settings(
                        home=case.home,
                        plugin_source_roots=(case.catalog,),
                        plugin_id=VECTOR,
                        settings=case.settings.settings,
                        expected_revision=previous.revision,
                        command_origin="local.cli",
                        storage_provider=case.storage,
                    )
                    revisions.append(previous.revision)
                with case.storage.session(readonly=True) as session, session.read_snapshot():
                    current = session.settings.get(plugin_id=VECTOR)
                    self.assertEqual(current.settings, case.settings.settings)
                    self.assertEqual(current.revision, revisions[-1])
                    events = tuple(session.events.get_event(revision) for revision in revisions)
                    self.assertTrue(all(event is not None for event in events))
                    self.assertEqual(tuple(event.id for event in events), tuple(revisions))
                    self.assertEqual(len(set(revisions)), 3)
                    self.assertLess(events[0].sequence, events[1].sequence)
                    self.assertLess(events[1].sequence, events[2].sequence)
                changed.append(True)
                return claim(operation)

            with patch.object(_BoundEmbeddingOperation, "claim", before):
                attempt = service.run_once()
            self.assertEqual(changed, [True])
            self.assertEqual(str(attempt.state), "retry")
            self.assertFalse(case.call_log.exists())
            self.assertEqual(
                case._embedding_facts(attempt.job_id), ((0, 0, 0), 0, ("reserved",), 0)
            )

    def test_new_source_count_retires_untouched_claim_before_ordinary_preparation(self):
        with self.worker() as (case, service, _):
            claim, added, states = _BoundEmbeddingOperation.claim, [], []

            def before(operation):
                if not added:
                    self.assertIsNotNone(operation.inputs.inspect_claim)
                    case.message(case.focus, text="A fresh independently committed message")
                    added.append(True)
                result = claim(operation)
                states.append((operation.inputs.inspect_claim is not None, operation.state, result))
                if operation.state == "unprepared":
                    with case.storage.session(readonly=True) as session, session.read_snapshot():
                        self.assertEqual(
                            session.events.list_events_by_type(
                                event_types=("kernel.model.embedding.started",),
                            ),
                            [],
                        )
                return result

            with patch.object(_BoundEmbeddingOperation, "claim", before):
                attempt = service.run_once()
            self.assertEqual(added, [True])
            self.assertEqual(
                states, [(True, "unprepared", "unavailable"), (False, "claimed", None)]
            )
            self.assertEqual(str(attempt.state), "applied", attempt)
            self.assertEqual(case.call_log.read_text().splitlines(), ["called"])
            self.assertEqual(
                case._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("completed",), 1)
            )

    def test_unconfirmed_empty_claim_cleanup_never_enters_ordinary_fallback(self):
        with self.worker() as (case, service, _):
            from branespace.app.services.models.embedding.bound_operation import (
                _EmbeddingPreparationRequired,
            )

            acquire = type(case.storage).phase_session
            requested, closed, states = [], [], []
            claim = _BoundEmbeddingOperation.claim

            def needs_callback(*args):
                requested.append(True)
                raise _EmbeddingPreparationRequired

            @contextmanager
            def unconfirmed(provider, **options):
                with acquire(provider, **options) as owner:
                    yield owner
                if requested and not closed:
                    closed.append(True)
                    owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

            def observe(operation):
                result = claim(operation)
                states.append((operation.state, operation.failure))
                return result

            with (
                patch.object(embedding_handoff, "_require_claim_plan", needs_callback),
                patch.object(type(case.storage), "phase_session", unconfirmed),
                patch.object(_BoundEmbeddingOperation, "claim", observe),
            ):
                attempt = service.run_once()
            self.assertEqual(requested, [True])
            self.assertEqual(closed, [True])
            self.assertEqual(states, [("failed", "outcome_unknown")])
            self.assertEqual(str(attempt.state), "retry")
            self.assertFalse(case.call_log.exists())
            self.assertEqual(
                case._embedding_facts(attempt.job_id), ((0, 0, 0), 0, ("reserved",), 0)
            )

    def test_self_restoring_custom_lookup_keeps_the_whole_ordinary_path(self):
        with self.worker() as (case, service, _):
            planner_type = type(service._planner)
            lookup = planner_type.__getattribute__
            calls, adopted = [], []
            select = worker_protocol.claim_inputs

            def custom(owner, name):
                method = lookup(owner, name)
                if name != "_prepare_record_authorization":
                    return method

                def callback(*args, **options):
                    observed = options.get("observation")
                    scope = None if observed is None else observed.storage.scope
                    calls.append("writer" if scope is not None else "ordinary")
                    if scope is not None:
                        planner_type.__getattribute__ = lookup
                    return method(*args, **options)

                return callback

            def selected(**options):
                result = select(**options)
                adopted.append(result is not None)
                return result

            with (
                patch.object(planner_type, "__getattribute__", custom),
                patch.object(worker_protocol, "claim_inputs", selected),
            ):
                attempt = service.run_once()
            self.owner_probe = {"lookup_calls": calls, "adopted": adopted}
            self.assertTrue(calls)
            self.assertNotIn("writer", calls)
            self.assertEqual(adopted, [False])
            self.assertEqual(str(attempt.state), "applied", attempt)
            self.assertEqual(
                case._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("completed",), 1)
            )

    def test_custom_mounted_scope_lookup_never_runs_in_claim(self):
        with self.worker() as (case, service, _):
            mounted_type = type(case.mounted)
            lookup, calls, adopted = mounted_type.__getattribute__, [], []
            select = worker_protocol.claim_inputs

            def custom(owner, name):
                method = lookup(owner, name)
                if name != "open_operation_scope":
                    return method

                def callback():
                    frame, inside = inspect.currentframe(), False
                    while frame is not None:
                        inside |= frame.f_code.co_name == "_require_claim_plan"
                        frame = frame.f_back
                    calls.append("writer" if inside else "ordinary")
                    return method()

                return callback

            def selected(**options):
                result = select(**options)
                adopted.append(result is not None)
                return result

            with (
                patch.object(mounted_type, "__getattribute__", custom),
                patch.object(worker_protocol, "claim_inputs", selected),
            ):
                attempt = service.run_once()
            self.assertTrue(calls)
            self.assertNotIn("writer", calls)
            self.assertEqual(adopted, [False])
            self.assertEqual(str(attempt.state), "applied", attempt)
            self.assertEqual(
                case._embedding_facts(attempt.job_id), ((1, 1, 0), 1, ("completed",), 1)
            )
