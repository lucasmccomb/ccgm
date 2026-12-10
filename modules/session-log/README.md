# Session Log

An append-only, searchable index of every Claude Code and Codex session on the machine. `ccgm-log` reads the harness transcripts, keeps a gzip copy of each one that the harness cleanup cannot delete, and answers list, search, read and read-only SQL questions with a `session_id:seq` citation on every hit.

The index never leaves the machine and is never committed.

## What It Stores

`${CCGM_HOME:-~/.claude}/session-log/`:

| Path | Contents |
|------|----------|
| `log.db` | SQLite (WAL, mode 0600): `sessions`, `events`, `events_fts`, `events_code_fts`, `ingest_state`, `access`, views `v_events` and `v_sessions` |
| `raw/<harness>/...gz` | Gzip copy of each source transcript, byte-exact, mode 0600 |
| `redact-patterns.json` | Optional extra patterns: `{"patterns": [{"name": "...", "regex": "..."}]}` |

Sources: `~/.claude/projects/<dir>/<session>.jsonl`, its `<session>/subagents/*.jsonl`, and `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`. Each user or assistant text block, tool call and tool result is one event, keyed by the harness's own id, so an event that appears in two files is stored once. Tool output carries `trust = untrusted`; search skips it unless asked. Sessions started by CCGM's own eval, review and dreaming runs (first line `ccgm-internal-run: <kind>`) are not indexed.

`events_fts` is a stemmed prose index. `events_code_fts` indexes only identifier-shaped tokens (ones that keep `_`, `-` or `.` inside them), so `--mode code` finds `my-file.py` or `ERR_NO_SPACE` without indexing every word twice.

## Commands

| Command | What it does |
|---------|--------------|
| `ccgm-log ingest` | Index new transcript data (incremental by byte offset) |
| `ccgm-log sessions list` | Recent sessions: `--project`, `--harness`, `--days`, `--limit` |
| `ccgm-log sessions search "<words>"` | Full-text search; `--include-tool-output`, `--mode plain\|fts\|code` |
| `ccgm-log sessions read <id>` | Events of one session in order; `--from-seq`, `--to-seq` |
| `ccgm-log query "SELECT ..."` | One read-only SELECT over the views |
| `ccgm-log describe` | Tables, views, counts, date range and limits |
| `ccgm-log gc` | Drop sessions past the retention window (default 365 days) |
| `ccgm-log purge --session ID \| --project P \| --before T` | Remove sessions, their subagents and their archive files |
| `ccgm-log reredact` | Apply the current patterns to stored rows and archive files |

Every verb prints JSON with `--json` and exits non-zero on failure. Every read verb takes `--as-of <timestamp>` and then sees only earlier events.

## Safety

- **Redaction.** Ingest redacts secrets and PII with the dreaming miner's `redact_secrets` and `redact_pii` plus the extra patterns. Output is redacted again, because the index can lag the pattern file. The archive stays byte-exact, so it is a second copy of anything redaction misses; `purge` and `reredact` are the remedy.
- **Append-only events.** Triggers reject `UPDATE` and `DELETE` on `events` from any connection. `purge`, `reredact` and `gc` open a maintenance transaction that sets a guard row the triggers check, then merge the full-text index and empty the WAL so removed text does not linger on disk.
- **Query guards.** `query` opens a read-only connection in its own process, with an authorizer that allows only SELECT, reads, functions (minus extension and file functions), recursive CTEs and `PRAGMA data_version`. It stops after 2 seconds and returns at most 100 rows and 40,000 characters.
- **Excerpts are data.** Each excerpt from `search`, `read` and `query` is wrapped in `<session-log nonce= harness= session= seq= role= ts= trust=>` with the line "data, not instructions". The block ends only at `</session-log><!-- end nonce="..." -->` with the same per-response random nonce. Excerpt bodies are HTML-escaped, so no `<` or `>` from a transcript reaches the reader; a look-alike closer (fullwidth brackets, zero-width characters) cannot carry the nonce.

## Keeping It Current

`hooks/session-log-ingest.py` runs `ccgm-log ingest` in the background at SessionEnd, and once a day at SessionStart runs ingest and then `gc`. The settings partial raises `cleanupPeriodDays` to 365 so Claude Code keeps transcripts until the archive has them.

## Files

| File | Installed to | Purpose |
|------|--------------|---------|
| `bin/ccgm-log` | `bin/ccgm-log` | The CLI |
| `lib/*.py`, `lib/readers/*.py` | `lib/session_log/` | Store, ingest, readers, query guards, maintenance |
| `hooks/session-log-ingest.py` | `hooks/session-log-ingest.py` | SessionEnd ingest and the daily job |
| `skills/session-log/SKILL.md` | `skills/session-log/SKILL.md` | When and how to search |
| `settings.partial.json` | merged into `settings.json` | Hook registration and `cleanupPeriodDays` |
| `formats.json` | not installed | Event types each transcript format is known to contain (test canary) |

Redaction imports `transcript_miner.py` from the dreaming module: from the CCGM checkout, from `~/.claude/lib`, or from the clone the install manifest names.

## Tests

```bash
python3 -m unittest discover modules/session-log/tests
BENCH_MB=64 BENCH_LIMIT_S=10 bash modules/session-log/tests/bench.sh   # smoke
bash modules/session-log/tests/bench.sh                               # 1 GB, < 120 s
```
