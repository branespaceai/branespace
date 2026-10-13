-- Each operation owns one Move, allowance and pair of canonical fact identities.
-- Concrete indexes enforce the existing operation-store uniqueness contract.
CREATE UNIQUE INDEX sequential_computer_operation_move
    ON agent_run_sequential_computer_operations(move_id);
CREATE UNIQUE INDEX sequential_computer_operation_run_sequence
    ON agent_run_sequential_computer_operations(run_id, move_sequence);
CREATE UNIQUE INDEX sequential_computer_operation_allowance
    ON agent_run_sequential_computer_operations(delegation_id, allowance_ordinal);
CREATE UNIQUE INDEX sequential_computer_operation_request
    ON agent_run_sequential_computer_operations(operation_request_commitment);
CREATE UNIQUE INDEX sequential_computer_operation_intent
    ON agent_run_sequential_computer_operations(intent_event_id);
CREATE UNIQUE INDEX sequential_computer_operation_terminal
    ON agent_run_sequential_computer_operations(terminal_event_id);
