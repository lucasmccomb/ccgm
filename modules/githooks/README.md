# Git Hooks

`ccgm-githooks install` writes `pre-commit`, `commit-msg` and `pre-push`
dispatchers into the repo in the current directory. Each dispatcher runs the
scripts in `.git/hooks/<name>.d/` in name order and stops at the first failure.

```
cd my-repo
ccgm-githooks install            # plain repo: writes the dispatchers and drop-ins
ccgm-githooks install --write    # repo with core.hooksPath (husky): edits its hook files
```

## Drop-ins

A module adds a git hook by shipping a file at `modules/<module>/githooks/<name>.d/<order>-<task>`.
The installer copies every such file into the repo's `<name>.d/` folder. No
module writes `.git/hooks/<name>` itself.

This module ships `pre-push.d/10-run-all`. In a repo that has `tests/run-all.sh`
it runs that script, and a failure blocks the push. When the suite passes it
runs `tests/e2e/run.sh --fast` if that file exists. In any other repo it does
nothing.

## Husky and other `core.hooksPath` repos

The repo's own tool owns those hooks. Without `--write`, the command prints the
line to add to each hook file and changes nothing. With `--write`, it adds that
line to the hook file (creating it when missing), and writes the dispatchers
and drop-ins into the repo's git hooks folder. It never sets `core.hooksPath`,
locally or globally: a global value would silence every repo's own hooks.

## Tests

`bash modules/githooks/tests/test_dispatcher.sh` runs against temporary plain
and husky repos, each with a local bare remote.
