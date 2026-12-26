"""Connection projections and their canonical lifecycle evidence."""

_EVENT_FIELDS = ("sequence", "id", "event_type", "actor_id", "source", "payload_json", "created_at")


def joined_connection(row, decode, fields):
    """Decode the projection first, even if its joined event is absent."""
    if row is None:
        return None, None
    record = decode({key: value for key, value in dict(row).items() if not key.startswith("fact_")})
    fact = None if row["fact_sequence"] is None else {name: row["fact_" + name] for name in fields}
    return record, fact
