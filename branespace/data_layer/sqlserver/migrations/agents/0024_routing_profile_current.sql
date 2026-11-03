-- Current routing Profile coordinates; canonical events remain authoritative.
-- Explicit maintenance validates history and completes this derived projection.
ALTER TABLE events ADD routing_profile_id AS (CASE WHEN source='kernel.profile.routing_presets' AND DATALENGTH(JSON_VALUE(payload_json, '$.profile_id'))<=78 THEN CONVERT(nvarchar(39),JSON_VALUE(payload_json, '$.profile_id')) END) PERSISTED
/
CREATE INDEX routing_profile_events_idx ON events (routing_profile_id,sequence)
/
CREATE TABLE routing_profile_heads (
    profile_id nvarchar(39) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(profile_id)<=78),
    status nvarchar(7) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(status)<=14),
    creation_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(creation_event_id)<=72),
    current_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK (DATALENGTH(current_event_id)<=72),
    PRIMARY KEY NONCLUSTERED (profile_id),
    UNIQUE (creation_event_id),
    UNIQUE (current_event_id),
    FOREIGN KEY (creation_event_id) REFERENCES events(id),
    FOREIGN KEY (current_event_id) REFERENCES events(id),
    CHECK (status IN ('active','deleted'))
)
/
CREATE INDEX routing_profile_heads_page_idx ON routing_profile_heads (status,profile_id)
/
CREATE INDEX routing_profiles_page_idx ON routing_profiles (status,profile_id)
/
CREATE TABLE routing_profile_projection_state (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    format_version BIGINT NOT NULL CHECK (format_version BETWEEN 1 AND 1),
    complete BIGINT NOT NULL CHECK (complete BETWEEN 0 AND 1),
    PRIMARY KEY NONCLUSTERED (singleton)
)
/
INSERT INTO routing_profile_projection_state (singleton,format_version,complete) VALUES (1,1,0)
/
CREATE TABLE routing_profile_global (
    singleton BIGINT NOT NULL CHECK (singleton BETWEEN 1 AND 1),
    last_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 CHECK (DATALENGTH(last_event_id)<=72),
    last_sequence BIGINT NOT NULL CHECK (last_sequence BETWEEN 0 AND 9223372036854775807),
    PRIMARY KEY NONCLUSTERED (singleton),
    FOREIGN KEY (last_event_id) REFERENCES events(id),
    CHECK ((last_event_id IS NULL AND last_sequence=0) OR (last_event_id IS NOT NULL AND last_sequence>0))
)
/
INSERT INTO routing_profile_global (singleton,last_event_id,last_sequence) VALUES (1,NULL,0)
/
CREATE TRIGGER core_changed_7d8c47ce4ec83c16 ON routing_profile_global AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_2d7057d436a9b977 ON routing_profile_heads AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
CREATE TRIGGER core_changed_388489c2460edefd ON routing_profile_projection_state AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
