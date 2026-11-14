-- Queue candidates and complete identity histories use bounded indexed seeks.
ALTER TABLE events ADD correlation_session_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'session_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_session_id ON events(correlation_session_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_input_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'input_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_input_id ON events(correlation_input_id,event_type,sequence)
/
ALTER TABLE events ADD correlation_attempt_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'attempt_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_attempt_id ON events(correlation_attempt_id,event_type,sequence)
/
