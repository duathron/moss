"""Would this release still let Claude help with understanding in another version of moss?

freigabe_passt.py FOLDER FILE, with the folder `src/moss` of that version. `-` for FILE reads it from the input.
Prints `passt`, `passt nicht` or `fehlt`. The code of the other version is only read, never run: this is asked before
the owner has said yes to it. Every doubt is a no; moss decides again by itself when it starts.
"""

import ast
import sys
from pathlib import Path

from moss import release

BOUND = ("SCHEMA_VERSION", "JUDGE_SHA256", "SET_SHA256")  # what `release.check` compares beside the hash of the source


def judge(folder: Path, raw: bytes) -> str:
    try:
        for node in ast.parse((folder / "release.py").read_bytes()).body:
            if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id in BOUND:
                setattr(release, node.target.id, ast.literal_eval(node.value or node.target))
        art = release.strict_loads(raw)
        # Model and requests lie in the source, and that is compared as a whole.
        found = release.check(raw, art["model"], art["prompt_hash"], release.src_sha256(folder))  # type: ignore[index]
    except Exception:
        return "passt nicht"
    return "passt" if isinstance(found, release.Release) else "passt nicht"


def main(folder: str, file: str) -> str:
    if file == "-":
        return judge(Path(folder), sys.stdin.buffer.read(release.MAX_ARTIFACT + 1))
    if not Path(file).exists():
        return "fehlt"
    try:
        return judge(Path(folder), release.read_artifact(file, private=True))
    except release.ArtifactError:
        return "passt nicht"


if __name__ == "__main__":
    print(main(*sys.argv[1:]))
