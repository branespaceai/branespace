-- Exact journal/projection validation addresses adjacency by its owning relation.
CREATE INDEX relation_adjacency_relation_idx ON relation_adjacency (relation_id);
