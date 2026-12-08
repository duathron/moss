"""Part 0h, task 1: pins on `scripts/container_policy.py` (rows A1, U1-U8, C3, C4 of the plan).

The policy runs as `python3 -I scripts/container_policy.py <mode> ...`; where the output format matters the tests
run it that way. Logic that needs recorded constants (`EXPECTED_CONTAINER`, `EXPECTED_IMAGE`, `IGNORED`) is driven
in-process with `monkeypatch`, because those constants are recorded on the CI runner in task 2. Task 2
recorded them (local OrbStack values, to be replaced by runner values) and added the recorded-fixture rows U1 and A1.
"""

import ast
import copy
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
POLICY = ROOT / "scripts" / "container_policy.py"
FIX = ROOT / "tests" / "fixtures"
HAND = FIX / "hand"

_spec = importlib.util.spec_from_file_location("container_policy", POLICY)
assert _spec is not None
assert _spec.loader is not None
pol = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pol)

GOOD_DOCKERFILE = (HAND / "Dockerfile.good").read_text(encoding="utf-8")
COMPOSE = json.loads((FIX / "compose.json").read_text(encoding="utf-8"))
CONTAINER = json.loads((HAND / "container.json").read_text(encoding="utf-8"))
IMAGE = json.loads((HAND / "image.json").read_text(encoding="utf-8"))

# The plan's `.dockerignore` section, written out a second time on purpose (the policy holds its own copy).
DOCKERIGNORE = (
    "*\n"
    "!pyproject.toml\n"
    "!uv.lock\n"
    "!README.md\n"
    "!src/moss/**/*.py\n"
    "**/.env*\n"
    "**/*.db*\n"
    "**/*.sqlite*\n"
    "**/*.pem\n"
    "**/*.key\n"
    "**/*.p12\n"
    "**/.git\n"
    "**/__pycache__\n"
)


def run(*args, env=None):
    proc = subprocess.run(
        [sys.executable, "-I", str(POLICY), *map(str, args)],
        capture_output=True,
        check=False,
        env=env,
    )
    return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")


def write_json(tmp_path, doc, name="in.json"):
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def lines(out):
    return out.splitlines()


def set_path(doc, dotted, value):
    node = doc
    parts = dotted.split(".")
    for part in parts[:-1]:
        node = node[part]
    node[parts[-1]] = value


# --------------------------------------------------------------------------------------------- A1: invariants

INVARIANT_NAMES = [
    "user",
    "privileged",
    "cap_drop",
    "cap_add",
    "security_opt",
    "read_only",
    "binds",
    "devices",
    "ports",
    "network",
    "namespaces",
    "mounts",
    "limits",
    "healthcheck",
    "image_volumes",
    "image_ports",
    "entrypoint",
    "cgroupns",
]

# (kind, invariant name, dotted path, flipped value)
FLIPS = [
    ("container", "user", "Config.User", "0:0"),
    ("container", "user", "Config.User", ""),
    ("container", "privileged", "HostConfig.Privileged", True),
    ("container", "privileged", "HostConfig.Privileged", None),
    ("container", "cap_drop", "HostConfig.CapDrop", []),
    ("container", "cap_drop", "HostConfig.CapDrop", ["NET_RAW"]),
    ("container", "cap_drop", "HostConfig.CapDrop", ["all"]),
    ("container", "cap_add", "HostConfig.CapAdd", ["NET_ADMIN"]),
    ("container", "security_opt", "HostConfig.SecurityOpt", []),
    ("container", "security_opt", "HostConfig.SecurityOpt", ["no-new-privileges:true", "seccomp=unconfined"]),
    ("container", "read_only", "HostConfig.ReadonlyRootfs", False),
    ("container", "binds", "HostConfig.Binds", ["/etc:/data"]),
    ("container", "binds", "HostConfig.Binds", ["/etc:/data:rw"]),
    ("container", "binds", "HostConfig.Binds", ["./x:/data:rw"]),
    ("container", "binds", "HostConfig.Binds", ["moss_moss-data:/etc:rw"]),
    ("container", "binds", "HostConfig.Binds", ["moss_moss-data:/data:ro"]),
    ("container", "binds", "HostConfig.Binds", ["moss_moss-data:/data:rw", "/etc:/x"]),
    ("container", "binds", "HostConfig.Binds", ["moss_moss-data:/data:rw:z"]),
    ("container", "binds", "HostConfig.Binds", ["moss_moss-data:/data:rw", "moss_moss-data:/data:rw"]),
    ("container", "devices", "HostConfig.Devices", [{"PathOnHost": "/dev/null"}]),
    ("container", "ports", "HostConfig.PortBindings", {"8080/tcp": [{"HostPort": "8080"}]}),
    ("container", "ports", "HostConfig.PublishAllPorts", True),
    ("container", "network", "HostConfig.NetworkMode", "host"),
    ("container", "network", "HostConfig.NetworkMode", "signal_default"),
    ("container", "namespaces", "HostConfig.PidMode", "host"),
    ("container", "namespaces", "HostConfig.PidMode", "container:abc"),
    ("container", "namespaces", "HostConfig.IpcMode", "host"),
    ("container", "namespaces", "HostConfig.IpcMode", "container:abc"),
    ("container", "namespaces", "HostConfig.UTSMode", "host"),
    ("container", "namespaces", "HostConfig.UsernsMode", "host"),
    ("container", "mounts", "Mounts", []),
    ("container", "mounts", "Mounts", [{"Type": "bind", "Source": "/etc", "Destination": "/data"}]),
    (
        "container",
        "mounts",
        "Mounts",
        [{"Type": "volume", "Name": "moss_moss-data", "Destination": "/data"}, {"Type": "volume", "Name": "x"}],
    ),
    ("container", "mounts", "Mounts", [{"Type": "volume", "Name": "moss_moss-data", "Destination": "/etc"}]),
    ("container", "mounts", "HostConfig.Mounts", [{"Type": "bind", "Source": "/etc", "Target": "/data"}]),
    ("container", "limits", "HostConfig.Memory", 0),
    ("container", "limits", "HostConfig.MemorySwap", -1),
    ("container", "limits", "HostConfig.PidsLimit", 0),
    ("container", "limits", "HostConfig.PidsLimit", -1),
    ("container", "limits", "HostConfig.PidsLimit", None),
    ("container", "healthcheck", "Config.Healthcheck", {"Test": ["CMD", "true"]}),
    ("container", "entrypoint", "Config.Entrypoint", ["sh"]),
    ("container", "cgroupns", "HostConfig.CgroupnsMode", "host"),
    ("image", "user", "Config.User", "0:0"),
    ("image", "healthcheck", "Config.Healthcheck", {"Test": ["CMD", "true"]}),
    ("image", "image_volumes", "Config.Volumes", {"/app": {}}),
    ("image", "image_ports", "Config.ExposedPorts", {"80/tcp": {}}),
    ("image", "entrypoint", "Config.Entrypoint", ["sh"]),
]


def fixture_for(kind):
    return copy.deepcopy(CONTAINER if kind == "container" else IMAGE)


def test_invariant_names_pinned():
    assert sorted(INVARIANT_NAMES) == sorted(pol.INVARIANT_NAMES)


def test_every_invariant_has_a_flip():
    assert {name for _, name, _, _ in FLIPS} == set(INVARIANT_NAMES)


@pytest.mark.parametrize("kind", ["container", "image"])
def test_hand_fixture_satisfies_every_invariant(kind):
    assert pol.invariant_violations(kind, fixture_for(kind)) == []


@pytest.mark.parametrize(("kind", "name", "path", "value"), FLIPS)
def test_each_flipped_invariant_gives_exactly_its_line(kind, name, path, value):
    doc = fixture_for(kind)
    set_path(doc, path, value)
    assert pol.invariant_violations(kind, doc) == [f"invariant {name}"]


@pytest.mark.parametrize(("kind", "doc_fix"), [("container", CONTAINER), ("image", IMAGE)])
def test_removed_key_is_a_violation_not_a_crash(kind, doc_fix):
    # null control for "missing means fine": every key the invariants read, deleted, must not pass silently
    # (except the ones whose absence is the required state).
    absent_ok = {"Config.Healthcheck", "Config.Entrypoint", "Config.Volumes", "Config.ExposedPorts", "HostConfig.Binds"}
    absent_ok |= {"HostConfig.CapAdd", "HostConfig.Devices", "HostConfig.PortBindings", "HostConfig.Mounts"}
    for kind_, _name, path, _value in FLIPS:
        if kind_ != kind or path in absent_ok:
            continue
        doc = copy.deepcopy(doc_fix)
        node = doc
        parts = path.split(".")
        for part in parts[:-1]:
            node = node[part]
        node.pop(parts[-1], None)
        assert pol.invariant_violations(kind, doc) != [], path


def test_named_volume_bind_is_not_a_host_bind():
    # Measured (Docker 29.8.2, Compose 5.5.0): the daemon reports the named volume as HostConfig.Binds
    # ["moss_moss-data:/data:rw"] (HostConfig.Mounts is null). Only that shape is allowed; host paths are not.
    for binds in (["moss_moss-data:/data:rw"], ["moss_moss-data:/data"]):
        doc = fixture_for("container")
        doc["HostConfig"]["Binds"] = binds
        assert pol.invariant_violations("container", doc) == [], binds


# CgroupnsMode is not a pinned field: it is compared with the reference container (plan: `container` mode fields), so
# the recorded model does not hold it and the model alone cannot satisfy that one invariant. Container mode checks it
# on the real inspect document.
UNPINNED_INVARIANTS = ["invariant cgroupns"]


def test_recorded_models_satisfy_invariants():
    assert pol.invariant_violations("container", pol.EXPECTED_CONTAINER) == UNPINNED_INVARIANTS
    assert pol.invariant_violations("image", pol.EXPECTED_IMAGE) == []


# ------------------------------------------------------------------------------------------------ U1: compose


def test_expected_compose_is_the_measured_fixture():
    assert pol.EXPECTED_COMPOSE == COMPOSE


def test_compose_fixture_is_ok(tmp_path):
    rc, out, err = run("compose", FIX / "compose.json")
    assert (rc, out, err) == (0, "compose policy: OK\n", "")


# ------------------------------------------------------------------------------------------------- U2: diff


def mutate(path, fn):
    doc = copy.deepcopy(COMPOSE)
    node = doc
    parts = path.split(".")
    for part in parts[:-1]:
        node = node[part]
    fn(node, parts[-1])
    return doc


def put(value):
    def fn(node, key):
        node[key] = value

    return fn


def drop(node, key):
    del node[key]


U2_CASES = [
    ("missing key", "services.moss.user", drop, "services.moss.user: missing"),
    ("missing top key", "name", drop, "name: missing"),
    ("extra top key", "x-extra", put(1), "x-extra: unexpected"),
    ("extra service key", "services.moss.privileged", put(True), "services.moss.privileged: unexpected"),
    ("extra service", "services.signal", put({"image": "x"}), "services.signal: unexpected"),
    (
        "volume driver_opts",
        "volumes.moss-data.driver_opts",
        put({"o": "bind"}),
        "volumes.moss-data.driver_opts: unexpected",
    ),
    ("network ipam", "networks.default.ipam", put({"driver": "default"}), "networks.default.ipam: unexpected"),
    (
        "logging option",
        "services.moss.logging.options.mode",
        put("x"),
        "services.moss.logging.options.mode: unexpected",
    ),
    ("changed value", "services.moss.user", put("0:0"), "services.moss.user: differs"),
    ("changed name", "name", put("signal"), "name: differs"),
    ("str vs int", "services.moss.mem_limit", put(268435456), "services.moss.mem_limit: differs"),
    ("int vs str", "services.moss.pids_limit", put("64"), "services.moss.pids_limit: differs"),
    ("bool vs str", "services.moss.read_only", put("true"), "services.moss.read_only: differs"),
    ("int vs bool", "services.moss.pids_limit", put(True), "services.moss.pids_limit: differs"),
    ("list order", "services.moss.command", put(["moss", "python", "-m"]), "services.moss.command: differs"),
    ("list longer", "services.moss.cap_drop", put(["ALL", "NET_RAW"]), "services.moss.cap_drop: differs"),
    ("list shorter", "services.moss.command", put(["python"]), "services.moss.command: differs"),
    ("list emptied", "services.moss.security_opt", put([]), "services.moss.security_opt: differs"),
    ("list element dict", "services.moss.volumes", put([{"type": "bind"}]), "services.moss.volumes: differs"),
    ("dict vs null", "services.moss.networks.default", put({}), "services.moss.networks.default: differs"),
    ("null vs dict", "volumes.moss-data", put(None), "volumes.moss-data: differs"),
    ("env value", "services.moss.environment.TZ", put("Canary/Zone"), "services.moss.environment.TZ: differs"),
]


@pytest.mark.parametrize(("label", "path", "fn", "line"), U2_CASES, ids=[c[0] for c in U2_CASES])
def test_diff_mutants_give_exactly_their_path(tmp_path, label, path, fn, line):
    doc = mutate(path, fn)
    rc, out, err = run("compose", write_json(tmp_path, doc))
    assert (rc, lines(out), err) == (1, [f"compose: {line}"], "")
    assert "Canary" not in out


def test_two_mutants_give_two_sorted_lines(tmp_path):
    doc = mutate("services.moss.user", put("0:0"))
    doc["a-extra"] = 1
    rc, out, _ = run("compose", write_json(tmp_path, doc))
    assert rc == 1
    assert lines(out) == ["compose: a-extra: unexpected", "compose: services.moss.user: differs"]


def test_diff_function_contract():
    assert pol.diff({"a": 1}, {"a": 1}) == []
    assert pol.diff({"a": [1, 2]}, {"a": [1]}) == ["a: differs"]
    assert pol.diff({"a": {"b": 1}}, {"a": {}}) == ["a.b: missing"]
    assert pol.diff({"a": 1}, {"a": 1, "b": 2}) == ["b: unexpected"]
    assert pol.diff({"a": 1}, {"a": True}) == ["a: differs"]
    assert pol.diff({"a": 1}, {"a": 1.0}) == ["a: differs"]
    assert pol.diff(1, 2) == ["<root>: differs"]


def test_env_value_change_is_a_difference_and_never_printed():
    expected = {"Config": {"Env": ["PATH=/app/.venv/bin:/usr/bin:/bin"]}}
    actual = {"Config": {"Env": ["PATH=/data-canary:/app/.venv/bin:/usr/bin:/bin"]}}
    out = pol.diff(expected, actual)
    assert out == ["Config.Env: differs"]
    assert "canary" not in "".join(out)


# ----------------------------------------------------------------------------------------- U3: unreadable input


def nested(depth):
    doc = {"leaf": 1}
    for _ in range(depth - 1):
        doc = {"a": doc}
    return doc


def sized(total):
    base = '{"a":"'
    tail = '"}'
    return base + "x" * (total - len(base) - len(tail)) + tail


U3_CASES = {
    "empty object": "{}",
    "empty list": "[]",
    "list of object": "[{}]",
    "scalar": "1",
    "null": "null",
    "depth 65": json.dumps(nested(65)),
    "depth 100": json.dumps(nested(100)),
    "depth 5000": "[" * 5000 + "]" * 5000,
    "2 MiB": sized(2 * 1024 * 1024),
    "1 MiB + 1": sized(1024 * 1024 + 1),
    "invalid json": '{"a": ',
    "trailing junk": '{"a": 1} x',
    "NaN": '{"a": NaN}',
    "duplicate key": '{"a": 1, "a": 2}',
    "bad utf-8": b'{"a": "\xff"}',
    "empty file": "",
}


@pytest.mark.parametrize("label", list(U3_CASES))
def test_unreadable_input_is_rc_2(tmp_path, label):
    path = tmp_path / "in.json"
    raw = U3_CASES[label]
    path.write_bytes(raw if isinstance(raw, bytes) else raw.encode("utf-8"))
    for mode in ("compose", "record"):
        args = [mode, path] if mode == "compose" else [mode, "compose", path]
        rc, out, err = run(*args)
        assert (rc, out, err) == (2, f"{mode} policy: input unreadable\n", ""), mode


def test_missing_and_directory_input_are_rc_2(tmp_path):
    assert run("compose", tmp_path / "nope.json") == (2, "compose policy: input unreadable\n", "")
    assert run("compose", tmp_path) == (2, "compose policy: input unreadable\n", "")
    assert run("compose") == (2, "compose policy: input unreadable\n", "")


def test_limits_are_inclusive(tmp_path):
    rc, out, _ = run("compose", write_json(tmp_path, nested(64)))
    assert rc == 1
    assert out
    path = tmp_path / "exact.json"
    path.write_text(sized(1024 * 1024), encoding="utf-8")
    rc, out, _ = run("compose", path)
    assert rc == 1
    assert out.startswith("compose: ")


def test_odd_argv_never_a_traceback():
    for args in (
        [],
        ["nosuchmode"],
        ["record"],
        ["record", "nosuchkind", "x"],
        ["container"],
        ["files"],
        ["files", "/nope"],
    ):
        rc, out, err = run(*args)
        assert rc == 2, args
        assert err == "", args
        assert "Traceback" not in out, args


# --------------------------------------------------------------------------------------------- U4: escaping


def test_control_and_format_characters_are_escaped_one_line_each(tmp_path):
    doc = copy.deepcopy(COMPOSE)
    doc["a\x1b[31m"] = 1
    doc["a\n::error::x"] = 1
    doc["b‮x​"] = 1
    doc["c\x7f\x85"] = 1
    doc["d\ud800"] = 1
    path = tmp_path / "in.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    rc, out, err = run("compose", path)
    assert rc == 1
    assert err == ""
    assert lines(out) == sorted(
        [
            "compose: a\\u001b[31m: unexpected",
            "compose: a\\u000a::error::x: unexpected",
            "compose: b\\u202ex\\u200b: unexpected",
            "compose: c\\u007f\\u0085: unexpected",
            "compose: d\\ud800: unexpected",
        ]
    )
    assert all(ch.isprintable() or ch == "\n" for ch in out)


def test_non_ascii_printable_is_kept_and_survives_a_c_locale(tmp_path):
    doc = copy.deepcopy(COMPOSE)
    doc["café"] = 1
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    rc, out, err = run("compose", write_json(tmp_path, doc), env=env)
    assert (rc, err) == (1, "")
    assert lines(out) == ["compose: café: unexpected"]


# ---------------------------------------------------------------------------------------------- U5: files


def clean_repo(root):
    (root / "compose.yaml").write_text("name: moss\nservices:\n  moss:\n    image: moss:local\n", encoding="utf-8")
    (root / "Dockerfile").write_text(GOOD_DOCKERFILE, encoding="utf-8")
    (root / ".dockerignore").write_text(DOCKERIGNORE, encoding="utf-8")
    (root / "README.md").write_text("x\n", encoding="utf-8")
    (root / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (root / "src").mkdir()
    return root


def test_files_clean_set_is_ok(tmp_path):
    clean_repo(tmp_path)
    assert run("files", tmp_path) == (0, "files policy: OK\n", "")


FORBIDDEN = [
    "COMPOSE.override.yaml",
    "Docker-Compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.override.yaml",
    "Dockerfile.dockerignore",
    "x.dockerignore",
    ".dockerignore.bak",
    ".DockerIgnore2",
    ".ENV",
    ".env",
    ".env.local",
    "Containerfile",
    "containerfile.prod",
    "dockerfile.dev",
    "Dockerfile.dev",
    "DOCKERFILE2",
    ".env\x1b[31m",
]


@pytest.mark.parametrize("name", FORBIDDEN)
def test_files_forbidden_names(tmp_path, name):
    clean_repo(tmp_path)
    (tmp_path / name).write_text("x\n", encoding="utf-8")
    rc, out, err = run("files", tmp_path)
    shown = name.translate({0x1B: "\\u001b"})
    assert (rc, lines(out), err) == (1, [f"files: {shown}: unexpected"], "")


def test_files_forbidden_directory_name(tmp_path):
    clean_repo(tmp_path)
    (tmp_path / "compose-extra").mkdir()
    assert run("files", tmp_path)[:2] == (1, "files: compose-extra: unexpected\n")


def test_files_prefix_match_is_literal(tmp_path):
    clean_repo(tmp_path)
    for name in ("uv.lock", "environment.md", "docs"):
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    assert run("files", tmp_path)[:2] == (0, "files policy: OK\n")
    (tmp_path / "composer.json").write_text("x\n", encoding="utf-8")  # `compose*` is a prefix match
    assert run("files", tmp_path)[:2] == (1, "files: composer.json: unexpected\n")


def test_files_symlinked_compose(tmp_path):
    clean_repo(tmp_path)
    (tmp_path / "compose.yaml").unlink()
    (tmp_path / "real.yaml").write_text("name: moss\n", encoding="utf-8")
    (tmp_path / "compose.yaml").symlink_to("real.yaml")
    assert run("files", tmp_path) == (1, "files: compose.yaml: differs\n", "")


@pytest.mark.parametrize("name", ["Dockerfile", ".dockerignore"])
def test_files_symlinked_or_missing_required(tmp_path, name):
    clean_repo(tmp_path)
    (tmp_path / name).unlink()
    assert run("files", tmp_path) == (1, f"files: {name}: missing\n", "")
    (tmp_path / "t").write_text("x\n", encoding="utf-8")
    (tmp_path / name).symlink_to("t")
    assert run("files", tmp_path) == (1, f"files: {name}: differs\n", "")


def test_files_directory_in_place_of_file(tmp_path):
    clean_repo(tmp_path)
    (tmp_path / "Dockerfile").unlink()
    (tmp_path / "Dockerfile").mkdir()
    assert run("files", tmp_path) == (1, "files: Dockerfile: differs\n", "")


@pytest.mark.parametrize(
    "text",
    [
        "include: other.yaml\n",
        "  extends:\n    file: x\n",
        "name: moss\n\tinclude : x\n",
        "name: moss\r\ninclude:\r\n  - x\r\n",
    ],
)
def test_files_include_and_extends_tripwire(tmp_path, text):
    clean_repo(tmp_path)
    (tmp_path / "compose.yaml").write_text(text, encoding="utf-8")
    assert run("files", tmp_path) == (1, "files: compose.yaml: unexpected\n", "")


def test_files_words_that_only_contain_include_are_fine(tmp_path):
    clean_repo(tmp_path)
    (tmp_path / "compose.yaml").write_text(
        "name: moss\n# include: later\nx-includes: 1\nextended: 2\n", encoding="utf-8"
    )
    assert run("files", tmp_path) == (0, "files policy: OK\n", "")


def test_files_not_a_directory(tmp_path):
    assert run("files", tmp_path / "nope") == (2, "files policy: input unreadable\n", "")


# ------------------------------------------------------------------------------------------- U6: dockerfile

BUILDER_FROM = "FROM debian:trixie-slim@sha256:" + "a" * 64 + " AS builder\n"
FINAL_FROM = "FROM debian:trixie-slim@sha256:" + "a" * 64 + "\n"


def df(tmp_path, text):
    path = tmp_path / "Dockerfile"
    path.write_text(text, encoding="utf-8")
    return run("dockerfile", path)


def test_good_dockerfile_fixture_is_ok(tmp_path):
    assert df(tmp_path, GOOD_DOCKERFILE) == (0, "dockerfile policy: OK\n", "")


def test_good_dockerfile_survives_case_crlf_and_directive(tmp_path):
    lowered = "\n".join(
        (line.split(" ", 1)[0].lower() + " " + line.split(" ", 1)[1]) if line[:1].isupper() and " " in line else line
        for line in GOOD_DOCKERFILE.split("\n")
    )
    assert df(tmp_path, lowered)[:2] == (0, "dockerfile policy: OK\n")
    assert df(tmp_path, GOOD_DOCKERFILE.replace("\n", "\r\n"))[:2] == (0, "dockerfile policy: OK\n")
    assert df(tmp_path, "# escape=`\n" + GOOD_DOCKERFILE)[:2] == (0, "dockerfile policy: OK\n")


def final_tail(extra):
    # insert one instruction before the final CMD
    return GOOD_DOCKERFILE.replace('CMD ["python"', extra + '\nCMD ["python"')


def builder_extra(extra):
    return GOOD_DOCKERFILE.replace("RUN mkdir -p /data-skel", extra + "\nRUN mkdir -p /data-skel")


U6_BAD = {
    "unpinned FROM": (GOOD_DOCKERFILE.replace(BUILDER_FROM, "FROM debian:trixie-slim AS builder\n"), "from_pinned"),
    "short digest": (GOOD_DOCKERFILE.replace(BUILDER_FROM, "FROM debian@sha256:abc AS builder\n"), "from_pinned"),
    "FROM builder:latest": (GOOD_DOCKERFILE.replace(FINAL_FROM, "FROM builder:latest\n"), "from_pinned"),
    "FROM unknown alias": (GOOD_DOCKERFILE.replace(FINAL_FROM, "FROM other\n"), "from_pinned"),
    "FROM $X": (GOOD_DOCKERFILE.replace(FINAL_FROM, "FROM $X\n"), "from_var"),
    "FROM ${X}": (GOOD_DOCKERFILE.replace(BUILDER_FROM, "FROM ${X} AS builder\n"), "from_var"),
    "ARG before FROM": ("ARG X=1\n" + GOOD_DOCKERFILE, "from_var"),
    "COPY --from=img:1": (final_tail("COPY --from=img:1 /a /b"), "copy_from"),
    "COPY --from=numeric": (final_tail("COPY --from=0 /a /b"), "copy_from"),
    "syntax directive": ("# syntax=x\n" + GOOD_DOCKERFILE, "syntax"),
    "syntax directive spaced": ("#  Syntax = x\n" + GOOD_DOCKERFILE, "syntax"),
    "ADD": (builder_extra("ADD a b"), "add"),
    "add": (builder_extra("add a b"), "add"),
    "final RUN": (final_tail("RUN true"), "final_run"),
    "final run lower": (final_tail("run true"), "final_run"),
    "final VOLUME": (final_tail("VOLUME /app"), "final_instr"),
    "final ENTRYPOINT": (final_tail('ENTRYPOINT ["sh"]'), "final_instr"),
    "final HEALTHCHECK": (final_tail("HEALTHCHECK CMD true"), "final_instr"),
    "final ONBUILD": (final_tail("ONBUILD RUN true"), "final_instr"),
    "final SHELL": (final_tail('SHELL ["/bin/sh", "-c"]'), "final_instr"),
    "final EXPOSE": (final_tail("EXPOSE 80"), "final_instr"),
    "final ARG": (final_tail("ARG X=1"), "final_instr"),
    "final COPY without --from": (final_tail("COPY a b"), "final_instr"),
    # null control: the shape that Docker 28 BuildKit leaves at 0755 (--chmod ignored for the directory itself)
    "old shape --chmod copy": (
        GOOD_DOCKERFILE.replace(
            "COPY --from=builder /data-skel/ /", "COPY --from=builder --chown=10001:10001 --chmod=0700 /data-skel /data"
        ).replace(
            "RUN mkdir -p /data-skel/data && chmod 0700 /data-skel/data && chown 10001:10001 /data-skel/data",
            "RUN mkdir -m 0700 /data-skel",
        ),
        "data_skel_builder\ndockerfile: invariant data_skel_copy",
    ),
    "data copy with --chmod": (
        GOOD_DOCKERFILE.replace("COPY --from=builder /data-skel/ /", "COPY --from=builder --chmod=0700 /data-skel/ /"),
        "data_skel_copy",
    ),
    "data copy with --chown": (
        GOOD_DOCKERFILE.replace("COPY --from=builder /data-skel/ /", "COPY --from=builder --chown=0:0 /data-skel/ /"),
        "data_skel_copy",
    ),
    "data copy to /data": (
        GOOD_DOCKERFILE.replace("COPY --from=builder /data-skel/ /", "COPY --from=builder /data-skel /data"),
        "data_skel_copy",
    ),
    "data copy missing": (GOOD_DOCKERFILE.replace("COPY --from=builder /data-skel/ /\n", ""), "data_skel_copy"),
    "builder data mode 0755": (GOOD_DOCKERFILE.replace("chmod 0700", "chmod 0755"), "data_skel_builder"),
    "builder data owner root": (GOOD_DOCKERFILE.replace("chown 10001:10001", "chown 0:0"), "data_skel_builder"),
    "builder data line missing": (
        GOOD_DOCKERFILE.replace(
            "RUN mkdir -p /data-skel/data && chmod 0700 /data-skel/data && chown 10001:10001 /data-skel/data\n", ""
        ),
        "data_skel_builder",
    ),
    "builder apt-get": (builder_extra("RUN apt-get install x"), "builder_fetch"),
    "builder apk": (builder_extra("RUN apk add x"), "builder_fetch"),
    "builder pip": (builder_extra("RUN pip install x"), "builder_fetch"),
    "builder uv pip": (builder_extra("RUN uv pip install x"), "builder_fetch"),
    "builder curl": (builder_extra("RUN curl -O x"), "builder_fetch"),
    "builder wget": (builder_extra("RUN wget x"), "builder_fetch"),
    "builder git": (builder_extra("RUN git clone x"), "builder_fetch"),
    "builder chained": (builder_extra("RUN true && pip install x"), "builder_fetch"),
    "uv sync without --frozen": (
        GOOD_DOCKERFILE.replace("uv sync --frozen --no-dev --no-editable", "uv sync --no-dev"),
        "builder_fetch",
    ),
    "uv sync extra flag": (
        GOOD_DOCKERFILE.replace("--no-editable", "--no-editable --index-url x"),
        "builder_fetch",
    ),
    "uv python install 3.13": (GOOD_DOCKERFILE.replace("install 3.14.10", "install 3.13"), "builder_fetch"),
    "uv run": (builder_extra("RUN uv run x"), "builder_fetch"),
    "uv in env prefix": (builder_extra("RUN X=1 uv tool install y"), "builder_fetch"),
    "continuation cu+rl": (builder_extra("RUN cu\\\nrl -O x"), "builder_fetch"),
    "continuation with comment": (builder_extra("RUN true && \\\n# note\n  wget x"), "builder_fetch"),
    "backtick escape": ("# escape=`\n" + builder_extra("RUN cu`\nrl -O x"), "builder_fetch"),
}


@pytest.mark.parametrize("label", list(U6_BAD))
def test_dockerfile_bad_variant_gives_exactly_its_rule(tmp_path, label):
    text, rule = U6_BAD[label]
    assert text != GOOD_DOCKERFILE
    assert df(tmp_path, text) == (1, f"dockerfile: invariant {rule}\n", "")


def test_dockerfile_violations_function_and_two_rules(tmp_path):
    assert pol.dockerfile_violations(GOOD_DOCKERFILE) == []
    text = "# syntax=x\n" + builder_extra("ADD a b")
    assert pol.dockerfile_violations(text) == ["invariant add", "invariant syntax"]
    assert df(tmp_path, text)[1] == "dockerfile: invariant add\ndockerfile: invariant syntax\n"


def test_dockerfile_without_from_is_red(tmp_path):
    rc, out, _ = df(tmp_path, 'CMD ["x"]\n')
    assert rc == 1
    assert "invariant from_pinned" in out


# ----------------------------------------------------------------------------------------- U7: dockerignore


def di(tmp_path, text):
    path = tmp_path / ".dockerignore"
    path.write_bytes(text.encode("utf-8"))
    return run("dockerignore", path)


def test_dockerignore_exact_extra_missing_crlf(tmp_path):
    assert di(tmp_path, DOCKERIGNORE) == (0, "dockerignore policy: OK\n", "")
    assert di(tmp_path, DOCKERIGNORE + "!secret\n")[:2] == (1, "dockerignore: content: differs\n")
    assert di(tmp_path, DOCKERIGNORE.replace("**/*.pem\n", ""))[:2] == (1, "dockerignore: content: differs\n")
    assert di(tmp_path, DOCKERIGNORE.replace("\n", "\r\n")) == (0, "dockerignore policy: OK\n", "")


def test_dockerignore_other_deviations(tmp_path):
    assert di(tmp_path, DOCKERIGNORE.rstrip("\n"))[0] == 1  # no final newline
    assert di(tmp_path, DOCKERIGNORE.replace("**/*.pem", "**/*.pem "))[0] == 1  # trailing blank
    assert di(tmp_path, "\n" + DOCKERIGNORE)[0] == 1
    assert di(tmp_path, "")[0] == 1
    assert di(tmp_path, DOCKERIGNORE.replace("\n", "\r"))[0] == 1  # lone CR is not a line end
    rc, out, _ = run("dockerignore", tmp_path / "nope")
    assert (rc, out) == (2, "dockerignore policy: input unreadable\n")


def test_expected_dockerignore_constant():
    assert pol.EXPECTED_DOCKERIGNORE == DOCKERIGNORE


# -------------------------------------------------------------------- container and image: logic (in-process)


def call_main(capsys, *args):
    rc = pol.main([*map(str, args)])
    out = capsys.readouterr().out
    return rc, out


RECORDED = {
    name: json.loads((FIX / f"{name}.json").read_text(encoding="utf-8")) for name in ("container", "image", "reference")
}


def recorded_copy(name):
    return copy.deepcopy(RECORDED[name])


def test_u1_recorded_container_fixture_is_ok(tmp_path):
    c = write_json(tmp_path, RECORDED["container"], "c.json")
    r = write_json(tmp_path, RECORDED["reference"], "r.json")
    assert run("container", c, r) == (0, "container policy: OK\n", "")


def test_u1_recorded_image_fixture_is_ok(tmp_path):
    i = write_json(tmp_path, RECORDED["image"], "i.json")
    assert run("image", i) == (0, "image policy: OK\n", "")


def test_u1_recorded_constants_are_the_projection_of_the_fixtures():
    # null and absent are the same "unset" (`drop_unset`), so the models need not pin the runner's null keys.
    assert pol.drop_unset(pol.EXPECTED_CONTAINER) == pol.drop_unset(pol.project("container", RECORDED["container"]))
    assert pol.drop_unset(pol.EXPECTED_IMAGE) == pol.drop_unset(pol.project("image", RECORDED["image"]))


def test_u1_every_ignored_entry_has_a_one_line_reason():
    assert pol.IGNORED
    for path, reason in pol.IGNORED.items():
        assert path.startswith(("Config.", "HostConfig.")), path
        assert isinstance(reason, str)
        assert reason.strip()
        assert "\n" not in reason


def test_u1_record_of_the_fixtures_reproduces_the_constants(tmp_path):
    for kind, expected in (("container", pol.EXPECTED_CONTAINER), ("image", pol.EXPECTED_IMAGE)):
        path = write_json(tmp_path, RECORDED[kind], f"{kind}.json")
        rc, out, _err = run("record", kind, path)
        assert rc == 0
        assert pol.drop_unset(json.loads(out)) == pol.drop_unset(expected)


def test_a1_recorded_models_and_fixtures_satisfy_every_invariant():
    assert pol.invariant_violations("container", pol.EXPECTED_CONTAINER) == UNPINNED_INVARIANTS
    assert pol.invariant_violations("image", pol.EXPECTED_IMAGE) == []
    assert pol.invariant_violations("container", RECORDED["container"]) == []
    assert pol.invariant_violations("image", RECORDED["image"]) == []


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("Volumes", {"/app": {}}),
        ("Entrypoint", ["sh"]),
        ("OnBuild", ["RUN true"]),
        ("Labels", {"x": "y"}),
        ("Healthcheck", {"Test": ["CMD", "true"]}),
        ("ExposedPorts", {"80/tcp": {}}),
    ],
)
def test_runner_shape_null_keys_give_unexpected(tmp_path, key, value):
    # Docker 28 (the runner) lists unset keys as null, Docker 29 omits them: null is "unset" like absent, so setting
    # one is `unexpected` whichever daemon wrote the document.
    doc = recorded_copy("image")
    doc["Config"][key] = value
    rc, out, _err = run("image", write_json(tmp_path, doc, "i.json"))
    assert rc == 1
    assert f"image: Config.{key}: unexpected" in lines(out)
    assert f"image: Config.{key}: differs" not in lines(out)


def strip_nulls(node):
    if isinstance(node, dict):
        return {k: strip_nulls(v) for k, v in node.items() if v is not None}
    return node


def test_docker_29_shape_of_the_recorded_fixtures_is_ok(tmp_path):
    # The same documents with every null key left out (what Docker 29 writes) give the same verdict, in all
    # four combinations of container/reference shape.
    for strip_c in (False, True):
        for strip_r in (False, True):
            c = recorded_copy("container")
            r = recorded_copy("reference")
            c = strip_nulls(c) if strip_c else c
            r = strip_nulls(r) if strip_r else r
            rc = run("container", write_json(tmp_path, c, "c.json"), write_json(tmp_path, r, "r.json"))
            assert rc == (0, "container policy: OK\n", ""), (strip_c, strip_r)
    stripped = write_json(tmp_path, strip_nulls(recorded_copy("image")), "i.json")
    assert run("image", stripped) == (0, "image policy: OK\n", "")


# ------------------------------------------------------------------------- null is absent (both modes, both sides)

DATA = {"Config": {"User": "u"}}  # keys must be in IMAGE_CONFIG_FIELDS (`project` drops the rest)


def dkey(value, key="StopSignal"):
    doc = copy.deepcopy(DATA)
    if value is not pol._MISSING:
        doc["Config"][key] = value
    return doc


MISSING = pol._MISSING


def test_drop_unset_rule():
    got = pol.drop_unset({"a": None, "b": {"c": None, "d": 1}, "e": [], "f": {"g": None}, "h": [{"i": None, "j": 2}]})
    assert got == {"b": {"d": 1}, "e": [], "f": {}, "h": [{"j": 2}]}


@pytest.mark.parametrize("model", [MISSING, None])
@pytest.mark.parametrize("actual", [MISSING, None])
def test_unset_equals_unset_in_image_mode(model, actual):
    # model/input: absent or null on either side -> no line (all four combinations)
    expected = dkey(model)
    got = [v for v in pol.image_violations(dkey(actual), expected) if not v.startswith("invariant")]
    assert got == []


@pytest.mark.parametrize("model", [MISSING, None])
def test_model_unset_input_set_is_unexpected_in_image_mode(model):
    assert [x for x in pol.image_violations(dkey("v"), dkey(model)) if not x.startswith("invariant")] == [
        "Config.StopSignal: unexpected"
    ]


@pytest.mark.parametrize("actual", [MISSING, None])
def test_model_set_input_unset_is_missing_in_image_mode(actual):
    got = [x for x in pol.image_violations(dkey(actual), dkey("v")) if not x.startswith("invariant")]
    assert got == ["Config.StopSignal: missing"]


def test_nested_dicts_follow_the_same_rule_in_image_mode():
    model = {"Config": {"Labels": {"x": "1", "y": None}}}
    for actual in ({"x": "1"}, {"x": "1", "y": None}):
        assert not [v for v in pol.image_violations({"Config": {"Labels": actual}}, model) if v[0] != "i"]
    got = pol.image_violations({"Config": {"Labels": {"x": "1", "y": "5"}}}, model)
    assert "Config.Labels.y: unexpected" in got
    got = pol.image_violations({"Config": {"Labels": {"y": None}}}, {"Config": {"Labels": {"x": "1"}}})
    assert "Config.Labels.x: missing" in got


def test_null_and_empty_list_stay_different_in_image_mode():
    model = {"Config": {"Cmd": []}}
    got = [v for v in pol.image_violations({"Config": {"Cmd": None}}, model) if not v.startswith("invariant")]
    assert got == ["Config.Cmd: missing"]
    got = [v for v in pol.image_violations({"Config": {}}, model) if not v.startswith("invariant")]
    assert got == ["Config.Cmd: missing"]
    model = {"Config": {"Cmd": None}}
    got = [v for v in pol.image_violations({"Config": {"Cmd": []}}, model) if not v.startswith("invariant")]
    assert got == ["Config.Cmd: unexpected"]


def cont(host=None, conf=None):
    doc = copy.deepcopy(CONTAINER)
    for key, value in (host or {}).items():
        if value is MISSING:
            doc["HostConfig"].pop(key, None)
        else:
            doc["HostConfig"][key] = value
    for key, value in (conf or {}).items():
        if value is MISSING:
            doc["Config"].pop(key, None)
        else:
            doc["Config"][key] = value
    return doc


def policy_lines(doc, ref, model=None, ignored=None):
    model = pol.project("container", CONTAINER) if model is None else model
    return [v for v in pol.container_violations(doc, ref, model, ignored or {}) if not v.startswith("invariant")]


@pytest.mark.parametrize("model", [MISSING, None])
@pytest.mark.parametrize("actual", [MISSING, None])
def test_unset_equals_unset_for_the_model_in_container_mode(model, actual):
    expected = pol.project("container", cont({"CapAdd": model}))
    if model is MISSING:
        expected["HostConfig"].pop("CapAdd", None)
    assert policy_lines(cont({"CapAdd": actual}), CONTAINER, expected) == []


@pytest.mark.parametrize("model", [MISSING, None])
def test_model_unset_input_set_is_unexpected_in_container_mode(model):
    expected = pol.project("container", cont({"CapAdd": None}))
    if model is MISSING:
        expected["HostConfig"].pop("CapAdd")
    assert policy_lines(cont({"CapAdd": ["NET_ADMIN"]}), CONTAINER, expected) == ["HostConfig.CapAdd: unexpected"]


@pytest.mark.parametrize("actual", [MISSING, None])
def test_model_set_input_unset_is_missing_in_container_mode(actual):
    assert policy_lines(cont({"CapDrop": actual}), CONTAINER) == ["HostConfig.CapDrop: missing"]


@pytest.mark.parametrize("reference", [MISSING, None])
@pytest.mark.parametrize("actual", [MISSING, None])
def test_unset_equals_unset_for_the_reference(reference, actual):
    ref = cont({"Runtime": reference}, {"Tty": reference})
    assert policy_lines(cont({"Runtime": actual}, {"Tty": actual}), ref) == []


@pytest.mark.parametrize("reference", [MISSING, None])
def test_reference_unset_input_set_is_unexpected(reference):
    ref = cont({"Runtime": reference}, {"Tty": reference})
    got = policy_lines(cont({"Runtime": "x"}, {"Tty": True}), ref)
    assert got == ["Config.Tty: unexpected", "HostConfig.Runtime: unexpected"]


@pytest.mark.parametrize("actual", [MISSING, None])
def test_reference_set_input_unset_is_missing(actual):
    got = policy_lines(cont({"Runtime": actual}, {"Tty": actual}), cont({"Runtime": "x"}, {"Tty": True}))
    assert got == ["Config.Tty: missing", "HostConfig.Runtime: missing"]


def test_nested_null_in_the_reference_comparison():
    ref = cont({"LogConfigX": {"a": None, "b": 1}})
    assert policy_lines(cont({"LogConfigX": {"b": 1}}), ref) == []
    assert policy_lines(cont({"LogConfigX": {"a": 2, "b": 1}}), ref) == ["HostConfig.LogConfigX.a: unexpected"]


def test_null_and_empty_list_stay_different_for_the_reference_unless_ignored():
    ref = cont({"Dns": []})
    sub = cont({"Dns": None})
    assert policy_lines(sub, ref) == ["HostConfig.Dns: missing"]
    assert policy_lines(cont({"Dns": []}), cont({"Dns": None})) == ["HostConfig.Dns: unexpected"]
    assert policy_lines(sub, ref, ignored={"HostConfig.Dns": "null vs []"}) == []


# invariants that read a key the daemon may list as null or leave out: green for both, red for a set value
NULLABLE = [
    ("container", "cap_add", "HostConfig.CapAdd", ["NET_ADMIN"]),
    ("container", "devices", "HostConfig.Devices", [{"PathOnHost": "/dev/null"}]),
    ("container", "ports", "HostConfig.PortBindings", {"8080/tcp": [{"HostPort": "8080"}]}),
    ("container", "binds", "HostConfig.Binds", ["/etc:/data"]),
    ("container", "mounts", "HostConfig.Mounts", [{"Type": "bind", "Source": "/etc", "Target": "/data"}]),
    ("container", "healthcheck", "Config.Healthcheck", {"Test": ["CMD", "true"]}),
    ("container", "entrypoint", "Config.Entrypoint", ["sh"]),
    ("image", "healthcheck", "Config.Healthcheck", {"Test": ["CMD", "true"]}),
    ("image", "entrypoint", "Config.Entrypoint", ["sh"]),
    ("image", "image_volumes", "Config.Volumes", {"/app": {}}),
    ("image", "image_ports", "Config.ExposedPorts", {"80/tcp": {}}),
]


@pytest.mark.parametrize(("kind", "name", "path", "value"), NULLABLE)
def test_nullable_invariant_keys_absent_null_and_set(kind, name, path, value):
    for shape in ("absent", "null"):
        doc = fixture_for(kind)
        parent = doc
        *head, leaf = path.split(".")
        for part in head:
            parent = parent[part]
        if shape == "absent":
            parent.pop(leaf, None)
        else:
            parent[leaf] = None
        assert f"invariant {name}" not in pol.invariant_violations(kind, doc), (shape, path)
    doc = fixture_for(kind)
    set_path(doc, path, value)
    assert pol.invariant_violations(kind, doc) == [f"invariant {name}"]


@pytest.mark.parametrize(("kind", "name", "path", "value"), FLIPS)
def test_a1_null_control_flipped_recorded_fixture_names_the_invariant(tmp_path, kind, name, path, value):
    doc = recorded_copy(kind)
    set_path(doc, path, value)
    subject = write_json(tmp_path, doc, "subject.json")
    ref = write_json(tmp_path, RECORDED["reference"], "r.json")
    rc, out, _err = run(*(["container", subject, ref] if kind == "container" else ["image", subject]))
    assert rc == 1
    assert f"{kind}: invariant {name}" in lines(out)


@pytest.fixture
def recorded(monkeypatch):
    monkeypatch.setattr(pol, "EXPECTED_CONTAINER", pol.project("container", CONTAINER))
    monkeypatch.setattr(pol, "EXPECTED_IMAGE", pol.project("image", IMAGE))
    monkeypatch.setattr(pol, "IGNORED", {"Config.Hostname": "random per container", "Config.Labels": "compose temp"})


def ref_doc():
    ref = copy.deepcopy(CONTAINER)
    ref["Config"]["Hostname"] = "ffffffffffff"
    ref["Config"]["Labels"] = {"moss-check": "ref"}
    return ref


def test_container_ok_with_ignored_differences(tmp_path, capsys, recorded):
    c = write_json(tmp_path, CONTAINER, "c.json")
    r = write_json(tmp_path, ref_doc(), "r.json")
    assert call_main(capsys, "container", c, r) == (0, "container policy: OK\n")


def test_u8_reference_masked_paths_differ(tmp_path, capsys, recorded):
    ref = ref_doc()
    ref["HostConfig"]["MaskedPaths"] = ["/proc/kcore"]
    c = write_json(tmp_path, CONTAINER, "c.json")
    r = write_json(tmp_path, ref, "r.json")
    assert call_main(capsys, "container", c, r) == (1, "container: HostConfig.MaskedPaths: differs\n")


def test_container_reference_missing_and_extra_keys(tmp_path, capsys, recorded):
    ref = ref_doc()
    del ref["HostConfig"]["Runtime"]
    ref["Config"]["Tty"] = True
    sub = copy.deepcopy(CONTAINER)
    sub["HostConfig"]["FutureKey"] = {"a": 1}
    c = write_json(tmp_path, sub, "c.json")
    r = write_json(tmp_path, ref, "r.json")
    rc, out = call_main(capsys, "container", c, r)
    assert rc == 1
    assert lines(out) == [
        "container: Config.Tty: differs",
        "container: HostConfig.FutureKey: unexpected",
        "container: HostConfig.Runtime: unexpected",
    ]


def test_container_privileged_like_l3(tmp_path, capsys, recorded):
    sub = copy.deepcopy(CONTAINER)
    sub["HostConfig"]["Privileged"] = True
    sub["HostConfig"]["MaskedPaths"] = []
    sub["HostConfig"]["ReadonlyPaths"] = []
    c = write_json(tmp_path, sub, "c.json")
    r = write_json(tmp_path, ref_doc(), "r.json")
    rc, out = call_main(capsys, "container", c, r)
    assert rc == 1
    assert lines(out) == [
        "container: HostConfig.MaskedPaths: differs",
        "container: HostConfig.Privileged: differs",
        "container: HostConfig.ReadonlyPaths: differs",
        "container: invariant privileged",
    ]


def test_container_listed_field_missing_and_env_value(tmp_path, capsys, recorded):
    sub = copy.deepcopy(CONTAINER)
    del sub["HostConfig"]["Tmpfs"]
    sub["Config"]["Env"][1] = "PATH=/data-canary:/usr/bin"
    c = write_json(tmp_path, sub, "c.json")
    r = write_json(tmp_path, ref_doc(), "r.json")
    rc, out = call_main(capsys, "container", c, r)
    assert rc == 1
    assert lines(out) == ["container: Config.Env: differs", "container: HostConfig.Tmpfs: missing"]
    assert "canary" not in out


def test_container_pinned_field_is_not_taken_from_reference(tmp_path, capsys, recorded):
    # The reference is a plain container: its CapDrop is empty. A subject that matches the reference on a pinned
    # field must still differ from the recorded model.
    sub = copy.deepcopy(CONTAINER)
    sub["HostConfig"]["CapDrop"] = None
    ref = ref_doc()
    ref["HostConfig"]["CapDrop"] = None
    c = write_json(tmp_path, sub, "c.json")
    r = write_json(tmp_path, ref, "r.json")
    rc, out = call_main(capsys, "container", c, r)
    assert rc == 1
    assert lines(out) == ["container: HostConfig.CapDrop: missing", "container: invariant cap_drop"]


def test_container_wrong_shape_is_unreadable(tmp_path, capsys, recorded):
    c = write_json(tmp_path, {"Config": {}}, "c.json")
    r = write_json(tmp_path, ref_doc(), "r.json")
    assert call_main(capsys, "container", c, r) == (2, "container policy: input unreadable\n")
    c = write_json(tmp_path, CONTAINER, "c2.json")
    assert call_main(capsys, "container", c) == (2, "container policy: input unreadable\n")
    r2 = write_json(tmp_path, [CONTAINER], "r2.json")
    assert call_main(capsys, "container", c, r2) == (2, "container policy: input unreadable\n")


def test_image_ok_and_deviations(tmp_path, capsys, recorded):
    i = write_json(tmp_path, IMAGE, "i.json")
    assert call_main(capsys, "image", i) == (0, "image policy: OK\n")
    bad = copy.deepcopy(IMAGE)
    bad["Config"]["Env"][0] = "PATH=/data:/usr/bin"
    bad["Config"]["Volumes"] = {"/app": {}}
    path = write_json(tmp_path, bad, "bad.json")
    rc, out = call_main(capsys, "image", path)
    assert rc == 1
    assert lines(out) == [
        "image: Config.Env: differs",
        "image: Config.Volumes: unexpected",
        "image: invariant image_volumes",
    ]
    assert "/data" not in out


# ------------------------------------------------------------------------------------------------- record


def test_record_prints_listed_fields_with_values(tmp_path):
    rc, out, err = run("record", "compose", FIX / "compose.json")
    assert (rc, err) == (0, "")
    assert json.loads(out) == COMPOSE
    rc, out, _ = run("record", "container", HAND / "container.json")
    rec = json.loads(out)
    assert rc == 0
    assert rec["Config"]["Env"] == CONTAINER["Config"]["Env"]
    assert rec["HostConfig"]["SecurityOpt"] == ["no-new-privileges:true"]
    assert "Hostname" not in rec["Config"]
    assert "Id" not in rec
    assert "MaskedPaths" not in rec["HostConfig"]
    assert rec["Mounts"] == CONTAINER["Mounts"]
    rc, out, _ = run("record", "image", HAND / "image.json")
    rec = json.loads(out)
    assert rc == 0
    assert rec["Config"]["User"] == "10001:10001"
    assert "Hostname" not in rec["Config"]
    assert "Id" not in rec


def test_recorded_projection_reproduces_itself(tmp_path):
    rc, out, _ = run("record", "container", HAND / "container.json")
    assert rc == 0
    assert pol.diff(json.loads(out), pol.project("container", CONTAINER)) == []


# ------------------------------------------------------------------------------------------------ C3 / C4


def collect(cwd):
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        capture_output=True,
        check=False,
        cwd=cwd,
        text=True,
    )
    return proc.stdout


def test_c3_addopts_ignores_live():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert 'addopts = "--ignore=tests/live"' in text
    assert (ROOT / "tests" / "live").is_dir()
    assert "tests/live/" not in collect(ROOT)


def test_c3_null_control_live_test_is_collected_without_addopts(tmp_path):
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    (tmp_path / "tests" / "live").mkdir(parents=True)
    (tmp_path / "tests" / "test_a.py").write_text("def test_a():\n    pass\n", encoding="utf-8")
    (tmp_path / "tests" / "live" / "test_l.py").write_text("def test_l():\n    pass\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(text, encoding="utf-8")
    with_opts = collect(tmp_path)
    assert "tests/test_a.py" in with_opts
    assert "tests/live/" not in with_opts
    (tmp_path / "pyproject.toml").write_text(text.replace('addopts = "--ignore=tests/live"\n', ""), encoding="utf-8")
    assert "tests/live/test_l.py" in collect(tmp_path)


def test_c4_policy_parses_as_python_3_12():
    ast.parse(POLICY.read_text(encoding="utf-8"), feature_version=(3, 12))


def test_c4_null_control_really_fails_under_3_12():
    # PEP 758 (unparenthesised multi-exception `except`) is 3.14-only syntax; the runner's system Python is 3.12.
    line = "try:\n    pass\nexcept ValueError, TypeError:\n    pass\n"
    with pytest.raises(SyntaxError):
        ast.parse(line, feature_version=(3, 12))
    ast.parse(line)  # it is valid for this interpreter, so the failure above is the feature_version gate


def test_c4_policy_is_stdlib_only():
    tree = ast.parse(POLICY.read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    assert roots <= set(sys.stdlib_module_names)
