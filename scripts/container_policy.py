"""Container policy checker (part 0h). stdlib only, Python 3.12-compatible syntax.

Run as `python3 -I scripts/container_policy.py <mode> ...`.

Modes: files <dir> | compose <json> | container <json> <ref-json> | image <json> | dockerignore <path> |
dockerfile <path> | record <kind> <json>.

Output: rc 0 `<mode> policy: OK`; rc 1 sorted lines `<mode>: <path>: missing|unexpected|differs` or
`<mode>: invariant <name>` (values are never printed, except by `record`); rc 2 `<mode> policy: input unreadable`
(or `not recorded`). A traceback is never printed.
"""

import json
import os
import re
import stat
import sys
import unicodedata

MAX_BYTES = 1024 * 1024
MAX_DEPTH = 64

# ------------------------------------------------------------------------------------------------ constants

# `docker compose --profile '*' config --format json --no-interpolate --no-env-resolution`, Compose v5.5.0.
EXPECTED_COMPOSE = {
    "name": "moss",
    "networks": {"default": {"name": "moss_default"}},
    "services": {
        "moss": {
            "cap_drop": ["ALL"],
            "command": ["python", "-m", "moss", "--channel", "cli", "--db", "/data/moss.db"],
            "environment": {"TZ": "Europe/Berlin"},
            "image": "moss:local",
            "logging": {"driver": "local", "options": {"max-file": "3", "max-size": "10m"}},
            "mem_limit": "256m",
            "memswap_limit": "256m",
            "networks": {"default": None},
            "pids_limit": 64,
            "pull_policy": "never",
            "read_only": True,
            "security_opt": ["no-new-privileges:true"],
            "tmpfs": ["/tmp:size=16m,mode=1777"],  # noqa: S108
            "user": "10001:10001",
            "volumes": [{"source": "moss-data", "target": "/data", "type": "volume", "volume": {}}],
        }
    },
    "volumes": {"moss-data": {"name": "moss_moss-data"}},
}

EXPECTED_DOCKERIGNORE = (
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

# recorded: CI runner ubuntu-24.04-arm, Docker 28.0.4 / Compose v2.38.2 (run 48057031232)
EXPECTED_CONTAINER = {
    "Config": {
        "Cmd": ["python", "-m", "moss", "--channel", "cli", "--db", "/data/moss.db"],
        "Entrypoint": None,
        "Env": ["TZ=Europe/Berlin", "PATH=/app/.venv/bin:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE=1"],
        "User": "10001:10001",
        "WorkingDir": "/app",
    },
    "HostConfig": {
        "Binds": ["moss_moss-data:/data:rw"],
        "CapAdd": None,
        "CapDrop": ["ALL"],
        "Devices": None,
        "ExtraHosts": [],
        "GroupAdd": None,
        "IpcMode": "private",
        "LogConfig": {"Config": {"max-file": "3", "max-size": "10m"}, "Type": "local"},
        "Memory": 268435456,
        "MemorySwap": 268435456,
        "NetworkMode": "moss_default",
        "PidMode": "",
        "PidsLimit": 64,
        "PortBindings": {},
        "Privileged": False,
        "PublishAllPorts": False,
        "ReadonlyRootfs": True,
        "SecurityOpt": ["no-new-privileges:true"],
        "Tmpfs": {"/tmp": "size=16m,mode=1777"},  # noqa: S108
        "UTSMode": "",
        "UsernsMode": "",
        "VolumesFrom": None,
    },
    "Mounts": [
        {
            "Destination": "/data",
            "Driver": "local",
            "Mode": "rw",
            "Name": "moss_moss-data",
            "Propagation": "",
            "RW": True,
            "Source": "/var/lib/docker/volumes/moss_moss-data/_data",
            "Type": "volume",
        }
    ],
}
EXPECTED_IMAGE = {
    "Config": {
        "Cmd": ["python", "-m", "moss", "--channel", "cli", "--db", "/data/moss.db"],
        "Env": ["PATH=/app/.venv/bin:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE=1"],
        "User": "10001:10001",
        "WorkingDir": "/app",
    }
}
# path -> one-line reason; keys of Config/HostConfig that may differ from the reference container. Null is the same as
# absent everywhere (`drop_unset`), so no entry exists for that; these differ in a real value.
# recorded: CI runner ubuntu-24.04-arm, Docker 28.0.4 / Compose v2.38.2 (run 48057031232)
_NULL_VS_EMPTY = "unset list: null from Compose's API client, [] from the docker CLI; nothing is set either way"
IGNORED = {
    "Config.Hostname": "random per container (the container id prefix)",
    "Config.Labels": "compose labels hold the project path, config hash and image id; the reference has moss-check",
    "HostConfig.BlkioDeviceReadBps": _NULL_VS_EMPTY,
    "HostConfig.BlkioDeviceReadIOps": _NULL_VS_EMPTY,
    "HostConfig.BlkioDeviceWriteBps": _NULL_VS_EMPTY,
    "HostConfig.BlkioDeviceWriteIOps": _NULL_VS_EMPTY,
    "HostConfig.BlkioWeightDevice": _NULL_VS_EMPTY,
    "HostConfig.Dns": _NULL_VS_EMPTY,
    "HostConfig.DnsOptions": _NULL_VS_EMPTY,
    "HostConfig.DnsSearch": _NULL_VS_EMPTY,
    "HostConfig.Ulimits": _NULL_VS_EMPTY,
}

# Fields compared with the recorded model (everything else in Config/HostConfig is compared with the reference).
CONTAINER_HOSTCONFIG_FIELDS = (
    "Privileged",
    "CapAdd",
    "CapDrop",
    "SecurityOpt",
    "ReadonlyRootfs",
    "Binds",
    "Devices",
    "PidMode",
    "IpcMode",
    "UTSMode",
    "UsernsMode",
    "NetworkMode",
    "Memory",
    "MemorySwap",
    "PidsLimit",
    "ExtraHosts",
    "GroupAdd",
    "Tmpfs",
    "PortBindings",
    "PublishAllPorts",
    "LogConfig",
    "Init",
    "VolumesFrom",
    "Mounts",
)
CONTAINER_CONFIG_FIELDS = ("User", "Env", "Cmd", "Entrypoint", "WorkingDir", "Healthcheck")
IMAGE_CONFIG_FIELDS = (
    "User",
    "Env",
    "Cmd",
    "Entrypoint",
    "WorkingDir",
    "Volumes",
    "ExposedPorts",
    "Healthcheck",
    "OnBuild",
    "Shell",
    "StopSignal",
    "Labels",
)

_MISSING = object()


def _get(doc, *keys):
    node = doc
    for key in keys:
        if not isinstance(node, dict) or key not in node:
            return _MISSING
        node = node[key]
    return node


def _empty(value):
    """Absent, null or an empty container/string (a key the daemon leaves out or sets to null)."""
    return value is _MISSING or value is None or (isinstance(value, (list, dict, str)) and len(value) == 0)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


# -------------------------------------------------------------------------------------------- invariants


def _inv_user(doc):
    return _get(doc, "Config", "User") == "10001:10001"


def _inv_privileged(doc):
    return _get(doc, "HostConfig", "Privileged") is False


def _inv_cap_drop(doc):
    return _get(doc, "HostConfig", "CapDrop") == ["ALL"]


def _inv_cap_add(doc):
    return _empty(_get(doc, "HostConfig", "CapAdd"))


def _inv_security_opt(doc):
    return _get(doc, "HostConfig", "SecurityOpt") == ["no-new-privileges:true"]


def _inv_read_only(doc):
    return _get(doc, "HostConfig", "ReadonlyRootfs") is True


# Docker 29 reports the named volume as a bind string `<volume-name>:/data:rw`; a host path never matches (no `/`, `.`
# or `~` in the name). The `mounts` invariant separately requires exactly one named volume at /data.
_NAMED_VOLUME_BIND = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*:/data(:rw)?")


def _inv_binds(doc):
    binds = _get(doc, "HostConfig", "Binds")
    if _empty(binds):
        return True
    return (
        isinstance(binds, list)
        and len(binds) == 1
        and all(isinstance(b, str) and _NAMED_VOLUME_BIND.fullmatch(b) for b in binds)
    )


def _inv_devices(doc):
    return _empty(_get(doc, "HostConfig", "Devices"))


def _inv_ports(doc):
    return _empty(_get(doc, "HostConfig", "PortBindings")) and _get(doc, "HostConfig", "PublishAllPorts") is False


def _inv_network(doc):
    return _get(doc, "HostConfig", "NetworkMode") == "moss_default"


def _inv_namespaces(doc):
    for key in ("PidMode", "IpcMode", "UTSMode", "UsernsMode"):
        value = _get(doc, "HostConfig", key)
        if not isinstance(value, str):
            return False
        if value.strip().lower() == "host" or "container:" in value.lower():
            return False
    return True


def _inv_mounts(doc):
    mounts = _get(doc, "Mounts")
    if not isinstance(mounts, list) or len(mounts) != 1 or not isinstance(mounts[0], dict):
        return False
    mount = mounts[0]
    name = mount.get("Name")
    if mount.get("Type") != "volume" or mount.get("Destination") != "/data" or not isinstance(name, str) or not name:
        return False
    declared = _get(doc, "HostConfig", "Mounts")
    if _empty(declared):
        return True
    return (
        isinstance(declared, list)
        and len(declared) == 1
        and isinstance(declared[0], dict)
        and declared[0].get("Type") == "volume"
        and declared[0].get("Target") == "/data"
    )


def _inv_limits(doc):
    memory = _get(doc, "HostConfig", "Memory")
    swap = _get(doc, "HostConfig", "MemorySwap")
    pids = _get(doc, "HostConfig", "PidsLimit")
    return _is_int(memory) and memory > 0 and swap == memory and _is_int(pids) and pids > 0


def _inv_healthcheck(doc):
    return _empty(_get(doc, "Config", "Healthcheck"))


def _inv_image_volumes(doc):
    return _empty(_get(doc, "Config", "Volumes"))


def _inv_image_ports(doc):
    return _empty(_get(doc, "Config", "ExposedPorts"))


def _inv_entrypoint(doc):
    return _empty(_get(doc, "Config", "Entrypoint"))


def _inv_cgroupns(doc):
    value = _get(doc, "HostConfig", "CgroupnsMode")
    return isinstance(value, str) and value.strip().lower() != "host"


_BOTH = ("container", "image")
_CONTAINER = ("container",)
_IMAGE = ("image",)

# Hand-written intent (Research 07), not derived from any recording: (name, kinds it applies to, check).
INVARIANTS = (
    ("user", _BOTH, _inv_user),
    ("privileged", _CONTAINER, _inv_privileged),
    ("cap_drop", _CONTAINER, _inv_cap_drop),
    ("cap_add", _CONTAINER, _inv_cap_add),
    ("security_opt", _CONTAINER, _inv_security_opt),
    ("read_only", _CONTAINER, _inv_read_only),
    ("binds", _CONTAINER, _inv_binds),
    ("devices", _CONTAINER, _inv_devices),
    ("ports", _CONTAINER, _inv_ports),
    ("network", _CONTAINER, _inv_network),
    ("namespaces", _CONTAINER, _inv_namespaces),
    ("mounts", _CONTAINER, _inv_mounts),
    ("limits", _CONTAINER, _inv_limits),
    ("healthcheck", _BOTH, _inv_healthcheck),
    ("image_volumes", _IMAGE, _inv_image_volumes),
    ("image_ports", _IMAGE, _inv_image_ports),
    ("entrypoint", _BOTH, _inv_entrypoint),
    ("cgroupns", _CONTAINER, _inv_cgroupns),
)
INVARIANT_NAMES = tuple(name for name, _kinds, _check in INVARIANTS)


def invariant_violations(kind, doc):
    if kind not in _BOTH:
        raise ValueError("kind")
    return [f"invariant {name}" for name, kinds, check in INVARIANTS if kind in kinds and not check(doc)]


# ------------------------------------------------------------------------------------------------- diff


def escape(text):
    """Control (Cc), format (Cf) and surrogate (Cs, which cannot be printed) characters become \\uXXXX."""
    return "".join(f"\\u{ord(ch):04x}" if unicodedata.category(ch) in ("Cc", "Cf", "Cs") else ch for ch in str(text))


def _fmt(path):
    return escape(".".join(str(p) for p in path)) if path else "<root>"


def _same(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    return a == b


def _diff(expected, actual, path):
    if isinstance(expected, dict) and isinstance(actual, dict):
        out = []
        for key in sorted(set(expected) | set(actual), key=str):
            sub = (*path, key)
            if key not in actual:
                out.append(f"{_fmt(sub)}: missing")
            elif key not in expected:
                out.append(f"{_fmt(sub)}: unexpected")
            else:
                out.extend(_diff(expected[key], actual[key], sub))
        return out
    return [] if _same(expected, actual) else [f"{_fmt(path)}: differs"]


def diff(expected, actual):
    """Lines `<path>: missing|unexpected|differs`. Lists (and scalars) are compared whole, with types."""
    return _diff(expected, actual, ())


def drop_unset(node):
    """Null means unset, like an absent key (Docker 28 lists unset keys as null, Docker 29 omits them): drop every
    null-valued dict key, recursively. `[]`, `{}` and `""` are values and stay."""
    if isinstance(node, dict):
        return {k: drop_unset(v) for k, v in node.items() if v is not None}
    if isinstance(node, list):
        return [drop_unset(v) for v in node]
    return node


def diff_unset(expected, actual):
    """`diff` of the two documents with null and absent treated alike; the one comparison of image/container mode."""
    return diff(drop_unset(expected), drop_unset(actual))


# ------------------------------------------------------------------------------------------- projections


def project(kind, doc):
    """The listed fields of an inspect/config document, with values (what `record` prints)."""
    if kind == "compose":
        return doc
    if kind == "container":
        host = doc.get("HostConfig")
        conf = doc.get("Config")
        out = {
            "HostConfig": {k: host[k] for k in CONTAINER_HOSTCONFIG_FIELDS if k in host},
            "Config": {k: conf[k] for k in CONTAINER_CONFIG_FIELDS if k in conf},
        }
        if "Mounts" in doc:
            out["Mounts"] = doc["Mounts"]
        return out
    if kind == "image":
        conf = doc.get("Config")
        return {"Config": {k: conf[k] for k in IMAGE_CONFIG_FIELDS if k in conf}}
    raise ValueError("kind")


def _reference_rest(doc):
    host = {k: v for k, v in doc["HostConfig"].items() if k not in CONTAINER_HOSTCONFIG_FIELDS}
    conf = {k: v for k, v in doc["Config"].items() if k not in CONTAINER_CONFIG_FIELDS}
    return {"HostConfig": host, "Config": conf}


def _drop_ignored(rest, ignored):
    for dotted in ignored:
        section, _, key = dotted.partition(".")
        if isinstance(rest.get(section), dict):
            rest[section].pop(key, None)
    return rest


def container_violations(doc, ref, expected, ignored):
    out = diff_unset(expected, project("container", doc))
    out += diff_unset(
        _drop_ignored(_reference_rest(ref), ignored),
        _drop_ignored(_reference_rest(doc), ignored),
    )
    out += invariant_violations("container", doc)
    return out


def image_violations(doc, expected):
    return diff_unset(expected, project("image", doc)) + invariant_violations("image", doc)


# --------------------------------------------------------------------------------------------- files

_REQUIRED_FILES = ("compose.yaml", "Dockerfile", ".dockerignore")
_FORBIDDEN_PREFIX = ("compose", "docker-compose", ".dockerignore", "dockerfile", "containerfile", ".env")
_FORBIDDEN_SUFFIX = (".dockerignore",)
_INCLUDE = re.compile(r"^\s*(include|extends)\s*:", re.MULTILINE)


def files_violations(directory):
    names = os.listdir(directory)
    out = []
    for name in names:
        if name in _REQUIRED_FILES:
            continue
        folded = name.casefold()
        if folded.startswith(_FORBIDDEN_PREFIX) or folded.endswith(_FORBIDDEN_SUFFIX):
            out.append(f"{escape(name)}: unexpected")
    for name in _REQUIRED_FILES:
        path = os.path.join(directory, name)
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            out.append(f"{name}: missing")
            continue
        if not stat.S_ISREG(mode):
            out.append(f"{name}: differs")
        elif name == "compose.yaml":
            with open(path, "rb") as handle:
                raw = handle.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError("too large")
            if _INCLUDE.search(raw.decode("utf-8", errors="replace")):
                out.append(f"{name}: unexpected")
    return out


# ---------------------------------------------------------------------------------------- dockerignore


def dockerignore_violations(text):
    normalised = text.replace("\r\n", "\n")
    return [] if normalised == EXPECTED_DOCKERIGNORE else ["content: differs"]


# ---------------------------------------------------------------------------------------- dockerfile

_PINNED = re.compile(r"@sha256:[0-9a-f]{64}$")
_SYNTAX = re.compile(r"^\s*#\s*syntax\s*=", re.IGNORECASE | re.MULTILINE)
_ESCAPE_DIRECTIVE = re.compile(r"^\s*#\s*escape\s*=\s*(\S)\s*$", re.IGNORECASE)
_FETCH_WORDS = re.compile(r"(?<![\w.-])(apt-get|apt|apk|pip|pip3|curl|wget|git)(?![\w-])")
_UV_WORD = re.compile(r"(?<![\w.-])uv(?![\w.-])")
_UV_ALLOWED = ("uv python install 3.14.10", "uv sync --frozen --no-dev --no-editable")
_FINAL_ALLOWED = ("FROM", "COPY", "ENV", "WORKDIR", "USER", "CMD")


def _logical_lines(text):
    physical = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    escape_char = "\\"
    for line in physical:  # parser directives: only the leading comment lines
        if not line.strip().startswith("#"):
            break
        found = _ESCAPE_DIRECTIVE.match(line)
        if found and found.group(1) in ("\\", "`"):
            escape_char = found.group(1)
    out = []
    current = None
    for line in physical:
        stripped = line.strip()
        if current is not None and (stripped.startswith("#") or not stripped):
            continue  # comment and blank lines inside a continuation are dropped
        if current is None and (stripped.startswith("#") or not stripped):
            continue
        body = line.rstrip()
        if body.endswith(escape_char):
            current = (current or "") + body[: -len(escape_char)]
            continue
        out.append((current or "") + line)
        current = None
    if current is not None:
        out.append(current)
    return out


def _split_instruction(logical):
    parts = logical.strip().split(None, 1)
    return parts[0].upper(), (parts[1] if len(parts) > 1 else "")


def dockerfile_violations(text):
    rules = set()
    if _SYNTAX.search(text):
        rules.add("syntax")
    stages = []  # each: {"alias": str|None, "instr": [(NAME, args)]}
    aliases = set()
    seen_from = False
    for logical in _logical_lines(text):
        name, args = _split_instruction(logical)
        if name == "FROM":
            seen_from = True
            tokens = [t for t in args.split() if not t.startswith("--")]
            alias = None
            if len(tokens) >= 3 and tokens[1].upper() == "AS":
                alias = tokens[2].lower()
            if "$" in args:
                rules.add("from_var")
            elif not tokens or not (_PINNED.search(tokens[0]) or tokens[0].lower() in aliases):
                rules.add("from_pinned")
            stages.append({"alias": alias, "instr": [(name, args)]})
            if alias:
                aliases.add(alias)
            continue
        if not seen_from:
            if name == "ARG":
                rules.add("from_var")
            continue
        stages[-1]["instr"].append((name, args))
    if not stages:
        rules.add("from_pinned")
    for position, stage in enumerate(stages):
        final = position == len(stages) - 1
        for name, args in stage["instr"]:
            if name == "ADD":
                rules.add("add")
            elif name == "COPY":
                _check_copy(args, aliases, rules)
            if final:
                if name == "RUN":
                    rules.add("final_run")
                elif name not in _FINAL_ALLOWED and name != "ADD":
                    rules.add("final_instr")
                elif name == "COPY" and not re.search(r"(^|\s)--from=", args):
                    rules.add("final_instr")
            elif name == "RUN":
                _check_builder_run(args, rules)
    if stages:
        _check_data_skel(stages, rules)
    return sorted(f"invariant {rule}" for rule in rules)


_DATA_COPY = ["--from=builder", "/data-skel/", "/"]
_DATA_BUILDER_RUN = "mkdir -p /data-skel/data && chmod 0700 /data-skel/data && chown 10001:10001 /data-skel/data"


def _check_data_skel(stages, rules):
    # /data must come from one directory copied as `COPY --from=builder /data-skel/ /`. BuildKit in Docker 28 ignores
    # --chmod for a copied directory itself, so no final COPY may carry --chmod/--chown; the builder sets mode+owner.
    final_copies = [args.split() for name, args in stages[-1]["instr"] if name == "COPY"]
    if final_copies.count(_DATA_COPY) != 1 or any(
        t.startswith(("--chmod", "--chown")) for tokens in final_copies for t in tokens
    ):
        rules.add("data_skel_copy")
    builder_runs = [" ".join(args.split()) for stage in stages[:-1] for name, args in stage["instr"] if name == "RUN"]
    if builder_runs.count(_DATA_BUILDER_RUN) != 1:
        rules.add("data_skel_builder")


def _check_copy(args, aliases, rules):
    for token in args.split():
        if token.startswith("--from="):
            source = token[len("--from=") :]
            if not (_PINNED.search(source) or source.lower() in aliases):
                rules.add("copy_from")


def _check_builder_run(args, rules):
    if _FETCH_WORDS.search(args):
        rules.add("builder_fetch")
    for segment in re.split(r"[;&|\n]+", args):
        if _UV_WORD.search(segment) and " ".join(segment.split()) not in _UV_ALLOWED:
            rules.add("builder_fetch")


# ------------------------------------------------------------------------------------------------ input


class Unreadable(Exception):
    pass


def _reject_constant(_name):
    raise ValueError("constant")


def _no_duplicates(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate")
        obj[key] = value
    return obj


def _depth(doc):
    deepest = 0
    stack = [(doc, 1)]
    while stack:
        node, level = stack.pop()
        deepest = max(deepest, level)
        if isinstance(node, dict):
            stack.extend((v, level + 1) for v in node.values() if isinstance(v, (dict, list)))
        elif isinstance(node, list):
            stack.extend((v, level + 1) for v in node if isinstance(v, (dict, list)))
    return deepest


def _read_bytes(path):
    with open(path, "rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise Unreadable
    return raw


def load_json(path):
    """A non-empty JSON object, at most 1 MiB and 64 levels deep; anything else is `Unreadable`."""
    try:
        doc = json.loads(
            _read_bytes(path).decode("utf-8"),
            object_pairs_hook=_no_duplicates,
            parse_constant=_reject_constant,
        )
    except Exception as exc:  # OSError, ValueError (incl. bad UTF-8), RecursionError
        raise Unreadable from exc
    if not isinstance(doc, dict) or not doc or _depth(doc) > MAX_DEPTH:
        raise Unreadable
    return doc


def _need_sections(doc, sections):
    for section in sections:
        if not isinstance(doc.get(section), dict):
            raise Unreadable
    return doc


# ------------------------------------------------------------------------------------------------ main

MODES = ("files", "compose", "container", "image", "dockerignore", "dockerfile", "record")


def _emit(text, stream=None):
    out = stream or sys.stdout
    out.buffer.write(text.encode("utf-8", errors="replace"))
    out.flush()


def _report(mode, violations):
    if not violations:
        _emit(f"{mode} policy: OK\n")
        return 0
    prefix = f"{mode}: "
    _emit("".join(f"{prefix}{line}\n" for line in sorted(set(violations))))
    return 1


def _run(mode, args):
    if mode == "files":
        if len(args) != 1:
            raise Unreadable
        if not os.path.isdir(args[0]):
            raise Unreadable
        return _report(mode, files_violations(args[0]))
    if mode == "compose":
        if len(args) != 1:
            raise Unreadable
        return _report(mode, diff(EXPECTED_COMPOSE, load_json(args[0])))
    if mode == "container":
        if EXPECTED_CONTAINER is None or IGNORED is None:
            _emit("container policy: not recorded\n")
            return 2
        if len(args) != 2:
            raise Unreadable
        doc = _need_sections(load_json(args[0]), ("HostConfig", "Config"))
        ref = _need_sections(load_json(args[1]), ("HostConfig", "Config"))
        return _report(mode, container_violations(doc, ref, EXPECTED_CONTAINER, IGNORED))
    if mode == "image":
        if EXPECTED_IMAGE is None:
            _emit("image policy: not recorded\n")
            return 2
        if len(args) != 1:
            raise Unreadable
        doc = _need_sections(load_json(args[0]), ("Config",))
        return _report(mode, image_violations(doc, EXPECTED_IMAGE))
    if mode == "dockerignore":
        if len(args) != 1:
            raise Unreadable
        return _report(mode, dockerignore_violations(_read_bytes(args[0]).decode("utf-8")))
    if mode == "dockerfile":
        if len(args) != 1:
            raise Unreadable
        return _report(mode, dockerfile_violations(_read_bytes(args[0]).decode("utf-8")))
    if mode == "record":
        if len(args) != 2 or args[0] not in ("compose", "container", "image"):
            raise Unreadable
        sections = {"compose": (), "container": ("HostConfig", "Config"), "image": ("Config",)}[args[0]]
        doc = _need_sections(load_json(args[1]), sections)
        _emit(json.dumps(project(args[0], doc), indent=2, sort_keys=True) + "\n")
        return 0
    raise Unreadable


def main(argv):
    mode = argv[0] if argv else ""
    try:
        return _run(mode, argv[1:])
    except Exception:  # fail closed: never a traceback, whatever went wrong
        label = mode if mode in MODES else ""
        _emit(f"{label} policy: input unreadable\n".lstrip())
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
