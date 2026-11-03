-- Keep relation_id out of the key width while covering the ownership relation.
CREATE INDEX identity_space_participant_idx ON relation_participants(target_id)
INCLUDE (relation_id)
WHERE target_type='brane' AND role='space' AND position=2
/
