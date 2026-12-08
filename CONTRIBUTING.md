# Contributing

Agents and humans: read [AGENTS.md](AGENTS.md) first.

## Process

- The CI `tier` step runs main's `scripts/tier.py` and fails a PR whose body declares `Tier: LIGHT` while the changed files are HIGH. It catches an explicit false claim; it does not require a claim (R-0m-7). The merge check below chooses the gate set.
- Plan gate (HIGH): a plan is reviewed by a Skeptic (independent reviewer) before building.
- PR gates (HIGH): Skeptic, code-security and adversarial review. All three must approve.
- A mutation sweep over the changed code lines runs at part end (HIGH). Parts without program code state that in the PR.
- Merge only via PR with the required check `check` green. No direct push to `main`, no force-push.
- Merge by Claude only after the gates, with `gh pr merge <n> --squash --match-head-commit <sha>`, where `<sha>` is the head the gates saw.
- Never use `gh pr merge --auto` on any PR; the gates must see the final head.
- Merges are squash only.
- Code-scanning alerts are read for the PR at `code-scanning/alerts?ref=refs/pull/<n>/head`, not `/merge` (it returned empty in the 0c probe). A PR with an open alert there does not merge.
- Dependabot alerts exist only for `main` and are read there.
- For every PR that changes `uv.lock`, `pyproject.toml` or `.github/`, including Dependabot PRs, the gates read the dependency and lockfile diff.
- This rule is enforced by the gates, not by a required check. Known-open, like R-0a-1.
- Break-glass for the container check: if a runner update turns `container` red on `main`, fix it with a PR that only changes the expected values and test fixtures of the container policy, never its hard rules. It needs `check` green and all three gates to approve. Then the owner takes only `container` out of the ruleset, merges with `--match-head-commit`, puts `container` back, and reads the required checks back with `gh api`. The next scheduled run must be green.

## Tiers

The tier of a change comes from `python3 -I scripts/tier.py origin/main`. It prints LIGHT or HIGH from the changed files.

- LIGHT: every changed file is on the LIGHT list in `scripts/tier.py`. The list is exactly two paths (the template
  default): `CHANGELOG.md` and `LICENSE`. Short plan, CI green, ONE independent review on the PR. It passes at 0
  BLOCKER/MAJOR; after 3 review rounds, stop and ask the owner. `src/moss/parse.py` and `src/moss/cli_text.py` are
  HIGH (owner decision 2026-12-07).
- HIGH: anything else, and the default. This includes README.md, all other markdown, the PR template, every file
  under `tests/`, and all of `src/`. An empty change set is HIGH too. Everything in
  Process above applies. Every gate loop is capped at 5 rounds; at the 5th unclean round, stop and ask the owner.
  Root-cause rule: at the first same-class repeat, stop patching single findings. Check reachability from the real
  entry point, measure every bound in the unit the checker reads, run a mutation sweep over every changed line, then
  one independent gate. Full HIGH rules: vault `AI/WORKFLOW.md` (Process, Gates, Binding principles).
- A change to `scripts/tier.py` itself is HIGH: it decides who gets reviewed.
- A project adds LIGHT paths by owner decision only, one test row each in `tests/test_tier.py`. Program code is never
  LIGHT. PR code still runs in CI before review for every PR (R-0m-1).
- Tests are HIGH: a test module can run any code, and one that ends the process with exit code 0 would keep CI green.
  `scripts/check.sh` therefore also requires a junit file with tests that really ran. The reviewer reads tests before
  running them. Never run `scripts/check.sh` on a PR branch you have not read. Never put secrets into the env of the
  `scripts/check.sh` step.

## Merge check

A PR runs its own `ci.yml`, so CI alone cannot stop a PR that drops the tier step and declares LIGHT (R-0m-1). The
merger therefore runs the merge check when the gate set is chosen, and again right before a LIGHT merge. Never check
out the PR for it.

1. `git -c core.hooksPath=/dev/null fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main`
2. `git show refs/remotes/origin/main:scripts/tier.py | python3 -I - --merge-check <n> <sha>`, where `<sha>` is the
   full sha the gates saw and the one given to `--match-head-commit`.
3. Merge LIGHT only if line 1 is `LIGHT` and the exit code is 0. Paste the output into the merge note.

The merge check fetches PR `<n>` into `refs/moss-pr/<n>`, requires that ref to equal `<sha>`, and classifies the diff
`refs/remotes/origin/main...<sha>`. It exits 2 on any failure.

## PR fields

The PR template has the fields: What, Damage path, Tier, Residuals, Null control, Smoke test (real entry point),
Threat model (HIGH only), Mutation table (HIGH only, code PRs). Fill every field; the HIGH-only fields may be deleted
for a LIGHT PR. The Tier line is line 1 of `python3 -I scripts/tier.py origin/main`, in the exact form `Tier: HIGH` or `Tier: LIGHT`.

## Data

Synthetic data only. No real names, numbers, dates or messages in the repo, commits, PRs or issues.

The leak-check hooks (`.githooks/`, see `docs/leakcheck.md`) are mandatory. CI runs the same check over all history and the PR title; a hit turns `check` red.
