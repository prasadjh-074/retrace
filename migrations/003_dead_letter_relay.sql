ALTER TABLE outbox ADD COLUMN dead_relayed_at timestamptz;
CREATE INDEX outbox_dead_relay ON outbox (id) WHERE dead_at IS NOT NULL AND dead_relayed_at IS NULL;
