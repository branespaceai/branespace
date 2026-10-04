-- Queue reconciliation reads the latest routing attempt, including outcomes
-- that ended before a turn existed. Keep that lookup bounded per conversation.
CREATE INDEX routing_attempts_by_conversation
ON conversation_routing_attempts(conversation_id);
