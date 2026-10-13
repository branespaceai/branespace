CREATE TABLE agent_run_sequential_delegations (
    schema_id nvarchar(256) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (schema_id='computer.execute.run_delegation.v1'),
    schema_version TINYINT NOT NULL CHECK (schema_version=1),
    delegation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    challenge_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    invocation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    job_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    delegation_scope_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(delegation_scope_json,VALUE)=1),
    delegation_scope_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(11) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','exhausted','expired','revoked','closed','quarantined')),
    revision BIGINT NOT NULL CHECK (revision>0),
    allowance_reserved BIGINT NOT NULL CHECK (allowance_reserved>=0),
    next_allowance_ordinal BIGINT NOT NULL,
    active_operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    state_changed_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    terminal_at nvarchar(24) COLLATE Latin1_General_100_BIN2_UTF8,
    terminal_reason nvarchar(32) COLLATE Latin1_General_100_BIN2_UTF8
        CHECK (terminal_reason IN ('run_completed','run_failed','run_cancelled','computer_outcome_unknown')),
    CHECK (next_allowance_ordinal=allowance_reserved+1),
    FOREIGN KEY (job_id) REFERENCES jobs(id),
    FOREIGN KEY (run_id) REFERENCES runs(id)
)
/
CREATE UNIQUE INDEX agent_run_sequential_delegations_u1 ON agent_run_sequential_delegations(challenge_id)
/
CREATE UNIQUE INDEX agent_run_sequential_delegations_u2 ON agent_run_sequential_delegations(invocation_id)
/
CREATE UNIQUE INDEX agent_run_sequential_delegations_u3 ON agent_run_sequential_delegations(job_id)
/
CREATE UNIQUE INDEX agent_run_sequential_delegations_u4 ON agent_run_sequential_delegations(run_id)
/
CREATE INDEX sequential_delegations_state ON agent_run_sequential_delegations (state,
    state_changed_at,
    delegation_id)
/
CREATE TABLE agent_run_sequential_move_prefixes (
    delegation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    move_count BIGINT DEFAULT 0 NOT NULL CHECK (move_count>=0),
    last_move_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
    last_move_state nvarchar(9) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (last_move_state IN ('pending','running','completed','failed','skipped')),
    CHECK ((move_count=0 AND last_move_id IS NULL AND last_move_state IS NULL)
        OR (move_count>0 AND last_move_id IS NOT NULL AND last_move_state IS NOT NULL)),
    FOREIGN KEY (delegation_id) REFERENCES agent_run_sequential_delegations(delegation_id),
    FOREIGN KEY (run_id) REFERENCES runs(id),
    FOREIGN KEY (last_move_id) REFERENCES moves(id)
)
/
CREATE UNIQUE INDEX agent_run_sequential_move_prefixes_u1 ON agent_run_sequential_move_prefixes(delegation_id)
/
CREATE UNIQUE INDEX agent_run_sequential_move_prefixes_u2 ON agent_run_sequential_move_prefixes(last_move_id) WHERE last_move_id IS NOT NULL
/
