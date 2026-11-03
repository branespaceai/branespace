-- The CASE retains target_id's bounded VARCHAR and binary collation.
CREATE INDEX identity_space_participant_idx ON relation_participants (
    (CASE WHEN target_type='brane' AND role='space' AND position=2 THEN target_id END)
)
/
