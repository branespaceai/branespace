"""Interleave a Web Shell queue reconciliation with a tool presenter's writer."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event
from uuid import uuid4

from branespace.app.runtime.plugins import snapshot_imports
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.sessions.inputs.service import PendingInputs
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)


def assert_presented_queue_reconciliation_allows_tool_readback(case):
    turn = case.create()
    item = case.record(turn.conversation_id)
    with case.transaction() as (_, store, __):
        pending = store.put(item, content=case.input_content)
        claiming = store.advance(pending, state="dispatching")
        store.advance(claiming, state="running", turn_id=turn.turn_id)
    case._cancel_for_history(turn)
    with case.storage.session(readonly=True) as session, session.read_snapshot():
        history = session.history.current()
    inputs = PendingInputs(
        case.home, execution=PersonalExecutionStorage(case.storage, expected_history=history)
    )
    coordinates = dict(
        host_generation_id=str(uuid4()),
        shell_origin="http://127.0.0.1:5173",
        actor_id="local.node.operator",
        authority_scope="app_home:" + str(case.home),
    )
    registry = InMemoryWebShellPresenterRegistry(**coordinates)
    case.addCleanup(registry.close)
    launch = registry.redeem(
        bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code), **coordinates
    )
    parent_id = launch.presenter_session_id
    parent = registry.resolve_session(presenter_session_id=parent_id, **coordinates)
    job = str(uuid4())
    child = registry.issue_tool_operation_session(
        parent=parent, job_id=job, expires_at=parent.expires_at
    )
    binding = registry.resolve_tool_operation_session(
        job_id=job, presenter_session_id=child.presenter_session_id
    )

    queue_has_writer, tool_contending = Event(), Event()
    visits = []

    def check_surface(session):
        session.require_coherent_read()
        if visits:
            queue_has_writer.set()
            case.assertTrue(tool_contending.wait(30))
        visits.append(
            registry.resolve_active_successor(
                presenter_session_id=parent_id,
                storage_session=session,
                preliminary=True,
                **coordinates,
            )
        )
        case.assertEqual(visits[-1], parent)

    def tool_readback():
        tool_contending.set()
        with (
            closing(RunStorage(case.storage, history)) as run,
            run._tool_revalidation_readback() as phase,
        ):
            phase.require()

    def competing_tool():
        case.assertTrue(queue_has_writer.wait(30))
        gate = snapshot_imports._PLUGIN_RUNTIME_IMPORT_LOCK
        if not gate.acquire(blocking=False):
            tool_contending.set()
            gate.acquire()
        try:
            registry.run_while_tool_operation_session_active(
                job_id=job, binding=binding, operation=tool_readback
            )
        finally:
            gate.release()

    with ThreadPoolExecutor(max_workers=1) as pool:
        tool = pool.submit(competing_tool)
        snapshot = inputs.snapshot(turn.conversation_id, require_surface=check_surface)
        tool.result(timeout=30)
    case.assertEqual(visits, [parent, parent])
    case.assertTrue(snapshot["control"]["paused"])
    case.assertEqual(
        [(i["input_id"], i["reason"]) for i in snapshot["items"]],
        [(item.input_id, "turn_cancelled")],
    )
