"""Names and fixed budgets for the unchanged selected Memory-turn fixture.

This module instruments existing owners. It does not join sessions, feed facts,
change callbacks, or allow a helper to acquire merely because it has a row name.
Unconverted owners remain attributed violations in the whole-turn census.
"""

import functools
import io
import time
import unittest
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from .acquisition_fence import AcquisitionFence

TARGET_OPERATIONS = 19
BUDGET_ROWS = (
    "worker.admission",
    "recall.claim",
    "recall.generation",
    "embedding.claim",
    "embedding.settle",
    "recall.page",
    "recall.settle",
    "model.context.inputs",
    "context.begin",
    "context.progress",
    "context.publish",
    "model.claim",
    "model.settle",
    "worker.terminal",
    "observe.claim",
    "observe.generation",
    "observe.reserve_decline",
    "observe.settle",
    "turn.publish",
)
# Exact known owners only. Extra currentness, delivery and receipt acquisitions
# remain explicit violations until their complete operation is converted.
_RUN_ROWS = {
    "run.initialize": "worker.admission",
    "move.intent": "recall.claim",
    "move.terminal": "recall.settle",
    "model_move_start_command": "model.claim",
    "model_move_settle": "model.settle",
    "run_terminal_commit": "worker.terminal",
    "memory_observation_claim": "observe.claim",
    "memory_observation_terminal": "observe.settle",
}
# 2026-11-06: publication validates its new canonical turn in the original writer.
# Full capture 30/597/6 after the combined personal-turn receipt acquisition;
# the independent 19-operation target stays open.
BEST_DATABASE_UNITS = 30
BEST_ACQUISITIONS = 30
BEST_CUTS = 30
BEST_EXECUTES = 597
BEST_BATCHES = 6
_CORPUS_ACTIONS = (
    ("recall.generation", ["snapshot"]),
    ("recall.page", ["snapshot", "read_page"]),
    ("observe.generation", ["snapshot"]),
    ("observe.reserve_decline", ["snapshot", "reserve", "decline"]),
)


@contextmanager
def name_operations(meter):
    from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
    from branespace.app.services.memory.provider_databases.corpus_controller import (
        SelectedMemoryCorpusController,
    )
    from branespace.app.services.models.context import cache, journal
    from branespace.app.services.models.embedding.bound_operation import _BoundEmbeddingOperation
    from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
        SQLiteConversationStorageProvider,
    )

    with ExitStack() as patches:

        def phase_wrapper(original):
            @contextmanager
            @functools.wraps(original)
            def phase(owner, operation):
                with (
                    meter.operation(
                        operation,
                        owner=owner,
                        provider=owner.provider,
                        budget_row=_RUN_ROWS.get(operation),
                    ),
                    original(owner, operation) as value,
                ):
                    yield value

            return phase

        for name in ("read", "write"):
            patches.enter_context(
                patch.object(RunStorage, name, phase_wrapper(getattr(RunStorage, name)))
            )

        def facts_wrapper(original, name, row):
            @functools.wraps(original)
            def read(owner, *args, **kwargs):
                from branespace.kernel.domain.extensions.runtime import MoveState
                from branespace.kernel.ports.tools.currentness import (
                    FunctionToolMoveCurrentnessRequest,
                )

                delivery = (
                    name == "currentness_facts"
                    and args
                    and type(args[0]) is FunctionToolMoveCurrentnessRequest
                    and MoveState.RUNNING not in args[0].move_states
                )
                with meter.operation(
                    "callback.delivery" if delivery else name,
                    owner=owner,
                    provider=owner.provider,
                    budget_row=None if delivery else row,
                ):
                    return original(owner, *args, **kwargs)

            return read

        for name, row in (("currentness_facts", "model.context.inputs"),):
            patches.enter_context(
                patch.object(RunStorage, name, facts_wrapper(getattr(RunStorage, name), name, row))
            )

        def embedding_wrapper(original, row):
            @functools.wraps(original)
            def owned(owner, *args, **kwargs):
                with meter.operation(row, owner=owner, provider=owner.provider, budget_row=row):
                    return original(owner, *args, **kwargs)

            return owned

        for method, row in (("claim", "embedding.claim"), ("settle", "embedding.settle")):
            patches.enter_context(
                patch.object(
                    _BoundEmbeddingOperation,
                    method,
                    embedding_wrapper(getattr(_BoundEmbeddingOperation, method), row),
                )
            )

        transaction = SelectedMemoryCorpusController.with_transaction

        @functools.wraps(transaction)
        def corpus(owner, work):
            purpose = owner.purpose
            rows = {
                "recall": ("recall.generation", "recall.page"),
                "observe": ("observe.generation", "observe.reserve_decline"),
            }.get(purpose, ())
            prior = sum(r["name"] == "corpus." + purpose for r in meter.operations)
            row = rows[prior] if prior < len(rows) else None
            with meter.operation(
                "corpus." + purpose, owner=owner, provider=owner._provider, budget_row=row
            ):
                return transaction(owner, work)

        patches.enter_context(
            patch.object(SelectedMemoryCorpusController, "with_transaction", corpus)
        )
        dispatch = SelectedMemoryCorpusController._dispatch

        @functools.wraps(dispatch)
        def corpus_action(owner, session, scope, action, **kwargs):
            operation = meter._operation.get()
            if operation is not None:
                operation.setdefault("corpus_actions", []).append(action)
            return dispatch(owner, session, scope, action, **kwargs)

        patches.enter_context(
            patch.object(SelectedMemoryCorpusController, "_dispatch", corpus_action)
        )

        def command_wrapper(original, row):
            @functools.wraps(original)
            def command(provider, *args, **kwargs):
                with meter.operation(row, owner=provider, provider=provider, budget_row=row):
                    return original(provider, *args, **kwargs)

            return command

        for name, row in (("record_context_progress", "context.progress"),):
            patches.enter_context(
                patch.object(
                    SQLiteConversationStorageProvider,
                    name,
                    command_wrapper(getattr(SQLiteConversationStorageProvider, name), row),
                )
            )

        # A cache miss begins the journal in the lookup writer. On a hit,
        # ContextJournal.begin below still owns a separate acquisition.
        journal_transaction = cache._journal_transaction

        @contextmanager
        @functools.wraps(journal_transaction)
        def lookup_and_begin(provider, **kwargs):
            with (
                meter.operation(
                    "context.begin", owner=provider, provider=provider, budget_row="context.begin"
                ),
                journal_transaction(provider, **kwargs) as value,
            ):
                yield value

        patches.enter_context(patch.object(cache, "_journal_transaction", lookup_and_begin))
        begin = journal.ContextJournal.begin.__func__

        @functools.wraps(begin)
        def context_begin(cls, *, storage_provider, **kwargs):
            with meter.operation(
                "context.begin",
                owner=storage_provider,
                provider=storage_provider,
                budget_row="context.begin",
            ):
                return begin(cls, storage_provider=storage_provider, **kwargs)

        patches.enter_context(
            patch.object(journal.ContextJournal, "begin", classmethod(context_begin))
        )
        publish = journal.ContextJournal.publish

        @functools.wraps(publish)
        def context_publication(owner, *args, **kwargs):
            with meter.operation(
                "context.publish",
                owner=owner,
                provider=owner.provider,
                budget_row="context.publish",
            ):
                return publish(owner, *args, **kwargs)

        patches.enter_context(patch.object(journal.ContextJournal, "publish", context_publication))

        from branespace.app.services.agents.sessions.lifecycle import completion

        complete = completion.complete_sequential_turn

        @functools.wraps(complete)
        def turn_publication(*args, **kwargs):
            provider = kwargs["storage_provider"]
            with meter.operation(
                "turn.publish", owner=provider, provider=provider, budget_row="turn.publish"
            ):
                return complete(*args, **kwargs)

        patches.enter_context(
            patch.object(completion, "complete_sequential_turn", turn_publication)
        )
        yield


def capture_memory_turn(*, strict=False):
    from branespace.data_layer.common.memory_corpus import coordination
    from tests.integration.agents.function_tools.native_storage import test_memory

    meter = AcquisitionFence(strict=strict, budget_rows=BUDGET_ROWS)
    original = test_memory.execute_function_tool_cli_turn
    case = test_memory.SQLiteMemoryTests(
        "test_memory_corpus_and_conversation_use_the_same_selected_database"
    )
    state = None
    active = False
    locks = []
    acquire_lock = coordination._acquire_file_fence

    def file_lock(*args, **kwargs):
        started = time.monotonic()
        result = acquire_lock(*args, **kwargs)
        if active:
            locks.append(
                dict(
                    kind=kwargs["fence_kind"],
                    exclusive=kwargs["exclusive"],
                    elapsed_seconds=time.monotonic() - started,
                )
            )
        return result

    @functools.wraps(original)
    def measured(*args, **kwargs):
        nonlocal state, active
        with meter.turn(case.provider):
            active = True
            try:
                result = original(*args, **kwargs)
                state = result.state.value
                return result
            finally:
                active = False

    # Keep failure diagnostics separate from SQL evidence; the fixture uses
    # synthetic inputs only. Its own assertion verifies real publication.
    output = io.StringIO()
    instrumentation_failure = None
    result = unittest.TestResult()
    try:
        with (
            meter.enabled(),
            name_operations(meter),
            patch.object(test_memory, "execute_function_tool_cli_turn", measured),
            patch.object(coordination, "_acquire_file_fence", file_lock),
        ):
            result = unittest.TextTestRunner(stream=output, verbosity=1).run(case)
    except Exception as error:
        # Preserve incomplete diagnostics; assertions below forbid treating
        # observer failure or a swallowed fence rejection as successful evidence.
        instrumentation_failure = type(error).__name__
    report = meter.acquisition_report()
    report.update(
        complete=result.wasSuccessful() and instrumentation_failure is None,
        instrumentation_failure=instrumentation_failure,
        state=state,
        target=TARGET_OPERATIONS,
        budget_rows=BUDGET_ROWS,
        case=case.id(),
        coordination_file_locks=locks,
    )
    return report, output.getvalue()


def assert_complete_census(case, report):
    case.assertTrue(report["complete"], "The unchanged Memory fixture must succeed in census mode")
    case.assertEqual(report["state"], "completed")
    case.assertEqual(report["observer_errors"], {})
    case.assertEqual(report["counts"]["unattributed"], 0)
    case.assertEqual(
        [(r["kind"], r["exclusive"]) for r in report["coordination_file_locks"]],
        [("provider", False), ("scope", True)] * 2,
        "Both Observe callbacks must retain their provider/scope exclusion",
    )
    coverage = {
        "missing_provider_hook",
        "unobserved_borrow",
        "native_without_acquisition",
        "unclassified_native_call",
        "acquisition_profile_changed",
        "unbounded_script",
        "acquisition_actor_changed",
        "autocommit_batch",
    }
    case.assertFalse(
        [r for r in report["violations"] if r["code"] in coverage],
        "Incomplete acquisition coverage cannot establish the ratchet",
    )
    case.assertEqual(
        tuple(
            (r["budget_row"], r.get("corpus_actions"))
            for r in report["operations"]
            if r["name"].startswith("corpus.")
        ),
        _CORPUS_ACTIONS,
        "Budget labels must match the fixture's unchanged real provider callbacks",
    )


def assert_ratchet(case, report):
    assert_complete_census(case, report)
    case.assertFalse(
        [
            row
            for row in report["acquisitions"]
            if any(site.endswith(":_preseal_model_inference_child") for site in row["sites"])
        ],
        "Inert optional model-child construction must not acquire storage",
    )
    for row in report["operations"]:
        case.assertNotIn(
            row["name"],
            {
                "move.initial",
                "move.prefix",
                "move.delivery",
                "run.callback.delivery",
                "run.callback.currentness",
                "move.intent.readback",
                "move.terminal.readback",
                "memory_observation_claim_readback",
                "memory_observation_effect_readback",
                "memory_observation_terminal_readback",
                "memory_observation_dispatch",
                "memory.callback.delegation",
                "memory_recall_dispatch_intent",
                "memory_observe_provider_readback",
                "run.terminal.delegation",
                "run_terminal_readback",
                "model_move_readback",
                "model_move_receipt",
                "model_context_terminal",
            },
        )
        if row["budget_row"] in {
            "recall.claim",
            "recall.settle",
            "observe.claim",
            "observe.settle",
            "recall.generation",
            "recall.page",
            "observe.generation",
            "observe.reserve_decline",
            "context.begin",
            "context.publish",
            "worker.terminal",
            "embedding.claim",
            "embedding.settle",
            "model.settle",
            "turn.publish",
        } or row["name"] in {"currentness_facts", "callback.delivery"}:
            case.assertEqual(len(row["acquisitions"]), 1, row["budget_row"])
            case.assertEqual(len(row["cuts"]), 1, row["budget_row"])
        if row["name"] == "callback.delivery":
            case.assertIsNone(
                row["budget_row"], "Separate delivery is still outside the 19-row budget"
            )
    case.assertEqual(
        [
            row["budget_row"]
            for row in report["operations"]
            if row["budget_row"]
            in {"embedding.claim", "embedding.settle", "model.settle", "turn.publish"}
        ],
        ["embedding.claim", "embedding.settle", "model.settle", "turn.publish"],
    )
    inspection_reads = [
        row
        for row in report["acquisitions"]
        if row["owner"]
        == "branespace/app/services/agents/runs/function_tools/inspection/runs.py:inspect_function_tool_run"
    ]
    case.assertEqual(
        inspection_reads, [], "Publication validates its receipt inside its own writer"
    )
    memory_events = [
        row
        for row in report["acquisitions"]
        if row["owner"]
        == "branespace/app/services/memory/operation_authority/invocation_events.py:_append_and_confirm"
    ]
    case.assertEqual(memory_events, [], "Observe intent/outcome belong to claim/settlement")
    notifications = [
        row
        for row in report["acquisitions"]
        if any(
            site.startswith("branespace/app/services/governance/notifications/completions.py:")
            and site.endswith(":publish_agent_turn_completion")
            for site in row["sites"]
        )
    ]
    case.assertEqual(notifications, [], "A successful reply must not open the inbox")
    for counter, maximum in (
        ("database_units", BEST_DATABASE_UNITS),
        ("acquisitions", BEST_ACQUISITIONS),
        ("cuts", BEST_CUTS),
        ("executes", BEST_EXECUTES),
        ("batches", BEST_BATCHES),
    ):
        case.assertLessEqual(report["counts"][counter], maximum, counter + " regressed")
