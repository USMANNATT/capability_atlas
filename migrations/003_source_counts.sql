ALTER TABLE records ADD COLUMN content_hash text;
CREATE TABLE batch_counts (
  batch_id text REFERENCES batches PRIMARY KEY,
  fetched bigint NOT NULL,
  inserted bigint NOT NULL,
  updated bigint NOT NULL,
  skipped bigint NOT NULL
);
