"""Home-relative secret paths that no agent or check command may read.

One list shared by settings.py (Claude Code deny rules and sandbox denyRead)
and checks.py (the sandbox-exec and bwrap profiles), so the two cannot drift.
"""

SECRET_PATHS = (
    ".ssh",
    ".aws",
    ".config/gh",
    ".config/app-improve",
    ".claude",
    ".wrangler",
    "Library/Keychains",
    ".gnupg",
    ".docker",
    ".kube",
    ".netrc",
    ".npmrc",
    ".git-credentials",
    ".config/git/credentials",
    ".config/gcloud",
    ".pypirc",
    ".yarnrc",
    ".yarnrc.yml",
)
