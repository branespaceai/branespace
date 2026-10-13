CREATE TABLE agent_tool_operation_approvals (
    approval_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    run_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_model_move_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    state nvarchar(11) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('prepared','approved','consumed','denied','expired','invalidated')),
    revision TINYINT NOT NULL CHECK (revision BETWEEN 1 AND 3),
    record_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    record_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(record_json,VALUE)=1),
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (approval_id) REFERENCES branes(id),
    FOREIGN KEY (run_id) REFERENCES runs(id),
    FOREIGN KEY (source_model_move_id) REFERENCES moves(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(approval_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX agent_tool_operation_approvals_u1 ON agent_tool_operation_approvals(source_event_id)
/
CREATE UNIQUE INDEX tool_one_pending_approval ON agent_tool_operation_approvals(run_id) WHERE state IN ('prepared','approved')
/
CREATE TABLE agent_tool_remote_sources (
    source_brane_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 PRIMARY KEY NONCLUSTERED,
    revision BIGINT NOT NULL CHECK (revision>0),
    state nvarchar(8) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (state IN ('active','disabled','deleted')),
    content_json nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (ISJSON(content_json,VALUE)=1),
    content_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    connection_id nvarchar(37) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    connection_created_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_binding_digest nvarchar(71) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    source_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
    FOREIGN KEY (source_brane_id) REFERENCES branes(id),
    FOREIGN KEY (connection_id) REFERENCES connections(connection_id),
    FOREIGN KEY (connection_created_event_id) REFERENCES events(id),
    FOREIGN KEY (source_event_id) REFERENCES events(id),
    CHECK (DATALENGTH(source_brane_id)<=72),
    CHECK (DATALENGTH(connection_created_event_id)<=72),
    CHECK (DATALENGTH(source_event_id)<=72)
)
/
CREATE UNIQUE INDEX agent_tool_remote_sources_u1 ON agent_tool_remote_sources(source_event_id)
/
