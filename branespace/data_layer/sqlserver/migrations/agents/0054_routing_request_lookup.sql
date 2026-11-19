-- Locate canonical routing requests independently of their mutable attempt projection.
ALTER TABLE events ADD correlation_request_key_digest AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'request_key_digest',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_request_key_digest ON events(correlation_request_key_digest,event_type,sequence)
/
