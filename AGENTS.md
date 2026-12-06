# Rules for agents working in this repository

- Synthetic data only (family "Muster"). Never real names, numbers, dates or messages.
- Work on a branch. Merge only via PR with a green `check`.
- Run `sh scripts/check.sh` before you push your own branch.
- Never run `scripts/check.sh` or tests on a branch you have not reviewed; planted code runs as the owner.
- Every test has a timeout.
- Subprocess only as an argv list, never through a shell string.
- Never delete files outside your task.
- A PR that touches `.github/` or `scripts/`: read every changed line of those files in review.
- Process and PR fields: see `CONTRIBUTING.md`.
