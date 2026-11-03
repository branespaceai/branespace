-- Prove bounded anchor cardinality without visiting accumulated history receipts.
CREATE INDEX core_history_anchor_receipts_lookup
ON core_storage_history_receipts(receipt_id) WHERE kind='anchor';
