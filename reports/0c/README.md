# reports/0c

Settings before/after for part 0c. `b-*` = before, `a-*` = after.

- `n1-alerts.json` is a summary (selected fields only). The raw GET is `n1-alerts-raw.json` (`code-scanning/alerts?ref=refs/pull/6/head`).
- `a-codeql-default.json` is a mid-state: the response right after the PATCH, with `languages: []` and `updated_at: null`. The final state is `a-codeql-default-final.json`. (`a-codeql-default2.json` is a later read.)
- N1 results are stored under `refs/pull/6/head`; `refs/pull/6/merge` returned an empty list.
- `n3-push-protection.md`: N3 result (push not blocked, cause unproven).
