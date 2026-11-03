-- Total candidates preserve ambiguous keys for the existing strict read path.
-- '#' cannot be a valid requested UUID. It never authorizes a matching record.
CREATE FUNCTION [__core__].core_event_selector_prefix(
    @document nvarchar(max), @key nvarchar(128)
) RETURNS nvarchar(36) WITH SCHEMABINDING AS
BEGIN
    IF ISJSON(@document,VALUE)<>1 RETURN NULL;
    IF ISJSON(@document,OBJECT)<>1 RETURN N'#';
    DECLARE @matches bigint, @value nvarchar(36);
    SELECT @matches=COUNT_BIG(*),
        @value=MAX(CASE WHEN [type]=1 THEN LEFT([value],36) END)
    FROM OPENJSON(@document,N'$')
    WHERE CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),@key);
    IF @matches>1 RETURN N'#';
    RETURN @value;
END
/
-- Protected current locators; selected candidates retain canonical owner validation.
CREATE TABLE conversation_intake_heads (
 kind nvarchar(10) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL CHECK(kind IN('routing','pending','occurrence')),
 coordinate_key binary(32) NOT NULL,
 record_key nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL,
 record_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
 first_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES events(id),
 first_sequence bigint NOT NULL,
 origin_session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
 session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,
 latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8 NOT NULL REFERENCES events(id),
 event_sequence bigint NOT NULL,
 state nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
 invalid int NOT NULL CHECK(invalid IN(0,1)),
 candidate int NOT NULL CHECK(candidate IN(0,1)),
 PRIMARY KEY(kind,coordinate_key), CHECK(first_sequence>0 AND event_sequence>=first_sequence)
)
/
CREATE INDEX intake_current_session ON conversation_intake_heads(kind,candidate,session_id,first_sequence,coordinate_key)
/
CREATE INDEX intake_current_origin ON conversation_intake_heads(kind,candidate,origin_session_id,first_sequence,coordinate_key)
/
CREATE INDEX intake_current_identity ON conversation_intake_heads(kind,record_id)
/
ALTER TABLE events ADD intake_routing_prefix AS (
 CASE WHEN event_type=N'kernel.profile_routing.attempt.updated' THEN [__core__].core_event_selector_prefix(payload_json,N'attempt_id') END COLLATE Latin1_General_100_BIN2_UTF8
) PERSISTED
/
CREATE INDEX events_intake_routing_identity ON events(intake_routing_prefix,sequence) WHERE event_type=N'kernel.profile_routing.attempt.updated'
/
ALTER TABLE conversation_routing_attempts ADD intake_candidate AS (CASE WHEN CONVERT(varbinary(max),state) NOT IN(CONVERT(varbinary(max),N'submitted'),CONVERT(varbinary(max),N'failed'),CONVERT(varbinary(max),N'outcome_unknown'),CONVERT(varbinary(max),N'cancelled')) OR state IS NULL THEN 1 ELSE 0 END) PERSISTED
/
CREATE INDEX intake_routing_projection ON conversation_routing_attempts(conversation_id,intake_candidate,attempt_id)
/
WITH facts AS (SELECT e.id,e.sequence,e.actor_id,e.intake_routing_prefix AS prefix,
   k.record_key,HASHBYTES('SHA2_256',CONVERT(varbinary(max),k.record_key)) AS coordinate_key,
   s.record_id,s.session_id,CASE WHEN j.state_type=1 THEN j.state_value END AS state,
   CASE WHEN s.record_id IS NULL OR (s.session_id IS NULL)
    OR e.source IS NULL OR CONVERT(varbinary(max),e.source)<>CONVERT(varbinary(max),N'kernel.profile_routing')
    OR (CONVERT(varbinary(max),e.actor_id)<>CONVERT(varbinary(max),N'local.node.operator') OR e.actor_id IS NULL) OR j.key_count<>1 OR j.session_count<>1 OR j.state_count<>1
    OR COALESCE(CONVERT(int,j.state_type),-1)<>1 THEN 1 ELSE 0 END AS invalid
 FROM events e
 OUTER APPLY(SELECT
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'attempt_id') THEN [value] END) AS key_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'attempt_id') THEN [type] END) AS key_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'attempt_id') THEN 1 END) AS key_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [value] END) AS session_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [type] END) AS session_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN 1 END) AS session_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [value] END) AS state_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [type] END) AS state_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN 1 END) AS state_count
   FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END,N'$')) j
 CROSS APPLY(SELECT CONVERT(nvarchar(max),COALESCE(CONVERT(int,j.key_type),-1))+N':'+COALESCE(j.key_value,N'') AS record_key) k
 CROSS APPLY(SELECT
   CASE WHEN j.key_type=1 AND LEN(j.key_value+N'#')-1=36 THEN j.key_value END AS record_id,
   CASE WHEN j.session_type=1 AND LEN(j.session_value+N'#')-1=36 THEN j.session_value END AS session_id) s
 WHERE e.event_type=N'kernel.profile_routing.attempt.updated' ), summary AS (
 SELECT coordinate_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
  MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,
  MAX(invalid) AS invalid,COUNT(DISTINCT HASHBYTES('SHA2_256',CONVERT(varbinary(max),actor_id))) AS actors
 FROM facts GROUP BY coordinate_key
), selected AS (
 SELECT s.coordinate_key,
  CASE WHEN EXISTS(SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key
   AND CONVERT(varbinary(max),x.record_key)<>CONVERT(varbinary(max),f.record_key)) THEN NULL ELSE f.record_key END AS record_key,
  l.record_id,f.id AS first_event_id,s.first_sequence,o.session_id AS origin_session_id,
  l.session_id,l.id AS latest_event_id,l.sequence AS event_sequence,l.state,
  CASE WHEN s.invalid=1 OR s.actors>1 OR (o.session_id IS NOT NULL AND EXISTS(
   SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key AND x.sequence>=s.origin_sequence
   AND (x.session_id IS NULL OR x.session_id<>o.session_id))) THEN 1 ELSE 0 END AS invalid
 FROM summary s JOIN facts f ON f.sequence=s.first_sequence
 JOIN facts l ON l.sequence=s.event_sequence LEFT JOIN facts o ON o.sequence=s.origin_sequence
)
INSERT INTO conversation_intake_heads
SELECT 'routing',coordinate_key,record_key,record_id,first_event_id,first_sequence,origin_session_id,
 session_id,latest_event_id,event_sequence,state,invalid,
 CASE WHEN invalid=1 OR state IS NULL OR CONVERT(varbinary(max),state) NOT IN(CONVERT(varbinary(max),N'submitted'),CONVERT(varbinary(max),N'failed'),CONVERT(varbinary(max),N'outcome_unknown'),CONVERT(varbinary(max),N'cancelled')) THEN 1 ELSE 0 END FROM selected
/
CREATE TRIGGER intake_routing_event_insert ON events AFTER INSERT AS
BEGIN
 SET XACT_ABORT ON;
 SET NOCOUNT ON;
 IF NOT EXISTS(SELECT 1 FROM inserted WHERE event_type=N'kernel.profile_routing.attempt.updated') RETURN;
 DECLARE @facts TABLE(id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,sequence bigint,actor_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
  prefix nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,record_key nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,coordinate_key binary(32),
  record_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,state nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,invalid int);
 INSERT INTO @facts SELECT e.id,e.sequence,e.actor_id,e.intake_routing_prefix AS prefix,
   k.record_key,HASHBYTES('SHA2_256',CONVERT(varbinary(max),k.record_key)) AS coordinate_key,
   s.record_id,s.session_id,CASE WHEN j.state_type=1 THEN j.state_value END AS state,
   CASE WHEN s.record_id IS NULL OR (s.session_id IS NULL)
    OR e.source IS NULL OR CONVERT(varbinary(max),e.source)<>CONVERT(varbinary(max),N'kernel.profile_routing')
    OR (CONVERT(varbinary(max),e.actor_id)<>CONVERT(varbinary(max),N'local.node.operator') OR e.actor_id IS NULL) OR j.key_count<>1 OR j.session_count<>1 OR j.state_count<>1
    OR COALESCE(CONVERT(int,j.state_type),-1)<>1 THEN 1 ELSE 0 END AS invalid
 FROM inserted e
 OUTER APPLY(SELECT
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'attempt_id') THEN [value] END) AS key_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'attempt_id') THEN [type] END) AS key_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'attempt_id') THEN 1 END) AS key_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [value] END) AS session_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [type] END) AS session_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN 1 END) AS session_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [value] END) AS state_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [type] END) AS state_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN 1 END) AS state_count
   FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END,N'$')) j
 CROSS APPLY(SELECT CONVERT(nvarchar(max),COALESCE(CONVERT(int,j.key_type),-1))+N':'+COALESCE(j.key_value,N'') AS record_key) k
 CROSS APPLY(SELECT
   CASE WHEN j.key_type=1 AND LEN(j.key_value+N'#')-1=36 THEN j.key_value END AS record_id,
   CASE WHEN j.session_type=1 AND LEN(j.session_value+N'#')-1=36 THEN j.session_value END AS session_id) s
 WHERE e.event_type=N'kernel.profile_routing.attempt.updated' ;
 IF EXISTS(SELECT 1 FROM @facts f JOIN @facts x ON x.coordinate_key=f.coordinate_key
   WHERE CONVERT(varbinary(max),x.record_key)<>CONVERT(varbinary(max),f.record_key))
  THROW 50036,'Current intake locator identity differs',1;
 IF EXISTS(SELECT 1 FROM @facts f JOIN conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK)
   ON h.kind='routing' AND h.coordinate_key=f.coordinate_key
   WHERE CONVERT(varbinary(max),h.record_key)<>CONVERT(varbinary(max),f.record_key))
  THROW 50036,'Current intake locator identity differs',1;
 -- The prefix only narrows the search; complete typed raw identity decides it.
 IF EXISTS(SELECT 1 FROM @facts n WHERE NOT EXISTS(
   SELECT 1 FROM conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK)
   WHERE h.kind='routing' AND h.coordinate_key=n.coordinate_key)
  AND EXISTS(SELECT 1 FROM events e
   OUTER APPLY(SELECT MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'attempt_id') THEN [type] END) AS key_type,
    MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'attempt_id') THEN [value] END) AS key_value FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END,N'$')) j
   WHERE e.event_type=N'kernel.profile_routing.attempt.updated' AND (e.intake_routing_prefix=n.prefix OR e.intake_routing_prefix=N'#' OR n.prefix=N'#' OR (e.intake_routing_prefix IS NULL AND n.prefix IS NULL))
    AND e.sequence<n.sequence AND NOT EXISTS(SELECT 1 FROM @facts own WHERE own.id=e.id)
    AND CONVERT(varbinary(max),CONVERT(nvarchar(max),COALESCE(CONVERT(int,j.key_type),-1))+N':'+COALESCE(j.key_value,N''))=CONVERT(varbinary(max),n.record_key)))
  THROW 50036,'Current intake locators are unavailable',1;
 DECLARE @next TABLE(coordinate_key binary(32) PRIMARY KEY,record_key nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
  record_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,first_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,first_sequence bigint,
  origin_session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
  event_sequence bigint,state nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,invalid int);
 WITH summary AS (
  SELECT coordinate_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
   MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,MAX(invalid) AS invalid
  FROM @facts GROUP BY coordinate_key
 )
 INSERT INTO @next
 SELECT s.coordinate_key,f.record_key,l.record_id,COALESCE(h.first_event_id,f.id),
  COALESCE(h.first_sequence,s.first_sequence),COALESCE(h.origin_session_id,o.session_id),
  l.session_id,l.id,l.sequence,l.state,
  CASE WHEN s.invalid=1 OR h.invalid=1 OR EXISTS(SELECT 1 FROM @facts x WHERE x.coordinate_key=s.coordinate_key
   AND (CONVERT(varbinary(max),x.actor_id)<>CONVERT(varbinary(max),COALESCE(first_event.actor_id,f.actor_id))
    OR x.actor_id IS NULL)) OR (COALESCE(h.origin_session_id,o.session_id) IS NOT NULL AND EXISTS(
   SELECT 1 FROM @facts x WHERE x.coordinate_key=s.coordinate_key
    AND (h.origin_session_id IS NOT NULL OR x.sequence>=s.origin_sequence)
    AND (x.session_id IS NULL OR x.session_id<>COALESCE(h.origin_session_id,o.session_id)))) THEN 1 ELSE 0 END
 FROM summary s JOIN @facts f ON f.sequence=s.first_sequence JOIN @facts l ON l.sequence=s.event_sequence
 LEFT JOIN @facts o ON o.sequence=s.origin_sequence
 LEFT JOIN conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK) ON h.kind='routing' AND h.coordinate_key=s.coordinate_key
 LEFT JOIN events first_event ON first_event.id=h.first_event_id;
 UPDATE h SET record_id=n.record_id,origin_session_id=n.origin_session_id,session_id=n.session_id,
  latest_event_id=n.latest_event_id,event_sequence=n.event_sequence,state=n.state,invalid=n.invalid,
  candidate=CASE WHEN n.invalid=1 OR n.state IS NULL OR CONVERT(varbinary(max),n.state) NOT IN(CONVERT(varbinary(max),N'submitted'),CONVERT(varbinary(max),N'failed'),CONVERT(varbinary(max),N'outcome_unknown'),CONVERT(varbinary(max),N'cancelled')) THEN 1 ELSE 0 END
 FROM conversation_intake_heads h JOIN @next n ON h.coordinate_key=n.coordinate_key
 WHERE h.kind='routing' AND n.event_sequence>h.event_sequence;
 INSERT INTO conversation_intake_heads
 SELECT 'routing',n.coordinate_key,n.record_key,n.record_id,n.first_event_id,n.first_sequence,n.origin_session_id,
  n.session_id,n.latest_event_id,n.event_sequence,n.state,n.invalid,
  CASE WHEN n.invalid=1 OR n.state IS NULL OR CONVERT(varbinary(max),n.state) NOT IN(CONVERT(varbinary(max),N'submitted'),CONVERT(varbinary(max),N'failed'),CONVERT(varbinary(max),N'outcome_unknown'),CONVERT(varbinary(max),N'cancelled')) THEN 1 ELSE 0 END
 FROM @next n WHERE NOT EXISTS(SELECT 1 FROM conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK)
  WHERE h.kind='routing' AND h.coordinate_key=n.coordinate_key);
END
/
ALTER TABLE events ADD intake_pending_prefix AS (
 CASE WHEN event_type=N'kernel.conversation_inputs.updated' THEN [__core__].core_event_selector_prefix(payload_json,N'input_id') END COLLATE Latin1_General_100_BIN2_UTF8
) PERSISTED
/
CREATE INDEX events_intake_pending_identity ON events(intake_pending_prefix,sequence) WHERE event_type=N'kernel.conversation_inputs.updated'
/
ALTER TABLE conversation_pending_inputs ADD intake_candidate AS (CASE WHEN CONVERT(varbinary(max),state) NOT IN(CONVERT(varbinary(max),N'completed'),CONVERT(varbinary(max),N'removed')) OR state IS NULL THEN 1 ELSE 0 END) PERSISTED
/
CREATE INDEX intake_pending_projection ON conversation_pending_inputs(session_id,intake_candidate,input_id)
/
WITH facts AS (SELECT e.id,e.sequence,e.actor_id,e.intake_pending_prefix AS prefix,
   k.record_key,HASHBYTES('SHA2_256',CONVERT(varbinary(max),k.record_key)) AS coordinate_key,
   s.record_id,s.session_id,CASE WHEN j.state_type=1 THEN j.state_value END AS state,
   CASE WHEN s.record_id IS NULL OR (s.session_id IS NULL)
    OR e.source IS NULL OR CONVERT(varbinary(max),e.source)<>CONVERT(varbinary(max),N'kernel.conversation_inputs')
    OR (e.actor_id IS NULL OR DATALENGTH(e.actor_id)=0) OR j.key_count<>1 OR j.session_count<>1 OR j.state_count<>1
    OR COALESCE(CONVERT(int,j.state_type),-1)<>1 THEN 1 ELSE 0 END AS invalid
 FROM events e
 OUTER APPLY(SELECT
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'input_id') THEN [value] END) AS key_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'input_id') THEN [type] END) AS key_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'input_id') THEN 1 END) AS key_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [value] END) AS session_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [type] END) AS session_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN 1 END) AS session_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [value] END) AS state_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [type] END) AS state_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN 1 END) AS state_count
   FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END,N'$')) j
 CROSS APPLY(SELECT CONVERT(nvarchar(max),COALESCE(CONVERT(int,j.key_type),-1))+N':'+COALESCE(j.key_value,N'') AS record_key) k
 CROSS APPLY(SELECT
   CASE WHEN j.key_type=1 AND LEN(j.key_value+N'#')-1=36 THEN j.key_value END AS record_id,
   CASE WHEN j.session_type=1 AND LEN(j.session_value+N'#')-1=36 THEN j.session_value END AS session_id) s
 WHERE e.event_type=N'kernel.conversation_inputs.updated' ), summary AS (
 SELECT coordinate_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
  MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,
  MAX(invalid) AS invalid,COUNT(DISTINCT HASHBYTES('SHA2_256',CONVERT(varbinary(max),actor_id))) AS actors
 FROM facts GROUP BY coordinate_key
), selected AS (
 SELECT s.coordinate_key,
  CASE WHEN EXISTS(SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key
   AND CONVERT(varbinary(max),x.record_key)<>CONVERT(varbinary(max),f.record_key)) THEN NULL ELSE f.record_key END AS record_key,
  l.record_id,f.id AS first_event_id,s.first_sequence,o.session_id AS origin_session_id,
  l.session_id,l.id AS latest_event_id,l.sequence AS event_sequence,l.state,
  CASE WHEN s.invalid=1 OR s.actors>1 OR (o.session_id IS NOT NULL AND EXISTS(
   SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key AND x.sequence>=s.origin_sequence
   AND (x.session_id IS NULL OR x.session_id<>o.session_id))) THEN 1 ELSE 0 END AS invalid
 FROM summary s JOIN facts f ON f.sequence=s.first_sequence
 JOIN facts l ON l.sequence=s.event_sequence LEFT JOIN facts o ON o.sequence=s.origin_sequence
)
INSERT INTO conversation_intake_heads
SELECT 'pending',coordinate_key,record_key,record_id,first_event_id,first_sequence,origin_session_id,
 session_id,latest_event_id,event_sequence,state,invalid,
 CASE WHEN invalid=1 OR state IS NULL OR CONVERT(varbinary(max),state) NOT IN(CONVERT(varbinary(max),N'completed'),CONVERT(varbinary(max),N'removed')) THEN 1 ELSE 0 END FROM selected
/
CREATE TRIGGER intake_pending_event_insert ON events AFTER INSERT AS
BEGIN
 SET XACT_ABORT ON;
 SET NOCOUNT ON;
 IF NOT EXISTS(SELECT 1 FROM inserted WHERE event_type=N'kernel.conversation_inputs.updated') RETURN;
 DECLARE @facts TABLE(id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,sequence bigint,actor_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
  prefix nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,record_key nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,coordinate_key binary(32),
  record_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,state nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,invalid int);
 INSERT INTO @facts SELECT e.id,e.sequence,e.actor_id,e.intake_pending_prefix AS prefix,
   k.record_key,HASHBYTES('SHA2_256',CONVERT(varbinary(max),k.record_key)) AS coordinate_key,
   s.record_id,s.session_id,CASE WHEN j.state_type=1 THEN j.state_value END AS state,
   CASE WHEN s.record_id IS NULL OR (s.session_id IS NULL)
    OR e.source IS NULL OR CONVERT(varbinary(max),e.source)<>CONVERT(varbinary(max),N'kernel.conversation_inputs')
    OR (e.actor_id IS NULL OR DATALENGTH(e.actor_id)=0) OR j.key_count<>1 OR j.session_count<>1 OR j.state_count<>1
    OR COALESCE(CONVERT(int,j.state_type),-1)<>1 THEN 1 ELSE 0 END AS invalid
 FROM inserted e
 OUTER APPLY(SELECT
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'input_id') THEN [value] END) AS key_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'input_id') THEN [type] END) AS key_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'input_id') THEN 1 END) AS key_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [value] END) AS session_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [type] END) AS session_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN 1 END) AS session_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [value] END) AS state_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [type] END) AS state_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN 1 END) AS state_count
   FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END,N'$')) j
 CROSS APPLY(SELECT CONVERT(nvarchar(max),COALESCE(CONVERT(int,j.key_type),-1))+N':'+COALESCE(j.key_value,N'') AS record_key) k
 CROSS APPLY(SELECT
   CASE WHEN j.key_type=1 AND LEN(j.key_value+N'#')-1=36 THEN j.key_value END AS record_id,
   CASE WHEN j.session_type=1 AND LEN(j.session_value+N'#')-1=36 THEN j.session_value END AS session_id) s
 WHERE e.event_type=N'kernel.conversation_inputs.updated' ;
 IF EXISTS(SELECT 1 FROM @facts f JOIN @facts x ON x.coordinate_key=f.coordinate_key
   WHERE CONVERT(varbinary(max),x.record_key)<>CONVERT(varbinary(max),f.record_key))
  THROW 50036,'Current intake locator identity differs',1;
 IF EXISTS(SELECT 1 FROM @facts f JOIN conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK)
   ON h.kind='pending' AND h.coordinate_key=f.coordinate_key
   WHERE CONVERT(varbinary(max),h.record_key)<>CONVERT(varbinary(max),f.record_key))
  THROW 50036,'Current intake locator identity differs',1;
 -- The prefix only narrows the search; complete typed raw identity decides it.
 IF EXISTS(SELECT 1 FROM @facts n WHERE NOT EXISTS(
   SELECT 1 FROM conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK)
   WHERE h.kind='pending' AND h.coordinate_key=n.coordinate_key)
  AND EXISTS(SELECT 1 FROM events e
   OUTER APPLY(SELECT MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'input_id') THEN [type] END) AS key_type,
    MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'input_id') THEN [value] END) AS key_value FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END,N'$')) j
   WHERE e.event_type=N'kernel.conversation_inputs.updated' AND (e.intake_pending_prefix=n.prefix OR e.intake_pending_prefix=N'#' OR n.prefix=N'#' OR (e.intake_pending_prefix IS NULL AND n.prefix IS NULL))
    AND e.sequence<n.sequence AND NOT EXISTS(SELECT 1 FROM @facts own WHERE own.id=e.id)
    AND CONVERT(varbinary(max),CONVERT(nvarchar(max),COALESCE(CONVERT(int,j.key_type),-1))+N':'+COALESCE(j.key_value,N''))=CONVERT(varbinary(max),n.record_key)))
  THROW 50036,'Current intake locators are unavailable',1;
 DECLARE @next TABLE(coordinate_key binary(32) PRIMARY KEY,record_key nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
  record_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,first_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,first_sequence bigint,
  origin_session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
  event_sequence bigint,state nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,invalid int);
 WITH summary AS (
  SELECT coordinate_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
   MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,MAX(invalid) AS invalid
  FROM @facts GROUP BY coordinate_key
 )
 INSERT INTO @next
 SELECT s.coordinate_key,f.record_key,l.record_id,COALESCE(h.first_event_id,f.id),
  COALESCE(h.first_sequence,s.first_sequence),COALESCE(h.origin_session_id,o.session_id),
  l.session_id,l.id,l.sequence,l.state,
  CASE WHEN s.invalid=1 OR h.invalid=1 OR EXISTS(SELECT 1 FROM @facts x WHERE x.coordinate_key=s.coordinate_key
   AND (CONVERT(varbinary(max),x.actor_id)<>CONVERT(varbinary(max),COALESCE(first_event.actor_id,f.actor_id))
    OR x.actor_id IS NULL)) OR (COALESCE(h.origin_session_id,o.session_id) IS NOT NULL AND EXISTS(
   SELECT 1 FROM @facts x WHERE x.coordinate_key=s.coordinate_key
    AND (h.origin_session_id IS NOT NULL OR x.sequence>=s.origin_sequence)
    AND (x.session_id IS NULL OR x.session_id<>COALESCE(h.origin_session_id,o.session_id)))) THEN 1 ELSE 0 END
 FROM summary s JOIN @facts f ON f.sequence=s.first_sequence JOIN @facts l ON l.sequence=s.event_sequence
 LEFT JOIN @facts o ON o.sequence=s.origin_sequence
 LEFT JOIN conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK) ON h.kind='pending' AND h.coordinate_key=s.coordinate_key
 LEFT JOIN events first_event ON first_event.id=h.first_event_id;
 UPDATE h SET record_id=n.record_id,origin_session_id=n.origin_session_id,session_id=n.session_id,
  latest_event_id=n.latest_event_id,event_sequence=n.event_sequence,state=n.state,invalid=n.invalid,
  candidate=CASE WHEN n.invalid=1 OR n.state IS NULL OR CONVERT(varbinary(max),n.state) NOT IN(CONVERT(varbinary(max),N'completed'),CONVERT(varbinary(max),N'removed')) THEN 1 ELSE 0 END
 FROM conversation_intake_heads h JOIN @next n ON h.coordinate_key=n.coordinate_key
 WHERE h.kind='pending' AND n.event_sequence>h.event_sequence;
 INSERT INTO conversation_intake_heads
 SELECT 'pending',n.coordinate_key,n.record_key,n.record_id,n.first_event_id,n.first_sequence,n.origin_session_id,
  n.session_id,n.latest_event_id,n.event_sequence,n.state,n.invalid,
  CASE WHEN n.invalid=1 OR n.state IS NULL OR CONVERT(varbinary(max),n.state) NOT IN(CONVERT(varbinary(max),N'completed'),CONVERT(varbinary(max),N'removed')) THEN 1 ELSE 0 END
 FROM @next n WHERE NOT EXISTS(SELECT 1 FROM conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK)
  WHERE h.kind='pending' AND h.coordinate_key=n.coordinate_key);
END
/
ALTER TABLE events ADD intake_occurrence_prefix AS (
 CASE WHEN event_type=N'kernel.scheduling.occurrence' THEN [__core__].core_event_selector_prefix(payload_json,N'occurrence_id') END COLLATE Latin1_General_100_BIN2_UTF8
) PERSISTED
/
CREATE INDEX events_intake_occurrence_identity ON events(intake_occurrence_prefix,sequence) WHERE event_type=N'kernel.scheduling.occurrence'
/
ALTER TABLE scheduled_occurrences ADD intake_candidate AS (CASE WHEN CONVERT(varbinary(max),state) NOT IN(CONVERT(varbinary(max),N'completed'),CONVERT(varbinary(max),N'failed'),CONVERT(varbinary(max),N'cancelled'),CONVERT(varbinary(max),N'outcome_unknown'),CONVERT(varbinary(max),N'skipped')) OR state IS NULL THEN 1 ELSE 0 END) PERSISTED
/
CREATE INDEX intake_occurrence_projection ON scheduled_occurrences(session_id,intake_candidate,occurrence_id)
/
WITH facts AS (SELECT e.id,e.sequence,e.actor_id,e.intake_occurrence_prefix AS prefix,
   k.record_key,HASHBYTES('SHA2_256',CONVERT(varbinary(max),k.record_key)) AS coordinate_key,
   s.record_id,s.session_id,CASE WHEN j.state_type=1 THEN j.state_value END AS state,
   CASE WHEN s.record_id IS NULL OR (s.session_id IS NULL AND COALESCE(CONVERT(int,j.session_type),-1)<>0)
    OR e.source IS NULL OR CONVERT(varbinary(max),e.source)<>CONVERT(varbinary(max),N'kernel.scheduling')
    OR (CONVERT(varbinary(max),e.actor_id)<>CONVERT(varbinary(max),N'local.node.operator') OR e.actor_id IS NULL) OR j.key_count<>1 OR j.session_count<>1 OR j.state_count<>1
    OR COALESCE(CONVERT(int,j.state_type),-1)<>1 THEN 1 ELSE 0 END AS invalid
 FROM events e
 OUTER APPLY(SELECT
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'occurrence_id') THEN [value] END) AS key_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'occurrence_id') THEN [type] END) AS key_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'occurrence_id') THEN 1 END) AS key_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [value] END) AS session_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [type] END) AS session_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN 1 END) AS session_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [value] END) AS state_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [type] END) AS state_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN 1 END) AS state_count
   FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END,N'$')) j
 CROSS APPLY(SELECT CONVERT(nvarchar(max),COALESCE(CONVERT(int,j.key_type),-1))+N':'+COALESCE(j.key_value,N'') AS record_key) k
 CROSS APPLY(SELECT
   CASE WHEN j.key_type=1 AND LEN(j.key_value+N'#')-1=36 THEN j.key_value END AS record_id,
   CASE WHEN j.session_type=1 AND LEN(j.session_value+N'#')-1=36 THEN j.session_value END AS session_id) s
 WHERE e.event_type=N'kernel.scheduling.occurrence' ), summary AS (
 SELECT coordinate_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
  MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,
  MAX(invalid) AS invalid,COUNT(DISTINCT HASHBYTES('SHA2_256',CONVERT(varbinary(max),actor_id))) AS actors
 FROM facts GROUP BY coordinate_key
), selected AS (
 SELECT s.coordinate_key,
  CASE WHEN EXISTS(SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key
   AND CONVERT(varbinary(max),x.record_key)<>CONVERT(varbinary(max),f.record_key)) THEN NULL ELSE f.record_key END AS record_key,
  l.record_id,f.id AS first_event_id,s.first_sequence,o.session_id AS origin_session_id,
  l.session_id,l.id AS latest_event_id,l.sequence AS event_sequence,l.state,
  CASE WHEN s.invalid=1 OR s.actors>1 OR (o.session_id IS NOT NULL AND EXISTS(
   SELECT 1 FROM facts x WHERE x.coordinate_key=s.coordinate_key AND x.sequence>=s.origin_sequence
   AND (x.session_id IS NULL OR x.session_id<>o.session_id))) THEN 1 ELSE 0 END AS invalid
 FROM summary s JOIN facts f ON f.sequence=s.first_sequence
 JOIN facts l ON l.sequence=s.event_sequence LEFT JOIN facts o ON o.sequence=s.origin_sequence
)
INSERT INTO conversation_intake_heads
SELECT 'occurrence',coordinate_key,record_key,record_id,first_event_id,first_sequence,origin_session_id,
 session_id,latest_event_id,event_sequence,state,invalid,
 CASE WHEN invalid=1 OR state IS NULL OR CONVERT(varbinary(max),state) NOT IN(CONVERT(varbinary(max),N'completed'),CONVERT(varbinary(max),N'failed'),CONVERT(varbinary(max),N'cancelled'),CONVERT(varbinary(max),N'outcome_unknown'),CONVERT(varbinary(max),N'skipped')) THEN 1 ELSE 0 END FROM selected
/
CREATE TRIGGER intake_occurrence_event_insert ON events AFTER INSERT AS
BEGIN
 SET XACT_ABORT ON;
 SET NOCOUNT ON;
 IF NOT EXISTS(SELECT 1 FROM inserted WHERE event_type=N'kernel.scheduling.occurrence') RETURN;
 DECLARE @facts TABLE(id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,sequence bigint,actor_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
  prefix nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,record_key nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,coordinate_key binary(32),
  record_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,state nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,invalid int);
 INSERT INTO @facts SELECT e.id,e.sequence,e.actor_id,e.intake_occurrence_prefix AS prefix,
   k.record_key,HASHBYTES('SHA2_256',CONVERT(varbinary(max),k.record_key)) AS coordinate_key,
   s.record_id,s.session_id,CASE WHEN j.state_type=1 THEN j.state_value END AS state,
   CASE WHEN s.record_id IS NULL OR (s.session_id IS NULL AND COALESCE(CONVERT(int,j.session_type),-1)<>0)
    OR e.source IS NULL OR CONVERT(varbinary(max),e.source)<>CONVERT(varbinary(max),N'kernel.scheduling')
    OR (CONVERT(varbinary(max),e.actor_id)<>CONVERT(varbinary(max),N'local.node.operator') OR e.actor_id IS NULL) OR j.key_count<>1 OR j.session_count<>1 OR j.state_count<>1
    OR COALESCE(CONVERT(int,j.state_type),-1)<>1 THEN 1 ELSE 0 END AS invalid
 FROM inserted e
 OUTER APPLY(SELECT
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'occurrence_id') THEN [value] END) AS key_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'occurrence_id') THEN [type] END) AS key_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'occurrence_id') THEN 1 END) AS key_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [value] END) AS session_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN [type] END) AS session_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'session_id') THEN 1 END) AS session_count,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [value] END) AS state_value,
   MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN [type] END) AS state_type,
   COUNT(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'state') THEN 1 END) AS state_count
   FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END,N'$')) j
 CROSS APPLY(SELECT CONVERT(nvarchar(max),COALESCE(CONVERT(int,j.key_type),-1))+N':'+COALESCE(j.key_value,N'') AS record_key) k
 CROSS APPLY(SELECT
   CASE WHEN j.key_type=1 AND LEN(j.key_value+N'#')-1=36 THEN j.key_value END AS record_id,
   CASE WHEN j.session_type=1 AND LEN(j.session_value+N'#')-1=36 THEN j.session_value END AS session_id) s
 WHERE e.event_type=N'kernel.scheduling.occurrence' ;
 IF EXISTS(SELECT 1 FROM @facts f JOIN @facts x ON x.coordinate_key=f.coordinate_key
   WHERE CONVERT(varbinary(max),x.record_key)<>CONVERT(varbinary(max),f.record_key))
  THROW 50036,'Current intake locator identity differs',1;
 IF EXISTS(SELECT 1 FROM @facts f JOIN conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK)
   ON h.kind='occurrence' AND h.coordinate_key=f.coordinate_key
   WHERE CONVERT(varbinary(max),h.record_key)<>CONVERT(varbinary(max),f.record_key))
  THROW 50036,'Current intake locator identity differs',1;
 -- The prefix only narrows the search; complete typed raw identity decides it.
 IF EXISTS(SELECT 1 FROM @facts n WHERE NOT EXISTS(
   SELECT 1 FROM conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK)
   WHERE h.kind='occurrence' AND h.coordinate_key=n.coordinate_key)
  AND EXISTS(SELECT 1 FROM events e
   OUTER APPLY(SELECT MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'occurrence_id') THEN [type] END) AS key_type,
    MAX(CASE WHEN CONVERT(varbinary(max),[key])=CONVERT(varbinary(max),N'occurrence_id') THEN [value] END) AS key_value FROM OPENJSON(CASE WHEN ISJSON(e.payload_json,OBJECT)=1 THEN e.payload_json ELSE N'{}' END,N'$')) j
   WHERE e.event_type=N'kernel.scheduling.occurrence' AND (e.intake_occurrence_prefix=n.prefix OR e.intake_occurrence_prefix=N'#' OR n.prefix=N'#' OR (e.intake_occurrence_prefix IS NULL AND n.prefix IS NULL))
    AND e.sequence<n.sequence AND NOT EXISTS(SELECT 1 FROM @facts own WHERE own.id=e.id)
    AND CONVERT(varbinary(max),CONVERT(nvarchar(max),COALESCE(CONVERT(int,j.key_type),-1))+N':'+COALESCE(j.key_value,N''))=CONVERT(varbinary(max),n.record_key)))
  THROW 50036,'Current intake locators are unavailable',1;
 DECLARE @next TABLE(coordinate_key binary(32) PRIMARY KEY,record_key nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,
  record_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,first_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,first_sequence bigint,
  origin_session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,session_id nvarchar(36) COLLATE Latin1_General_100_BIN2_UTF8,latest_event_id nvarchar(512) COLLATE Latin1_General_100_BIN2_UTF8,
  event_sequence bigint,state nvarchar(max) COLLATE Latin1_General_100_BIN2_UTF8,invalid int);
 WITH summary AS (
  SELECT coordinate_key,MIN(sequence) AS first_sequence,MAX(sequence) AS event_sequence,
   MIN(CASE WHEN session_id IS NOT NULL THEN sequence END) AS origin_sequence,MAX(invalid) AS invalid
  FROM @facts GROUP BY coordinate_key
 )
 INSERT INTO @next
 SELECT s.coordinate_key,f.record_key,l.record_id,COALESCE(h.first_event_id,f.id),
  COALESCE(h.first_sequence,s.first_sequence),COALESCE(h.origin_session_id,o.session_id),
  l.session_id,l.id,l.sequence,l.state,
  CASE WHEN s.invalid=1 OR h.invalid=1 OR EXISTS(SELECT 1 FROM @facts x WHERE x.coordinate_key=s.coordinate_key
   AND (CONVERT(varbinary(max),x.actor_id)<>CONVERT(varbinary(max),COALESCE(first_event.actor_id,f.actor_id))
    OR x.actor_id IS NULL)) OR (COALESCE(h.origin_session_id,o.session_id) IS NOT NULL AND EXISTS(
   SELECT 1 FROM @facts x WHERE x.coordinate_key=s.coordinate_key
    AND (h.origin_session_id IS NOT NULL OR x.sequence>=s.origin_sequence)
    AND (x.session_id IS NULL OR x.session_id<>COALESCE(h.origin_session_id,o.session_id)))) THEN 1 ELSE 0 END
 FROM summary s JOIN @facts f ON f.sequence=s.first_sequence JOIN @facts l ON l.sequence=s.event_sequence
 LEFT JOIN @facts o ON o.sequence=s.origin_sequence
 LEFT JOIN conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK) ON h.kind='occurrence' AND h.coordinate_key=s.coordinate_key
 LEFT JOIN events first_event ON first_event.id=h.first_event_id;
 UPDATE h SET record_id=n.record_id,origin_session_id=n.origin_session_id,session_id=n.session_id,
  latest_event_id=n.latest_event_id,event_sequence=n.event_sequence,state=n.state,invalid=n.invalid,
  candidate=CASE WHEN n.invalid=1 OR n.state IS NULL OR CONVERT(varbinary(max),n.state) NOT IN(CONVERT(varbinary(max),N'completed'),CONVERT(varbinary(max),N'failed'),CONVERT(varbinary(max),N'cancelled'),CONVERT(varbinary(max),N'outcome_unknown'),CONVERT(varbinary(max),N'skipped')) THEN 1 ELSE 0 END
 FROM conversation_intake_heads h JOIN @next n ON h.coordinate_key=n.coordinate_key
 WHERE h.kind='occurrence' AND n.event_sequence>h.event_sequence;
 INSERT INTO conversation_intake_heads
 SELECT 'occurrence',n.coordinate_key,n.record_key,n.record_id,n.first_event_id,n.first_sequence,n.origin_session_id,
  n.session_id,n.latest_event_id,n.event_sequence,n.state,n.invalid,
  CASE WHEN n.invalid=1 OR n.state IS NULL OR CONVERT(varbinary(max),n.state) NOT IN(CONVERT(varbinary(max),N'completed'),CONVERT(varbinary(max),N'failed'),CONVERT(varbinary(max),N'cancelled'),CONVERT(varbinary(max),N'outcome_unknown'),CONVERT(varbinary(max),N'skipped')) THEN 1 ELSE 0 END
 FROM @next n WHERE NOT EXISTS(SELECT 1 FROM conversation_intake_heads h WITH(UPDLOCK,HOLDLOCK)
  WHERE h.kind='occurrence' AND h.coordinate_key=n.coordinate_key);
END
/
ALTER TABLE events ADD accepted_conversation_prefix AS (
    CASE WHEN event_type=N'kernel.conversation.turn.accepted'
    THEN [__core__].core_event_selector_prefix(payload_json,N'conversation_id') END COLLATE Latin1_General_100_BIN2_UTF8
) PERSISTED
/
ALTER TABLE events ADD accepted_turn_prefix AS (
    CASE WHEN event_type=N'kernel.conversation.turn.accepted'
    THEN [__core__].core_event_selector_prefix(payload_json,N'turn_id') END COLLATE Latin1_General_100_BIN2_UTF8
) PERSISTED
/
CREATE INDEX events_accepted_conversation ON events(accepted_conversation_prefix,sequence)
/
CREATE INDEX events_accepted_turn ON events(accepted_turn_prefix,sequence)
/

CREATE OR ALTER TRIGGER core_changed_f14b25a574e62b86 ON conversation_intake_heads AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
