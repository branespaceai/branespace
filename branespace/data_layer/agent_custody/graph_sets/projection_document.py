"""Encode the bounded relation program for native JSON consumers."""

import json

from branespace.kernel.domain.substrate.branes import relation_participants_payload


def projection_documents(created, new_events):
    """Yield bounded ASCII envelopes, or the individual relation for scalar binding."""
    events = {row[0]: row for row in new_events}
    entries, size = [], 2
    for identity, source_id, draft in created:
        entry = dict(id=identity, source_event_id=source_id, relation_type=draft.relation_type,
                     weight=draft.weight, schema_version=draft.schema_version,
                     participants=relation_participants_payload(draft.participants))
        if source_id in events:
            _, _, actor, _, payload = events[source_id]
            entry.update(actor=actor, event_payload=payload)
        encoded = json.dumps(entry, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
        if entries and size + 1 + len(encoded) > 256 * 1024:
            yield "[" + ",".join(entries) + "]", None
            entries, size = [], 2
        if 2 + len(encoded) > 256 * 1024:
            yield None, ((identity, source_id, draft), events.get(source_id))
        else:
            size += len(encoded) + bool(entries)
            entries.append(encoded)
    if entries:
        yield "[" + ",".join(entries) + "]", None
