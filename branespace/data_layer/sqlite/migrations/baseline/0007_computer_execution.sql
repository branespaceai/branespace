-- Fresh-install baseline: computer execution.
-- Definitions preserve the completed private pre-release schema.

CREATE TABLE computer_execution_operations (
    schema_id TEXT NOT NULL CHECK (
        schema_id = 'computer.execute.operation_record.v1'
    ),
    operation_id TEXT NOT NULL PRIMARY KEY CHECK (
        typeof(operation_id) = 'text'
        AND length(operation_id) = 36
        AND substr(operation_id, 9, 1) = '-'
        AND substr(operation_id, 14, 1) = '-'
        AND substr(operation_id, 19, 1) = '-'
        AND substr(operation_id, 24, 1) = '-'
        AND operation_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    profile_id TEXT NOT NULL CHECK (
        profile_id = 'computer.execute.direct_supervised.v1'
    ),
    state TEXT NOT NULL CHECK (
        state IN ('intent_recorded', 'terminal_recorded')
    ),
    actor_id TEXT NOT NULL CHECK (actor_id = 'local.node.operator'),
    command_name TEXT NOT NULL CHECK (
        command_name = 'kernel.computer_executions.execute_supervised'
    ),
    command_origin TEXT NOT NULL CHECK (
        command_origin IN ('local.cli', 'local.http')
    ),
    authority_scope TEXT NOT NULL CHECK (
        typeof(authority_scope) = 'text'
        AND length(CAST(authority_scope AS BLOB)) BETWEEN 1 AND 8192
        AND instr(authority_scope, char(0)) = 0
        AND authority_scope = trim(authority_scope)
    ),
    challenge_id TEXT NOT NULL UNIQUE REFERENCES computer_supervised_challenges(challenge_id),
    authority_id TEXT NOT NULL UNIQUE REFERENCES computer_supervised_authorities(authority_id),
    authority_digest TEXT NOT NULL CHECK (
        typeof(authority_digest) = 'text'
        AND length(authority_digest) = 71
        AND substr(authority_digest, 1, 7) = 'sha256:'
        AND substr(authority_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    binding_digest TEXT NOT NULL CHECK (
        typeof(binding_digest) = 'text'
        AND length(binding_digest) = 71
        AND substr(binding_digest, 1, 7) = 'sha256:'
        AND substr(binding_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    policy_digest TEXT NOT NULL CHECK (
        typeof(policy_digest) = 'text'
        AND length(policy_digest) = 71
        AND substr(policy_digest, 1, 7) = 'sha256:'
        AND substr(policy_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    limits_digest TEXT NOT NULL CHECK (
        typeof(limits_digest) = 'text'
        AND length(limits_digest) = 71
        AND substr(limits_digest, 1, 7) = 'sha256:'
        AND substr(limits_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    plan_commitment TEXT NOT NULL CHECK (
        typeof(plan_commitment) = 'text'
        AND length(plan_commitment) = 76
        AND substr(plan_commitment, 1, 12) = 'hmac-sha256:'
        AND substr(plan_commitment, 13) NOT GLOB '*[^0123456789abcdef]*'
    ),
    physical_resource_lock_id TEXT NOT NULL CHECK (
        typeof(physical_resource_lock_id) = 'text'
        AND length(physical_resource_lock_id) = 71
        AND substr(physical_resource_lock_id, 1, 7) = 'sha256:'
        AND substr(physical_resource_lock_id, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    request_schema_id TEXT NOT NULL CHECK (
        request_schema_id = 'computer.execute.request.trusted_host.v1'
    ),
    warning_id TEXT NOT NULL CHECK (
        warning_id = 'computer.execute.warning.trusted_host.v1'
    ),
    http_idempotency_request_digest TEXT CHECK (
        http_idempotency_request_digest IS NULL
        OR (
            typeof(http_idempotency_request_digest) = 'text'
            AND length(http_idempotency_request_digest) = 71
            AND substr(http_idempotency_request_digest, 1, 7) = 'sha256:'
            AND substr(http_idempotency_request_digest, 8)
                NOT GLOB '*[^0123456789abcdef]*'
        )
    ),
    intent_event_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    terminal_event_id TEXT UNIQUE REFERENCES events(id),
    provider_outcome TEXT CHECK (
        provider_outcome IS NULL
        OR provider_outcome IN (
            'launch_failed',
            'completed',
            'cancelled',
            'deadline_exceeded',
            'output_limit_exceeded'
        )
    ),
    created_at TEXT NOT NULL CHECK (
        typeof(created_at) = 'text'
        AND length(created_at) = 20
        AND unixepoch(created_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', created_at) = created_at
    ),
    updated_at TEXT NOT NULL CHECK (
        typeof(updated_at) = 'text'
        AND length(updated_at) = 20
        AND unixepoch(updated_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', updated_at) = updated_at
        AND updated_at >= created_at
    ),
    CHECK (
        (command_origin = 'local.cli' AND http_idempotency_request_digest IS NULL)
        OR (command_origin = 'local.http' AND http_idempotency_request_digest IS NOT NULL)
    ),
    CHECK (
        (
            state = 'intent_recorded'
            AND terminal_event_id IS NULL
            AND provider_outcome IS NULL
            AND updated_at = created_at
        ) OR (
            state = 'terminal_recorded'
            AND terminal_event_id IS NOT NULL
            AND provider_outcome IS NOT NULL
        )
    )
);

CREATE UNIQUE INDEX computer_execution_operations_unresolved_physical_lock_uq
ON computer_execution_operations (physical_resource_lock_id)
WHERE state = 'intent_recorded';

CREATE TRIGGER computer_execution_direct_reservation_acquire
AFTER INSERT ON computer_execution_operations
WHEN NEW.state = 'intent_recorded'
BEGIN
    INSERT INTO computer_execution_physical_resource_reservations (
        physical_resource_lock_id,
        operation_schema_id,
        operation_id,
        reserved_at
    ) VALUES (
        NEW.physical_resource_lock_id,
        NEW.schema_id,
        NEW.operation_id,
        NEW.created_at
    );
END;

CREATE TRIGGER computer_execution_direct_reservation_release
AFTER UPDATE OF state ON computer_execution_operations
WHEN OLD.state = 'intent_recorded' AND NEW.state = 'terminal_recorded'
BEGIN
    DELETE FROM computer_execution_physical_resource_reservations
    WHERE physical_resource_lock_id = OLD.physical_resource_lock_id
      AND operation_schema_id = OLD.schema_id
      AND operation_id = OLD.operation_id
      AND reserved_at = OLD.created_at;
END;

CREATE TABLE computer_execution_physical_resource_reservations (
    physical_resource_lock_id TEXT NOT NULL PRIMARY KEY CHECK (
        typeof(physical_resource_lock_id) = 'text'
        AND length(physical_resource_lock_id) = 71
        AND substr(physical_resource_lock_id, 1, 7) = 'sha256:'
        AND substr(physical_resource_lock_id, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    operation_schema_id TEXT NOT NULL CHECK (
        operation_schema_id IN (
            'computer.execute.operation_record.v1',
            'computer.execute.operation_record.run_delegated.v1'
        )
    ),
    operation_id TEXT NOT NULL CHECK (
        typeof(operation_id) = 'text'
        AND length(operation_id) = 36
        AND substr(operation_id, 9, 1) = '-'
        AND substr(operation_id, 14, 1) = '-'
        AND substr(operation_id, 19, 1) = '-'
        AND substr(operation_id, 24, 1) = '-'
        AND operation_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    reserved_at TEXT NOT NULL CHECK (
        typeof(reserved_at) = 'text'
        AND length(reserved_at) = 20
        AND unixepoch(reserved_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', reserved_at) = reserved_at
    ),
    UNIQUE (operation_schema_id, operation_id)
);

CREATE TABLE computer_supervised_authorities (
    schema_id TEXT NOT NULL CHECK (
        schema_id = 'computer.execute.supervised_authority.v1'
    ),
    authority_id TEXT NOT NULL PRIMARY KEY CHECK (
        typeof(authority_id) = 'text'
        AND length(authority_id) = 36
        AND substr(authority_id, 9, 1) = '-'
        AND substr(authority_id, 14, 1) = '-'
        AND substr(authority_id, 19, 1) = '-'
        AND substr(authority_id, 24, 1) = '-'
        AND authority_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    authority_form TEXT NOT NULL CHECK (authority_form = 'supervised'),
    actor_id TEXT NOT NULL CHECK (actor_id = 'local.node.operator'),
    command_origin TEXT NOT NULL CHECK (
        command_origin IN ('local.cli', 'local.http')
    ),
    authority_scope TEXT NOT NULL CHECK (
        typeof(authority_scope) = 'text'
        AND length(CAST(authority_scope AS BLOB)) BETWEEN 1 AND 8192
        AND instr(authority_scope, char(0)) = 0
        AND authority_scope = trim(authority_scope)
    ),
    presenter_id TEXT NOT NULL CHECK (
        presenter_id = 'computer.execute.presenter.local_cli_controlling_tty.v1'
    ),
    approval_method TEXT NOT NULL CHECK (
        approval_method = 'computer.execute.approval.controlling_tty_exact_phrase.v1'
    ),
    challenge_id TEXT NOT NULL UNIQUE REFERENCES computer_supervised_challenges(challenge_id),
    operation_id TEXT NOT NULL UNIQUE CHECK (
        typeof(operation_id) = 'text'
        AND length(operation_id) = 36
        AND substr(operation_id, 9, 1) = '-'
        AND substr(operation_id, 14, 1) = '-'
        AND substr(operation_id, 19, 1) = '-'
        AND substr(operation_id, 24, 1) = '-'
        AND operation_id NOT GLOB '*[^0123456789abcdef-]*'
    ) REFERENCES computer_execution_operations(operation_id)
        DEFERRABLE INITIALLY DEFERRED,
    host_generation_id TEXT NOT NULL CHECK (
        typeof(host_generation_id) = 'text'
        AND length(host_generation_id) = 36
        AND substr(host_generation_id, 9, 1) = '-'
        AND substr(host_generation_id, 14, 1) = '-'
        AND substr(host_generation_id, 19, 1) = '-'
        AND substr(host_generation_id, 24, 1) = '-'
        AND host_generation_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    binding_digest TEXT NOT NULL CHECK (
        typeof(binding_digest) = 'text'
        AND length(binding_digest) = 71
        AND substr(binding_digest, 1, 7) = 'sha256:'
        AND substr(binding_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    policy_digest TEXT NOT NULL CHECK (
        typeof(policy_digest) = 'text'
        AND length(policy_digest) = 71
        AND substr(policy_digest, 1, 7) = 'sha256:'
        AND substr(policy_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    limits_digest TEXT NOT NULL CHECK (
        typeof(limits_digest) = 'text'
        AND length(limits_digest) = 71
        AND substr(limits_digest, 1, 7) = 'sha256:'
        AND substr(limits_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    plan_commitment TEXT NOT NULL CHECK (
        typeof(plan_commitment) = 'text'
        AND length(plan_commitment) = 76
        AND substr(plan_commitment, 1, 12) = 'hmac-sha256:'
        AND substr(plan_commitment, 13) NOT GLOB '*[^0123456789abcdef]*'
    ),
    approved_at TEXT NOT NULL CHECK (
        typeof(approved_at) = 'text'
        AND length(approved_at) = 20
        AND unixepoch(approved_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', approved_at) = approved_at
    ),
    consumed_at TEXT NOT NULL CHECK (
        typeof(consumed_at) = 'text'
        AND length(consumed_at) = 20
        AND unixepoch(consumed_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', consumed_at) = consumed_at
        AND consumed_at >= approved_at
    ),
    expires_at TEXT NOT NULL CHECK (
        typeof(expires_at) = 'text'
        AND length(expires_at) = 20
        AND unixepoch(expires_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', expires_at) = expires_at
        AND expires_at > consumed_at
    ),
    authority_digest TEXT NOT NULL UNIQUE CHECK (
        typeof(authority_digest) = 'text'
        AND length(authority_digest) = 71
        AND substr(authority_digest, 1, 7) = 'sha256:'
        AND substr(authority_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    )
);

CREATE TABLE computer_supervised_challenges (
    schema_id TEXT NOT NULL CHECK (
        schema_id = 'computer.execute.supervised_challenge.v1'
    ),
    challenge_id TEXT NOT NULL PRIMARY KEY CHECK (
        typeof(challenge_id) = 'text'
        AND length(challenge_id) = 36
        AND substr(challenge_id, 9, 1) = '-'
        AND substr(challenge_id, 14, 1) = '-'
        AND substr(challenge_id, 19, 1) = '-'
        AND substr(challenge_id, 24, 1) = '-'
        AND challenge_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    profile_id TEXT NOT NULL CHECK (
        profile_id = 'computer.execute.direct_supervised.v1'
    ),
    state TEXT NOT NULL CHECK (
        state IN ('prepared', 'approved', 'consumed', 'expired', 'invalidated')
    ),
    actor_id TEXT NOT NULL CHECK (actor_id = 'local.node.operator'),
    command_name TEXT NOT NULL CHECK (
        command_name = 'kernel.computer_executions.execute_supervised'
    ),
    command_origin TEXT NOT NULL CHECK (
        command_origin IN ('local.cli', 'local.http')
    ),
    authority_scope TEXT NOT NULL CHECK (
        typeof(authority_scope) = 'text'
        AND length(CAST(authority_scope AS BLOB)) BETWEEN 1 AND 8192
        AND instr(authority_scope, char(0)) = 0
        AND authority_scope = trim(authority_scope)
    ),
    presenter_id TEXT NOT NULL CHECK (
        presenter_id = 'computer.execute.presenter.local_cli_controlling_tty.v1'
    ),
    approval_method TEXT NOT NULL CHECK (
        approval_method = 'computer.execute.approval.controlling_tty_exact_phrase.v1'
    ),
    host_generation_id TEXT NOT NULL CHECK (
        typeof(host_generation_id) = 'text'
        AND length(host_generation_id) = 36
        AND substr(host_generation_id, 9, 1) = '-'
        AND substr(host_generation_id, 14, 1) = '-'
        AND substr(host_generation_id, 19, 1) = '-'
        AND substr(host_generation_id, 24, 1) = '-'
        AND host_generation_id NOT GLOB '*[^0123456789abcdef-]*'
    ),
    resource_reference TEXT NOT NULL CHECK (
        typeof(resource_reference) = 'text'
        AND length(resource_reference) = 36
        AND substr(resource_reference, 9, 1) = '-'
        AND substr(resource_reference, 14, 1) = '-'
        AND substr(resource_reference, 19, 1) = '-'
        AND substr(resource_reference, 24, 1) = '-'
        AND resource_reference NOT GLOB '*[^0123456789abcdef-]*'
    ),
    physical_resource_lock_id TEXT NOT NULL CHECK (
        typeof(physical_resource_lock_id) = 'text'
        AND length(physical_resource_lock_id) = 71
        AND substr(physical_resource_lock_id, 1, 7) = 'sha256:'
        AND substr(physical_resource_lock_id, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    binding_digest TEXT NOT NULL CHECK (
        typeof(binding_digest) = 'text'
        AND length(binding_digest) = 71
        AND substr(binding_digest, 1, 7) = 'sha256:'
        AND substr(binding_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    policy_digest TEXT NOT NULL CHECK (
        typeof(policy_digest) = 'text'
        AND length(policy_digest) = 71
        AND substr(policy_digest, 1, 7) = 'sha256:'
        AND substr(policy_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    limits_digest TEXT NOT NULL CHECK (
        typeof(limits_digest) = 'text'
        AND length(limits_digest) = 71
        AND substr(limits_digest, 1, 7) = 'sha256:'
        AND substr(limits_digest, 8) NOT GLOB '*[^0123456789abcdef]*'
    ),
    plan_commitment TEXT NOT NULL CHECK (
        typeof(plan_commitment) = 'text'
        AND length(plan_commitment) = 76
        AND substr(plan_commitment, 1, 12) = 'hmac-sha256:'
        AND substr(plan_commitment, 13) NOT GLOB '*[^0123456789abcdef]*'
    ),
    fingerprint TEXT NOT NULL CHECK (
        typeof(fingerprint) = 'text'
        AND length(fingerprint) = 16
        AND fingerprint NOT GLOB '*[^0123456789abcdef]*'
        AND fingerprint = substr(plan_commitment, 13, 16)
    ),
    request_schema_id TEXT NOT NULL CHECK (
        request_schema_id = 'computer.execute.request.trusted_host.v1'
    ),
    warning_id TEXT NOT NULL CHECK (
        warning_id = 'computer.execute.warning.trusted_host.v1'
    ),
    issued_at TEXT NOT NULL CHECK (
        typeof(issued_at) = 'text'
        AND length(issued_at) = 20
        AND unixepoch(issued_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', issued_at) = issued_at
    ),
    expires_at TEXT NOT NULL CHECK (
        typeof(expires_at) = 'text'
        AND length(expires_at) = 20
        AND unixepoch(expires_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', expires_at) = expires_at
        AND unixepoch(expires_at) - unixepoch(issued_at) = 300
    ),
    state_changed_at TEXT NOT NULL CHECK (
        typeof(state_changed_at) = 'text'
        AND length(state_changed_at) = 20
        AND unixepoch(state_changed_at) IS NOT NULL
        AND strftime('%Y-%m-%dT%H:%M:%SZ', state_changed_at) = state_changed_at
        AND state_changed_at >= issued_at
    ),
    approved_at TEXT CHECK (
        approved_at IS NULL
        OR (
            typeof(approved_at) = 'text'
            AND length(approved_at) = 20
            AND unixepoch(approved_at) IS NOT NULL
            AND strftime('%Y-%m-%dT%H:%M:%SZ', approved_at) = approved_at
            AND approved_at >= issued_at
        )
    ),
    consumed_at TEXT CHECK (
        consumed_at IS NULL
        OR (
            typeof(consumed_at) = 'text'
            AND length(consumed_at) = 20
            AND unixepoch(consumed_at) IS NOT NULL
            AND strftime('%Y-%m-%dT%H:%M:%SZ', consumed_at) = consumed_at
        )
    ),
    authority_id TEXT UNIQUE CHECK (
        authority_id IS NULL
        OR (
            typeof(authority_id) = 'text'
            AND length(authority_id) = 36
            AND substr(authority_id, 9, 1) = '-'
            AND substr(authority_id, 14, 1) = '-'
            AND substr(authority_id, 19, 1) = '-'
            AND substr(authority_id, 24, 1) = '-'
            AND authority_id NOT GLOB '*[^0123456789abcdef-]*'
        )
    ),
    operation_id TEXT UNIQUE CHECK (
        operation_id IS NULL
        OR (
            typeof(operation_id) = 'text'
            AND length(operation_id) = 36
            AND substr(operation_id, 9, 1) = '-'
            AND substr(operation_id, 14, 1) = '-'
            AND substr(operation_id, 19, 1) = '-'
            AND substr(operation_id, 24, 1) = '-'
            AND operation_id NOT GLOB '*[^0123456789abcdef-]*'
        )
    ),
    invalidation_code TEXT CHECK (
        invalidation_code IS NULL
        OR invalidation_code IN (
            'expired',
            'generation_changed',
            'binding_changed',
            'policy_changed',
            'limits_changed',
            'presenter_denied',
            'replaced'
        )
    ),
    CHECK (
        (
            state = 'prepared'
            AND state_changed_at = issued_at
            AND state_changed_at < expires_at
            AND approved_at IS NULL
            AND consumed_at IS NULL
            AND authority_id IS NULL
            AND operation_id IS NULL
            AND invalidation_code IS NULL
        ) OR (
            state = 'approved'
            AND state_changed_at < expires_at
            AND approved_at = state_changed_at
            AND consumed_at IS NULL
            AND authority_id IS NULL
            AND operation_id IS NULL
            AND invalidation_code IS NULL
        ) OR (
            state = 'consumed'
            AND approved_at IS NOT NULL
            AND consumed_at = state_changed_at
            AND approved_at <= consumed_at
            AND consumed_at < expires_at
            AND authority_id IS NOT NULL
            AND operation_id IS NOT NULL
            AND invalidation_code IS NULL
        ) OR (
            state = 'expired'
            AND state_changed_at >= expires_at
            AND consumed_at IS NULL
            AND authority_id IS NULL
            AND operation_id IS NULL
            AND invalidation_code = 'expired'
            AND (approved_at IS NULL OR approved_at <= state_changed_at)
        ) OR (
            state = 'invalidated'
            AND state_changed_at < expires_at
            AND consumed_at IS NULL
            AND authority_id IS NULL
            AND operation_id IS NULL
            AND (
                (
                    approved_at IS NULL
                    AND invalidation_code IN ('presenter_denied', 'replaced')
                ) OR (
                    approved_at IS NOT NULL
                    AND approved_at <= state_changed_at
                    AND invalidation_code IN (
                        'generation_changed',
                        'binding_changed',
                        'policy_changed',
                        'limits_changed'
                    )
                )
            )
        )
    ),
    FOREIGN KEY (authority_id)
        REFERENCES computer_supervised_authorities(authority_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (operation_id)
        REFERENCES computer_execution_operations(operation_id)
        DEFERRABLE INITIALLY DEFERRED
);

CREATE INDEX computer_supervised_challenges_active_expiry_idx
ON computer_supervised_challenges (state, expires_at, challenge_id)
WHERE state IN ('prepared', 'approved');

CREATE UNIQUE INDEX computer_supervised_challenges_active_scope_resource_uq
ON computer_supervised_challenges (authority_scope, physical_resource_lock_id)
WHERE state IN ('prepared', 'approved');

CREATE TRIGGER computer_supervised_challenges_cross_profile_insert
BEFORE INSERT ON computer_supervised_challenges
BEGIN
    SELECT CASE WHEN EXISTS (
        SELECT 1
        FROM agent_run_sequential_supervised_challenges
        WHERE authority_scope = NEW.authority_scope
          AND physical_resource_lock_id = NEW.physical_resource_lock_id
          AND state IN ('prepared', 'approved')
    ) THEN RAISE(ABORT, 'supervised challenge tuple already active') END;
    SELECT CASE WHEN (
        (SELECT COUNT(*) FROM computer_supervised_challenges
            WHERE state IN ('prepared', 'approved'))
        + (SELECT COUNT(*) FROM agent_run_sequential_supervised_challenges
            WHERE state IN ('prepared', 'approved'))
    ) >= 256 THEN RAISE(ABORT, 'supervised challenge active limit reached') END;
END;

