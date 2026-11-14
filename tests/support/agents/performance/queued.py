"""The composer's real queue and concurrent workers on a disposable fixed home."""

import asyncio
from time import monotonic, sleep
from uuid import uuid4

from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
    AppPendingInputEndpoint,
)
from branespace.app.server.features.agents.agent_sessions.polling import AgentWorkPolling


class QueuedWorkers:
    def __init__(self, *, provider, home, sessions, tools, routing, worker):
        self.polling = AgentWorkPolling(provider)
        self.pending = AppPendingInputEndpoint(
            home=home, session=sessions, function_tools=tools, routing=routing,
            work_poll=self.polling.subscribe("pending"),
        )
        self.worker = worker
        worker._work_poll = self.polling.subscribe()
        worker.pending_input_owner = self.pending
        self.started = False

    async def start(self):
        self.polling.start()
        try:
            await self.worker.start()
        except BaseException:
            await asyncio.to_thread(self.polling.stop)
            await asyncio.to_thread(self.pending.close)
            raise
        self.started = True

    async def stop(self):
        if self.started:
            self.started = False
            # Release subscription waits before draining their owners.
            await asyncio.to_thread(self.polling.stop)
            await self.worker.stop()


def submit(fixture, metadata, *, scenario, headers):
    """Use HTTP admission, then await existing owners without extra database polls."""
    session_id = metadata["conversation_id"]
    path = f"/api/v1/agent-sessions/{session_id}"
    body = dict(goal=[dict(type="text", text="Reply READY.")])
    if scenario.startswith("routed_"):
        route = metadata["scenarios"][scenario]
        family = "routing"
        body.update(router_profile_id=route["profile_id"], expected_revision=route["revision"],
                    computer_allowance=1, delegation_lifetime_seconds=600)
    elif scenario == "fixed_tools":
        family = "function_tools"
        body.update(preset_id=metadata["scenarios"]["tool_preset_id"],
                    expected_revision=metadata["scenarios"]["tool_revision"],
                    computer_allowance=1, delegation_lifetime_seconds=600)
    elif scenario == "fixed_basic":
        family = "ordinary"
        body.update(preset_id=metadata["preset_id"], preset_revision=metadata["preset_revision"])
    else:
        raise ValueError("Unknown queued fixture scenario.")
    input_id = str(uuid4())
    response = fixture.client.post(path + "/inputs", headers=headers,
        json=dict(input_id=input_id, mode="queue", family=family, submission=body))
    if response.status_code != 202:
        raise RuntimeError(f"Synthetic queue HTTP status {response.status_code}: {response.text}")
    pending, deadline = fixture.lifecycle.pending, monotonic() + 90
    while True:
        # Wait only on in-process scheduling. Durable authority remains in the
        # ordinary queue/turn owners, including their normal polling cadence.
        with pending._condition:
            future = pending._futures.get(session_id)
        if future is not None:
            future.result(timeout=max(0.01, deadline - monotonic()))
            break
        if monotonic() >= deadline:
            raise RuntimeError("Synthetic queue did not dispatch its input.")
        sleep(0.01)
    if family == "routing":
        with fixture.routing._lock:
            owners = tuple(fixture.routing._owners.values())
        for _, thread, _ in owners:
            thread.join(max(0.01, deadline - monotonic()))
            if thread.is_alive():
                raise RuntimeError("Synthetic queued router did not settle.")
        response = fixture.client.get(path + "/routing-turns/submission",
            headers={**headers, "Idempotency-Key": "pending-input-" + input_id})
        if response.status_code != 200 or response.json()["state"] != "submitted":
            raise RuntimeError("Synthetic queued router did not accept its destination: " + response.text)
        return response.json()["submission"]["turn"]["turn_id"]
    # Read the exact input receipt, never infer a new turn from a history page.
    with pending.service.content_transaction(readonly=True) as (_, store):
        record = store.get(input_id)
    if record is None or record.turn_id is None:
        raise RuntimeError("Synthetic queued input did not acknowledge its turn.")
    return record.turn_id
