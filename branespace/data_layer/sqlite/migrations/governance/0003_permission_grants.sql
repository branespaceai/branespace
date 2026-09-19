CREATE TABLE permission_grants (
    caller_plugin_id TEXT NOT NULL CHECK (
        length(trim(caller_plugin_id)) > 0
        AND caller_plugin_id = trim(caller_plugin_id)
    ),
    capability_name TEXT NOT NULL CHECK (
        length(trim(capability_name)) > 0
        AND capability_name = trim(capability_name)
    ),
    risk_class TEXT NOT NULL CHECK (
        risk_class IN (
            'low',
            'medium',
            'high',
            'critical',
            'physical.observe',
            'physical.simulate',
            'physical.actuate',
            'physical.emergency_stop'
        )
    ),
    granted_by TEXT CHECK (
        granted_by IS NULL
        OR (
            typeof(granted_by) = 'text'
            AND length(granted_by) > 0
            AND granted_by = trim(granted_by)
        )
    ),
    granted_at TEXT NOT NULL CHECK (
        length(trim(granted_at)) > 0
        AND granted_at = trim(granted_at)
    )
        DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (caller_plugin_id, capability_name, risk_class)
);

CREATE INDEX permission_grants_capability_idx
ON permission_grants (capability_name, risk_class);
