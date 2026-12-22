# Leak check (operator)

`moss.leakcheck` stops a commit or PR that contains a listed personal term. Only keyed hashes (HMAC-SHA256) are
compared. The list of terms is never in the repo, a log or an output. Without key and list the check fails (rc 2).

## Env file

`~/.config/moss/leakcheck.env`, mode 0600, owned by you, a regular file (no symlink). Two lines:
`MOSS_LEAK_KEY=<64 hex>` and `MOSS_LEAK_HASHES=<64 hex> <64 hex>`. Make a key with
`uv run python -m moss.leakcheck new-key`. Never paste the key or the file into a chat or a PR.

## Add terms

    printf '%s\n' 'Erika Musterfrau' '+49 151 0000000' | uv run python -m moss.leakcheck hash --env-file ~/.config/moss/leakcheck.env

Append the printed digests to `MOSS_LEAK_HASHES` in the file. Rules: list a phone number whole; for a name list both
`ue` and `ü` spellings (`Mueller`, `Müller`); a term has 1-3 words. Then update both secret stores
(`--app actions` and `--app dependabot`) with the new value, read from stdin, never from argv:
`printf %s "$value" | gh secret set MOSS_LEAK_HASHES --app actions`

## Enable the hooks

`git config core.hooksPath .githooks`. The hooks need the env file. `MOSS_LEAK_ENV` overrides its path. CI runs the
same check on all history and on the PR title; hooks are a convenience, CI enforces. A blob over 1 MiB, a binary
file and a submodule are refused.

Public word lists: content whose SHA-256 is in `PUBLIC_BLOBS` (`src/moss/leakcheck.py`) is not searched, not even for long
digit runs. Path, commit message, size and binary checks stay. Add the hash before the file is first staged; never
remove one. If a hit from a public list is already in a public CI log, its line number names the term: treat the term
as exposed and tell the owner. Do not look the word up, do not repeat the line number anywhere.
