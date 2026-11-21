CREATE PROCEDURE core_project_oauth_resource_event(
    IN resource_before JSON,
    IN resource_after JSON,
    IN binding_before JSON,
    IN binding_after JSON,
    IN frontier_before JSON,
    IN frontier_after JSON)
SQL SECURITY INVOKER MODIFIES SQL DATA
BEGIN
    IF resource_before IS NULL THEN
        INSERT INTO oauth_resource_use_current (
            resource_kind, resource_id, binding_digest, reservation_event_id, dispatch_event_id, terminal_event_id, closure_event_id, rejection_event_id, last_event_id, last_sequence, held_refresh, held_replacement
        ) SELECT v.resource_kind, v.resource_id, v.binding_digest, v.reservation_event_id, v.dispatch_event_id, v.terminal_event_id, v.closure_event_id, v.rejection_event_id, v.last_event_id, v.last_sequence, v.held_refresh, v.held_replacement
        FROM JSON_TABLE(resource_after, '$' COLUMNS (
            resource_kind VARCHAR(128) PATH '$[0]' ERROR ON EMPTY ERROR ON ERROR,
            resource_id VARCHAR(128) PATH '$[1]' ERROR ON EMPTY ERROR ON ERROR,
            binding_digest VARCHAR(128) PATH '$[2]' ERROR ON EMPTY ERROR ON ERROR,
            reservation_event_id VARCHAR(128) PATH '$[3]' ERROR ON EMPTY ERROR ON ERROR,
            dispatch_event_id VARCHAR(128) PATH '$[4]' ERROR ON EMPTY ERROR ON ERROR,
            terminal_event_id VARCHAR(128) PATH '$[5]' ERROR ON EMPTY ERROR ON ERROR,
            closure_event_id VARCHAR(128) PATH '$[6]' ERROR ON EMPTY ERROR ON ERROR,
            rejection_event_id VARCHAR(128) PATH '$[7]' ERROR ON EMPTY ERROR ON ERROR,
            last_event_id VARCHAR(128) PATH '$[8]' ERROR ON EMPTY ERROR ON ERROR,
            last_sequence BIGINT PATH '$[9]' ERROR ON EMPTY ERROR ON ERROR,
            held_refresh BIGINT PATH '$[10]' ERROR ON EMPTY ERROR ON ERROR,
            held_replacement BIGINT PATH '$[11]' ERROR ON EMPTY ERROR ON ERROR
        )) v;
        IF ROW_COUNT() <> 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Resource projection changed'; END IF;
    ELSE
        UPDATE oauth_resource_use_current t
        JOIN JSON_TABLE(resource_before, '$' COLUMNS (
            resource_kind VARCHAR(128) PATH '$[0]' ERROR ON EMPTY ERROR ON ERROR,
            resource_id VARCHAR(128) PATH '$[1]' ERROR ON EMPTY ERROR ON ERROR,
            binding_digest VARCHAR(128) PATH '$[2]' ERROR ON EMPTY ERROR ON ERROR,
            reservation_event_id VARCHAR(128) PATH '$[3]' ERROR ON EMPTY ERROR ON ERROR,
            dispatch_event_id VARCHAR(128) PATH '$[4]' ERROR ON EMPTY ERROR ON ERROR,
            terminal_event_id VARCHAR(128) PATH '$[5]' ERROR ON EMPTY ERROR ON ERROR,
            closure_event_id VARCHAR(128) PATH '$[6]' ERROR ON EMPTY ERROR ON ERROR,
            rejection_event_id VARCHAR(128) PATH '$[7]' ERROR ON EMPTY ERROR ON ERROR,
            last_event_id VARCHAR(128) PATH '$[8]' ERROR ON EMPTY ERROR ON ERROR,
            last_sequence BIGINT PATH '$[9]' ERROR ON EMPTY ERROR ON ERROR,
            held_refresh BIGINT PATH '$[10]' ERROR ON EMPTY ERROR ON ERROR,
            held_replacement BIGINT PATH '$[11]' ERROR ON EMPTY ERROR ON ERROR
        )) prior ON t.resource_kind <=> prior.resource_kind
            AND t.resource_id <=> prior.resource_id
            AND t.binding_digest <=> prior.binding_digest
            AND t.reservation_event_id <=> prior.reservation_event_id
            AND t.dispatch_event_id <=> prior.dispatch_event_id
            AND t.terminal_event_id <=> prior.terminal_event_id
            AND t.closure_event_id <=> prior.closure_event_id
            AND t.rejection_event_id <=> prior.rejection_event_id
            AND t.last_event_id <=> prior.last_event_id
            AND t.last_sequence <=> prior.last_sequence
            AND t.held_refresh <=> prior.held_refresh
            AND t.held_replacement <=> prior.held_replacement
        CROSS JOIN JSON_TABLE(resource_after, '$' COLUMNS (
            resource_kind VARCHAR(128) PATH '$[0]' ERROR ON EMPTY ERROR ON ERROR,
            resource_id VARCHAR(128) PATH '$[1]' ERROR ON EMPTY ERROR ON ERROR,
            binding_digest VARCHAR(128) PATH '$[2]' ERROR ON EMPTY ERROR ON ERROR,
            reservation_event_id VARCHAR(128) PATH '$[3]' ERROR ON EMPTY ERROR ON ERROR,
            dispatch_event_id VARCHAR(128) PATH '$[4]' ERROR ON EMPTY ERROR ON ERROR,
            terminal_event_id VARCHAR(128) PATH '$[5]' ERROR ON EMPTY ERROR ON ERROR,
            closure_event_id VARCHAR(128) PATH '$[6]' ERROR ON EMPTY ERROR ON ERROR,
            rejection_event_id VARCHAR(128) PATH '$[7]' ERROR ON EMPTY ERROR ON ERROR,
            last_event_id VARCHAR(128) PATH '$[8]' ERROR ON EMPTY ERROR ON ERROR,
            last_sequence BIGINT PATH '$[9]' ERROR ON EMPTY ERROR ON ERROR,
            held_refresh BIGINT PATH '$[10]' ERROR ON EMPTY ERROR ON ERROR,
            held_replacement BIGINT PATH '$[11]' ERROR ON EMPTY ERROR ON ERROR
        )) v
        SET t.binding_digest = v.binding_digest,
            t.reservation_event_id = v.reservation_event_id,
            t.dispatch_event_id = v.dispatch_event_id,
            t.terminal_event_id = v.terminal_event_id,
            t.closure_event_id = v.closure_event_id,
            t.rejection_event_id = v.rejection_event_id,
            t.last_event_id = v.last_event_id,
            t.last_sequence = v.last_sequence,
            t.held_refresh = v.held_refresh,
            t.held_replacement = v.held_replacement;
        IF ROW_COUNT() <> 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Resource projection changed'; END IF;
    END IF;

    IF binding_before IS NULL THEN
        INSERT INTO oauth_resource_use_bindings (
            binding_digest, first_event_id, last_resource_kind, last_resource_id, last_event_id, last_sequence, held_refresh_count, held_replacement_count
        ) SELECT v.binding_digest, v.first_event_id, v.last_resource_kind, v.last_resource_id, v.last_event_id, v.last_sequence, v.held_refresh_count, v.held_replacement_count
        FROM JSON_TABLE(binding_after, '$' COLUMNS (
            binding_digest VARCHAR(128) PATH '$[0]' ERROR ON EMPTY ERROR ON ERROR,
            first_event_id VARCHAR(128) PATH '$[1]' ERROR ON EMPTY ERROR ON ERROR,
            last_resource_kind VARCHAR(128) PATH '$[2]' ERROR ON EMPTY ERROR ON ERROR,
            last_resource_id VARCHAR(128) PATH '$[3]' ERROR ON EMPTY ERROR ON ERROR,
            last_event_id VARCHAR(128) PATH '$[4]' ERROR ON EMPTY ERROR ON ERROR,
            last_sequence BIGINT PATH '$[5]' ERROR ON EMPTY ERROR ON ERROR,
            held_refresh_count BIGINT PATH '$[6]' ERROR ON EMPTY ERROR ON ERROR,
            held_replacement_count BIGINT PATH '$[7]' ERROR ON EMPTY ERROR ON ERROR
        )) v;
        IF ROW_COUNT() <> 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Resource projection changed'; END IF;
    ELSE
        UPDATE oauth_resource_use_bindings t
        JOIN JSON_TABLE(binding_before, '$' COLUMNS (
            binding_digest VARCHAR(128) PATH '$[0]' ERROR ON EMPTY ERROR ON ERROR,
            first_event_id VARCHAR(128) PATH '$[1]' ERROR ON EMPTY ERROR ON ERROR,
            last_resource_kind VARCHAR(128) PATH '$[2]' ERROR ON EMPTY ERROR ON ERROR,
            last_resource_id VARCHAR(128) PATH '$[3]' ERROR ON EMPTY ERROR ON ERROR,
            last_event_id VARCHAR(128) PATH '$[4]' ERROR ON EMPTY ERROR ON ERROR,
            last_sequence BIGINT PATH '$[5]' ERROR ON EMPTY ERROR ON ERROR,
            held_refresh_count BIGINT PATH '$[6]' ERROR ON EMPTY ERROR ON ERROR,
            held_replacement_count BIGINT PATH '$[7]' ERROR ON EMPTY ERROR ON ERROR
        )) prior ON t.binding_digest <=> prior.binding_digest
            AND t.first_event_id <=> prior.first_event_id
            AND t.last_resource_kind <=> prior.last_resource_kind
            AND t.last_resource_id <=> prior.last_resource_id
            AND t.last_event_id <=> prior.last_event_id
            AND t.last_sequence <=> prior.last_sequence
            AND t.held_refresh_count <=> prior.held_refresh_count
            AND t.held_replacement_count <=> prior.held_replacement_count
        CROSS JOIN JSON_TABLE(binding_after, '$' COLUMNS (
            binding_digest VARCHAR(128) PATH '$[0]' ERROR ON EMPTY ERROR ON ERROR,
            first_event_id VARCHAR(128) PATH '$[1]' ERROR ON EMPTY ERROR ON ERROR,
            last_resource_kind VARCHAR(128) PATH '$[2]' ERROR ON EMPTY ERROR ON ERROR,
            last_resource_id VARCHAR(128) PATH '$[3]' ERROR ON EMPTY ERROR ON ERROR,
            last_event_id VARCHAR(128) PATH '$[4]' ERROR ON EMPTY ERROR ON ERROR,
            last_sequence BIGINT PATH '$[5]' ERROR ON EMPTY ERROR ON ERROR,
            held_refresh_count BIGINT PATH '$[6]' ERROR ON EMPTY ERROR ON ERROR,
            held_replacement_count BIGINT PATH '$[7]' ERROR ON EMPTY ERROR ON ERROR
        )) v
        SET t.first_event_id = v.first_event_id,
            t.last_resource_kind = v.last_resource_kind,
            t.last_resource_id = v.last_resource_id,
            t.last_event_id = v.last_event_id,
            t.last_sequence = v.last_sequence,
            t.held_refresh_count = v.held_refresh_count,
            t.held_replacement_count = v.held_replacement_count;
        IF ROW_COUNT() <> 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Resource projection changed'; END IF;
    END IF;

    UPDATE oauth_resource_use_global t
    JOIN JSON_TABLE(frontier_before, '$' COLUMNS (
        singleton BIGINT PATH '$[0]' ERROR ON EMPTY ERROR ON ERROR,
        last_event_id VARCHAR(128) PATH '$[1]' ERROR ON EMPTY ERROR ON ERROR,
        last_sequence BIGINT PATH '$[2]' ERROR ON EMPTY ERROR ON ERROR
    )) prior ON t.singleton <=> prior.singleton
        AND t.last_event_id <=> prior.last_event_id
        AND t.last_sequence <=> prior.last_sequence
    CROSS JOIN JSON_TABLE(frontier_after, '$' COLUMNS (
        singleton BIGINT PATH '$[0]' ERROR ON EMPTY ERROR ON ERROR,
        last_event_id VARCHAR(128) PATH '$[1]' ERROR ON EMPTY ERROR ON ERROR,
        last_sequence BIGINT PATH '$[2]' ERROR ON EMPTY ERROR ON ERROR
    )) v
    SET t.last_event_id = v.last_event_id,
        t.last_sequence = v.last_sequence;
    IF ROW_COUNT() <> 1 THEN SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT='Resource projection changed'; END IF;
END
/
