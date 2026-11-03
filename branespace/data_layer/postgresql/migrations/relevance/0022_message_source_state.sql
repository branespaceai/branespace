-- Derived eligible-message cardinality; canonical events and corpus revisions are unchanged.
CREATE TABLE conversation_relevance_state (
    singleton SMALLINT PRIMARY KEY CHECK (singleton=1),
    eligible_count BIGINT NOT NULL CHECK (eligible_count>=0),
    projection_revision BIGINT NOT NULL CHECK (projection_revision>=0)
);
INSERT INTO conversation_relevance_state
SELECT 1, COUNT(*), 0 FROM conversation_relevance_messages WHERE eligible=TRUE;
CREATE FUNCTION maintain_message_source_state() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
DECLARE delta bigint; affected bigint;
BEGIN
    IF TG_OP='INSERT' THEN delta := NEW.eligible::int;
    ELSIF TG_OP='DELETE' THEN delta := -OLD.eligible::int;
    ELSE delta := NEW.eligible::int-OLD.eligible::int;
    END IF;
    -- The native trigger supplies its own table namespace. No caller search_path is used.
    EXECUTE pg_catalog.format(
        'UPDATE %I.conversation_relevance_state SET eligible_count=eligible_count+$1, projection_revision=projection_revision+1 WHERE singleton=1',
        TG_TABLE_SCHEMA) USING delta;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected<>1 THEN RAISE EXCEPTION 'message source state is unavailable'; END IF;
    RETURN NULL;
END;
$$;
REVOKE ALL ON FUNCTION maintain_message_source_state() FROM PUBLIC;
CREATE TRIGGER message_source_state_change AFTER INSERT OR UPDATE OR DELETE
ON conversation_relevance_messages FOR EACH ROW EXECUTE FUNCTION maintain_message_source_state();
