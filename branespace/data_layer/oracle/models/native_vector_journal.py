"""Normalized projection of canonical preparation events in the selected DB."""

from branespace.data_layer.oracle.database.statements import execute, row
from branespace.data_layer.oracle.relevance.projections import (
    OracleRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import storage_payload_digest
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable
from branespace.kernel.ports.relevance.projection_generations import ProjectionRetirementRecord

EVENT_SOURCE = "kernel.storage.native_vector_layout"


class LayoutJournal:
    layouts_table = "relevance_native_vector_layouts"
    steps_table = "relevance_native_vector_steps"
    identity_column = "job_id"

    @property
    def identity(self):
        return getattr(self.request, self.identity_column)

    def __init__(self, connection, transactions, request, facts):
        self.connection, self.transactions = connection, transactions
        self.request, self.facts = request, to_json_compatible(facts)
        self.digest = "sha256:" + storage_payload_digest(self.facts)
        self.events = OracleEventStore(connection, transactions)

    def _payload(self, step):
        payload = {"request_digest": self.digest, "step": step, **self.facts}
        if step == "retire":
            payload.update(self.retirement_facts())
        return payload

    def retirement_facts(self):
        """Closed message cleanup authority, reconstructed from canonical retirement."""
        if self.layouts_table != "relevance_native_vector_layouts":
            raise NativeVectorLayoutUnavailable("This native family cannot be retired here.")
        retained = row(
            self.connection,
            "SELECT r.job_id,r.request_digest,j.state AS job_state,g.state AS generation_state,"
            "(SELECT COUNT(*) FROM relevance_message_vectors v WHERE v.job_id=r.job_id) AS has_vectors "
            "FROM relevance_projection_retirements r JOIN jobs j ON j.id=r.job_id "
            "LEFT JOIN relevance_projection_generations g ON g.job_id=r.job_id WHERE r.job_id=:id",
            {"id": self.identity},
        )
        if (
            retained is None
            or retained["job_state"] != "failed"
            or retained["has_vectors"]
            or (retained["generation_state"] not in (None, "abandoned"))
        ):
            raise NativeVectorLayoutUnavailable(
                "Native cleanup requires completed logical retirement."
            )
        retirement = ProjectionRetirementRecord(retained["job_id"], retained["request_digest"])
        coordination = OracleRelevanceHostProjectionCoordinationStore(
            self.connection, transactions=self.transactions
        )
        record = coordination.get(self.identity)
        if (
            record is None
            or record.lifecycle_state is not RelevanceHostProjectionLifecycleState.OUTCOME_UNKNOWN
        ):
            raise NativeVectorLayoutUnavailable(
                "Native cleanup requires a frozen unpublished generation."
            )
        event = coordination.read_abandonment(record)
        if event is None or event.payload["request_digest"] != retirement.request_digest:
            raise NativeVectorLayoutUnavailable("Native cleanup lacks its canonical abandonment.")
        return {
            "retirement_request_digest": retirement.request_digest,
            "abandonment_event_id": event.id,
        }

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
        self.transactions.require_readable(self.connection)
        parent = row(
            self.connection,
            f"SELECT request_digest FROM {self.layouts_table} WHERE {self.identity_column}=:id",
            {"id": self.identity},
        )
        if parent is not None and parent["request_digest"] != self.digest:
            raise NativeVectorLayoutUnavailable("Native vector intent identity differs.")
        result = row(
            self.connection,
            "SELECT intent_event_id,completion_event_id "
            f"FROM {self.steps_table} WHERE {self.identity_column}=:job_id AND step=:step",
            {"job_id": self.identity, "step": step},
        )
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
        if (
            row(
                self.connection,
                f"SELECT 1 FROM {self.layouts_table} WHERE {self.identity_column}=:id",
                {"id": self.identity},
            )
            is None
        ):
            execute(
                self.connection,
                f"INSERT INTO {self.layouts_table}({self.identity_column},request_digest) VALUES (:id,:digest)",
                {"id": self.identity, "digest": self.digest},
            )
        event = self._append(step, "entered")
        execute(
            self.connection,
            f"INSERT INTO {self.steps_table} "
            f"({self.identity_column},step,intent_event_id) VALUES (:job_id,:step,:event)",
            {"job_id": self.identity, "step": step, "event": event.id},
        )

    def settle(self, step):
        self.transactions.require_writable(self.connection)
        current = self.read(step)
        if current is None:
            raise NativeVectorLayoutUnavailable("Native vector intent is missing.")
        if current["completion_event_id"] is not None:
            return current["completion_event_id"]
        event = self._append(step, "settled")
        changed = execute(
            self.connection,
            f"UPDATE {self.steps_table} SET completion_event_id=:event "
            f"WHERE {self.identity_column}=:job_id AND step=:step AND completion_event_id IS NULL",
            {"job_id": self.identity, "step": step, "event": event.id},
        )
        if changed != 1:
            raise NativeVectorLayoutUnavailable("Native vector settlement lost its fence.")
        return event.id
