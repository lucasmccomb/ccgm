# Reliability checklist format

File: `.claude/reliability-checklist.md` in the target repo. The matcher (`ccgm-reliability-match`) parses it from the base ref.

## Shape

One `##` heading per item: `## <id>: <title>`. Under it, three bullet fields in any order.

```
## RC-001: <title>

- **Trigger:**
  - paths: `<glob>`, `<glob>`
  - added: `<regex>`
  - removed: `<regex>`
  - note: <optional prose>
- **Check:** <what to verify; a command or a concrete question>
- **Incidents:** <PR, issue, or commit refs>
```

## Trigger rules

Patterns go in backticks, comma-separated. All matching reads the diff `base...head`; the checklist file itself is excluded.

- `paths` - globs over changed file paths. `*` and `?` stay inside one directory; `**/` spans directories. Any changed file matching any glob counts.
- `added` / `removed` - regexes (Python `re`, searched per line) over added or removed lines.
- `paths` with `added` or `removed`: the regex only counts in files matching `paths`.
- `paths` alone: the item fires when any changed file matches.
- `added` or `removed` alone: any changed file is in scope.
- Several regexes: any one matching fires the item.
- `note` is prose for the human reader and is never matched.
- A trigger with no pattern in backticks is reported under `errors`, not matched.

Keep a trigger narrow. An item that fires on most diffs gets ignored.

## Check and Incidents

- **Check** says what to verify. Prefer a command to run or a question with a yes/no answer. State the pass condition.
- **Incidents** lists the PRs, issues, or commits behind the item, so a failing check points at the outage it prevents. An item with no incident does not belong here.

## Full example

```
## RC-001: --resume loads old transcripts

- **Trigger:**
  - paths: `src/session/**`, `src/messages/*.ts`
  - added: `(interface|type) \w*Message`
  - note: fires when session storage or message types change
- **Check:** Load a transcript saved before this change with `node src/resume.js fixtures/old-transcript.json`. A field added by this diff must default safely; exit code 0.
- **Incidents:** #101 (resume crashed on transcripts without `tags`), #145
```

## Matcher output

`ccgm-reliability-match <base> [<head>]` prints JSON: `checklist_found`, `items_total`, `matched[]` (`id`, `title`, `note`, `check`, `incidents`, `reasons[]` with `kind`, `file`, and for regex matches `pattern` and `line`), and `errors[]`. It exits 2 on a bad ref or usage.
