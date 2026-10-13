-- Existing ADR-123 finite delegation and contiguous Move-prefix projections.
-- Application admission owns consent and policy; these native routines only
-- enforce durable lifecycle correlation and mutation discipline.
CREATE TABLE agent_run_sequential_delegations (
    schema_id TEXT NOT NULL CHECK (schema_id='computer.execute.run_delegation.v1'),
    schema_version INTEGER NOT NULL CHECK (schema_version=1),
    delegation_id TEXT COLLATE "C" PRIMARY KEY,
    challenge_id TEXT COLLATE "C" NOT NULL UNIQUE,
    invocation_id TEXT COLLATE "C" NOT NULL UNIQUE,
    job_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES jobs(id),
    run_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES runs(id),
    delegation_scope_json TEXT NOT NULL CHECK (jsonb_typeof(delegation_scope_json::jsonb)='object'),
    delegation_scope_digest TEXT NOT NULL CHECK (delegation_scope_digest ~ '^sha256:[0-9a-f]{64}$'),
    state TEXT NOT NULL CHECK (state IN ('active','exhausted','expired','revoked','closed','quarantined')),
    revision BIGINT NOT NULL CHECK (revision>0),
    allowance_reserved BIGINT NOT NULL CHECK (allowance_reserved>=0),
    next_allowance_ordinal BIGINT NOT NULL CHECK (next_allowance_ordinal=allowance_reserved+1),
    active_operation_id TEXT COLLATE "C",
    state_changed_at TEXT COLLATE "C" NOT NULL,
    terminal_at TEXT COLLATE "C",
    terminal_reason TEXT CHECK (terminal_reason IN ('run_completed','run_failed','run_cancelled','computer_outcome_unknown')),
    CHECK ((delegation_scope_json::jsonb ->> 'delegation_id' = delegation_id
        AND delegation_scope_json::jsonb ->> 'challenge_id' = challenge_id
        AND delegation_scope_json::jsonb ->> 'invocation_id' = invocation_id
        AND delegation_scope_json::jsonb ->> 'job_id' = job_id
        AND delegation_scope_json::jsonb ->> 'run_id' = run_id
        AND delegation_scope_json::jsonb ->> 'schema_id' IN (
            'computer.execute.run_delegation_scope.v1','computer.execute.remote_channel.run_scope.v1')
        AND delegation_scope_json::jsonb -> 'schema_version' = '1'::jsonb
        AND delegation_scope_json::jsonb -> 'concurrency' = '1'::jsonb
        AND delegation_scope_json::jsonb ->> 'allowance_total' ~ '^[1-9][0-9]*$'
        AND (delegation_scope_json::jsonb ->> 'allowance_total')::bigint BETWEEN 1 AND 9007199254740991
        AND delegation_scope_json::jsonb ->> 'predicate_count' ~ '^[1-9][0-9]*$'
        AND (delegation_scope_json::jsonb ->> 'predicate_count')::integer BETWEEN 1 AND 16
        AND state_changed_at >= delegation_scope_json::jsonb ->> 'consumed_at') IS TRUE),
    CHECK (allowance_reserved <= (delegation_scope_json::jsonb ->> 'allowance_total')::bigint),
    CHECK (state NOT IN ('active','exhausted','expired') OR
        ((state IN ('active','expired') AND allowance_reserved < (delegation_scope_json::jsonb ->> 'allowance_total')::bigint)
        OR (state='exhausted' AND allowance_reserved = (delegation_scope_json::jsonb ->> 'allowance_total')::bigint))),
    CHECK (((state IN ('active','exhausted','expired','revoked') AND terminal_at IS NULL AND terminal_reason IS NULL)
        OR (state='closed' AND active_operation_id IS NULL AND terminal_at=state_changed_at
            AND terminal_reason IN ('run_completed','run_failed','run_cancelled'))
        OR (state='quarantined' AND active_operation_id IS NOT NULL AND terminal_at=state_changed_at
            AND terminal_reason='computer_outcome_unknown')) IS TRUE)
);
CREATE INDEX sequential_delegations_state ON agent_run_sequential_delegations(state,state_changed_at,delegation_id);

CREATE TABLE agent_run_sequential_move_prefixes (
    delegation_id TEXT COLLATE "C" NOT NULL UNIQUE REFERENCES agent_run_sequential_delegations(delegation_id),
    run_id TEXT COLLATE "C" PRIMARY KEY REFERENCES runs(id),
    move_count BIGINT NOT NULL DEFAULT 0 CHECK (move_count>=0),
    last_move_id TEXT COLLATE "C" UNIQUE REFERENCES moves(id),
    last_move_state TEXT CHECK (last_move_state IN ('pending','running','completed','failed','skipped')),
    CHECK ((move_count=0 AND last_move_id IS NULL AND last_move_state IS NULL)
        OR (move_count>0 AND last_move_id IS NOT NULL AND last_move_state IS NOT NULL))
);

CREATE FUNCTION sequential_delegation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        RAISE EXCEPTION 'sequential delegation records are durable';
    ELSIF TG_OP='UPDATE' THEN
        IF ROW(NEW.schema_id,NEW.schema_version,NEW.delegation_id,NEW.challenge_id,NEW.invocation_id,
            NEW.job_id,NEW.run_id,NEW.delegation_scope_json,NEW.delegation_scope_digest)
            IS DISTINCT FROM ROW(OLD.schema_id,OLD.schema_version,OLD.delegation_id,OLD.challenge_id,OLD.invocation_id,
            OLD.job_id,OLD.run_id,OLD.delegation_scope_json,OLD.delegation_scope_digest)
            OR OLD.state IN ('closed','quarantined') OR NEW.revision<>OLD.revision+1
            OR NEW.state_changed_at<OLD.state_changed_at OR NEW.allowance_reserved<OLD.allowance_reserved THEN
            RAISE EXCEPTION 'sequential delegation mutation is incoherent';
        END IF;
    ELSE
        IF NOT EXISTS (
            SELECT 1 FROM jobs j JOIN runs r ON r.job_id=j.id
            WHERE j.id=NEW.job_id AND r.id=NEW.run_id AND j.job_type='agent.run.v1'
                AND j.state='running' AND r.state='running'
                AND ((j.payload_json::jsonb ->> 'schema_id'='agent.run.sequential.job_metadata.v1'
                    AND NEW.delegation_scope_json::jsonb ->> 'command_origin' IN ('local.cli','local.http'))
                    OR (j.payload_json::jsonb ->> 'schema_id'='agent.run.remote_channel.job_metadata.v1'
                    AND NEW.delegation_scope_json::jsonb ->> 'command_origin'='remote.channel'
                    AND j.payload_json::jsonb #>> '{initiator,actor_id}'=NEW.delegation_scope_json::jsonb ->> 'actor_id'
                    AND j.payload_json::jsonb #> '{initiator,remote_channel}'=NEW.delegation_scope_json::jsonb -> 'remote_channel'))
                AND j.payload_json::jsonb ->> 'invocation_id'=NEW.invocation_id
                AND j.payload_json::jsonb ->> 'delegation_id'=NEW.delegation_id
                AND j.payload_json::jsonb ->> 'delegation_scope_digest'=NEW.delegation_scope_digest
                AND j.payload_json::jsonb ->> 'plan_commitment'=NEW.delegation_scope_json::jsonb ->> 'plan_commitment'
        ) OR EXISTS(SELECT 1 FROM moves WHERE run_id=NEW.run_id) THEN
            RAISE EXCEPTION 'sequential delegation requires the exact zero-Move lifecycle';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER sequential_delegation_guard BEFORE INSERT OR UPDATE OR DELETE ON agent_run_sequential_delegations
FOR EACH ROW EXECUTE FUNCTION sequential_delegation_guard();

CREATE FUNCTION sequential_prefix_initialize() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO agent_run_sequential_move_prefixes(delegation_id,run_id) VALUES (NEW.delegation_id,NEW.run_id);
    RETURN NEW;
END;
$$;
CREATE TRIGGER sequential_prefix_initialize AFTER INSERT ON agent_run_sequential_delegations
FOR EACH ROW EXECUTE FUNCTION sequential_prefix_initialize();

CREATE FUNCTION sequential_move_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE prefix agent_run_sequential_move_prefixes%ROWTYPE;
BEGIN
    SELECT * INTO prefix FROM agent_run_sequential_move_prefixes
        WHERE run_id=CASE WHEN TG_OP='INSERT' THEN NEW.run_id ELSE OLD.run_id END;
    IF NOT FOUND THEN
        -- A Move from an unrelated Run cannot be moved into this protected lane.
        IF TG_OP='UPDATE' AND NEW.run_id IS DISTINCT FROM OLD.run_id
            AND EXISTS(SELECT 1 FROM agent_run_sequential_move_prefixes WHERE run_id=NEW.run_id) THEN
            RAISE EXCEPTION 'sequential Move identity is immutable';
        END IF;
        IF TG_OP='DELETE' THEN RETURN OLD; END IF;
        RETURN NEW;
    END IF;
    IF TG_OP='DELETE' THEN RAISE EXCEPTION 'sequential Moves are durable'; END IF;
    IF TG_OP='INSERT' THEN
        IF NEW.sequence<>prefix.move_count+1 OR NEW.state<>'pending'
            OR (prefix.move_count>0 AND prefix.last_move_state<>'completed') THEN
            RAISE EXCEPTION 'sequential Move does not extend the completed prefix';
        END IF;
    ELSE
        IF ROW(NEW.id,NEW.run_id,NEW.sequence,NEW.move_type,NEW.payload_json)
            IS DISTINCT FROM ROW(OLD.id,OLD.run_id,OLD.sequence,OLD.move_type,OLD.payload_json) THEN
            RAISE EXCEPTION 'sequential Move identity is immutable';
        END IF;
        IF prefix.last_move_id<>OLD.id
            OR prefix.last_move_state<>OLD.state OR NOT (
                (OLD.state='pending' AND NEW.state='running')
                OR (OLD.state='running' AND NEW.state IN ('completed','failed'))) THEN
            RAISE EXCEPTION 'sequential Move transition is not the live tail';
        END IF;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER sequential_move_guard BEFORE INSERT OR DELETE OR UPDATE OF id,run_id,sequence,move_type,payload_json,state ON moves
FOR EACH ROW EXECUTE FUNCTION sequential_move_guard();

CREATE FUNCTION sequential_move_prefix_update() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='INSERT' THEN
        UPDATE agent_run_sequential_move_prefixes SET move_count=move_count+1,
            last_move_id=NEW.id,last_move_state=NEW.state WHERE run_id=NEW.run_id;
    ELSE
        UPDATE agent_run_sequential_move_prefixes SET last_move_state=NEW.state
            WHERE run_id=NEW.run_id AND last_move_id=NEW.id;
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER sequential_move_prefix_update AFTER INSERT OR UPDATE OF state ON moves
FOR EACH ROW EXECUTE FUNCTION sequential_move_prefix_update();
