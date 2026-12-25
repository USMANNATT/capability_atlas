CREATE TABLE batches (
 batch_id text PRIMARY KEY, source text NOT NULL, raw_path text NOT NULL,
 checksum text, status text NOT NULL DEFAULT 'pending'
   CHECK(status IN ('pending','processing','done','failed')),
 attempts integer NOT NULL DEFAULT 0, collected_at timestamptz,
 updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE batch_files (
 batch_id text REFERENCES batches, raw_path text, source text NOT NULL,
 checksum text NOT NULL, source_url text, PRIMARY KEY(batch_id,raw_path)
);
CREATE TABLE records (
 record_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 batch_id text NOT NULL REFERENCES batches, source text NOT NULL, source_id text NOT NULL,
 source_tier text NOT NULL, title text, clean_text text, source_url text NOT NULL,
 published_at timestamptz, collected_at timestamptz NOT NULL, raw_path text NOT NULL,
 evidence_status text NOT NULL, domain text, details jsonb NOT NULL,
 UNIQUE(source,source_id), UNIQUE(record_id,source_tier),
 CHECK(source_tier <> 'community' OR evidence_status='unreviewed')
);
CREATE INDEX records_by_batch ON records(batch_id);
CREATE TABLE assessments (
 assessment_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 record_id bigint NOT NULL, batch_id text NOT NULL REFERENCES batches,
 version integer NOT NULL, domain text, company text, model_version text,
 result text, human_help text, evidence_status text NOT NULL,
 autonomous_steps bigint, total_steps bigint, autonomy_pct double precision,
 evaluation_date timestamptz, source_tier text NOT NULL CHECK(source_tier <> 'community'),
 score double precision, cost double precision, pass_rate double precision,
 resolve_rate double precision, license text, source_url text NOT NULL,
 fingerprint text NOT NULL, UNIQUE(record_id,version),
 FOREIGN KEY (record_id,source_tier) REFERENCES records(record_id,source_tier),
 CHECK(autonomy_pct IS NULL OR
       (total_steps > 0 AND autonomous_steps BETWEEN 0 AND total_steps AND autonomy_pct BETWEEN 0 AND 100))
);
CREATE TABLE processing_errors (
 error_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 batch_id text REFERENCES batches, stage text NOT NULL, reason text NOT NULL,
 attempt integer NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX errors_by_batch ON processing_errors(batch_id);
CREATE TABLE topic_mentions (
 topic text, source text, window_start timestamptz, count bigint NOT NULL,
 PRIMARY KEY(topic,source,window_start)
);
