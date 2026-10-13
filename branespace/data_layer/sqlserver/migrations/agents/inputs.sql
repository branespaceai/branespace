CREATE TABLE origin_attempt_custody (
    custody_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    context_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    local_principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    store_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    node_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    operation_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    attempt_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    custody_state nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (custody_state IN ('unresolved','settled','disposed')),
    revision BIGINT NOT NULL CHECK (revision>=1),
    payload_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(payload_json,VALUE)=1),
    prepared_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (custody_id) REFERENCES branes(id),
    FOREIGN KEY (context_id) REFERENCES local_managed_contexts(context_id),
    FOREIGN KEY (local_principal_id) REFERENCES branes(id),
    FOREIGN KEY (prepared_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(custody_id)<=72),
    CHECK (DATALENGTH(context_id)<=72),
    CHECK (DATALENGTH(local_principal_id)<=72),
    CHECK (DATALENGTH(prepared_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX origin_attempt_custody_u1 ON origin_attempt_custody(prepared_event_id)
/
CREATE UNIQUE INDEX origin_attempt_custody_u2 ON origin_attempt_custody(store_id,history_id,node_id,operation_id,attempt_id)
/
CREATE TABLE conversation_pending_inputs (
    input_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    session_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    [mode] nvarchar(5) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK ([mode] IN ('queue','steer')),
    revision BIGINT NOT NULL CHECK (revision>0),
    state nvarchar(11) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('pending','dispatching','running','applied','held','completed','removed')),
    position BIGINT NOT NULL CHECK (position>0),
    command_object_id nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    request_digest nvarchar(64) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    target_turn_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
    turn_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
    reason nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (input_id) REFERENCES branes(id),
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (target_turn_id) REFERENCES branes(id),
    FOREIGN KEY (turn_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(input_id)<=72),
    CHECK (DATALENGTH(session_id)<=72),
    CHECK (DATALENGTH(target_turn_id)<=72),
    CHECK (DATALENGTH(turn_id)<=72),
    CHECK (DATALENGTH(latest_event_id)<=72)
)
/
CREATE INDEX pending_input_session_idx ON conversation_pending_inputs (session_id)
/
CREATE TABLE managed_pending_input_origins (
    input_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    session_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    store_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    context_id nvarchar(255) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    principal_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    private_space_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    node_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    enrollment_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (input_id) REFERENCES conversation_pending_inputs(input_id) ON DELETE CASCADE,
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (principal_id) REFERENCES branes(id),
    FOREIGN KEY (private_space_id) REFERENCES branes(id),
    FOREIGN KEY (node_id) REFERENCES enrolled_nodes(node_id),
    FOREIGN KEY (enrollment_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(input_id)<=72),
    CHECK (DATALENGTH(session_id)<=72),
    CHECK (DATALENGTH(principal_id)<=72),
    CHECK (DATALENGTH(private_space_id)<=72),
    CHECK (DATALENGTH(node_id)<=72),
    CHECK (DATALENGTH(enrollment_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX managed_pending_input_origins_u1 ON managed_pending_input_origins(source_event_id)
/
CREATE INDEX managed_origin_session_idx ON managed_pending_input_origins (session_id)
/
CREATE TABLE conversation_input_controls (
    session_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    history_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    revision BIGINT NOT NULL CHECK (revision>0),
    paused TINYINT NOT NULL CHECK (paused IN (0,1)),
    reviewed_turn_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
    latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    PRIMARY KEY NONCLUSTERED (history_id,session_id),
    FOREIGN KEY (session_id) REFERENCES branes(id),
    FOREIGN KEY (reviewed_turn_id) REFERENCES branes(id),
    FOREIGN KEY (latest_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(session_id)<=72),
    CHECK (DATALENGTH(reviewed_turn_id)<=72),
    CHECK (DATALENGTH(latest_event_id)<=72)
)
/
CREATE UNIQUE INDEX conversation_input_controls_u1 ON conversation_input_controls(latest_event_id)
/
