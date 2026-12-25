CREATE TABLE claims (
 claim_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 domain text NOT NULL, family text NOT NULL, model_version text NOT NULL,
 status text NOT NULL CHECK(status IN ('ready','insufficient_evidence')),
 facts jsonb NOT NULL, claim_text text, text_source text CHECK(text_source IN ('ai','template')),
 text_status text NOT NULL, computed_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(domain,family)
);
CREATE TABLE claim_evidence (
 claim_id bigint REFERENCES claims ON DELETE CASCADE, record_id bigint REFERENCES records,
 role text NOT NULL CHECK(role IN ('independent','vendor')), benchmark text,
 PRIMARY KEY(claim_id,record_id)
);
CREATE TABLE model_matches (
 input text PRIMARY KEY, family text, version text, method text CHECK(method IN ('ai','rule'))
);
CREATE TABLE domain_matches (
 record_id bigint PRIMARY KEY REFERENCES records ON DELETE CASCADE,
 domain text NOT NULL, method text NOT NULL CHECK(method IN ('ai','rule'))
);
CREATE TABLE claim_cache (key text PRIMARY KEY, answer jsonb NOT NULL);
CREATE TABLE claim_requests (day date PRIMARY KEY, calls integer NOT NULL);
CREATE TABLE claim_runs (
 run_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 finished_at timestamptz NOT NULL DEFAULT clock_timestamp(), duration double precision NOT NULL,
 written integer NOT NULL, failed boolean NOT NULL, stats jsonb NOT NULL
);
