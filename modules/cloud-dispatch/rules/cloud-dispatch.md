# Cloud Dispatch Rules

Rules that apply when working with cloud-dispatched agents.

## VM Agent Behavior

When running as an agent on a cloud VM:
- Always create a feature branch before making changes and never push directly to main (`branch-guard.py` and `enforce-git-workflow.py` block both)
- Commit frequently (every significant change) for git-based recovery
- Create a PR when work is complete

## Dispatch Workflow

When dispatching work to cloud VMs:
- Verify VMs are healthy before dispatching
- Monitor agent status periodically
- Collect results and clean up VMs when done
- Track costs and stay within budget

## Security

- Never embed secrets in cloud-init or commit them to git
- Use fine-grained GitHub PATs scoped to the target repo
