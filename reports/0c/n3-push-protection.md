# N3 push protection null control

A branch with one file holding a random, non-functional string in the GitHub personal access token format was pushed. The push was accepted. The random string failed GitHub's token checksum, so push protection did not treat it as a token. Claude deleted the branch within minutes. Result: residual R-0c-2. Push protection can be verified only through its settings (`secret_scanning_push_protection: enabled`), because there is no safe test token. N3 and its positive control are not repeated.
