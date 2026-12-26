"""Shared checks for native managed namespace snapshots and admission."""

from branespace.kernel.ports.substrate.namespace import NamespaceAdmissionError, NamespaceStamp


def initialize_runtime(
    self,
    runtime,
    expected_store_id,
    *,
    expected_identity=None,
    expected_revision=None,
    expected_history=None,
):
    self._runtime = runtime
    self.expected_store_id = expected_store_id
    self.expected_identity = expected_identity
    self.expected_revision = expected_revision
    self.expected_history = expected_history
    self._custody_failed = False


def checked_namespace_state(current, history, schema_checksum):
    if (
        current is None
        or (current["store_id"], current["history_id"])
        != (history.identity.store_id, history.history_id)
        or current["schema_checksum"] != schema_checksum
    ):
        raise NamespaceAdmissionError("Managed namespace identity or schema is unavailable.")
    return NamespaceStamp(
        current["store_id"], current["history_id"], current["generation"]
    ), current["phase"]
