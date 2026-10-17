"""Operator-owned normalization of canonical native preparation events."""

from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import storage_payload_digest
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable

EVENT_SOURCE = "kernel.storage.native_vector_layout"


class LayoutJournal:
    def __init__(self, connection, transactions, request, facts):
        self.connection, self.transactions, self.request = connection, transactions, request
        self.facts = to_json_compatible(facts)
        self.digest = "sha256:" + storage_payload_digest(self.facts)
        self.events = PostgreSQLEventStore(connection, transactions)

    def _payload(self, step):
        return {"request_digest": self.digest, "step": step, **self.facts}

    def _append(self, step, phase):
        return self.events.append(
            event_type=EVENT_SOURCE + "." + phase + ".v1",
            source=EVENT_SOURCE,
            actor_id="local.node.operator",
            payload=self._payload(step),
        )

    def _verify(self, event_id, step, phase):
        event = self.events.get_event(event_id)
        if (
            event is None
            or event.source != EVENT_SOURCE
            or event.actor_id != "local.node.operator"
            or event.event_type != EVENT_SOURCE + "." + phase + ".v1"
            or event.payload != self._payload(step)
        ):
            raise NativeVectorLayoutUnavailable("Native vector intent contradicts its event.")
        return event

    def read(self, step):
        if self.connection.info.transaction_status != TransactionStatus.INTRANS:
            raise NativeVectorLayoutUnavailable("Native vector inspection requires a snapshot.")
        parent = self.connection.execute(
            "SELECT request_digest FROM relevance_native_vector_layouts WHERE job_id=%s",
            (self.request.job_id,),
        ).fetchone()
        if parent is not None and parent["request_digest"] != self.digest:
            raise NativeVectorLayoutUnavailable("Native vector intent identity differs.")
        result = self.connection.execute(
            "SELECT intent_event_id,completion_event_id FROM relevance_native_vector_steps "
            "WHERE job_id=%s AND step=%s",
            (self.request.job_id, step),
        ).fetchone()
        if result is None:
            return None
        if parent is None:
            raise NativeVectorLayoutUnavailable("Native vector intent identity differs.")
        entered = self._verify(result["intent_event_id"], step, "entered")
        if result["completion_event_id"] is not None:
            settled = self._verify(result["completion_event_id"], step, "settled")
            if settled.sequence <= entered.sequence:
                raise NativeVectorLayoutUnavailable("Native vector event order differs.")
        return result

    def enter(self, step):
        self.transactions.require_writable(self.connection)
        self.connection.execute(
            "INSERT INTO relevance_native_vector_layouts(job_id,request_digest) VALUES (%s,%s) "
            "ON CONFLICT(job_id) DO NOTHING",
            (self.request.job_id, self.digest),
        )
        event = self._append(step, "entered")
        self.connection.execute(
            "INSERT INTO relevance_native_vector_steps(job_id,step,intent_event_id) VALUES (%s,%s,%s)",
            (self.request.job_id, step, event.id),
        )

    def settle(self, step):
        self.transactions.require_writable(self.connection)
        current = self.read(step)
        if current is None:
            raise NativeVectorLayoutUnavailable("Native vector intent is missing.")
        if current["completion_event_id"] is not None:
            return current["completion_event_id"]
        event = self._append(step, "settled")
        changed = self.connection.execute(
            "UPDATE relevance_native_vector_steps SET completion_event_id=%s "
            "WHERE job_id=%s AND step=%s AND completion_event_id IS NULL",
            (event.id, self.request.job_id, step),
        ).rowcount
        if changed != 1:
            raise NativeVectorLayoutUnavailable("Native vector settlement lost its fence.")
        return event.id
