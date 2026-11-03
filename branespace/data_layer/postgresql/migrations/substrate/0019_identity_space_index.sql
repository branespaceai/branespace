-- Keep exact identity lookup independent of broader target-index estimates.
CREATE INDEX identity_space_participant_idx ON relation_participants (
    (CASE WHEN target_type='brane' AND role='space' AND position=2 THEN target_id END)
);
