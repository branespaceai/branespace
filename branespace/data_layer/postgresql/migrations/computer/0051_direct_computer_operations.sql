-- Direct supervision identities and unresolved physical custody are unique.
-- The adapter writes the common cross-profile reservation in the same UOW.
CREATE UNIQUE INDEX direct_challenge_authority ON computer_supervised_challenges(authority_id);
CREATE UNIQUE INDEX direct_challenge_operation ON computer_supervised_challenges(operation_id);
CREATE UNIQUE INDEX direct_authority_challenge ON computer_supervised_authorities(challenge_id);
CREATE UNIQUE INDEX direct_authority_operation ON computer_supervised_authorities(operation_id);
CREATE UNIQUE INDEX direct_authority_digest ON computer_supervised_authorities(authority_digest);
CREATE UNIQUE INDEX direct_operation_challenge ON computer_execution_operations(challenge_id);
CREATE UNIQUE INDEX direct_operation_authority ON computer_execution_operations(authority_id);
CREATE UNIQUE INDEX direct_operation_intent ON computer_execution_operations(intent_event_id);
CREATE UNIQUE INDEX direct_operation_terminal ON computer_execution_operations(terminal_event_id);
CREATE UNIQUE INDEX direct_operation_unresolved ON computer_execution_operations(physical_resource_lock_id) WHERE state = 'intent_recorded';
