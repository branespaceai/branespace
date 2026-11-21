-- Each document contains one row in the column order of the corresponding projection.
CREATE VIEW oauth_resource_projection_commands (
    resource_before, resource_after, binding_before, binding_after, frontier_before, frontier_after
) AS SELECT NULL, NULL, NULL, NULL, NULL, NULL WHERE 0;

CREATE TRIGGER write_oauth_resource_projection INSTEAD OF INSERT ON oauth_resource_projection_commands
BEGIN
    INSERT INTO oauth_resource_use_current (
        resource_kind, resource_id, binding_digest, reservation_event_id, dispatch_event_id, terminal_event_id, closure_event_id, rejection_event_id, last_event_id, last_sequence, held_refresh, held_replacement
    ) SELECT
        json_extract(NEW.resource_after, '$[0]'),
        json_extract(NEW.resource_after, '$[1]'),
        json_extract(NEW.resource_after, '$[2]'),
        json_extract(NEW.resource_after, '$[3]'),
        json_extract(NEW.resource_after, '$[4]'),
        json_extract(NEW.resource_after, '$[5]'),
        json_extract(NEW.resource_after, '$[6]'),
        json_extract(NEW.resource_after, '$[7]'),
        json_extract(NEW.resource_after, '$[8]'),
        json_extract(NEW.resource_after, '$[9]'),
        json_extract(NEW.resource_after, '$[10]'),
        json_extract(NEW.resource_after, '$[11]')
    WHERE NEW.resource_before IS NULL OR EXISTS (
        SELECT 1 FROM oauth_resource_use_current WHERE resource_kind = json_extract(NEW.resource_before, '$[0]') AND resource_id = json_extract(NEW.resource_before, '$[1]')
    )
    ON CONFLICT (resource_kind, resource_id) DO UPDATE SET
        binding_digest = excluded.binding_digest,
        reservation_event_id = excluded.reservation_event_id,
        dispatch_event_id = excluded.dispatch_event_id,
        terminal_event_id = excluded.terminal_event_id,
        closure_event_id = excluded.closure_event_id,
        rejection_event_id = excluded.rejection_event_id,
        last_event_id = excluded.last_event_id,
        last_sequence = excluded.last_sequence,
        held_refresh = excluded.held_refresh,
        held_replacement = excluded.held_replacement
    WHERE NEW.resource_before IS NOT NULL
      AND resource_kind IS json_extract(NEW.resource_before, '$[0]')
      AND resource_id IS json_extract(NEW.resource_before, '$[1]')
      AND binding_digest IS json_extract(NEW.resource_before, '$[2]')
      AND reservation_event_id IS json_extract(NEW.resource_before, '$[3]')
      AND dispatch_event_id IS json_extract(NEW.resource_before, '$[4]')
      AND terminal_event_id IS json_extract(NEW.resource_before, '$[5]')
      AND closure_event_id IS json_extract(NEW.resource_before, '$[6]')
      AND rejection_event_id IS json_extract(NEW.resource_before, '$[7]')
      AND last_event_id IS json_extract(NEW.resource_before, '$[8]')
      AND last_sequence IS json_extract(NEW.resource_before, '$[9]')
      AND held_refresh IS json_extract(NEW.resource_before, '$[10]')
      AND held_replacement IS json_extract(NEW.resource_before, '$[11]');
    SELECT CASE WHEN changes() <> 1 THEN RAISE(ABORT, 'Resource projection changed') END;

    INSERT INTO oauth_resource_use_bindings (
        binding_digest, first_event_id, last_resource_kind, last_resource_id, last_event_id, last_sequence, held_refresh_count, held_replacement_count
    ) SELECT
        json_extract(NEW.binding_after, '$[0]'),
        json_extract(NEW.binding_after, '$[1]'),
        json_extract(NEW.binding_after, '$[2]'),
        json_extract(NEW.binding_after, '$[3]'),
        json_extract(NEW.binding_after, '$[4]'),
        json_extract(NEW.binding_after, '$[5]'),
        json_extract(NEW.binding_after, '$[6]'),
        json_extract(NEW.binding_after, '$[7]')
    WHERE NEW.binding_before IS NULL OR EXISTS (
        SELECT 1 FROM oauth_resource_use_bindings WHERE binding_digest = json_extract(NEW.binding_before, '$[0]')
    )
    ON CONFLICT (binding_digest) DO UPDATE SET
        first_event_id = excluded.first_event_id,
        last_resource_kind = excluded.last_resource_kind,
        last_resource_id = excluded.last_resource_id,
        last_event_id = excluded.last_event_id,
        last_sequence = excluded.last_sequence,
        held_refresh_count = excluded.held_refresh_count,
        held_replacement_count = excluded.held_replacement_count
    WHERE NEW.binding_before IS NOT NULL
      AND binding_digest IS json_extract(NEW.binding_before, '$[0]')
      AND first_event_id IS json_extract(NEW.binding_before, '$[1]')
      AND last_resource_kind IS json_extract(NEW.binding_before, '$[2]')
      AND last_resource_id IS json_extract(NEW.binding_before, '$[3]')
      AND last_event_id IS json_extract(NEW.binding_before, '$[4]')
      AND last_sequence IS json_extract(NEW.binding_before, '$[5]')
      AND held_refresh_count IS json_extract(NEW.binding_before, '$[6]')
      AND held_replacement_count IS json_extract(NEW.binding_before, '$[7]');
    SELECT CASE WHEN changes() <> 1 THEN RAISE(ABORT, 'Resource projection changed') END;

    UPDATE oauth_resource_use_global SET
        singleton = json_extract(NEW.frontier_after, '$[0]'),
        last_event_id = json_extract(NEW.frontier_after, '$[1]'),
        last_sequence = json_extract(NEW.frontier_after, '$[2]')
    WHERE singleton IS json_extract(NEW.frontier_before, '$[0]')
      AND last_event_id IS json_extract(NEW.frontier_before, '$[1]')
      AND last_sequence IS json_extract(NEW.frontier_before, '$[2]');
    SELECT CASE WHEN changes() <> 1 THEN RAISE(ABORT, 'Resource projection changed') END;
END;
