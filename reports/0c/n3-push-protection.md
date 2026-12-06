# N3 push protection null control

A branch with one file holding a random, non-functional string in the GitHub personal access token format was pushed. GitHub did not block the push. The reason was not measured; the cause is unproven. Claude deleted the branch within minutes.

Push protection is enabled (`secret_scanning_push_protection: enabled`), but its blocking was not witnessed. Result: residual R-0c-2.

The orphan commit is still reachable by its SHA on GitHub and cannot be removed from the public side. The string is fake and non-functional. No SHA and no fragment of the string are recorded here.

N3 and its positive control are not repeated.
