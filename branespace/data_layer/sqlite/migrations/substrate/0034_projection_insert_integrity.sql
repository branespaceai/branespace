-- SQLite REPLACE may omit delete triggers. Immutable identities must therefore
-- reject a duplicate before insertion, including INSERT OR REPLACE/IGNORE.
CREATE TRIGGER event_duplicate_insert_guard BEFORE INSERT ON events
WHEN EXISTS (SELECT 1 FROM events WHERE id=NEW.id OR sequence=NEW.sequence)
BEGIN
    SELECT RAISE(ABORT,'Canonical event identity already exists');
END;

CREATE TRIGGER message_source_duplicate_insert_guard BEFORE INSERT ON conversation_relevance_messages
WHEN EXISTS (SELECT 1 FROM conversation_relevance_messages WHERE message_id=NEW.message_id)
BEGIN
    SELECT RAISE(ABORT,'Message source identity already exists');
END;

CREATE TRIGGER message_source_identity_update_guard
BEFORE UPDATE OF message_id ON conversation_relevance_messages
WHEN NEW.message_id IS NOT OLD.message_id
BEGIN
    SELECT RAISE(ABORT,'Message source identity is immutable');
END;

-- Reconcile physical cardinality once at the forward maintenance boundary.
-- A changed count also advances its witness; ordinary reads never recount it.
UPDATE conversation_relevance_state
SET eligible_count=(SELECT COUNT(*) FROM conversation_relevance_messages WHERE eligible=1),
    projection_revision=projection_revision+1
WHERE eligible_count<>(SELECT COUNT(*) FROM conversation_relevance_messages WHERE eligible=1);
