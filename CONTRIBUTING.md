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
- Code-scanning alerts are read for the PR at `code-scanning/alerts?ref=refs/pull/<n>/head`, not `/merge` (it returned empty in the 0c probe). A PR with an open alert there does not merge.
- Dependabot alerts exist only for `main` and are read there.
- For every PR that changes `uv.lock`, `pyproject.toml` or `.github/`, including Dependabot PRs, the gates read the dependency and lockfile diff.
- This rule is enforced by the gates, not by a required check. Known-open, like R-0a-1.

## PR fields

The PR template has the fields: What, Damage path, Residuals, Null control, Smoke test (real entry point), Threat model, Mutation table (code PRs). Fill every field.

## Data

Synthetic data only. No real names, numbers, dates or messages in the repo, commits, PRs or issues.

The leak-check hooks (`.githooks/`, see `docs/leakcheck.md`) are mandatory. CI runs the same check over all history and the PR title; a hit turns `check` red.
