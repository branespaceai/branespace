-- Locate every operation carrying a generation identity; canonical validation remains complete.
ALTER TABLE events ADD correlation_generation_id AS (CONVERT(binary(32),HASHBYTES('SHA2_256',CONVERT(varbinary(max),[__core__].core_json_scalar(payload_json,N'$',N'generation_id',N'1'))))) PERSISTED
/
CREATE INDEX events_correlation_generation_id ON events(correlation_generation_id,event_type,sequence)
/
