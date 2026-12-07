## What

<!-- One or two sentences. Which plan part? -->

## Damage path

<!-- What could this change damage (data, credentials, messages sent, network, subprocess)? "None" needs a reason. -->

## Tier

<!-- Run `python3 -I scripts/tier.py origin/main`. Set the line below to its line 1 (LIGHT or HIGH), exact format.
     CI fails a PR that declares LIGHT while tier.py says HIGH. Paste the HIGH-triggering files under the line. -->

Tier: HIGH

## Residuals

<!-- Known open risks, each with an ID and who accepted it. "None" if none. -->

## Null control

<!-- For every witness: the same check run on main (or on a planted fault) and its failing output. -->

## Smoke test (real entry point)

<!-- Command through the real entry point and its output. -->

## Threat model (HIGH only)

<!-- Untrusted input, trust boundary, what an attacker inside the PR could do. Delete for LIGHT. -->

## Mutation table (HIGH only, code PRs)

<!-- Changed code lines, mutants, killed or equivalent (one-line proof). "No program code" if none. -->
