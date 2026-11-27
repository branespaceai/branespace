"""Run the actual selected worker with disposable storage and synthetic embedding.

Supply BRANESPACE_RELEVANCE_PLUGIN_ROOT explicitly, pointing at a disposable
source capture. Setup, production transitions, verification, and cleanup have
separate windows; only reconcile/run_once windows form the application workload.
The reported baseline is observation, never a corrected acceptance threshold.

Example:
  BRANESPACE_RELEVANCE_PLUGIN_ROOT=/private/tmp/brane-planner-inputs-plugins \
    .venv/bin/python -B -m tests.integration.relevance.performance.indexing \
    --output /private/tmp/branespace-indexing-observation.json
"""

import argparse
import json
import os
import unittest
from collections import Counter
from contextlib import contextmanager
from functools import wraps
from pathlib import Path
from unittest.mock import patch

from branespace.kernel.domain.extensions.runtime import JobState

from .boundaries import BoundaryMeter
from .meter import SQLiteMeter


@contextmanager
def _observe_boundaries(boundaries):
    from branespace.app.services.governance.capabilities.invocations import membrane
    from branespace.data_layer.common.transactions.phase import DeferredStorageSession
    from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
        SQLiteConversationStorageProvider,
    )

    original = membrane._pre_handler_revalidation_result

    @wraps(original)
    def before_handler(**kwargs):
        result = original(**kwargs)
        if result is None and kwargs["request_envelope"].capability_name == "model.embed":
            # The membrane calls the handler immediately after this successful
            # check; no authority check is bypassed or moved by the observer.
            boundaries.mark("embedding_provider_dispatch")
        return result

    with (
        boundaries.observe(DeferredStorageSession, "admitted_read", kind="phase.read"),
        boundaries.observe(
            DeferredStorageSession, "admitted_read_with_completion", kind="phase.read"
        ),
        boundaries.observe(DeferredStorageSession, "admitted_transaction", kind="phase.write"),
        boundaries.observe(
            SQLiteConversationStorageProvider,
            "projection_operation_session",
            kind="phase.projection_operation",
        ),
        boundaries.observe(
            SQLiteConversationStorageProvider, "phase_session", kind="borrower.primary"
        ),
        patch.object(membrane, "_pre_handler_revalidation_result", before_handler),
    ):
        yield


def _verify(case, authorization):
    route = authorization.source_coordinate.maintenance_route_digest(authorization.sealed_route)
    with case.storage.session(readonly=True) as session, session.read_snapshot():
        record = session.relevance_projections.get_promoted_for_route(route)
        case.assertIsNotNone(record)
        case.assertEqual(session.runtime.get_job(record.job_id).state, JobState.COMPLETED)
        generation = session.relevance_generations.get(job_id=record.job_id)
        case.assertEqual(str(generation.state), "ready")
        case.assertEqual(session.message_vectors.count(job_id=record.job_id), 1)
        started = session.events.list_events_by_type(
            event_types=("kernel.model.embedding.started",)
        )
        completed = session.events.list_events_by_type(
            event_types=("kernel.model.embedding.completed",)
        )
        case.assertEqual(len(started), 1)
        case.assertEqual(len(completed), 1)
        case.assertEqual(started[0].payload["invocation_id"], completed[0].payload["invocation_id"])
    case.assertEqual(case.call_log.read_text().splitlines(), ["called"])


def application_totals(report):
    """Sum production windows only; do not hide any production frame within one."""
    selected = [
        item
        for item in report["windows"]
        if item["name"] == "reconcile" or item["name"].startswith("run_once.")
    ]
    statements = Counter()
    for item in selected:
        statements.update(item["statements"])
    return {
        "statements": dict(statements),
        "sql_read_statements": statements["SELECT"] + statements["WITH"],
        **{
            name: sum(item[name] for item in selected)
            for name in (
                "connections_opened",
                "connections_closed",
                "vm_steps_approx",
                "elapsed_seconds",
                "process_cpu_seconds",
            )
        },
        "connections_live_peak": max(
            (item["connections_live_peak"] for item in selected), default=0
        ),
    }


def run_indexing(*, meter=None, boundaries=None):
    if not os.environ.get("BRANESPACE_RELEVANCE_PLUGIN_ROOT"):
        raise unittest.SkipTest("requires explicit disposable relevance plugin source")
    meter = meter or SQLiteMeter()
    boundaries = boundaries or BoundaryMeter(meter.root, lambda: meter.active_window_name)
    states = []
    with meter.enabled(), _observe_boundaries(boundaries):
        # Module reference avoids exposing another TestCase to test discovery.
        from tests.integration.relevance.runtime import test_selected_worker as fixture

        case = fixture.SQLiteSelectedWorkerTests("runTest")
        primary = None
        try:
            with meter.measure("setup"):
                case.setUp()
                case.prepare()
                authorization = case.authorize()
                service = case.composition.maintenance_runtime.service
            with meter.measure("reconcile"):
                result = service.reconcile()
                case.assertEqual((result.created, result.unavailable), (1, 0))
            for index in range(24):
                with meter.measure(f"run_once.{index + 1}"):
                    result = service.run_once()
                    state = str(result.state)
                    case.assertNotIn(state, ("retry", "outcome_unknown"))
                states.append(state)
                if state == "idle":
                    break
            else:
                raise AssertionError("Worker did not settle within 24 bounded transitions")
            with meter.measure("verification"):
                case.assertIn("promoted", states)
                _verify(case, authorization)
        except BaseException as error:
            primary = error
            raise
        finally:
            try:
                with meter.measure("cleanup"):
                    if not case.doCleanups():
                        raise AssertionError("Disposable fixture cleanup failed")
            except BaseException:
                if primary is None:
                    raise
                primary.add_note("Disposable fixture cleanup failed; inspect cleanup measurement")
    report = meter.report()
    report.update(
        run_status="completed",
        scenario="selected_worker_single_message",
        worker_states=states,
        application=application_totals(report),
        boundaries=boundaries.report(),
    )
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    meter = SQLiteMeter()
    boundaries = BoundaryMeter(meter.root, lambda: meter.active_window_name)
    try:
        report = run_indexing(meter=meter, boundaries=boundaries)
        code = 0
    except BaseException as error:
        report = meter.report()
        report["scenario"] = "selected_worker_single_message"
        report["run_status"] = "failed"
        report["application"] = application_totals(report)
        try:
            report["boundaries"] = boundaries.report()
        except Exception:
            report["valid"] = False
            report["boundary_observer_error"] = "observation_failed"
        report["run_error_type"] = (
            type(error).__name__
            if type(error).__module__ in {"builtins", "sqlite3"}
            else "application_exception"
        )
        code = 130 if isinstance(error, KeyboardInterrupt) else 1
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
