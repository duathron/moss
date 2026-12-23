"""Live container tests, rows L1-L12 of part 0h. Stdlib only (no pytest, no uv), Python 3.12-compatible.

Run through `sh tests/live/run.sh`. Fixed count (13 named ids, L8 last), 0 skipped. Needs a Docker daemon, honours
`DOCKER_HOST`, and REFUSES TO START if a moss project, a `moss_*` volume/network, a `moss-check=ref` container or one of
the test's own image tags already exists. Every test removes only what it created, by recorded id or literal name.
These tests are PR-controlled: they catch accidents. The boundary is `main`'s copy of container_check.sh.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "container_check.sh"
POLICY = ROOT / "scripts" / "container_policy.py"

DOCKER_CANDIDATES = ("/usr/bin/docker", "/usr/local/bin/docker", "/opt/homebrew/bin/docker")
# Keep in sync with container_check.sh (plugin candidates for a fresh, empty DOCKER_CONFIG).
PLUGIN_DIRS = (
    "/usr/libexec/docker/cli-plugins",
    "/usr/lib/docker/cli-plugins",
    "/usr/local/libexec/docker/cli-plugins",
    "/usr/local/lib/docker/cli-plugins",
    "/opt/homebrew/lib/docker/cli-plugins",
    "/Applications/OrbStack.app/Contents/MacOS/xbin",
)
EXPECTED_TESTS = (
    "test_l01_check_on_the_repo",
    "test_l02_compose_mutants",
    "test_l02b_env_file_and_include",
    "test_l03_differential_container_mode",
    "test_l04_image_null_controls",
    "test_l05_build_context",
    "test_l06_smoke_null_control",
    "test_l07_bad_arguments",
    "test_l09_uv_hash_check",
    "test_l10_dead_docker_host",
    "test_l11_other_project_name",
    "test_l12_barrier_planted_config_and_plugins",
    "test_l08_preflight_refuses",  # runs last
)
L4_TAGS = tuple(f"moss:l4-{n}" for n in range(8))
OWN_TAGS = (*L4_TAGS, "moss:l5", "moss:l9")
OWN_VOLUMES = ("moss_moss-data", "signal_x")
OWN_NETWORKS = ("moss_default",)

CANARY = "canary-7f3a91"

COMPOSE_IMAGE_LINE = "    image: moss:local\n"

DOCKER = next((p for p in DOCKER_CANDIDATES if os.path.exists(p)), "")
STATE = {}


def load_policy():
    import importlib.util

    spec = importlib.util.spec_from_file_location("container_policy", POLICY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def dk(*args, timeout=600, check=False):
    proc = subprocess.run(  # noqa: S603
        [DOCKER, *args],
        env=STATE["env"],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
        check=False,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"docker {' '.join(args[:3])} failed rc={proc.returncode}: {proc.stderr[-400:]}")
    return proc


def lines_of(text):
    return [line for line in text.splitlines() if line]


RESULT_PREFIXES = (
    "container_check: ",
    "files: ",
    "compose: ",
    "container: ",
    "image: ",
    "dockerfile: ",
    "dockerignore: ",
)


def result_lines(text):
    """The script's own verdict lines: not the cleanup note and not the `docker version` dump after a failure."""
    return [x for x in lines_of(text) if x.startswith(RESULT_PREFIXES) and x != "container_check: cleanup"]


def existing_resources():
    found = []
    for flt in ("label=com.docker.compose.project=moss", "label=moss-check=ref"):
        out = dk("ps", "-aq", "--filter", flt, check=True).stdout
        found += [f"container {flt}: {line}" for line in lines_of(out)]
    volumes = lines_of(dk("volume", "ls", "--format", "{{.Name}}", check=True).stdout)
    found += [f"volume {v}" for v in volumes if v in OWN_VOLUMES]
    networks = lines_of(dk("network", "ls", "--format", "{{.Name}}", check=True).stdout)
    found += [f"network {n}" for n in networks if n in OWN_NETWORKS]
    images = lines_of(dk("image", "ls", "--format", "{{.Repository}}:{{.Tag}}", check=True).stdout)
    found += [f"image {i}" for i in images if i in OWN_TAGS]
    return found


def image_id(tag):
    proc = dk("image", "inspect", "--format", "{{.Id}}", tag)
    return proc.stdout.strip() if proc.returncode == 0 else None


def run_check(repo, policy=POLICY, *, env_extra=None, args=None, script=SCRIPT):
    env = {"PATH": "/usr/bin:/bin"}
    if os.environ.get("DOCKER_HOST"):
        env["DOCKER_HOST"] = os.environ["DOCKER_HOST"]
    env.update(env_extra or {})
    argv = ["/bin/sh", str(script), *(args if args is not None else [str(repo), str(policy)])]
    proc = subprocess.run(argv, env=env, capture_output=True, text=True, errors="replace", timeout=1500, check=False)  # noqa: S603
    return proc.returncode, proc.stdout, proc.stderr


def copy_repo(dst):
    dst = Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    for name in ("Dockerfile", ".dockerignore", "compose.yaml", "pyproject.toml", "uv.lock", "README.md"):
        shutil.copy2(ROOT / name, dst / name)
    shutil.copytree(ROOT / "src", dst / "src", ignore=shutil.ignore_patterns("__pycache__"))
    return dst


def edit_file(path, edit):
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    new = edit(text)
    assert new != text, "the edit changed nothing"
    path.write_text(new, encoding="utf-8")


def insert(block):
    return lambda text: text.replace(COMPOSE_IMAGE_LINE, COMPOSE_IMAGE_LINE + block, 1)


def replace(old, new):
    def edit(text):
        assert old in text, old
        return text.replace(old, new, 1)

    return edit


def before_top_volumes(block):
    return lambda text: text.replace("volumes:\n  moss-data: {}\n", block + "volumes:\n  moss-data: {}\n", 1)


# (label, edit, expected output lines). The lines are what `container_check.sh` prints at the compose step.
S = "compose: services.moss."
MUTANTS = (
    ("privileged", insert("    privileged: true\n"), [S + "privileged: unexpected"]),
    ("devices", insert(f'    devices: ["/dev/null:/dev/{CANARY}"]\n'), [S + "devices: unexpected"]),
    ("volumes_from", insert(f'    volumes_from: ["container:{CANARY}"]\n'), [S + "volumes_from: unexpected"]),
    (
        "network_mode_host",
        insert("    network_mode: host\n"),
        ["compose: networks: missing", S + "network_mode: unexpected", S + "networks: missing"],
    ),
    ("pid_host", insert("    pid: host\n"), [S + "pid: unexpected"]),
    ("ipc_host", insert("    ipc: host\n"), [S + "ipc: unexpected"]),
    ("cgroup_host", insert("    cgroup: host\n"), [S + "cgroup: unexpected"]),
    ("userns_mode_host", insert("    userns_mode: host\n"), [S + "userns_mode: unexpected"]),
    ("sysctls", insert(f'    sysctls: {{"net.ipv4.{CANARY}": "1"}}\n'), [S + "sysctls: unexpected"]),
    ("extra_hosts", insert(f'    extra_hosts: ["{CANARY}:10.9.8.7"]\n'), [S + "extra_hosts: unexpected"]),
    ("group_add", insert('    group_add: ["0"]\n'), [S + "group_add: unexpected"]),
    ("cap_add", insert("    cap_add: [NET_ADMIN]\n"), [S + "cap_add: unexpected"]),
    ("entrypoint", insert(f'    entrypoint: ["{CANARY}"]\n'), [S + "entrypoint: unexpected"]),
    ("runtime", insert(f"    runtime: {CANARY}\n"), [S + "runtime: unexpected"]),
    ("init", insert("    init: true\n"), [S + "init: unexpected"]),
    (
        "healthcheck",
        insert(f'    healthcheck: {{test: ["CMD", "{CANARY}"]}}\n'),
        [S + "healthcheck: unexpected"],
    ),
    ("working_dir", insert("    working_dir: /data\n"), [S + "working_dir: unexpected"]),
    ("labels", insert(f"    labels: {{{CANARY}: {CANARY}}}\n"), [S + "labels: unexpected"]),
    ("ports", insert('    ports: ["127.0.0.1:8080:8080"]\n'), [S + "ports: unexpected"]),
    ("memswap_limit_unlimited", replace("memswap_limit: 256m", "memswap_limit: -1"), [S + "memswap_limit: differs"]),
    ("mem_limit_zero", replace("mem_limit: 256m", "mem_limit: 0"), [S + "mem_limit: differs"]),
    ("pids_limit_raised", replace("pids_limit: 64", "pids_limit: 640"), [S + "pids_limit: differs"]),
    ("read_only_false", replace("read_only: true", "read_only: false"), [S + "read_only: differs"]),
    ("read_only_variable", replace("read_only: true", 'read_only: "${RO}"'), [S + "read_only: differs"]),
    ("user_root", replace('user: "10001:10001"', 'user: "0:0"'), [S + "user: differs"]),
    ("cap_drop_lowercase", replace('cap_drop: ["ALL"]', 'cap_drop: ["all"]'), [S + "cap_drop: differs"]),
    (
        "seccomp_unconfined",
        replace(
            'security_opt: ["no-new-privileges:true"]', 'security_opt: ["no-new-privileges:true", "seccomp=unconfined"]'
        ),
        [S + "security_opt: differs"],
    ),
    (
        "bind_volume",
        replace('volumes: ["moss-data:/data"]', f'volumes: ["moss-data:/data", "/etc:/{CANARY}"]'),
        [S + "volumes: differs"],
    ),
    (
        "top_level_volume_driver_opts_bind",
        replace("  moss-data: {}", f"  moss-data:\n    driver_opts: {{type: none, o: bind, device: /{CANARY}}}"),
        ["compose: volumes.moss-data.driver_opts: unexpected"],
    ),
    (
        "name_signal",
        replace("name: moss", "name: signal"),
        [
            "compose: name: differs",
            "compose: networks.default.name: differs",
            "compose: volumes.moss-data.name: differs",
        ],
    ),
    (
        "second_service_profile",
        before_top_volumes(f"  debug:\n    image: moss:{CANARY}\n    profiles: [debug]\n"),
        ["compose: services.debug: unexpected"],
    ),
    ("tmpfs_exec", replace("/tmp:size=16m,mode=1777", "/tmp:exec"), [S + "tmpfs: differs"]),  # noqa: S108
    (
        "environment_null",
        replace("environment: {TZ: Europe/Berlin}", "environment: {TZ: Europe/Berlin, X: null}"),
        [S + "environment.X: unexpected"],
    ),
    ("logging_without_max_file", replace(', max-file: "3"', ""), [S + "logging.options.max-file: missing"]),
)


class Live(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not DOCKER:
            raise RuntimeError("no docker binary in the candidate list")
        tmp = tempfile.TemporaryDirectory(prefix="moss-live-")
        STATE["tmp"] = tmp
        cfg = Path(tmp.name) / "docker"
        (cfg / "cli-plugins").mkdir(parents=True)
        for plugin in ("docker-compose", "docker-buildx"):
            found = next((Path(d) / plugin for d in PLUGIN_DIRS if (Path(d) / plugin).exists()), None)
            if found:
                (cfg / "cli-plugins" / plugin).symlink_to(found)
        env = {"PATH": "/usr/bin:/bin", "HOME": tmp.name, "DOCKER_CONFIG": str(cfg)}
        if os.environ.get("DOCKER_HOST"):
            env["DOCKER_HOST"] = os.environ["DOCKER_HOST"]
        STATE["env"] = env
        found = existing_resources()
        if found:
            tmp.cleanup()
            raise RuntimeError(
                "refusing to start, these exist on the daemon (nothing was deleted): " + "; ".join(found)
            )
        STATE["local_before"] = image_id("moss:local")
        STATE["policy"] = load_policy()

    @classmethod
    def tearDownClass(cls):
        if STATE.get("local_before") is None and "env" in STATE:
            dk("image", "rm", "moss:local")  # a tag this run created
        STATE["tmp"].cleanup()

    # ------------------------------------------------------------------------------------------ helpers

    def workdir(self, name):
        path = Path(STATE["tmp"].name) / name
        self.addCleanup(shutil.rmtree, path, True)
        return path

    def own_image(self, tag):
        self.addCleanup(lambda: dk("image", "rm", tag))

    def own_container(self, cid):
        self.addCleanup(lambda: dk("rm", "-f", cid))

    def own_volume(self, name):
        self.addCleanup(lambda: dk("volume", "rm", name))

    def own_network(self, name):
        self.addCleanup(lambda: dk("network", "rm", name))

    def assert_nothing_left(self, volumes=(), networks=()):
        left = [r for r in existing_resources() if not r.startswith("image ")]
        for kept in (*volumes, *networks):
            left = [r for r in left if not r.endswith(kept)]
        self.assertEqual(left, [], "container_check.sh left resources behind")

    def policy_container(self, cid, ref_cid, where):
        for name, one in (("variant.json", cid), ("ref.json", ref_cid)):
            out = dk("inspect", "--format", "{{json .}}", one, check=True).stdout
            (where / name).write_text(out, encoding="utf-8")
        proc = subprocess.run(  # noqa: S603
            [sys.executable, "-I", str(POLICY), "container", str(where / "variant.json"), str(where / "ref.json")],
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode, sorted(lines_of(proc.stdout))

    # ------------------------------------------------------------------------------------------------ L1

    def test_l01_check_on_the_repo(self):
        rc, out, err = run_check(ROOT)
        self.assertEqual((rc, result_lines(out)), (0, ["container_check: OK"]), out + err)
        self.assertEqual(result_lines(err), [])
        self.assert_nothing_left()
        self.assertIsNotNone(image_id("moss:local"))

    # ------------------------------------------------------------------------------------------------ L2

    def test_l02_compose_mutants(self):
        before = image_id("moss:local")
        self.assertIsNotNone(before, "L1 must have built moss:local")
        for label, edit, expected in MUTANTS:
            with self.subTest(mutant=label):
                repo = copy_repo(self.workdir(f"l2-{label}"))
                edit_file(repo / "compose.yaml", edit)
                rc, out, err = run_check(repo)
                self.assertEqual((rc, sorted(lines_of(out))), (1, sorted(expected)), out + err)
                self.assertNotIn(CANARY, out + err)
                self.assertEqual(image_id("moss:local"), before, "an image was built before the compose step")
                self.assert_nothing_left()

    # ----------------------------------------------------------------------------------------------- L2b

    def test_l02b_env_file_and_include(self):
        before = image_id("moss:local")
        self.assertIsNotNone(before)
        absolute = self.workdir("l2b-abs")
        absolute.mkdir()
        (absolute / "abs.env").write_text(f"SECRET={CANARY}\n", encoding="utf-8")
        cases = (
            ("env_file_absolute", f"    env_file: {absolute / 'abs.env'}\n", 1, [ENV_FILE_LINE]),
            ("env_file_relative_missing", "    env_file: ./x.env\n", 1, [ENV_FILE_LINE]),
            ("broken_yaml", "    : [\n", 3, ["container_check: compose config failed"]),
            ("include", "include:\n  - other.yaml\n", 1, ["files: compose.yaml: unexpected"]),
        )
        for label, block, want_rc, want_lines in cases:
            with self.subTest(case=label):
                repo = copy_repo(self.workdir(f"l2b-{label}"))
                if label == "include":
                    edit_file(repo / "compose.yaml", lambda text, b=block: b + text)
                else:
                    edit_file(repo / "compose.yaml", insert(block))
                rc, out, err = run_check(repo)
                combined = sorted(result_lines(out + err))
                self.assertEqual((rc, combined), (want_rc, sorted(want_lines)), out + err)
                self.assertNotIn(CANARY, out + err)
                self.assertEqual(image_id("moss:local"), before)
                self.assert_nothing_left()

    # ------------------------------------------------------------------------------------------------ L3

    def test_l03_differential_container_mode(self):
        policy = STATE["policy"]
        work = self.workdir("l3")
        work.mkdir()
        ref = dk("create", "--label", "moss-check=ref", "--network", "none", "moss:local", check=True).stdout.strip()
        self.own_container(ref)

        def create(compose_text, name):
            directory = work / name
            directory.mkdir()
            (directory / "compose.yaml").write_text(compose_text, encoding="utf-8")
            base = [
                "compose",
                "-f",
                str(directory / "compose.yaml"),
                "--project-directory",
                str(directory),
                "-p",
                "moss",
            ]
            dk(*base, "--progress", "quiet", "create", check=True)
            cid = dk(*base, "ps", "-aq", check=True).stdout.strip()
            self.assertRegex(cid, r"^[0-9a-f]{64}$")
            return cid

        def drop(cid):
            dk("rm", "-f", cid)
            dk("network", "rm", "moss_default")
            dk("volume", "rm", "moss_moss-data")

        real = (ROOT / "compose.yaml").read_text(encoding="utf-8")
        self.addCleanup(lambda: dk("network", "rm", "moss_default"))
        self.addCleanup(lambda: dk("volume", "rm", "moss_moss-data"))

        base_cid = create(real, "baseline")
        rc, out = self.policy_container(base_cid, ref, work)
        self.assertEqual((rc, out), (0, ["container policy: OK"]))
        doc = json.loads((work / "variant.json").read_text(encoding="utf-8"))
        self.assertEqual(
            policy.drop_unset(policy.project("container", doc)), policy.drop_unset(policy.EXPECTED_CONTAINER)
        )
        drop(base_cid)

        for label, edit, expected in L3_VARIANTS:
            with self.subTest(variant=label):
                cid = create(edit(real), label)
                try:
                    rc, out = self.policy_container(cid, ref, work)
                finally:
                    drop(cid)
                self.assertEqual((rc, out), (1, sorted(f"container: {line}" for line in expected)))

    # ------------------------------------------------------------------------------------------------ L4

    def test_l04_image_null_controls(self):
        ctx = copy_repo(self.workdir("l4"))
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        final_cmd = "\nCMD ["
        self.assertEqual(dockerfile.count(final_cmd), 1)
        for number, (label, line, expected) in enumerate(L4_VARIANTS):
            with self.subTest(variant=label):
                tag = f"moss:l4-{number}"
                text = dockerfile if line is None else dockerfile.replace(final_cmd, f"\n{line}{final_cmd}", 1)
                (ctx / "Dockerfile").write_text(text, encoding="utf-8")
                build = dk("build", "--pull=false", "-t", tag, str(ctx))
                self.own_image(tag)
                self.assertEqual(build.returncode, 0, build.stderr[-600:])
                out = dk("image", "inspect", "--format", "{{json .}}", tag, check=True).stdout
                path = ctx.parent / f"l4-{number}.json"
                path.write_text(out, encoding="utf-8")
                proc = subprocess.run(  # noqa: S603
                    [sys.executable, "-I", str(POLICY), "image", str(path)], capture_output=True, text=True, check=False
                )
                want = (0, ["image policy: OK"]) if not expected else (1, sorted(f"image: {x}" for x in expected))
                self.assertEqual((proc.returncode, sorted(lines_of(proc.stdout))), want)

    # ------------------------------------------------------------------------------------------------ L5

    def test_l05_build_context(self):
        # Canaries that only the re-exclude lines catch. `*` plus `!src/moss/**/*.py` already drops every name that
        # does not end in .py, so a plain `.env` proves nothing about the lines after it. These end in .py (the `!`
        # line re-includes them) and only `**/.env*`, `**/*.db*` and `**/*.sqlite*` exclude them.
        # Not witnessable here (measured: the row stayed green with the lines removed): `*.pem`, `*.key`, `*.p12` (no
        # name ends in both .py and .pem) and `**/.git`, `**/__pycache__` (a directory under src/moss is dropped by
        # the `*` line whatever follows).
        ctx = copy_repo(self.workdir("l5"))
        package = ctx / "src" / "moss"
        plain = (".env", "x.db", "k.pem", "K.PEM", ".ENV")
        reincluded = (".env.py", "x.db.py", "a.sqlite.py", ".env.local.py", "x.db-wal.py", "a.sqlite3.py")
        for name in (*plain, *reincluded):
            (package / name).write_text(f"{CANARY}\n", encoding="utf-8")
        (package / "wordlists" / "note.md").write_text(f"{CANARY}\n", encoding="utf-8")
        (package / "canary_ok.py").write_text("OK = True\n", encoding="utf-8")
        build = dk("build", "--pull=false", "-t", "moss:l5", str(ctx))
        self.own_image("moss:l5")
        self.assertEqual(build.returncode, 0, build.stderr[-600:])
        cid = dk("create", "moss:l5", check=True).stdout.strip()
        self.own_container(cid)
        archive = ctx.parent / "l5.tar"
        dk("export", "-o", str(archive), cid, check=True)
        with tarfile.open(archive) as tar:
            names = tar.getnames()
            lists = {
                n.rsplit("/", 1)[-1]: hashlib.sha256(tar.extractfile(n).read()).hexdigest()
                for n in names
                if "/moss/wordlists/" in n
            }
        archive.unlink()
        self.assertTrue(any(n.endswith("moss/canary_ok.py") for n in names), "canary_ok.py missing")
        # T19 of the filter plan: every word list is in the image, unchanged, and nothing else from that folder
        want = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (ROOT / "src/moss/wordlists").iterdir()}
        self.assertEqual(len([n for n in want if n.startswith("words-")]), 9)
        self.assertEqual(sorted(lists), sorted(want))
        self.assertEqual([n for n in want if lists[n] != want[n]], [])
        for bad in (*plain, *reincluded):
            self.assertEqual([n for n in names if n.rsplit("/", 1)[-1] == bad], [], bad)
        history = dk("history", "--no-trunc", "moss:l5", check=True).stdout
        self.assertNotIn(CANARY, history)
        # The transport to the Claude API trusts what it finds at OpenSSL's compiled paths. Without a CA list in the
        # image every call would end in a certificate error; the null control hides the folder of the list.
        self.assertGreater(self.trusted_authorities("moss:l5"), 100)
        self.assertEqual(self.trusted_authorities("moss:l5", "--tmpfs", "/etc/ssl"), 0)

    def trusted_authorities(self, image, *options):
        """How many certificate authorities the context of the transport trusts inside the image."""
        code = "from moss.claude import _tls_context as c; print(len(c().get_ca_certs()))"
        argv = ("run", "--rm", "--network", "none", "--read-only", *options, image, "python", "-c", code)
        return int(dk(*argv, check=True).stdout)

    # ------------------------------------------------------------------------------------------------ L6

    def mutated_repo(self, label, old, new):
        """A repo copy whose Dockerfile has one edit, and a policy copy that also allows that exact text.

        `dockerfile` mode is an exact compare with ALLOWED_DOCKERFILES, so a mutated Dockerfile stops at step 1 (rc 1).
        The rows that witness a LATER step run against this policy copy. Every assertion here guards against a
        no-op: the Dockerfile changed, the policy changed, and the patched policy accepts the mutated file."""
        repo = copy_repo(self.workdir(label))
        edit_file(repo / "Dockerfile", replace(old, new))
        text = (repo / "Dockerfile").read_text(encoding="utf-8")
        original = POLICY.read_text(encoding="utf-8")
        marker = '\nif __name__ == "__main__":'
        self.assertEqual(original.count(marker), 1)
        patched = original.replace(marker, f"\nALLOWED_DOCKERFILES = (*ALLOWED_DOCKERFILES, {text!r})\n{marker}", 1)
        self.assertNotEqual(patched, original, "the policy patch changed nothing")
        policy = self.workdir(f"{label}-policy") / "container_policy.py"
        policy.parent.mkdir(parents=True)
        policy.write_text(patched, encoding="utf-8")
        proc = subprocess.run(  # noqa: S603
            [sys.executable, "-I", str(policy), "dockerfile", str(repo / "Dockerfile")],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual((proc.returncode, proc.stdout), (0, "dockerfile policy: OK\n"), "the patched policy refuses")
        return repo, policy

    def smoke_null_control(self, label, old, new):
        original = image_id("moss:local")
        self.assertIsNotNone(original)
        self.addCleanup(lambda: dk("tag", original, "moss:local"))
        repo, policy = self.mutated_repo(label, old, new)
        rc, out, err = run_check(repo, policy)
        want = "container_check: smoke mismatch rc=3 stderr=moss: database directory permissions too open"
        self.assertEqual((rc, result_lines(out + err)), (5, [want]), out + err)
        self.assert_nothing_left()

    def test_l06_smoke_null_control(self):
        # two variants, one row: the owner half (root-owned /data-skel/data) and the mode half (the Docker 28 bug that
        # started this design: a 0755 /data). Both end in the same smoke message from `_check_dir`.
        variants = (
            ("owner", "chown 10001:10001 /data-skel/data", "chown 0:0 /data-skel/data"),
            ("mode", "chmod 0700 /data-skel/data", "chmod 0755 /data-skel/data"),
        )
        for label, old, new in variants:
            with self.subTest(variant=label):
                self.smoke_null_control(f"l6-{label}", old, new)

    # ------------------------------------------------------------------------------------------------ L7

    def test_l07_bad_arguments(self):
        rc, out, err = run_check(ROOT, args=[str(ROOT)])
        self.assertNotEqual(rc, 0)
        self.assertNotIn("OK", out + err)
        rc, out, err = run_check(ROOT, policy=Path(STATE["tmp"].name) / "no-such-policy.py")
        self.assertNotEqual(rc, 0)
        self.assertNotIn("OK", out + err)
        self.assert_nothing_left()

    # ------------------------------------------------------------------------------------------------ L9

    def test_l09_uv_hash_check(self):
        # Measurement row (R-0h-9). A builder base (the real Dockerfile up to the first RUN) with uv, and a mirror that
        # serves a VALID but wrong tar.gz: uv must refuse it with a hash mismatch (garbage would fail earlier, at the
        # extraction, which proves nothing about the hash check).
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        head = dockerfile[: dockerfile.index("RUN uv python install")]
        ctx = self.workdir("l9")
        ctx.mkdir()
        (ctx / "Dockerfile").write_text(head, encoding="utf-8")
        build = dk("build", "--pull=false", "-t", "moss:l9", str(ctx))
        self.own_image("moss:l9")
        self.assertEqual(build.returncode, 0, build.stderr[-600:])

        def install(mirror_dir):
            argv = ["create", "-e", "UV_PYTHON_INSTALL_MIRROR=file:///mirror", "--entrypoint", ""]
            if mirror_dir:
                argv += ["-v", f"{mirror_dir}:/mirror:ro"]
            cid = dk(*argv, "moss:l9", "uv", "python", "install", "-v", "3.14.10", check=True).stdout.strip()
            self.own_container(cid)
            proc = dk("start", "-a", cid)
            return proc.returncode, proc.stdout + proc.stderr

        rc, text = install(None)  # probe: no mirror content, uv names the file it wants
        self.assertNotEqual(rc, 0)
        match = re.search(r"Downloading `file:///mirror/([^`]+)`", text)
        self.assertIsNotNone(match, text[-600:])
        wanted = urllib.parse.unquote(match.group(1))
        mirror = ctx / "mirror"
        target = mirror / wanted
        target.parent.mkdir(parents=True)
        payload = ctx / "payload"
        (payload / "python" / "bin").mkdir(parents=True)
        (payload / "python" / "bin" / "python3").write_text("not python\n", encoding="utf-8")
        with tarfile.open(target, "w:gz") as tar:
            tar.add(payload / "python", arcname="python")
        rc, text = install(mirror)
        self.assertNotEqual(rc, 0, "uv installed a wrongly hashed Python")
        self.assertIn("Hash mismatch for", text)
        self.assertNotIn("Invalid gzip", text)

    # ----------------------------------------------------------------------------------------------- L10

    def test_l10_dead_docker_host(self):
        rc, out, err = run_check(ROOT, env_extra={"DOCKER_HOST": "unix:///nonexistent"})
        self.assertEqual(rc, 3, out + err)
        self.assertNotIn("OK", out + err)
        self.assertNotIn("container_check: cleanup", out + err)

    # ----------------------------------------------------------------------------------------------- L11

    def test_l11_other_project_name(self):
        dk("volume", "create", "signal_x", check=True)
        self.own_volume("signal_x")
        repo = copy_repo(self.workdir("l11"))
        edit_file(repo / "compose.yaml", replace("name: moss", "name: signal"))
        rc, out, err = run_check(repo)
        self.assertEqual(rc, 1, out + err)
        self.assertIn("compose: name: differs", lines_of(out))
        self.assertEqual(dk("volume", "inspect", "signal_x").returncode, 0, "signal_x was removed")
        self.assert_nothing_left(volumes=("signal_x",))

    # ----------------------------------------------------------------------------------------------- L12

    def test_l12_barrier_planted_config_and_plugins(self):
        # The barrier in container_check.sh (`env -i`, a fresh DOCKER_CONFIG, plugins linked from fixed paths): a
        # planted config.json (bogus currentContext) and planted cli-plugins that write a marker must have no effect.
        base = self.workdir("l12")
        base.mkdir()

        def plant(name, *, config):
            home = base / name
            (home / "cli-plugins").mkdir(parents=True)
            marker = base / f"{name}.marker"
            for plugin in ("docker-compose", "docker-buildx"):
                path = home / "cli-plugins" / plugin
                path.write_text(f"#!/bin/sh\necho ran > '{marker}'\nexit 1\n", encoding="utf-8")
                path.chmod(0o755)
            if config:
                (home / "config.json").write_text('{"currentContext": "bogus-context-l12"}\n', encoding="utf-8")
            return {"HOME": str(home), "DOCKER_CONFIG": str(home)}, marker

        env, marker = plant("real", config=True)
        rc, out, err = run_check(ROOT, env_extra=env)
        self.assertEqual((rc, result_lines(out + err)), (0, ["container_check: OK"]), out + err)
        self.assertFalse(marker.exists(), "a planted plugin ran inside the check")
        self.assert_nothing_left()

        # null controls: the same script with `env -i ...` replaced by a bare `env` lets the environment through
        text = SCRIPT.read_text(encoding="utf-8")
        line = 'env -i PATH=/usr/bin:/bin HOME="$tmp" DOCKER_CONFIG="$tmp/docker" \\\n'
        self.assertEqual(text.count(line), 1)
        loose = self.workdir("l12-loose")
        loose.mkdir()
        (loose / "container_check.sh").write_text(text.replace(line, "env \\\n", 1), encoding="utf-8")
        self.assertNotEqual((loose / "container_check.sh").read_text(encoding="utf-8"), text)
        env, marker = plant("loose-config", config=True)
        rc, out, err = run_check(ROOT, env_extra=env, script=loose / "container_check.sh")
        self.assertNotEqual(rc, 0, "the bogus currentContext did not break the loosened script: " + out + err)
        self.assertNotIn("container_check: OK", out + err)
        env, marker = plant("loose-plugins", config=False)
        rc, out, err = run_check(ROOT, env_extra=env, script=loose / "container_check.sh")
        self.assertTrue(marker.exists(), "the marker plant does not detect a leaking environment: " + out + err)
        self.assertNotEqual(rc, 0)
        self.assert_nothing_left()

    # ------------------------------------------------------------------------------------------------ L8

    def test_l08_preflight_refuses(self):
        # runs last. The class-level check proved that moss_moss-data did not exist when this run started.
        self.assertEqual(dk("volume", "inspect", "moss_moss-data").returncode, 1, "moss_moss-data exists, refusing")
        dk("volume", "create", "moss_moss-data", check=True)
        self.own_volume("moss_moss-data")
        write = "open('/data/marker', 'w').write('marker')"
        cid = dk(
            "create", "--user", "0:0", "-v", "moss_moss-data:/data", "moss:local", "python", "-c", write, check=True
        ).stdout.strip()
        self.own_container(cid)
        dk("start", "-a", cid, check=True)
        rc, out, err = run_check(ROOT)
        refusal = "container_check: moss project or moss-check reference already exists on this daemon, refusing"
        self.assertEqual((rc, result_lines(out + err)), (4, [refusal]), out + err)
        self.assertEqual(dk("volume", "inspect", "moss_moss-data").returncode, 0, "the volume was removed")
        read = dk(
            "create", "--user", "0:0", "-v", "moss_moss-data:/data", "moss:local", "python", "-c",
            "print(open('/data/marker').read())", check=True,
        ).stdout.strip()  # fmt: skip
        self.own_container(read)
        proc = dk("start", "-a", read, check=True)
        self.assertEqual(proc.stdout.strip(), "marker")


# Measured (Compose v5.5.0): with --no-env-resolution `env_file` is neither read nor checked for existence, so an
# absolute and a relative-missing path both give the plain model difference. `compose config failed` needs bad YAML.
ENV_FILE_LINE = "compose: services.moss.env_file: unexpected"
# Filled in from measurements on the real daemon (code-gate item 2).
L3_VARIANTS = (
    (
        "privileged",
        insert("    privileged: true\n"),
        [
            "HostConfig.Privileged: differs",
            "HostConfig.MaskedPaths: missing",
            "HostConfig.ReadonlyPaths: missing",
            "HostConfig.SecurityOpt: differs",
            "invariant privileged",
            "invariant security_opt",
        ],
    ),
    ("cap_add", insert("    cap_add: [NET_ADMIN]\n"), ["HostConfig.CapAdd: unexpected", "invariant cap_add"]),
    (
        "read_only_false",
        replace("read_only: true", "read_only: false"),
        ["HostConfig.ReadonlyRootfs: differs", "invariant read_only"],
    ),
    (
        "seccomp_unconfined",
        replace(
            'security_opt: ["no-new-privileges:true"]', 'security_opt: ["no-new-privileges:true", "seccomp=unconfined"]'
        ),
        ["HostConfig.SecurityOpt: differs", "invariant security_opt"],
    ),
    ("user_root", replace('user: "10001:10001"', 'user: "0:0"'), ["Config.User: differs", "invariant user"]),
    (
        "pid_host",
        insert("    pid: host\n"),
        [
            "HostConfig.PidMode: differs",
            "HostConfig.SecurityOpt: differs",
            "invariant namespaces",
            "invariant security_opt",
        ],
    ),
    (
        "bind_etc_data",
        replace('volumes: ["moss-data:/data"]', 'volumes: ["/etc:/data"]'),
        ["HostConfig.Binds: differs", "Mounts: differs", "invariant binds", "invariant mounts"],
    ),
    ("group_add", insert('    group_add: ["0"]\n'), ["HostConfig.GroupAdd: unexpected"]),
    (
        "devices",
        insert('    devices: ["/dev/null:/dev/nulltwo"]\n'),
        ["HostConfig.Devices: unexpected", "invariant devices"],
    ),
)


L4_VARIANTS = (
    ("control_unchanged", None, []),
    ("volume", "VOLUME /app", ["Config.Volumes: unexpected", "invariant image_volumes"]),
    ("env_pythonpath", "ENV PYTHONPATH=/data", ["Config.Env: differs"]),
    ("user_root", "USER 0:0", ["Config.User: differs", "invariant user"]),
    ("entrypoint", 'ENTRYPOINT ["sh"]', ["Config.Entrypoint: unexpected", "invariant entrypoint"]),
    ("healthcheck", "HEALTHCHECK CMD true", ["Config.Healthcheck: unexpected", "invariant healthcheck"]),
    ("expose", "EXPOSE 80", ["Config.ExposedPorts: unexpected", "invariant image_ports"]),
    ("env_path", "ENV PATH=/data:$PATH", ["Config.Env: differs"]),
)


def main():
    names = sorted(n for n in dir(Live) if n.startswith("test_"))
    if sorted(EXPECTED_TESTS) != names or len(EXPECTED_TESTS) != 13:
        print(f"test set changed: {names}", file=sys.stderr)
        return 3
    suite = unittest.TestSuite(Live(name) for name in EXPECTED_TESTS)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    ok = result.wasSuccessful() and result.testsRun == len(EXPECTED_TESTS)
    ok = ok and not result.skipped and not result.expectedFailures and not result.unexpectedSuccesses
    print(
        f"live: tests={result.testsRun} skipped={len(result.skipped)} failures+errors="
        f"{len(result.failures) + len(result.errors)}"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
