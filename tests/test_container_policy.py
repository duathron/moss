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
import re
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

REAL_DOCKERFILE = (ROOT / "Dockerfile").read_text(encoding="utf-8")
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

# The one other text (V1-0): the package's word files, one folder. The new line stands before the exclusions, so they
# still win.
DOCKERIGNORE_WORDS = (
    "*\n"
    "!pyproject.toml\n"
    "!uv.lock\n"
    "!README.md\n"
    "!src/moss/**/*.py\n"
    "!src/moss/wordlists/*.txt\n"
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
    # F6: values that differ only late or in the middle, so a prefix/slice compare in the invariant dies
    ("container", "user", "Config.User", "10001:0"),
    ("container", "user", "Config.User", "10001:100010"),
    ("container", "network", "HostConfig.NetworkMode", "moss_default_x"),
    ("container", "network", "HostConfig.NetworkMode", "Moss_default"),
    ("container", "mounts", "Mounts", [{"Type": "volume", "Name": "moss_moss-data", "Destination": "/data/../etc"}]),
    ("container", "mounts", "Mounts", [{"Type": "volume", "Name": "moss_moss-data", "Destination": "/data2"}]),
    ("container", "mounts", "Mounts", [{"Type": "volumex", "Name": "moss_moss-data", "Destination": "/data"}]),
    ("container", "mounts", "HostConfig.Mounts", [{"Type": "volumex", "Target": "/data"}]),
    ("container", "mounts", "HostConfig.Mounts", [{"Type": "volume", "Target": "/data2"}]),
    ("container", "mounts", "HostConfig.Mounts", [{"Type": "volume", "Target": "/data/../etc"}]),
    ("container", "limits", "HostConfig.PidsLimit", True),
    ("container", "cgroupns", "HostConfig.CgroupnsMode", "HOST"),
    ("container", "cgroupns", "HostConfig.CgroupnsMode", " host"),
    *[
        ("container", "namespaces", f"HostConfig.{key}", value)
        for key in ("PidMode", "IpcMode", "UTSMode", "UsernsMode")
        for value in (" host", "HOST", "host ", "Container:abc", "x container:abc")
    ],
    ("image", "user", "Config.User", "10001:0"),
    ("image", "user", "Config.User", "10001:100010"),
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


def test_limits_reject_bool_in_every_slot():
    # `_is_int(True)` must be False: True == 1, so a bool pair satisfies `swap == memory` and `> 0`
    doc = fixture_for("container")
    doc["HostConfig"]["Memory"] = True
    doc["HostConfig"]["MemorySwap"] = True
    assert pol.invariant_violations("container", doc) == ["invariant limits"]


def test_is_int_and_empty_contracts():
    MISSING = pol._MISSING
    assert pol._is_int(1) is True
    assert pol._is_int(0) is True
    assert [pol._is_int(v) for v in (True, False, 1.0, "1", None)] == [False] * 5
    for value in (MISSING, None, [], {}, ""):
        assert pol._empty(value) is True, value
    for value in (0, False, 0.0, "x", " ", [0], [[]], {"a": 1}, b""):
        assert pol._empty(value) is False, value


def test_empty_invariants_reject_non_str_scalars_that_look_falsy():
    # `_empty` must not be `not value`: 0 and False are values, not "unset"
    for path, name in (("Config.Entrypoint", "entrypoint"), ("Config.Healthcheck", "healthcheck")):
        for value in (0, False):
            doc = fixture_for("container")
            set_path(doc, path, value)
            assert pol.invariant_violations("container", doc) == [f"invariant {name}"], (path, value)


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
    (root / "Dockerfile").write_text(REAL_DOCKERFILE, encoding="utf-8")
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
    "X.DOCKERIGNORE",
    "x.DockerIgnore",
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
# `dockerfile` mode is an exact compare with ALLOWED_DOCKERFILES (full texts). No parser, so nothing to bypass: every
# byte of difference (BOM, CRLF, a trailing blank, one digest character, a heredoc, a directive) is `differs`.

MUTANT_DIR = FIX / "dockerfile-mutants"  # the adversarial gate's three bypasses of the old line parser
REAL_BYTES = REAL_DOCKERFILE.encode("utf-8")


def df_bytes(tmp_path, raw):
    path = tmp_path / "Dockerfile"
    path.write_bytes(raw)
    return run("dockerfile", path)


def test_the_repo_dockerfile_is_ok(tmp_path):
    assert df_bytes(tmp_path, REAL_BYTES) == (0, "dockerfile policy: OK\n", "")


def test_the_repo_dockerfile_equals_an_allowed_text_byte_for_byte_and_entries_are_unique():
    # Holds in every step of the update procedure (one entry, two entries, one entry again): no count, no index.
    assert isinstance(pol.ALLOWED_DOCKERFILES, tuple)
    assert all(isinstance(t, str) for t in pol.ALLOWED_DOCKERFILES)
    assert REAL_BYTES in [t.encode("utf-8") for t in pol.ALLOWED_DOCKERFILES]
    assert len(set(pol.ALLOWED_DOCKERFILES)) == len(pol.ALLOWED_DOCKERFILES)


def test_update_procedure_steps_each_stay_ok(monkeypatch):
    old = REAL_DOCKERFILE
    new = REAL_DOCKERFILE.replace("WORKDIR /app\n", "WORKDIR /app\n# new\n", 1)
    assert new != old
    old_b, new_b = old.encode("utf-8"), new.encode("utf-8")
    # step 1: the list holds old and new, the repo still has old
    monkeypatch.setattr(pol, "ALLOWED_DOCKERFILES", (old, new))
    assert pol.dockerfile_violations(old_b) == []
    # step 2: same list, the repo now has new
    assert pol.dockerfile_violations(new_b) == []
    # step 3: the list holds only new
    monkeypatch.setattr(pol, "ALLOWED_DOCKERFILES", (new,))
    assert pol.dockerfile_violations(new_b) == []
    # null control: the old text against the list of step 3 is `differs`
    assert pol.dockerfile_violations(old_b) == ["differs"]


def digest_changed(raw):
    at = raw.index(b"@sha256:") + len(b"@sha256:")
    return raw[:at] + (b"9" if raw[at : at + 1] != b"9" else b"8") + raw[at + 1 :]


def last_line_changed(raw):
    body = raw.rstrip(b"\n")
    head, _, last = body.rpartition(b"\n")
    return head + b"\n" + last + b" --x\n"


DF_MUTANTS = {
    "dA heredoc builder curl": (MUTANT_DIR / "dA").read_bytes(),
    "dB heredoc hides final RUN": (MUTANT_DIR / "dB").read_bytes(),
    "dE_esc late escape directive": (MUTANT_DIR / "dE_esc").read_bytes(),
    "BOM prefix": b"\xef\xbb\xbf" + REAL_BYTES,
    "CRLF": REAL_BYTES.replace(b"\n", b"\r\n"),
    "one digest character": digest_changed(REAL_BYTES),
    "last line changed": last_line_changed(REAL_BYTES),
    "trailing newline added": REAL_BYTES + b"\n",
    "trailing space": REAL_BYTES.replace(b"WORKDIR /app\n", b"WORKDIR /app \n"),
    "no final newline": REAL_BYTES.rstrip(b"\n"),
    "invalid utf-8 byte in a comment": REAL_BYTES.replace(b"# /data is made", b"# \xff/data is made", 1),
    "invalid utf-8 byte appended": REAL_BYTES + b"\xff",
    "NUL byte in a line": REAL_BYTES.replace(b"WORKDIR /app\n", b"WORKDIR /app\x00\n", 1),
    "NUL byte appended": REAL_BYTES + b"\x00",
    "case only: from instead of FROM": REAL_BYTES.replace(b"FROM debian", b"from debian", 1),
    "case only: upper-case hex digit": REAL_BYTES.replace(b"@sha256:8aa5", b"@sha256:8Aa5", 1),
    "empty": b"",
    "syntax directive": b"# syntax=x\n" + REAL_BYTES,
}


@pytest.mark.parametrize("label", list(DF_MUTANTS))
def test_dockerfile_mutant_is_differs_and_nothing_more(tmp_path, label):
    raw = DF_MUTANTS[label]
    assert raw != REAL_BYTES
    assert df_bytes(tmp_path, raw) == (1, "dockerfile: differs\n", "")


def test_dockerfile_oversize_and_missing_are_rc_2(tmp_path):
    assert df_bytes(tmp_path, b"x" * (1024 * 1024 + 1)) == (2, "dockerfile policy: input unreadable\n", "")
    assert run("dockerfile", tmp_path / "nope") == (2, "dockerfile policy: input unreadable\n", "")
    assert run("dockerfile") == (2, "dockerfile policy: input unreadable\n", "")


def test_a_second_allowed_text_is_accepted_and_the_first_still_is(tmp_path, monkeypatch):
    extra = REAL_DOCKERFILE.replace("WORKDIR /app\n", "WORKDIR /app\n# x\n")
    assert extra != REAL_DOCKERFILE
    monkeypatch.setattr(pol, "ALLOWED_DOCKERFILES", (REAL_DOCKERFILE, extra))
    assert pol.dockerfile_violations(REAL_BYTES) == []
    assert pol.dockerfile_violations(extra.encode("utf-8")) == []
    assert pol.dockerfile_violations(extra.encode("utf-8") + b"\n") == ["differs"]


# ---- review aids on every allowed text (they run on PR code: accident guards, not the boundary) -----------------

_SHA = re.compile(r"@sha256:[0-9a-f]{64}")
DATA_COPY = "COPY --from=builder /data-skel/ /"
_DIRECTIVE = re.compile(r"#\s*(syntax|escape|check)\s*=", re.IGNORECASE)


def logical_lines(text):
    """Tiny splitter for TRUSTED texts only: comments and blanks dropped, `\\` continuations joined."""
    out, cur = [], ""
    for line in text.split("\n"):
        if not cur and (not line.strip() or line.lstrip().startswith("#")):
            continue
        if line.endswith("\\"):
            cur += line[:-1]
            continue
        out.append((cur + line).strip())
        cur = ""
    return out


def stages_of(text):
    stages = [[]]  # stages[0] holds whatever precedes the first FROM (ARG, a BOM-glued line): none is allowed
    for line in logical_lines(text):
        if line.split()[0].upper() == "FROM":
            stages.append([])
        stages[-1].append(line)
    return stages


def allowed_problems(text):
    """Names of the review-aid rules a Dockerfile text breaks."""
    bad = set()
    if not text.isascii() or "﻿" in text:
        bad.add("ascii")
    if "<<" in text:
        bad.add("heredoc")
    if _DIRECTIVE.search(text):
        bad.add("directive")
    pre, *stages = stages_of(text)
    if pre:
        bad.add("pre_from")
    aliases = {s[0].split()[-1].lower() for s in stages if " AS " in s[0].upper()}
    for stage in stages:
        for line in stage:
            words = line.split()
            if words[0].upper() == "FROM" and not _SHA.search(next(w for w in words[1:] if not w.startswith("--"))):
                bad.add("from_pin")
            if words[0].upper() == "COPY":
                for w in words[1:]:
                    if w.startswith("--from=") and w[7:].lower() not in aliases and not _SHA.search(w):
                        bad.add("copy_from_pin")
    if len(stages) < 2:
        bad.add("two_stages")
        return bad
    final, builders = stages[-1], stages[:-1]
    if any(ln.split()[0].upper() in ("RUN", "ADD") for ln in final) or re.search(r"--ch(mod|own)", " ".join(final)):
        bad.add("final_stage")
    if sum(ln == DATA_COPY for ln in final) != 1 or sum("data-skel" in ln for ln in final) != 1:
        bad.add("data_skel_copy")
    builder_text = "\n".join(ln for stage in builders for ln in stage)
    if "chmod 0700 /data-skel/data" not in builder_text or "chown 10001:10001 /data-skel/data" not in builder_text:
        bad.add("data_skel_builder")
    return bad


@pytest.mark.parametrize("text", pol.ALLOWED_DOCKERFILES)
def test_every_allowed_dockerfile_passes_the_review_aids(text):
    assert allowed_problems(text) == set()


AID_MUTANTS = {
    "bom": ("ascii", lambda t: "\ufeff" + t),
    "nbsp": ("ascii", lambda t: t.replace("WORKDIR /app", "WORKDIR\u00a0/app")),
    "heredoc": ("heredoc", lambda t: t.replace("WORKDIR /app\n", "RUN <<EOF\nx\nEOF\n", 1)),
    "syntax": ("directive", lambda t: "# syntax=x\n" + t),
    "escape": ("directive", lambda t: t + "# Escape = `\n"),
    "check": ("directive", lambda t: t + "# check=skip=all\n"),
    "unpinned from": ("from_pin", lambda t: _SHA.sub("", t, count=1)),
    "image copy from": ("copy_from_pin", lambda t: t.replace("--from=builder /opt/python", "--from=img:1 /opt/python")),
    "final run": ("final_stage", lambda t: t.replace("USER 10001:10001\n", "RUN true\nUSER 10001:10001\n")),
    "final add": ("final_stage", lambda t: t.replace("USER 10001:10001\n", "ADD a b\nUSER 10001:10001\n")),
    "final chmod": (
        "final_stage",
        lambda t: t.replace("COPY --from=builder /opt/python", "COPY --chmod=4755 --from=builder /opt/python"),
    ),
    "final chown": (
        "final_stage",
        lambda t: t.replace("COPY --from=builder /opt/python", "COPY --chown=0:0 --from=builder /opt/python"),
    ),
    "data copy changed": ("data_skel_copy", lambda t: t.replace("/data-skel/ /\n", "/data-skel /data\n")),
    "data copy duplicated": (
        "data_skel_copy",
        lambda t: t.replace(DATA_COPY + "\n", DATA_COPY + "\n" + DATA_COPY + "\n"),
    ),
    "data copy missing": ("data_skel_copy", lambda t: t.replace(DATA_COPY + "\n", "")),
    "data copy extra mention": (
        "data_skel_copy",
        lambda t: t.replace("COPY --from=builder /app/.venv /app/.venv\n", "COPY --from=builder /data-skel/x /x\n"),
    ),
    "builder mode": ("data_skel_builder", lambda t: t.replace("chmod 0700", "chmod 0755")),
    "builder owner": ("data_skel_builder", lambda t: t.replace("chown 10001:10001", "chown 0:0")),
    "one stage": ("two_stages", lambda t: t[t.index("FROM", 10) :]),
}


@pytest.mark.parametrize("label", list(AID_MUTANTS))
def test_null_control_each_review_aid_catches_its_mutant(label):
    expected, fn = AID_MUTANTS[label]
    text = fn(pol.ALLOWED_DOCKERFILES[0])
    assert text != pol.ALLOWED_DOCKERFILES[0], label
    assert expected in allowed_problems(text), (label, allowed_problems(text))


def test_update_procedure_is_written_down_next_to_the_list():
    source = POLICY.read_text(encoding="utf-8")
    at = source.index("ALLOWED_DOCKERFILES = (")
    comment = source[:at].rsplit("\n\n", 1)[-1]
    for needle in ("adds the new text", "changes `Dockerfile`", "removes the old text", "main"):
        assert needle in comment, needle


# ----------------------------------------------------------------------------------------- U7: dockerignore


def di(tmp_path, text):
    path = tmp_path / ".dockerignore"
    path.write_bytes(text.encode("utf-8"))
    return run("dockerignore", path)


@pytest.mark.parametrize("text", [DOCKERIGNORE, DOCKERIGNORE_WORDS], ids=["today", "words"])
def test_dockerignore_exact_extra_missing_crlf(tmp_path, text):
    assert di(tmp_path, text) == (0, "dockerignore policy: OK\n", "")
    assert di(tmp_path, text + "!secret\n")[:2] == (1, "dockerignore: content: differs\n")
    assert di(tmp_path, text.replace("**/*.pem\n", ""))[:2] == (1, "dockerignore: content: differs\n")
    assert di(tmp_path, text.replace("\n", "\r\n")) == (0, "dockerignore policy: OK\n", "")


@pytest.mark.parametrize("text", [DOCKERIGNORE, DOCKERIGNORE_WORDS], ids=["today", "words"])
def test_dockerignore_other_deviations(tmp_path, text):
    assert di(tmp_path, text.rstrip("\n"))[0] == 1  # no final newline
    assert di(tmp_path, text.replace("**/*.pem", "**/*.pem "))[0] == 1  # trailing blank
    assert di(tmp_path, "\n" + text)[0] == 1
    assert di(tmp_path, "")[0] == 1
    assert di(tmp_path, text.replace("\n", "\r"))[0] == 1  # lone CR is not a line end
    rc, out, _ = run("dockerignore", tmp_path / "nope")
    assert (rc, out) == (2, "dockerignore policy: input unreadable\n")


WORDS_LINE = "!src/moss/wordlists/*.txt\n"
WORDS_MUTANTS = {
    # The last matching line wins: after the exclusions the new line would let a `.env.txt` back in.
    "at the end": DOCKERIGNORE + WORDS_LINE,
    "after one exclusion": DOCKERIGNORE.replace("**/.env*\n", "**/.env*\n" + WORDS_LINE),
    "before the star": WORDS_LINE + DOCKERIGNORE,
    "twice": DOCKERIGNORE_WORDS.replace(WORDS_LINE, WORDS_LINE * 2),
    "instead of the py line": DOCKERIGNORE.replace("!src/moss/**/*.py\n", WORDS_LINE),
    "whole repo": DOCKERIGNORE_WORDS.replace(WORDS_LINE, "!**/*.txt\n"),
    "all of src": DOCKERIGNORE_WORDS.replace(WORDS_LINE, "!src/**/*.txt\n"),
    "any folder of the package": DOCKERIGNORE_WORDS.replace(WORDS_LINE, "!src/moss/**/*.txt\n"),
    "everything in the folder": DOCKERIGNORE_WORDS.replace(WORDS_LINE, "!src/moss/wordlists/**\n"),
    "folders below": DOCKERIGNORE_WORDS.replace(WORDS_LINE, "!src/moss/wordlists/**/*.txt\n"),
    "the folder itself": DOCKERIGNORE_WORDS.replace(WORDS_LINE, "!src/moss/wordlists\n"),
    "other type": DOCKERIGNORE_WORDS.replace(WORDS_LINE, "!src/moss/wordlists/*.json\n"),
    "both texts": DOCKERIGNORE + DOCKERIGNORE_WORDS,
}


@pytest.mark.parametrize("label", list(WORDS_MUTANTS))
def test_dockerignore_words_line_only_in_its_exact_form_and_place(tmp_path, label):
    assert di(tmp_path, WORDS_MUTANTS[label])[:2] == (1, "dockerignore: content: differs\n")


def test_allowed_dockerignores_are_exactly_these_two():
    assert pol.ALLOWED_DOCKERIGNORES == (DOCKERIGNORE, DOCKERIGNORE_WORDS)


def test_the_repo_dockerignore_is_ok():
    assert run("dockerignore", ROOT / ".dockerignore") == (0, "dockerignore policy: OK\n", "")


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
    ref = cont({"XList": []})
    sub = cont({"XList": None})
    assert policy_lines(sub, ref) == ["HostConfig.XList: missing"]
    assert policy_lines(cont({"XList": []}), cont({"XList": None})) == ["HostConfig.XList: unexpected"]
    assert policy_lines(sub, ref, ignored={"HostConfig.XList": "null vs []"}) == []


# ---- F2: nine keys where only EMPTY is unset (null, [] and absent are alike); a value is compared like any other
EMPTY_IS_UNSET_VALUES = {
    "Dns": ["1.1.1.1"],
    "DnsOptions": ["ndots:1"],
    "DnsSearch": ["example.invalid"],
    "Ulimits": [{"Name": "nofile", "Hard": 1, "Soft": 1}],
    "BlkioDeviceReadBps": [{"Path": "/dev/x", "Rate": 1}],
    "BlkioDeviceReadIOps": [{"Path": "/dev/x", "Rate": 1}],
    "BlkioDeviceWriteBps": [{"Path": "/dev/x", "Rate": 1}],
    "BlkioDeviceWriteIOps": [{"Path": "/dev/x", "Rate": 1}],
    "BlkioWeightDevice": [{"Path": "/dev/x", "Weight": 10}],
}


def test_ignored_keeps_only_hostname_and_labels_and_empty_is_unset_lists_the_nine():
    assert set(pol.IGNORED) == {"Config.Hostname", "Config.Labels"}
    assert set(pol.EMPTY_IS_UNSET) == {f"HostConfig.{key}" for key in EMPTY_IS_UNSET_VALUES}
    assert len(pol.EMPTY_IS_UNSET) == 9


@pytest.mark.parametrize("key", list(EMPTY_IS_UNSET_VALUES))
def test_empty_is_unset_null_empty_list_and_absent_are_all_alike(key):
    for reference in ([], None, MISSING):
        for actual in ([], None, MISSING):
            assert policy_lines(cont({key: actual}), cont({key: reference})) == [], (reference, actual)


@pytest.mark.parametrize("key", list(EMPTY_IS_UNSET_VALUES))
def test_empty_is_unset_a_value_where_the_reference_has_none_is_unexpected(key):
    for reference in ([], None, MISSING):
        got = policy_lines(cont({key: EMPTY_IS_UNSET_VALUES[key]}), cont({key: reference}))
        assert got == [f"HostConfig.{key}: unexpected"], reference


@pytest.mark.parametrize("key", list(EMPTY_IS_UNSET_VALUES))
def test_empty_is_unset_none_where_the_reference_has_a_value_is_missing_and_other_value_differs(key):
    ref = cont({key: EMPTY_IS_UNSET_VALUES[key]})
    for actual in ([], None, MISSING):
        assert policy_lines(cont({key: actual}), ref) == [f"HostConfig.{key}: missing"]
    assert policy_lines(cont({key: [*EMPTY_IS_UNSET_VALUES[key], "more"]}), ref) == [f"HostConfig.{key}: differs"]
    assert policy_lines(cont({key: EMPTY_IS_UNSET_VALUES[key]}), ref) == []


@pytest.mark.parametrize("key", list(EMPTY_IS_UNSET_VALUES))
def test_empty_is_unset_on_the_recorded_fixtures_through_the_cli(tmp_path, key):
    # the null control: on 0f937f5 these rows were green-OK (`IGNORED` dropped the key, value and all)
    ref = write_json(tmp_path, RECORDED["reference"], "r.json")
    for empty in ([], None):
        doc = recorded_copy("container")
        doc["HostConfig"][key] = empty
        assert run("container", write_json(tmp_path, doc, "c.json"), ref) == (0, "container policy: OK\n", "")
    doc = recorded_copy("container")
    doc["HostConfig"][key] = EMPTY_IS_UNSET_VALUES[key]
    rc, out, err = run("container", write_json(tmp_path, doc, "c.json"), ref)
    assert (rc, lines(out), err) == (1, [f"container: HostConfig.{key}: unexpected"], "")


def test_empty_is_unset_does_not_make_other_empty_values_unset():
    # `{}` and `""` are values; only `[]` and null count as unset, and only at the listed paths
    assert policy_lines(cont({"Dns": {}}), cont({"Dns": []})) == ["HostConfig.Dns: unexpected"]
    assert policy_lines(cont({"Dns": ""}), cont({"Dns": []})) == ["HostConfig.Dns: unexpected"]
    assert policy_lines(cont({"XList": []}), cont({"XList": MISSING})) == ["HostConfig.XList: unexpected"]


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


# ---------------------------------------------------------------------------------------------- output cap


def many_keys(count):
    doc = copy.deepcopy(COMPOSE)
    for n in range(count):
        doc[f"x{n:04d}"] = 1
    return doc


@pytest.mark.parametrize(("count", "shown", "more"), [(1, 1, 0), (200, 200, 0), (201, 200, 1), (250, 200, 50)])
def test_output_is_capped_at_200_deviation_lines_then_n_more(tmp_path, count, shown, more):
    rc, out, err = run("compose", write_json(tmp_path, many_keys(count)))
    assert (rc, err) == (1, "")
    got = lines(out)
    want = [f"compose: x{n:04d}: unexpected" for n in range(shown)]
    if more:
        want.append(f"compose: \u2026 {more} more")
    assert got == want


# ------------------------------------------------ one candidate list in three files (check.sh, run.sh, live)

CHECK_SH = (ROOT / "scripts" / "container_check.sh").read_text(encoding="utf-8")
RUN_SH = (ROOT / "tests" / "live" / "run.sh").read_text(encoding="utf-8")
LIVE_PY = (ROOT / "tests" / "live" / "test_container_live.py").read_text(encoding="utf-8")


def sh_lists(text):
    """(docker candidates, python candidates, plugin dirs) from a shell file, each a tuple or None."""
    flat = re.sub(r"\\\n\s*", " ", text)
    loops = re.findall(r"for (?:candidate|dir) in ([^;]+); do", flat)
    docker = next((tuple(x.split()) for x in loops if "docker" in x and "cli-plugins" not in x), None)
    python = next((tuple(x.split()) for x in loops if "python3" in x), None)
    plugins = next((tuple(x.split()) for x in loops if "cli-plugins" in x), None)
    return docker, python, plugins


def py_lists(text):
    found = {}
    for node in ast.parse(text).body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in ("DOCKER_CANDIDATES", "PLUGIN_DIRS"):
                found[node.targets[0].id] = ast.literal_eval(node.value)
    return found.get("DOCKER_CANDIDATES"), found.get("PLUGIN_DIRS")


def test_docker_python_and_plugin_candidate_lists_are_identical_in_all_three_files():
    c_docker, c_python, c_plugins = sh_lists(CHECK_SH)
    r_docker, r_python, r_plugins = sh_lists(RUN_SH)
    l_docker, l_plugins = py_lists(LIVE_PY)
    assert c_docker and c_python and c_plugins, "container_check.sh lists not found"
    assert len(c_docker) == 3
    assert len(c_plugins) == 6
    assert c_python == r_python, "python candidates: container_check.sh vs run.sh"
    assert r_docker is None
    assert c_docker == l_docker, "docker candidates: container_check.sh vs test_container_live.py"
    assert c_plugins == l_plugins, "plugin dirs: container_check.sh vs test_container_live.py"


def test_null_control_candidate_list_extraction_sees_a_changed_entry():
    c_docker, c_python, c_plugins = sh_lists(CHECK_SH)
    assert sh_lists(CHECK_SH.replace("/usr/bin/docker ", "/usr/bin/docker2 ", 1))[0] != c_docker
    assert sh_lists(CHECK_SH.replace("/opt/homebrew/bin/python3", "/opt/homebrew/bin/python4"))[1] != c_python
    assert sh_lists(CHECK_SH.replace("/usr/lib/docker/cli-plugins", "/usr/lib/docker/cli-plugins2"))[2] != c_plugins
    assert py_lists(LIVE_PY.replace('"/usr/local/bin/docker", ', ""))[0] != py_lists(LIVE_PY)[0]
    assert py_lists(LIVE_PY.replace('"/usr/lib/docker/cli-plugins",', ""))[1] != py_lists(LIVE_PY)[1]
    assert sh_lists(RUN_SH.replace("/usr/bin/python3", "/usr/bin/python9"))[1] != sh_lists(RUN_SH)[1]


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
