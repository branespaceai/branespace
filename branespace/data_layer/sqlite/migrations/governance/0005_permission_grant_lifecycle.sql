ALTER TABLE permission_grants
ADD COLUMN status TEXT NOT NULL
    DEFAULT 'active'
    CHECK (status IN ('active', 'revoked'));

ALTER TABLE permission_grants
ADD COLUMN revoked_by TEXT CHECK (
    revoked_by IS NULL
    OR (
        typeof(revoked_by) = 'text'
        AND length(revoked_by) > 0
        AND revoked_by = trim(revoked_by)
    )
);

ALTER TABLE permission_grants
ADD COLUMN revoked_at TEXT CHECK (
    revoked_at IS NULL
    OR (
        typeof(revoked_at) = 'text'
        AND length(revoked_at) > 0
        AND revoked_at = trim(revoked_at)
    )
);

CREATE INDEX permission_grants_status_idx
ON permission_grants (status, capability_name, risk_class);

CREATE TRIGGER permission_grants_lifecycle_insert_check
BEFORE INSERT ON permission_grants
WHEN (
    NEW.status = 'active'
    AND (NEW.revoked_by IS NOT NULL OR NEW.revoked_at IS NOT NULL)
) OR (
    NEW.status = 'revoked'
    AND NEW.revoked_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid permission grant lifecycle state');
END;

CREATE TRIGGER permission_grants_lifecycle_update_check
BEFORE UPDATE ON permission_grants
WHEN (
    NEW.status = 'active'
    AND (NEW.revoked_by IS NOT NULL OR NEW.revoked_at IS NOT NULL)
) OR (
    NEW.status = 'revoked'
    AND NEW.revoked_at IS NULL
)
BEGIN
    SELECT RAISE(ABORT, 'invalid permission grant lifecycle state');
END;
