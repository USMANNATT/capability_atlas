CREATE TABLE dashboard_snapshots (
 domain text PRIMARY KEY, payload jsonb NOT NULL, facts_hash text NOT NULL,
 computed_at timestamptz NOT NULL, changed_at timestamptz NOT NULL
);
CREATE TABLE community_topics (
 record_id bigint PRIMARY KEY REFERENCES records ON DELETE CASCADE,
 topic text NOT NULL, method text NOT NULL CHECK(method IN ('rule','ai'))
);
