# Contributing

Agents and humans: read [AGENTS.md](AGENTS.md) first.

## Process

- Every PR is HIGH. There is no path filter. Exceptions only by owner decision per PR.
- Plan gate: a plan is reviewed by a Skeptic (independent reviewer) before building.
- PR gates: Skeptic, code-security and adversarial review. All three must approve.
- A mutation sweep over the changed code lines runs at part end. Parts without program code state that in the PR.
- Merge only via PR with the required check `check` green. No direct push to `main`, no force-push.
- Merge by Claude only after the gates, with `gh pr merge <n> --squash --match-head-commit <sha>`, where `<sha>` is the head the gates saw.
- Never use `gh pr merge --auto`; the gates must see the final head.
- Merges are squash only.
- A PR with an open CodeQL or Dependabot alert on its head does not merge. These scanners are not required checks; the gates read their results on every PR.

## PR fields

The PR template has the fields: What, Damage path, Residuals, Null control, Smoke test (real entry point), Threat model, Mutation table (code PRs). Fill every field.

## Data

Synthetic data only. No real names, numbers, dates or messages in the repo, commits, PRs or issues.
