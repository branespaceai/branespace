"""One bounded pure ceremony decode memo over freshly acquired exact raw rows.

This skips neither SQL nor currentness. Every field consumed by the ceremony
query decoder, its scalar type, order and multiplicity must match. Returned
facts are detached, and the current storage observation is always supplied by
this acquisition. Unknown or large values simply use the normal decoder.
"""

import struct
from contextlib import suppress
from dataclasses import replace

from branespace.data_layer.common.authorization_journal.phase.facts import CeremonyPhaseFacts
from branespace.data_layer.common.transactions.observations import (
    UnretainedObservation,
    detached,
    retained_size,
)

_MAX_BYTES = 4 * 1024 * 1024


def _key(records, columns):
    if type(records) is not tuple or len(records) > 2048 or type(columns) is not tuple:
        return None
    result, size = [], 0
    for row in records:
        if type(row) is not dict:
            return None
        values = []
        for column in columns:
            value = row[column]
            kind = type(value)
            if kind not in (type(None), str, int, float, bool, bytes):
                return None
            size += (
                len(value.encode("utf-8")) if kind is str else len(value) if kind is bytes else 8
            )
            if size > _MAX_BYTES // 2:
                return None
            # Python equality conflates bool/int and signed zero. Neither may
            # hide a changed native scalar representation from the decoder.
            values.append((kind, struct.pack("!d", value) if kind is float else value))
        result.append(tuple(values))
    return columns, tuple(result)


def _copy(facts, observation):
    return replace(
        facts,
        storage_observation=observation,
        state=detached(facts.state),
        rows=detached(facts.rows),
        graph_facts=detached(facts.graph_facts),
    )


class CeremonyDecodeMemo:
    """Attempt-owned, at most one 4MiB entry; no transport or decision is kept."""

    __slots__ = ("_entry",)

    def __init__(self):
        self._entry = None

    def clear(self):
        self._entry = None

    def decode(self, *, records, columns, observation, read):
        try:
            try:
                key = _key(records, columns)
            except KeyError, TypeError, ValueError, AttributeError, RuntimeError:
                key = None
            entry = self._entry
            if key is not None and entry is not None and key == entry[0]:
                return _copy(entry[1], observation)
            self.clear()
            value = read()
            if (
                type(value) is CeremonyPhaseFacts
                and value.authority is None
                and value.inputs is None
                and value.idle is None
                and value.storage_observation is observation
                and key is not None
            ):
                with suppress(UnretainedObservation):
                    retained = _copy(value, observation)
                    if retained_size((key, retained)) <= _MAX_BYTES:
                        self._entry = key, retained
            return value
        except BaseException:
            self.clear()
            raise
