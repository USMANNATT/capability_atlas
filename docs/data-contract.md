# Capability Atlas evidence contract (Step 2)

The canonical record is defined by [evidence_schema.py](../scripts/evidence_schema.py)
and exported as [evidence.schema.json](evidence.schema.json). It uses Pydantic
2. The contract is intentionally a record of **source-attributed evidence**,
not a scorecard or an assertion that a capability was independently proved.

## Fields

| Field | Required? | Meaning |
|---|---:|---|
| `schema_version` | yes | Contract version, currently `1.0`. |
| `source` | yes | Source family, such as `github`, `hacker_news`, or `hacker_news_comment`. |
| `source_id` | yes | Stable ID supplied by that source, normalized to a string. |
| `title` | yes | Cleaned source title. |
| `source_url` | yes | Direct attribution URL. Extracted claims cannot exist without it. |
| `published_at` | no | Source timestamp in UTC when supplied. |
| `collected_at` | yes | Time our collector obtained the source response, in UTC. |
| `project_url` | no | Explicit project link, otherwise `null`; never inferred from a similar name. |
| `domain` | yes | Bounded software domain label used for organization. |
| `company` | no | Named company only when the source supplies it; otherwise `null`. |
| `model_version` | no | Model/version only when explicitly stated; otherwise `null`. |
| `reported_outcome` | no | Cleaned source-reported outcome, not our verification. |
| `human_assistance` | no | Explicitly reported assistance, or `unknown`; silence is not evidence of autonomy. |
| `evidence_excerpt` | no | Safe cleaned excerpt from source text, or `null`. |
| `evidence_status` | yes | One of the review states below. |
| `limitations` | yes | Known uncertainty or scope limitation. |
| `extraction_version` | yes | Version of the normalization/extraction logic. |

Unknown facts use JSON `null`; `human_assistance` uses the explicit string
`unknown` because it is a categorical absence-of-evidence value. No autonomy
percentage, growth curve, historical value, model identity, or human-effort
claim is invented. Future numeric metrics require documented measurements and
will need a separately versioned measurement contract.

## Review statuses

- `unreviewed`: discovered or extracted, but not yet assessed.
- `author_reported`: the source text reports the claim, without independent verification.
- `supporting_artifacts_available`: a reviewer found artifacts that support review, but this still is not reproduction.
- `independently_reproduced`: a human has reproduced the result under documented conditions. The validator never assigns this automatically.

A repository link alone does not prove the claimed outcome. GitHub search and
HN search are discovery mechanisms; source records remain separate even when
they describe the same project. Records can be related through an explicit
`project_url`, but they are deduplicated only by `(source, source_id)`.

## Validation behavior

`normalize_capability_evidence.py` reads the saved Step 1 JSON, cleans HTML
text, canonicalizes IDs/timestamps/URLs, validates every field, and writes
validated output. Missing identifiers, malformed timestamps, invalid URLs, and
other invalid records go to `quarantine.json` with their original record and a
reason. Duplicate stable IDs are counted and skipped after the first record.
Untouched API bytes in `data/capability_atlas/raw/` are never rewritten.

A real normalized example is in `data/capability_atlas/validated_evidence.json`:
it retains a GitHub description as `author_reported`, leaves model and human
involvement unknown, and keeps the GitHub URL as attribution.

## Manual link review

The local `preview.html` also derives a link inventory from explicit URLs in
`source_url`, `project_url`, and collected source text. It displays separate
`Original source`, `Repository`, `Live site`, and `Demo` columns. A link is
never invented from a repository name or domain guess. A demo/evaluation link
is kept separate from a live-site link when the source text or URL provides
that explicit context. The normalizer checks at most 30 unique URLs, using one
HEAD request and a bounded one-byte GET fallback only when HEAD is unsupported.
Failures are reported as `Could not verify`, not as proof that a URL is broken.
