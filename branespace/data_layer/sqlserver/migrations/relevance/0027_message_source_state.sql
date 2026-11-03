-- Derived eligible-message cardinality; canonical events and corpus revisions are unchanged.
CREATE TABLE conversation_relevance_state (
    singleton BIGINT NOT NULL PRIMARY KEY NONCLUSTERED CHECK (singleton=1),
    eligible_count BIGINT NOT NULL CHECK (eligible_count>=0),
    projection_revision BIGINT NOT NULL CHECK (projection_revision>=0)
)
/
INSERT INTO conversation_relevance_state
SELECT 1, COUNT_BIG(*), 0 FROM conversation_relevance_messages WHERE eligible=1
/
CREATE TRIGGER message_source_state_change ON conversation_relevance_messages AFTER INSERT,UPDATE,DELETE AS
BEGIN
    SET XACT_ABORT OFF;
    SET NOCOUNT ON;
    IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN;
    DECLARE @delta bigint=(SELECT COALESCE(SUM(CONVERT(bigint,eligible)),0) FROM inserted)-(SELECT COALESCE(SUM(CONVERT(bigint,eligible)),0) FROM deleted);
    UPDATE conversation_relevance_state
    SET eligible_count=eligible_count+@delta, projection_revision=projection_revision+1
    WHERE singleton=1;
    IF @@ROWCOUNT<>1 THROW 50024,'message source state is unavailable',1;
END
/
CREATE TRIGGER core_changed_716fa5145d0485d2 ON conversation_relevance_state AFTER INSERT,UPDATE,DELETE AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; IF NOT EXISTS (SELECT 1 FROM inserted) AND NOT EXISTS (SELECT 1 FROM deleted) RETURN; UPDATE sqlserver_storage_changes SET revision=revision+1 WHERE singleton=1; IF @@ROWCOUNT<>1 THROW 50023,'Core mutation clock is unavailable',1; DECLARE @value bigint=CONVERT(bigint,SUBSTRING(CONTEXT_INFO(),1,8))+1; DECLARE @context binary(8)=CONVERT(binary(8),@value); SET CONTEXT_INFO @context; END
/
