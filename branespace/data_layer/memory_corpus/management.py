"""Selected-store manager facts, exact forget receipts and short write interlocks.

The plugin chooses the forget outcome from these facts. The adapter rejects a
receipt that contradicts them and atomically links a tombstone to that receipt.
"""

import hashlib
import json

from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusStorageError,
    MemoryForgetAction,
    MemoryForgetState,
    MemoryManagedItem,
    require_identifier,
)


class MemoryCorpusManagement:
    def query_items(self, *, plugin_id, before=None, limit=51):
        self._require_readable()
        require_identifier(plugin_id, limit=512)
        if type(limit) is not int or not 1 <= limit <= 256:
            raise MemoryCorpusStorageError("Memory manager bound is invalid.")
        if before is not None:
            if (
                type(before) is not tuple
                or len(before) != 2
                or type(before[0]) is not int
                or not 1 <= before[0] <= 9_007_199_254_740_991
            ):
                raise MemoryCorpusStorageError("Memory manager cursor is invalid.")
            require_identifier(before[1])
        return tuple(
            MemoryManagedItem(
                row["memory_id"],
                row["memory_scope_id"],
                row["revision"],
                row["mutation_sequence"],
                row["proposition_text"],
            )
            for row in self._manager_rows(plugin_id, before, limit)
        )

    def _locked_owner(self, owner, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        key = self._key(owner)
        row = self._scope(key)
        if row is None:
            self._insert_scope(key, owner)
        elif (row["plugin_id"], row["memory_scope_id"]) != (owner.plugin_id, owner.memory_scope_id):
            raise MemoryCorpusStorageError("Memory owner conflicts.")
        self._lock_scope(key)
        return key

    @staticmethod
    def _action_key(owner, action):
        if type(action) is not MemoryForgetAction:
            raise MemoryCorpusStorageError("Memory forget action is invalid.")
        action.__post_init__()
        return hashlib.sha256(
            json.dumps(
                [owner.plugin_id, action.action_id], separators=(",", ":"), ensure_ascii=True
            ).encode()
        ).hexdigest()

    def forget_state(self, *, owner, action, scope):
        action_key = self._action_key(owner, action)
        key = self._locked_owner(owner, scope)
        replay = self._forget_action(action_key)
        if replay is not None:
            if (
                replay["scope_key"],
                replay["action_id"],
                replay["memory_id"],
                replay["expected_revision"],
            ) != (key, action.action_id, action.memory_id, action.expected_revision):
                raise MemoryCorpusStorageError("Memory forget replay conflicts.")
            return MemoryForgetState(replay["outcome"], None, None, None)
        item = self._current_item(key, action.memory_id)
        forgotten = self._tombstone(key, action.memory_id)
        fence = self._write_fence(key)
        return MemoryForgetState(
            None,
            None if item is None else item["current_revision"],
            None if forgotten is None else forgotten["forgotten_revision"],
            None if fence is None else fence["phase"],
        )

    def record_forget(self, *, owner, action, outcome, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._atomic():
            state = self.forget_state(owner=owner, action=action, scope=scope)
            if state.replayed_outcome is not None:
                if outcome != state.replayed_outcome:
                    raise MemoryCorpusStorageError("Memory forget receipt conflicts.")
                return outcome
            facts_match = {
                "not_found": state.current_revision is None,
                "revision_conflict": state.current_revision is not None
                and state.current_revision != action.expected_revision,
                "already_forgotten": state.current_revision == action.expected_revision
                and state.forgotten_revision is not None,
                "forgotten": state.current_revision == action.expected_revision
                and state.forgotten_revision is None,
            }
            if state.rebuild_phase is not None or not facts_match.get(outcome, False):
                raise MemoryCorpusStorageError("Memory forget receipt contradicts current facts.")
            key, action_key = self._key(owner), self._action_key(owner, action)
            self._insert_forget_action(key, action_key, action, outcome)
            if outcome == "forgotten":
                self._insert_tombstone(key, action_key, action)
            return outcome

    def set_write_fence(self, *, owner, job_id, phase, scope):
        require_identifier(job_id)
        if phase not in {"building", "ready"}:
            raise MemoryCorpusStorageError("Memory write fence phase is invalid.")
        key = self._locked_owner(owner, scope)
        prior = self._write_fence(key)
        if prior is None:
            self._insert_write_fence(key, job_id, phase)
        elif prior["job_id"] != job_id or (prior["phase"] == "ready" and phase != "ready"):
            raise MemoryCorpusStorageError("Memory write fence conflicts.")
        elif prior["phase"] != phase:
            self._ready_write_fence(key, job_id)

    def clear_write_fence(self, *, owner, job_id, scope):
        require_identifier(job_id)
        key = self._locked_owner(owner, scope)
        prior = self._write_fence(key)
        if prior is None:
            return
        if prior["job_id"] != job_id:
            raise MemoryCorpusStorageError("Memory write fence owner differs.")
        self._delete_write_fence(key, job_id)
