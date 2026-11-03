"""Bounded publication and snapshot consistency for selected Memory storage.

The plugin supplies retention decisions and exact embedding facts. This adapter
only enforces persistence invariants; it never calls a model or selects content.
"""

import hashlib
import json

from branespace.data_layer.relevance.vectors.records import (
    require_vector_bytes as require_model_vector_bytes,
)
from branespace.data_layer.relevance.vectors.records import (
    space_from_row,
    space_values,
)
from branespace.data_layer.transactions.phase import read_observed_record
from branespace.kernel.ports.memory.corpus import (
    MemoryCorpusGeneration,
    MemoryCorpusOwner,
    MemoryCorpusSnapshot,
    MemoryCorpusStorageError,
    MemoryObservationIdentity,
    MemoryObservationReceipt,
    MemoryRecallCandidate,
    MemoryRetainedItem,
    require_identifier,
)

from .management import MemoryCorpusManagement
from .rebuild import MemoryCorpusRebuild


def require_vector_bytes(raw, space):
    try:
        require_model_vector_bytes(raw, space)
    except ValueError:
        raise MemoryCorpusStorageError("Memory vector dimensions or values differ.") from None


class SelectedMemoryCorpusStore(MemoryCorpusManagement, MemoryCorpusRebuild):
    def __init__(self, connection, transactions, *, require_readable):
        self._connection, self._transactions = connection, transactions
        self._require_readable = require_readable

    @staticmethod
    def _key(owner):
        if type(owner) is not MemoryCorpusOwner:
            raise MemoryCorpusStorageError("Memory corpus owner is invalid.")
        return hashlib.sha256(
            json.dumps(
                [owner.plugin_id, owner.memory_scope_id],
                ensure_ascii=True,
                separators=(",", ":"),
            ).encode()
        ).hexdigest()

    def snapshot(self, *, owner):
        self._require_readable()
        key = self._key(owner)
        return MemoryCorpusSnapshot(
            self._generation(key),
            read_observed_record(
                self, participant="memory_corpus", key=("high_water", key),
                read=lambda: self._high_water(key),
            ),
        )

    def _generation(self, key):
        row = read_observed_record(
            self, participant="memory_corpus", key=("generation", key),
            read=lambda: self._active_generation(key),
        )
        return (
            None
            if row is None
            else MemoryCorpusGeneration(
                row["generation_pin"], space_from_row(row), row["desired_settings_revision"]
            )
        )

    def _expect(self, key, pin):
        if pin is not None:
            require_identifier(pin)
        current = self._generation(key)
        if (None if current is None else current.generation_pin) != pin:
            raise MemoryCorpusStorageError("Memory active generation changed.")
        return current

    def read_receipt(self, *, owner, observation_id):
        self._require_readable()
        require_identifier(observation_id)
        return self._receipt(self._key(owner), observation_id)

    def _receipt(self, key, observation_id):
        row = self._observation(key, observation_id)
        if row is None:
            return None
        identity = MemoryObservationIdentity(
            observation_id, row["operation_binding_digest"], row["causal_exclusion_id"]
        )
        disposition, pin = row["disposition"], row["generation_pin"]
        if disposition not in {"reserved", "retained", "declined"}:
            raise MemoryCorpusStorageError("Stored Memory disposition is invalid.")
        rows = self._retained_rows(key, observation_id) if disposition == "retained" else ()
        if disposition == "retained":
            if pin is None or not 1 <= len(rows) <= 8 or len(rows) != row["proposition_count"]:
                raise MemoryCorpusStorageError("Stored Memory receipt is incomplete.")
        elif pin is not None or row["proposition_count"] is not None:
            raise MemoryCorpusStorageError("Stored Memory receipt conflicts.")
        items = []
        for ordinal, item in enumerate(rows):
            if item["proposition_ordinal"] != ordinal:
                raise MemoryCorpusStorageError("Stored Memory proposition order differs.")
            items.append(self._item(item))
        return MemoryObservationReceipt(identity, disposition, pin, tuple(items))

    def _item(self, row):
        return MemoryRetainedItem(
            row["memory_id"],
            row["revision"],
            row["proposition_text"],
            self._decode(row["vector_data"]),
        )

    def _write_key(self, owner, observation, expected_pin, scope, *, create=False):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(observation) is not MemoryObservationIdentity:
            raise MemoryCorpusStorageError("Memory observation identity is invalid.")
        key = self._key(owner)
        row = self._scope(key)
        if row is None and create:
            self._insert_scope(key, owner)
        elif row is None or (row["plugin_id"], row["memory_scope_id"]) != (
            owner.plugin_id,
            owner.memory_scope_id,
        ):
            raise MemoryCorpusStorageError("Memory corpus owner differs.")
        # Serialize writers for the exact owner, not across unrelated corpora.
        # The lock ends at this short transaction, before any model call.
        self._lock_scope(key)
        self._expect(key, expected_pin)
        return key

    @staticmethod
    def _same_observation(receipt, observation):
        if receipt is None or receipt.identity != observation:
            raise MemoryCorpusStorageError("Memory observation binding conflicts.")

    def reserve(self, *, owner, observation, expected_generation_pin, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._atomic():
            key = self._write_key(owner, observation, expected_generation_pin, scope, create=True)
            receipt = self._receipt(key, observation.observation_id)
            if receipt is None:
                self._insert_observation(key, observation)
                receipt = self._receipt(key, observation.observation_id)
            self._same_observation(receipt, observation)
            return receipt

    def decline(self, *, owner, observation, expected_generation_pin, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        with self._atomic():
            key = self._write_key(owner, observation, expected_generation_pin, scope)
            receipt = self._receipt(key, observation.observation_id)
            self._same_observation(receipt, observation)
            if receipt.disposition == "reserved":
                self._finish_observation(key, observation.observation_id, "declined")
                receipt = self._receipt(key, observation.observation_id)
            return receipt

    def retain(self, *, owner, observation, expected_generation_pin, generation, items, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if (
            type(generation) is not MemoryCorpusGeneration
            or type(items) is not tuple
            or not 1 <= len(items) <= 8
            or any(type(item) is not MemoryRetainedItem or item.revision != 1 for item in items)
            or len({item.memory_id for item in items}) != len(items)
        ):
            raise MemoryCorpusStorageError("Memory retention batch is invalid.")
        for item in items:
            require_vector_bytes(item.vector_f32le, generation.vector_space)
        with self._atomic():
            key = self._write_key(owner, observation, expected_generation_pin, scope)
            receipt = self._receipt(key, observation.observation_id)
            self._same_observation(receipt, observation)
            if receipt.disposition == "declined":
                return receipt
            current = self._generation(key)
            if current is not None and current != generation:
                raise MemoryCorpusStorageError("Memory generation facts conflict.")
            if receipt.disposition == "retained":
                if receipt.generation_pin != generation.generation_pin or receipt.items != items:
                    raise MemoryCorpusStorageError("Memory retained facts conflict.")
                return receipt
            # Existing receipts and decline remain usable while promotion is
            # ready; only new retained content must stop at this interlock.
            fence = self._write_fence(key)
            if fence is not None and fence["phase"] == "ready":
                raise MemoryCorpusStorageError(
                    "Memory retention is fenced for generation promotion."
                )
            if current is None:
                self._retain_space(generation.vector_space)
                self._insert_generation(key, generation, observation.observation_id)
                self._activate_generation(key, generation.generation_pin)
            self._insert_retention(
                key, observation.observation_id, generation.generation_pin, len(items)
            )
            self._insert_items(key, observation.observation_id, generation.generation_pin, items)
            self._finish_observation(key, observation.observation_id, "retained")
            return self._receipt(key, observation.observation_id)

    def _retain_space(self, space):
        row = self._space(space.digest)
        if row is None:
            self._insert_space(space_values(space))
        elif space_from_row(row) != space:
            raise MemoryCorpusStorageError("Memory embedding space conflicts.")

    def native_search_profile(self, *, owner, generation_pin):
        self._require_readable()
        require_identifier(generation_pin)
        self._expect(self._key(owner), generation_pin)
        return None

    def search_native(
        self,
        *,
        owner,
        generation_pin,
        high_water_sequence,
        exclude_causal_id,
        profile,
        query_f32le,
        limit=32,
    ):
        self._require_readable()
        raise MemoryCorpusStorageError("Memory native search is unavailable.")

    def read_page(
        self, *, owner, generation_pin, high_water_sequence, exclude_causal_id, after=None, limit=8
    ):
        self._require_readable()
        key = self._key(owner)
        require_identifier(generation_pin)
        require_identifier(exclude_causal_id)
        if (
            type(high_water_sequence) is not int
            or not 0 <= high_water_sequence <= 9_007_199_254_740_991
            or type(limit) is not int
            or not 1 <= limit <= 32
        ):
            raise MemoryCorpusStorageError("Memory snapshot bound is invalid.")
        if after is not None:
            if (
                type(after) is not tuple
                or len(after) != 2
                or type(after[0]) is not int
                or not 1 <= after[0] <= high_water_sequence
            ):
                raise MemoryCorpusStorageError("Memory page cursor is invalid.")
            require_identifier(after[1])
        generation = self._expect(key, generation_pin)
        rows = self._page(
            key, generation_pin, high_water_sequence, exclude_causal_id, after or (0, ""), limit
        )
        result = []
        for row in rows:
            item = self._item(row)
            require_vector_bytes(item.vector_f32le, generation.vector_space)
            result.append(
                MemoryRecallCandidate(row["mutation_sequence"], row["causal_exclusion_id"], item)
            )
        return tuple(result)
