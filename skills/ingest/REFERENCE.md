# ingest procedures

Broad discovery excludes declared history by default. Use `--include-history` or
an explicit historical scope when needed. Required governing/dependency inputs
override exclusion. `--output-mode refs` exposes content IDs and metadata; load
complete content with `context-artifact inspect` before relying on source details.

Use the read-only `ingest` command with an explicit registered repository, scoped paths, and a versioned profile. Index records include content hashes, commit identity, and line ranges. Reject paths or symlinks that escape the repository, refuse an explicit scope path that is a symlink or has a symlinked parent, and omit symlinks met while walking a scope (`INGEST_SYMLINK_REFUSED`, including links into `.git`). Exclusion is judged on the resolved path (`.git`, `.devflow`), gitignored files are skipped unless required or explicit history (skipped only when `.git` exists; an ignore-check failure there raises), and files over `max_file_bytes` (default: the effective `ingest.file_max_bytes`, 1,048,576 unless the project's committed settings change it; see [limits](../../docs/reference/limits.md)) are omitted with an `omissions` record `{path, reason: INGEST_FILE_TOO_LARGE, bytes, limit, measured, effective, source, setting}` (`limit` and `setting` are `ingest.file_max_bytes`; `source` is `argument` only when the profile's `max_file_bytes` differs from the effective value, otherwise `default` or `project`). Treat digests as source-grounded material; inferred facts and unresolved conflicts must remain explicit.

For durable cache/index reuse, specify `--root`, a registered `--repo-id`, and an explicit `--operation-id`. Index/cache commits require unchanged repository fingerprints. Recovery replays records without reading sources or rerunning extractors. See `../../docs/journal-integration.md`.
