"""Classify a change as LIGHT or HIGH from the files it touches (dev tool, stdlib only).

Usage: python3 -I scripts/tier.py BASE [--declared LEVEL | --declared-from-env NAME]
Prints LIGHT or HIGH on line 1, then one line per HIGH-triggering file with the reason.
Default is HIGH: a change is LIGHT only if every changed file matches LIGHT_RULES.
Exit 0 on success, 2 if git fails or the arguments are wrong, 3 if the change was declared LIGHT but is HIGH.
--declared LIGHT: the author claims LIGHT. --declared-from-env NAME: take the claim from the line
`Tier: LIGHT` (exact) in the text of environment variable NAME (the PR body). No such line = no claim.
CI runs the BASE branch's copy of this file with `python3 -I -`, so a PR cannot change how it is classified.

Merge check: tier.py --merge-check N SHA fetches main and PR N itself and classifies exactly the PR diff
(see CONTRIBUTING.md, "Merge check").

moss: the two lists below follow CONTRIBUTING.md (Tiers); LIGHT paths are added by owner decision only.
"""

import os
import re
import subprocess
import sys
import unicodedata
from fnmatch import fnmatchcase

# LIGHT list: (glob, why it is safe). Three entries (owner 2026-12-07; parse.py HIGH after PR gate).
# Everything else is HIGH, on purpose:
#   - README.md and other markdown are read by agents (prompt injection),
#   - the PR template holds the Tier and threat-model fields,
#   - a test module can end the pytest process with exit code 0 and zero tests (os._exit(0)), so a
#     hollowed test file would keep CI green for every later PR; test_tier.py holds the classifier guards.
# Glob form (see _light_match): the path is split on `/`; each segment is matched with stdlib
# fnmatch.fnmatchcase (so `*` never crosses `/`), and a segment `**` stands for one or more directories.
#
# moss adds LIGHT paths by owner decision, one test row each in tests/test_tier.py. A LIGHT path must not be
# able to run code: cli_text.py is pinned to constant text only (test T12b).
LIGHT_RULES: tuple[tuple[str, str], ...] = (
    ("CHANGELOG.md", "changelog"),
    ("LICENSE", "license"),
    ("src/moss/cli_text.py", "pure CLI text, owner 2026-12-07"),
)
# Checked first, against the lowercased path (fail-safe on case-insensitive file systems):
# these never count as LIGHT even if a LIGHT rule would match. Patterns are lowercase.
HIGH_OVERRIDES: tuple[tuple[str, str], ...] = (
    ("claude.md", "agent instructions"),
    ("agents.md", "agent instructions"),
    ("contributing.md", "process rules"),
    ("security.md", "security policy"),
    ("*/claude.md", "agent instructions"),
    ("*/agents.md", "agent instructions"),
    ("gemini.md", "agent instructions"),
    ("*/gemini.md", "agent instructions"),
    ("*/.claude/*", "steers Claude Code (nested)"),
    (".claude/*", "steers Claude Code (commands, agents, skills, hooks, settings)"),
    ("skills/*", "skills steer agents"),
    ("*/skills/*", "skills steer agents"),
    (".github/*instructions*", "agent instructions (Copilot and similar)"),
    ("conftest.py", "runs code at test time"),
    ("*/conftest.py", "runs code at test time"),
    ("features.json", "status flips only on a passing smoke test"),
)
HIGH_DEFAULT = "not on the LIGHT list"
HIGH_SPECIAL = "symlink or submodule"
SPECIAL_MODES = frozenset({"120000", "160000"})


HIGH_ODD_PATH = "absolute path or '..' segment"
HIGH_NO_CHANGES = "no changed files (wrong BASE or HEAD?)"


def _segments_match(patterns: list[str], parts: list[str]) -> bool:
    if not patterns:
        return not parts
    head, rest = patterns[0], patterns[1:]
    if head == "**":
        return any(_segments_match(rest, parts[n:]) for n in range(1, len(parts) + 1))
    return bool(parts) and fnmatchcase(parts[0], head) and _segments_match(rest, parts[1:])


def _light_match(pattern: str, path: str) -> bool:
    return _segments_match(pattern.split("/"), path.split("/"))


def high_reason(path: str, special: bool = False) -> str | None:
    """The single decision: why `path` is HIGH, or None if it is LIGHT."""
    if special:
        return HIGH_SPECIAL
    if path.startswith("/") or ".." in path.split("/"):
        return HIGH_ODD_PATH
    lowered = path.lower()
    for pattern, reason in HIGH_OVERRIDES:
        if fnmatchcase(lowered, pattern):
            return reason
    if any(_light_match(pattern, path) for pattern, _ in LIGHT_RULES):
        return None
    return HIGH_DEFAULT


def classify(paths: list[str], special: frozenset[str] = frozenset()) -> tuple[str, list[tuple[str, str]]]:
    """Return ("LIGHT" | "HIGH", [(path, reason), ...]) listing only HIGH-triggering paths.

    `special` holds paths whose mode is a symlink or submodule on either side of the diff.
    An empty change set is HIGH (a wrong BASE or HEAD must not read as LIGHT); its one entry has an empty path.
    """
    if not paths:
        return "HIGH", [("", HIGH_NO_CHANGES)]
    high = [(p, why) for p in paths if (why := high_reason(p, p in special)) is not None]
    return ("HIGH" if high else "LIGHT"), high


def _git(*args: str) -> str:
    return subprocess.run(
        ["git", "-c", "core.fsmonitor=false", *args],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="surrogateescape",
        timeout=60,
    ).stdout


def resolve_base(base: str) -> str:
    """Resolve BASE to a commit sha; refuses option-like input."""
    if base.startswith("-"):
        raise ValueError(f"BASE must not start with '-': {base!r}")
    return _git("rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}").strip()


def changed(base: str, head: str = "HEAD") -> tuple[list[str], frozenset[str]]:
    """Changed paths (old and new side, no rename detection) and the symlink/submodule ones."""
    sha = resolve_base(base)
    tokens = _git("diff", "--raw", "-z", "--no-renames", "--ignore-submodules=none", f"{sha}...{head}").split("\0")
    paths: list[str] = []
    special: set[str] = set()
    for meta, path in zip(tokens[0::2], tokens[1::2], strict=False):
        modes = meta.lstrip(":").split(" ")[:2]
        paths.append(path)
        if SPECIAL_MODES.intersection(modes):
            special.add(path)
    return paths, frozenset(special)


UNPRINTABLE = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"})


def _printable(text: str) -> str:
    """Escape control, format, line/paragraph separator, surrogate, private-use and unassigned characters.

    Surrogates come from undecodable bytes; escaping them also means printing cannot raise. Known-open:
    Zs spaces (U+00A0, U+3000) print raw; they can neither start a `::` line nor fake a line.
    """
    return "".join(
        ch.encode("unicode_escape").decode("ascii") if unicodedata.category(ch) in UNPRINTABLE else ch for ch in text
    )


DECLARED_LINE = re.compile(r"^Tier: (LIGHT|HIGH)[ \t\r]*$", re.MULTILINE)


def declared_tier(text: str) -> str | None:
    """The tier an author declared with an exact `Tier: LIGHT|HIGH` line; LIGHT wins if both appear."""
    found = set(DECLARED_LINE.findall(text))
    if "LIGHT" in found:
        return "LIGHT"
    return "HIGH" if found else None


def mismatch(level: str, declared: str | None) -> bool:
    """True when the author declared LIGHT but the paths say HIGH."""
    return declared == "LIGHT" and level == "HIGH"


PR_NUMBER = re.compile(r"[1-9][0-9]{0,6}", re.ASCII)
FULL_SHA = re.compile(r"[0-9a-f]{40}", re.ASCII)
MAIN_REF = "refs/remotes/origin/main"


def merge_head(number: str, sha: str) -> str:
    """Fetch main and PR `number` into named refs (no checkout, no FETCH_HEAD) and return the PR head sha.

    Raises ValueError if the input is malformed (before any git call) or if the fetched PR head is not `sha`.
    """
    if not PR_NUMBER.fullmatch(number) or not FULL_SHA.fullmatch(sha):
        raise ValueError("usage: tier.py --merge-check N SHA (N = PR number, SHA = 40 lowercase hex)")
    pr_ref = f"refs/moss-pr/{number}"
    _git(
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "transfer.fsckObjects=true",
        "fetch",
        "--no-tags",
        "origin",
        f"+refs/heads/main:{MAIN_REF}",
        f"+refs/pull/{number}/head:{pr_ref}",
    )
    got = _git("rev-parse", "--verify", "--end-of-options", f"{pr_ref}^{{commit}}").strip()
    if got != sha:
        raise ValueError(f"PR {number} head is {got}, expected {sha}")
    return got


USAGE = "usage: tier.py BASE [--declared LIGHT|HIGH | --declared-from-env NAME] | --merge-check N SHA"


def _report(paths: list[str], special: frozenset[str], declared: str | None) -> int:
    level, high = classify(paths, special)
    print(level)
    for path, reason in high:
        print(f"file: {_printable(path)}  ({reason})" if path else f"note: {reason}")
    if mismatch(level, declared):
        print("tier.py: declared Tier: LIGHT but the changed files are HIGH", file=sys.stderr)
        return 3
    return 0


def main(argv: list[str]) -> int:
    args = list(argv)
    declared: str | None = None
    head = "HEAD"
    try:
        if args[:1] == ["--merge-check"]:
            if len(args) != 3:
                print(USAGE, file=sys.stderr)
                return 2
            base, head = MAIN_REF, merge_head(args[1], args[2])
        else:
            if len(args) == 3 and args[1] == "--declared" and args[2] in {"LIGHT", "HIGH"}:
                declared = args[2]
            elif len(args) == 3 and args[1] == "--declared-from-env":
                declared = declared_tier(os.environ.get(args[2], ""))
            elif len(args) != 1:
                print(USAGE, file=sys.stderr)
                return 2
            base = args[0]
        paths, special = changed(base, head)
    except ValueError as exc:
        print(f"tier.py: {_printable(str(exc))}", file=sys.stderr)
        return 2
    except (subprocess.SubprocessError, OSError) as exc:
        detail = getattr(exc, "stderr", None) or str(exc)
        print(f"tier.py: git failed: {_printable(detail.strip())}", file=sys.stderr)
        return 2
    return _report(paths, special, declared)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
