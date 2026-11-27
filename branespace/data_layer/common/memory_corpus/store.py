"""Bounded publication and snapshot consistency for selected Memory storage.

The plugin supplies retention decisions and exact embedding facts. This adapter
only enforces persistence invariants; it never calls a model or selects content.
"""

import hashlib
import json

from branespace.data_layer.common.relevance.vectors.records import (
    require_vector_bytes as require_model_vector_bytes,
)
from branespace.data_layer.common.relevance.vectors.records import (
    space_from_row,
    space_values,
)
from branespace.data_layer.common.transactions.phase import read_observed_record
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
from .retention import new_items, validate_wordings


def require_vector_bytes(raw, space):
    try:
        require_model_vector_bytes(raw, space)
    except ValueError:
        raise MemoryCorpusStorageError("Memory vector dimensions or values differ.") from None


class SelectedMemoryCorpusStore(MemoryCorpusManagement, MemoryCorpusRebuild):
    _receipt_limit = " LIMIT 9"

    def __init__(self, connection, transactions, *, require_readable):
        self._connection, self._transactions = connection, transactions
        self._require_readable = require_readable
        self._last_reservation = None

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

        def read():
            row = self._row(self._snapshot_query(), (key, key))
            return MemoryCorpusSnapshot(self._decode_generation(row), row["high_water"])

        return read_observed_record(
            self,
            participant="memory_corpus",
            key=("snapshot", key),
            read=read,
            related=lambda value: {("generation", key): value.generation},
        )

    def _snapshot_query(self):
        high, active = self._snapshot_binds
        return (
            "SELECT h.high_water, gen.* FROM (SELECT COALESCE(MAX(mutation_sequence),0) AS high_water "
            f"FROM memory_corpus_retentions WHERE scope_key={high}) h LEFT JOIN ("
            + self._generation_query(active)
            + ") gen ON 1=1"
        )

    def snapshot_with_observation(self, *, owner, observation_id, expected_generation_pin):
        """Observe an exact receipt and its generation at the same visibility cut."""
        if any(
            getattr(getattr(self, name), "__func__", None) is not original
            for name, original in _OBSERVATION_READERS
        ):
            return NotImplemented
        self._require_readable()
        require_identifier(observation_id)
        key = self._key(owner)
        third, fourth = self._observation_binds
        source = (
            "(" + self._snapshot_query() + ") snap LEFT JOIN memory_corpus_observations o "
            f"ON o.scope_key={third} AND o.observation_id={fourth}"
        )
        rows = self._rows(self._receipt_query(source, "snap.*,"), (key, key, key, observation_id))
        snapshot = MemoryCorpusSnapshot(self._decode_generation(rows[0]), rows[0]["high_water"])
        pin = None if snapshot.generation is None else snapshot.generation.generation_pin
        # The controller rejects a changed pin before inspecting the receipt.
        receipt = (
            self._decode_receipt(rows, observation_id) if pin == expected_generation_pin else None
        )
        return snapshot, receipt

    def mutate_pinned_observation(
        self, action, *, owner, observation, expected_generation_pin, scope
    ):
        """The locked reserve/decline reads and checks this generation before changing its receipt."""
        if action not in ("reserve", "decline"):
            return NotImplemented
        for name, original in _PINNED_MUTATION_READERS:
            method = getattr(self, name)
            if getattr(method, "__func__", method) is not original:
                return NotImplemented
        self._require_readable()
        return getattr(self, action)(
            owner=owner,
            observation=observation,
            expected_generation_pin=expected_generation_pin,
            scope=scope,
        )

    @staticmethod
    def _generation_query(bind):
        return (
            "SELECT g.generation_pin,g.desired_settings_revision,s.* FROM memory_corpus_active a "
            "JOIN memory_corpus_generations g ON g.scope_key=a.scope_key AND g.generation_pin=a.generation_pin "
            f"JOIN relevance_vector_spaces s ON s.space_digest=g.space_digest WHERE a.scope_key={bind}"
        )

    @staticmethod
    def _decode_generation(row):
        if row is None or row["generation_pin"] is None:
            return None
        return MemoryCorpusGeneration(
            row["generation_pin"], space_from_row(row), row["desired_settings_revision"]
        )

    def _generation(self, key):
        return read_observed_record(
            self,
            participant="memory_corpus",
            key=("generation", key),
            read=lambda: self._decode_generation(
                self._row(self._generation_query(self._snapshot_binds[0]), (key,))
            ),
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
        rows = self._receipt_rows(key, observation_id, writer=False)
        return self._decode_receipt(rows, observation_id)

    def _receipt_rows(self, key, observation_id, *, writer):
        """A receipt has at most eight items. The ninth row proves overflow."""
        first, second = self._snapshot_binds
        if writer:
            # The owning scope row is locked. Read the pin, promotion interlock
            # and exactly this observation from one statement after that lock.
            source = (
                f"(SELECT * FROM memory_corpus_scopes WHERE scope_key={first}) owner_scope "
                "LEFT JOIN memory_corpus_observations o ON o.scope_key=owner_scope.scope_key "
                f"AND o.observation_id={second} "
                "LEFT JOIN memory_corpus_write_fences f ON f.scope_key=owner_scope.scope_key "
                "LEFT JOIN (SELECT a.scope_key,g.generation_pin,g.desired_settings_revision,s.* "
                "FROM memory_corpus_active a JOIN memory_corpus_generations g ON g.scope_key=a.scope_key "
                "AND g.generation_pin=a.generation_pin JOIN relevance_vector_spaces s "
                "ON s.space_digest=g.space_digest) gen ON gen.scope_key=owner_scope.scope_key "
            )
            fields = (
                "owner_scope.plugin_id,owner_scope.memory_scope_id,f.phase AS fence_phase,gen.*,"
            )
        else:
            source = (
                f"(SELECT * FROM memory_corpus_observations WHERE scope_key={first} "
                f"AND observation_id={second}) o "
            )
            fields = ""
        return self._rows(self._receipt_query(source, fields), (key, observation_id))

    def _receipt_query(self, source, fields):
        return (
            f"SELECT {fields}o.observation_id,o.operation_binding_digest,o.causal_exclusion_id,o.disposition,"
            "r.generation_pin AS receipt_generation_pin,r.proposition_count,m.memory_id,m.revision,"
            "m.proposition_text,m.proposition_ordinal,v.vector_data "
            f"FROM {source} LEFT JOIN memory_corpus_retentions r ON r.scope_key=o.scope_key "
            "AND r.observation_id=o.observation_id LEFT JOIN memory_corpus_revisions m "
            "ON o.disposition='retained' AND m.scope_key=r.scope_key AND m.observation_id=r.observation_id "
            "LEFT JOIN memory_corpus_vectors v ON v.scope_key=m.scope_key AND v.memory_id=m.memory_id "
            "AND v.revision=m.revision AND v.generation_pin=r.generation_pin ORDER BY m.proposition_ordinal"
        ) + self._receipt_limit

    def _decode_receipt(self, rows, observation_id):
        if not rows or rows[0]["observation_id"] is None:
            return None
        row = rows[0]
        identity = MemoryObservationIdentity(
            observation_id, row["operation_binding_digest"], row["causal_exclusion_id"]
        )
        disposition, pin = row["disposition"], row["receipt_generation_pin"]
        if disposition not in {"reserved", "retained", "declined"}:
            raise MemoryCorpusStorageError("Stored Memory disposition is invalid.")
        items = []
        if disposition == "retained":
            if (
                pin is None
                or not 1 <= len(rows) <= 8
                or len(rows) != row["proposition_count"]
                or any(item["memory_id"] is None or item["vector_data"] is None for item in rows)
            ):
                raise MemoryCorpusStorageError("Stored Memory receipt is incomplete.")
            for ordinal, item in enumerate(rows):
                if item["proposition_ordinal"] != ordinal:
                    raise MemoryCorpusStorageError("Stored Memory proposition order differs.")
                items.append(self._item(item))
        elif pin is not None or row["proposition_count"] is not None:
            raise MemoryCorpusStorageError("Stored Memory receipt conflicts.")
        return MemoryObservationReceipt(identity, disposition, pin, tuple(items))

    def _item(self, row):
        return MemoryRetainedItem(
            row["memory_id"],
            row["revision"],
            row["proposition_text"],
            self._decode(row["vector_data"]),
        )

    def _acquire_observation(self, owner, observation, expected_pin, scope, *, create=False):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        if type(observation) is not MemoryObservationIdentity:
            raise MemoryCorpusStorageError("Memory observation identity is invalid.")
        key = self._key(owner)
        if expected_pin is not None:
            require_identifier(expected_pin)
        locked = self._lock_scope(key)
        if locked != 1:
            # An indeterminate driver rowcount requires the ordinary existence
            # read followed by a new lock on the row found or inserted.
            exists = locked != 0 and self._scope(key) is not None
            if not exists and not create:
                raise MemoryCorpusStorageError("Memory corpus owner differs.")
            if not exists:
                self._insert_scope(key, owner)
            self._lock_scope(key)
        rows = self._receipt_rows(key, observation.observation_id, writer=True)
        if not rows or (rows[0]["plugin_id"], rows[0]["memory_scope_id"]) != (
            owner.plugin_id,
            owner.memory_scope_id,
        ):
            raise MemoryCorpusStorageError("Memory corpus owner differs.")
        generation = self._decode_generation(rows[0])
        if (None if generation is None else generation.generation_pin) != expected_pin:
            raise MemoryCorpusStorageError("Memory active generation changed.")
        return (
            key,
            generation,
            self._decode_receipt(rows, observation.observation_id),
            rows[0]["fence_phase"],
        )

    @staticmethod
    def _same_observation(receipt, observation):
        if receipt is None or receipt.identity != observation:
            raise MemoryCorpusStorageError("Memory observation binding conflicts.")

    def reserve(self, *, owner, observation, expected_generation_pin, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        self._last_reservation = None
        guarded = self._reservation_witness(scope) is not None
        with self._atomic():
            key, _, receipt, _ = self._acquire_observation(
                owner,
                observation,
                expected_generation_pin,
                scope,
                create=True,
            )
            if receipt is None:
                self._insert_observation(key, observation)
                if guarded:
                    # Re-read the pin and owner with the inserted receipt.
                    # An after-insert trigger may have changed either one.
                    rows = self._receipt_rows(key, observation.observation_id, writer=True)
                    generation = self._decode_generation(rows[0]) if rows else None
                    guarded = bool(rows) and (
                        rows[0]["plugin_id"],
                        rows[0]["memory_scope_id"],
                        None if generation is None else generation.generation_pin,
                    ) == (owner.plugin_id, owner.memory_scope_id, expected_generation_pin)
                    receipt = (
                        self._decode_receipt(rows, observation.observation_id) if rows else None
                    )
                else:
                    receipt = self._receipt(key, observation.observation_id)
            self._same_observation(receipt, observation)
            witness = (
                self._reservation_witness(scope)
                if guarded and receipt.disposition == "reserved"
                else None
            )
        if witness is not None:
            # The native witness includes the transaction incarnation and its
            # rollback epoch. Keep only detached identifiers and a reserved receipt.
            self._last_reservation = (key, observation, expected_generation_pin, witness, receipt)
        return receipt

    def _reservation_witness(self, scope):
        return None

    def decline(self, *, owner, observation, expected_generation_pin, scope):
        self._transactions.require_active_for_connection(scope, connection=self._connection)
        saved, self._last_reservation = self._last_reservation, None
        with self._atomic():
            if (
                saved is not None
                and type(observation) is MemoryObservationIdentity
                and (expected_generation_pin is None or type(expected_generation_pin) is str)
                and saved[:4]
                == (
                    self._key(owner),
                    observation,
                    expected_generation_pin,
                    self._reservation_witness(scope),
                )
            ):
                key, receipt = saved[0], saved[4]
            else:
                key, _, receipt, _ = self._acquire_observation(
                    owner, observation, expected_generation_pin, scope
                )
                self._same_observation(receipt, observation)
            if receipt.disposition == "reserved":
                self._finish_observation(key, observation.observation_id, "declined")
                receipt = self._receipt(key, observation.observation_id)
            return receipt

    def retain(self, *, owner, observation, expected_generation_pin, generation, items, scope):
        return self._retain(
            owner, observation, expected_generation_pin, generation, items, scope, None
        )

    def retain_new(
        self,
        *,
        owner,
        observation,
        expected_generation_pin,
        generation,
        items,
        scope,
        equivalent_wordings,
    ):
        if equivalent_wordings is None:
            raise MemoryCorpusStorageError("Memory wording batch is invalid.")
        return self._retain(
            owner,
            observation,
            expected_generation_pin,
            generation,
            items,
            scope,
            equivalent_wordings,
        )

    def _retain(
        self,
        owner,
        observation,
        expected_generation_pin,
        generation,
        items,
        scope,
        equivalent_wordings,
    ):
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
        if equivalent_wordings is not None:
            validate_wordings(items, equivalent_wordings)
        with self._atomic():
            key, current, receipt, fence_phase = self._acquire_observation(
                owner,
                observation,
                expected_generation_pin,
                scope,
            )
            self._same_observation(receipt, observation)
            if receipt.disposition == "declined":
                return receipt
            if current is not None and current != generation:
                raise MemoryCorpusStorageError("Memory generation facts conflict.")
            if receipt.disposition == "retained":
                if equivalent_wordings is not None:
                    # Suppressed proposals were never stored. Verify the published
                    # subset even if another observation's earlier fact was forgotten.
                    published_ids = {item.memory_id for item in receipt.items}
                    items = tuple(item for item in items if item.memory_id in published_ids)
                if receipt.generation_pin != generation.generation_pin or receipt.items != items:
                    raise MemoryCorpusStorageError("Memory retained facts conflict.")
                return receipt
            if equivalent_wordings is not None:
                items = new_items(self, key, current, items, equivalent_wordings)
            # Existing receipts and decline remain usable while promotion is
            # ready; only new retained content must stop at this interlock.
            if fence_phase == "ready":
                raise MemoryCorpusStorageError(
                    "Memory retention is fenced for generation promotion."
                )
            if not items:
                self._finish_observation(key, observation.observation_id, "declined")
                return self._receipt(key, observation.observation_id)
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

    def _wording_matches(self, statement, values):
        return self._row(statement, values)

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


_OBSERVATION_READERS = tuple(
    (name, getattr(SelectedMemoryCorpusStore, name))
    for name in ("snapshot", "read_receipt", "_receipt", "_receipt_rows")
)
_PINNED_MUTATION_READERS = tuple(
    (name, getattr(SelectedMemoryCorpusStore, name))
    for name in (
        "snapshot",
        "_acquire_observation",
        "_decode_generation",
        "_snapshot_query",
        "reserve",
        "decline",
        "_receipt_rows",
    )
)
