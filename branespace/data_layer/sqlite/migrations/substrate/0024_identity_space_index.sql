-- Resolve exact private-space ownership without scanning other roles or positions.
CREATE INDEX identity_space_participant_idx ON relation_participants(target_id)
WHERE target_type='brane' AND role='space' AND position=2;
