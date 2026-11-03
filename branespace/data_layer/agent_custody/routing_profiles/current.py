"""Current routing ownership; no ordinary read replays superseded revisions."""

from branespace.kernel.domain.agents.presets.composition_presets import validate_preset_id
from branespace.kernel.domain.agents.presets.routing_presets import RoutingProfileRecord

from .facts import canonical_record, records
from .queries import bind, query, split


class RoutingCurrentProjection:
    def __init__(self, connection, fields, *, dialect, read, execute, event):
        self._connection, self._fields, self._dialect = connection, fields, dialect
        self._read, self._execute, self._event = read, execute, event

    def _acquire(self, **options):
        statement, values, maximum = query(dialect=self._dialect, **options)
        return split(self._read(statement, values, maximum), event=self._event)

    def get(self, profile_id):
        validate_preset_id(profile_id)
        found, _, _ = records(self._acquire(profile_id=profile_id))
        return found[profile_id]

    def list_records(self, *, limit, after_profile_id=None, include_deleted=False):
        if type(limit) is not int or not 1 <= limit <= 101 or type(include_deleted) is not bool:
            raise ValueError("Invalid routing Profile page size.")
        if after_profile_id is not None:
            validate_preset_id(after_profile_id)
        found, _, _ = records(
            self._acquire(
                limit=limit, after_profile_id=after_profile_id, include_deleted=include_deleted
            )
        )
        result = []
        for profile_id in sorted(found):
            item = found[profile_id]
            if item is None or (not include_deleted and item.status.value != "active"):
                raise ValueError("Routing current inventory is inconsistent.")
            if after_profile_id is not None and profile_id <= after_profile_id:
                raise ValueError("Routing current page ordering is inconsistent.")
            result.append(item)
        if len(result) > limit:
            raise ValueError("Routing current page exceeds its bound.")
        return tuple(result)

    def save(self, record):
        if type(record) is not RoutingProfileRecord:
            raise ValueError("Invalid routing Profile record.")
        if self.get(record.profile_id) != record:
            raise ValueError("Routing save requires its exact published canonical event.")

    def publish(self, event):
        """Called only by the canonical append owner, inside its event savepoint."""
        record = canonical_record(event)
        bundle = self._acquire(profile_id=record.profile_id)
        found, frontier, events = records(bundle, pending=True)
        row = bundle["root"][record.profile_id]
        if (
            events[row["target_last_sequence"]] != event
            or event.sequence != frontier["canonical_global_sequence"]
        ):
            raise ValueError("Routing save requires the exact newly appended canonical event.")
        # The command's transaction already contains the event. Every normalized
        # destination, root and derived coordinate stays inside its savepoint.
        self._fields.save(record, event.id)

        def b(name):
            return bind(self._dialect, name)

        params = dict(
            profile_id=record.profile_id, status=record.status.value, next_event_id=event.id
        )
        if found[record.profile_id] is None:
            statement = (
                "INSERT INTO routing_profile_heads(profile_id,status,creation_event_id,current_event_id) VALUES ("
                + ",".join(b(n) for n in ("profile_id", "status", "next_event_id", "next_event_id"))
                + ")"
            )
        else:
            params["previous_event_id"] = row["h_current_event_id"]
            statement = (
                f"UPDATE routing_profile_heads SET status={b('status')},current_event_id={b('next_event_id')} "
                f"WHERE profile_id={b('profile_id')} AND current_event_id={b('previous_event_id')}"
            )
        if self._execute(statement, params) != 1:
            raise ValueError("Routing current head was not atomically advanced.")
        global_params = dict(
            next_event_id=event.id,
            next_sequence=event.sequence,
            previous_sequence=frontier["global_sequence"],
        )
        statement = (
            f"UPDATE routing_profile_global SET last_event_id={b('next_event_id')},last_sequence={b('next_sequence')} "
            f"WHERE singleton=1 AND last_sequence={b('previous_sequence')} AND "
        )
        if frontier["global_event_id"] is None:
            statement += "last_event_id IS NULL"
        else:
            global_params["previous_event_id"] = frontier["global_event_id"]
            statement += f"last_event_id={b('previous_event_id')}"
        if self._execute(statement, global_params) != 1:
            raise ValueError("Routing current frontier was not atomically advanced.")
        if self.get(record.profile_id) != record:
            raise ValueError("Routing current publication readback differs.")


def project_event(connection, event, *, dialect):
    # Deferred imports avoid a cycle through historical destination capture's
    # event reader. The admitted concrete adapter supplies this closed dialect.
    from .access import RoutingAccess, components

    fields, _ = components(connection, dialect)
    access = RoutingAccess(connection, dialect)
    RoutingCurrentProjection(
        connection,
        fields,
        dialect=dialect,
        read=access.read,
        execute=access.write,
        event=access.event,
    ).publish(event)
