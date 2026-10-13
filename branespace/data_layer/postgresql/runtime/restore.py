"""Native restore exclusion and caller-owned canonical publication; never auto-READY."""

from contextlib import contextmanager

from branespace.data_layer.postgresql.runtime.history import (
    PostgreSQLHistoryStore,
    inspect_current_history,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryTransition, CoreStorageUnavailable
from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError, NamespaceStamp


class PostgreSQLRestoreLease:
    """Constructed only while namespace owner/barrier/control locks remain held.

    This owns no external admission anchor. Its trusted application caller must
    hold that independent closed intent for the complete replacement/publication.
    """

    def __init__(self, namespace, connection, candidate_history, departed):
        from branespace.data_layer.postgresql.agents.composition.session import (
            PostgreSQLConversationSession,
        )

        self._namespace, self._connection = namespace, connection
        self._candidate_history, self.departed = candidate_history, departed
        self._session = PostgreSQLConversationSession(
            connection,
            namespace.expected_store_id,
            expected_revision=namespace.expected_revision,
            expected_history=candidate_history,
        )
        self._scope = None
        self._closed = False
        self._unknown = False

    def _require_open(self):
        self._namespace._require_custody()
        if self._closed or self._unknown or self._connection.closed:
            raise NamespaceAdmissionError("Native restore custody is unavailable.")
        self._connection.execute("SELECT 1")

    def snapshot(self, *, timeout=60):
        from branespace.data_layer.postgresql.database.snapshot import native_snapshot

        self._require_open()
        return native_snapshot(
            self,
            self._connection,
            self._candidate_history,
            self._namespace.expected_revision,
            timeout=timeout,
        )

    def inspect_history(self):
        self._require_open()
        return inspect_current_history(
            self._connection, expected_store_id=self._namespace.expected_store_id
        )

    def confirm_replacement(self, expected_fingerprint, *, timeout=60):
        """Compare the authenticated backup snapshot before adopting its exact pin.

        This is readback only: it never dispatches replacement or derives a new
        admissible history from the database. The application retains the fixed
        restore intent and independently authenticated backup provenance.
        """
        from branespace.data_layer.postgresql.database.snapshot import native_snapshot
        from branespace.kernel.domain.substrate.storage import CoreStorageFingerprint

        self._require_open()
        if self._scope is not None or type(expected_fingerprint) is not CoreStorageFingerprint:
            raise CoreStorageUnavailable("Replacement comparison requires exact backup custody.")
        expected = expected_fingerprint.history
        current = self._candidate_history
        if (expected.identity, expected.anchor_id, expected.anchor_digest) != (
            current.identity,
            current.anchor_id,
            current.anchor_digest,
        ):
            raise CoreStorageUnavailable("Replacement backup belongs to another deployment.")
        with native_snapshot(
            self, self._connection, expected, self._namespace.expected_revision, timeout=timeout
        ) as snapshot:
            actual = snapshot.fingerprint()
        if actual != expected_fingerprint:
            raise CoreStorageUnavailable("Replacement differs from the exact admitted backup.")
        self._candidate_history = expected
        self._session._expected_history = expected
        return actual

    @contextmanager
    def transaction(self):
        """Yield the actual selected session and exact caller-owned writer scope."""
        self._require_open()
        if self._scope is not None:
            raise NamespaceAdmissionError("Nested restore transaction is unsupported.")
        before = self._candidate_history
        scope = None
        try:
            with self._session.transactions.transaction() as scope:
                self._scope = scope
                self._session.history.require_current(before, scope=scope)
                self._session.require_participants(scope)
                yield self._session, scope
                self._require_open()
                self._session.require_participants(scope)
        finally:
            self._scope = None
            if scope is not None and scope.outcome == "committed":
                self._candidate_history = self._session._expected_history
            else:
                self._session._expected_history = before
                if scope is not None and scope.outcome not in {"rolled_back", "active"}:
                    self._unknown = True

    def publish_history(self, transition, *, scope):
        """Stage one history event and closed newer generation in the caller's writer."""
        self._require_open()
        self._session.transactions.require_active_for_connection(scope, connection=self._connection)
        if scope is not self._scope or type(transition) is not CoreHistoryTransition:
            raise CoreStorageUnavailable("Restore publication requires its owned writer.")
        if (
            transition.departed_history_id != self.departed.history_id
            or transition.departed_generation != self.departed.generation
            or transition.identity != self._candidate_history.identity
            or (transition.anchor_id, transition.anchor_digest)
            != (self._candidate_history.anchor_id, self._candidate_history.anchor_digest)
        ):
            raise CoreStorageUnavailable("Restore publication differs from retained custody.")
        store = PostgreSQLHistoryStore(self._connection, self._session.transactions)
        current = store.publish(transition, scope=scope)
        stamp = NamespaceStamp(
            transition.identity.store_id, transition.history_id, self.departed.generation + 1
        )
        latest = self._connection.execute(
            "SELECT * FROM managed_namespace_history ORDER BY revision DESC LIMIT 1"
        ).fetchone()
        if latest is None:
            raise NamespaceAdmissionError("Restore namespace receipt is missing.")
        if latest["history_id"] == stamp.history_id and (
            latest["generation"] != stamp.generation
            or latest["phase"] not in {"migrating", "recovery"}
        ):
            raise NamespaceAdmissionError("Restore generation has conflicting receipts.")
        if (latest["history_id"], latest["generation"], latest["phase"]) != (
            stamp.history_id,
            stamp.generation,
            "recovery",
        ):
            self._namespace._append(self._connection, stamp, "recovery")
        self._session._expected_history = current
        return current

    def close(self):
        self._closed = True


class PostgreSQLCaptureLease:
    """Read-only native custody before fixing a restore intent or dispatching replacement."""

    def __init__(self, namespace, connection, history, departed):
        self._namespace, self._connection = namespace, connection
        self.history, self.departed = history, departed
        self._closed = False

    def _require_open(self):
        self._namespace._require_custody()
        if self._closed or self._connection.closed:
            raise NamespaceAdmissionError("Native capture custody is unavailable.")
        self._connection.execute("SELECT 1")

    def snapshot(self, *, timeout=60):
        from branespace.data_layer.postgresql.database.snapshot import native_snapshot

        self._require_open()
        return native_snapshot(
            self, self._connection, self.history, self._namespace.expected_revision, timeout=timeout
        )

    def close(self):
        self._closed = True
