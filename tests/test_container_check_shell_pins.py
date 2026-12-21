"""Part 0h, fix round 4: pins from the mutation sweep of `scripts/container_check.sh` at 287fee9.

Each test kills mutants of the script that the first test round left alive; the comment inside each test lists the
mutant ids it kills (S0007 and so on, ids of the sweep ledger). No Docker, no network: the script is run as a COPY whose
fixed candidate lists (docker, python, timeout, CLI plugin dirs) are rewritten to point at fakes, the same text-rewrite
trick the live row L12 uses. The fake `docker` logs every call and fails on request; the fake policy returns a chosen
rc per mode. Every row asserts the rc, the exact verdict lines and, where it matters, the ORDER of the docker calls
(cleanup must go on after a failing `rm`). All data is synthetic. The script is POSIX sh but uses GNU tools
(`/usr/bin/timeout`, `stat -c`), so the file runs on Linux only (the CI runner) and is skipped elsewhere.
"""

import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = (ROOT / "scripts" / "container_check.sh").read_text(encoding="utf-8")
DOCKER_LINE = "for candidate in /usr/bin/docker /usr/local/bin/docker /opt/homebrew/bin/docker; do"
PY_LINE = "for candidate in /usr/bin/python3 /opt/homebrew/bin/python3; do"
assert DOCKER_LINE in SCRIPT
assert PY_LINE in SCRIPT
REAL_TIMEOUT = "/usr/bin/timeout"
_PLUG_AT = SCRIPT.index("    for dir in /usr/libexec")
PLUGIN_LOOP = SCRIPT[_PLUG_AT : SCRIPT.index("xbin; do\n", _PLUG_AT) + len("xbin; do\n")]
assert PLUGIN_LOOP in SCRIPT

IN_CI = os.environ.get("CI") == "true"  # GitHub sets it; in CI the file must never skip
NEEDS_MET = sys.platform == "linux" and os.access(REAL_TIMEOUT, os.X_OK)

pytestmark = pytest.mark.skipif(not IN_CI and not NEEDS_MET, reason="needs Linux and /usr/bin/timeout")


def test_p00_ci_preconditions():
    if not IN_CI:
        pytest.skip("only checked in CI")
    assert NEEDS_MET, (
        f"CI must run the shell pins on Linux with {REAL_TIMEOUT}: platform={sys.platform!r}, "
        f"timeout present={os.access(REAL_TIMEOUT, os.X_OK)}"
    )


SHIM = r"""#!/bin/sh
echo "D $*" >> "@@LOG@@"
{ echo "== $*"; env | sort; } >> "@@LOG@@.env"
@@FAIL@@
case "$*" in
  "ps -aq --filter label=com.docker.compose.project=moss")
    n=$(cat "@@CNT@@" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "@@CNT@@"
    if [ "$n" -ge 2 ] && [ "@@PSFAIL@@" = 1 ]; then exit 1; fi
    if [ "$n" = 1 ]; then printf '%s' "@@Q1@@"; else printf '%s' "@@LEFT@@"; fi ;;
  "volume ls --format {{.Name}} --filter name=moss_moss-data") printf '%s\n' "@@Q2@@" ;;
  "network ls --format {{.Name}} --filter name=moss_default") printf '%s\n' "@@Q3@@" ;;
  "ps -aq --filter label=moss-check=ref")
    echo "PL $(ls "$DOCKER_CONFIG/cli-plugins" | tr '\n' ' ')" >> "@@LOG@@"
    for f in "$DOCKER_CONFIG"/cli-plugins/*; do
      if [ -L "$f" ]; then echo "PLL $(basename "$f") $(readlink "$f")" >> "@@LOG@@"; fi
    done
    printf '%s' "@@Q4@@" ;;
  *" config "*) echo '{}'; echo "P $(stat -c %a "$HOME/compose.yaml")" >> "@@LOG@@" ;;
  "build "*) printf 'line one\nbad::line\n'; sleep @@BS@@ ;;
  "image inspect --format {{.Id}} moss:local") echo sha256:img ;;
  "image inspect --format {{json .}} sha256:img") echo '{}' ;;
  *" create") : ;;
  *"-p moss ps -aq") printf '%s\n' "@@CID@@" ;;
  "create --label moss-check=ref --network none moss:local") printf '%s\n' "@@REFOUT@@"; exit @@REFRC@@ ;;
  "inspect --format {{json .}} "*) echo '{}' ;;
  "inspect --format {{.Image}} abc123") echo "@@CIMG@@" ;;
  "start abc123") : ;;
  "wait abc123") echo "@@WRC@@" ;;
  "logs abc123") printf '%s' "@@SERR@@" >&2; printf '%s' "@@SOUT@@" ;;
  "rm -f "*) sleep @@RS@@; exit @@RMRC@@ ;;
  "version"|"compose version") exit @@VERRC@@ ;;
  "volume rm "*|"network rm "*) : ;;
esac
exit 0
"""

DEFAULTS = {
    "Q1": "",
    "Q2": "",
    "Q3": "",
    "Q4": "",
    "LEFT": "ghi789",
    "CID": "abc123",
    "CIMG": "sha256:img",
    "WRC": "3",
    "SERR": "moss: database missing\n",
    "SOUT": "",
    "RMRC": "0",
    "VERRC": "0",
    "BS": "0",
    "RS": "0",
    "PSFAIL": "0",
    "REFOUT": "def456def456",
    "REFRC": "0",
}


def write_exec(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)


class Rig:
    def __init__(self, tmp_path, fail=None, rc=None, repo_compose=True, plugins_exec=False, **kw):
        self.tmp = tmp_path
        self.log = tmp_path / "log.txt"
        self.log.write_text("", encoding="utf-8")
        self.scratch = tmp_path / "scratch"
        self.scratch.mkdir()
        self.repo = tmp_path / "repo"
        self.repo.mkdir()
        if repo_compose:
            (self.repo / "compose.yaml").write_text("name: x\n", encoding="utf-8")
        self.policy = tmp_path / "policy.py"
        self.policy.write_text(
            "import sys\n"
            f"RC = {rc or {}!r}\n"
            "mode = sys.argv[1]\n"
            "r = RC.get(mode, 0)\n"
            "if r:\n"
            "    print(f'{mode}: unexpected')\n"
            "sys.exit(r)\n",
            encoding="utf-8",
        )
        opts = {**DEFAULTS, **{k.upper(): str(v) for k, v in kw.items()}}
        failtxt = ""
        if fail:
            failtxt = f'case "$*" in *"{fail}"*) exit 1 ;; esac'
        shim = (
            SHIM.replace("@@LOG@@", str(self.log))
            .replace("@@CNT@@", str(tmp_path / "cnt"))
            .replace("@@FAIL@@", failtxt)
        )
        for key, val in opts.items():
            shim = shim.replace(f"@@{key}@@", val)
        self.docker = tmp_path / "docker"
        write_exec(self.docker, shim)
        self.plugins = tmp_path / "plugins"
        self.plugins.mkdir()
        for name in ("docker-compose", "docker-buildx"):
            (self.plugins / name).write_text("#!/bin/sh\n", encoding="utf-8")  # not executable unless asked
            if plugins_exec:
                (self.plugins / name).chmod(0o755)
        self.more_plugin_dirs = []
        self.timeout = tmp_path / "timeout"
        write_exec(self.timeout, f'#!/bin/sh\necho "T $1" >> "{self.log}"\nexec {REAL_TIMEOUT} "$@"\n')

    def script(self, docker=None, py=None):
        text = SCRIPT.replace(DOCKER_LINE, f"for candidate in {docker or self.docker}; do")
        text = text.replace(PY_LINE, f"for candidate in {py or sys.executable}; do")
        assert "[ ! -x /usr/bin/timeout ]" in text
        assert '/usr/bin/timeout "$secs"' in text
        assert PLUGIN_LOOP in text
        dirs = " ".join([str(self.plugins), *map(str, self.more_plugin_dirs)])
        text = text.replace(PLUGIN_LOOP, f"    for dir in {dirs}; do\n")
        text = text.replace("[ ! -x /usr/bin/timeout ]", f"[ ! -x {self.timeout} ]")
        text = text.replace('/usr/bin/timeout "$secs"', f'{self.timeout} "$secs"')
        path = self.tmp / "container_check_copy.sh"
        path.write_text(text, encoding="utf-8")
        return path

    def run(self, args=None, docker=None, py=None, timeout=60, tmpdir=None, env_extra=None):
        argv = [
            "/bin/sh",
            str(self.script(docker, py)),
            *(args if args is not None else [str(self.repo), str(self.policy)]),
        ]
        env = {"PATH": "/usr/bin:/bin", "TMPDIR": str(tmpdir or self.scratch), **(env_extra or {})}
        proc = subprocess.run(  # noqa: S603
            argv,
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            preexec_fn=lambda: os.umask(0o022),
        )
        return proc

    def calls(self):
        return [x[2:] for x in self.log.read_text(encoding="utf-8").splitlines() if x.startswith("D ")]

    def lines(self):
        return self.log.read_text(encoding="utf-8").splitlines()

    def envs(self):
        """One dict per docker call: the environment the fake docker really saw."""
        blocks, cur = [], None
        for line in Path(f"{self.log}.env").read_text(encoding="utf-8").splitlines():
            if line.startswith("== "):
                cur = {}
                blocks.append(cur)
            elif cur is not None and "=" in line:
                key, _, val = line.partition("=")
                cur[key] = val
        return blocks


def in_order(calls, wanted):
    """Each wanted substring appears in `calls`, in this order (other calls may sit between)."""
    pos = 0
    for want in wanted:
        for i in range(pos, len(calls)):
            if want in calls[i]:
                pos = i + 1
                break
        else:
            return False
    return True


def verdicts(proc):
    return [x for x in (proc.stdout + proc.stderr).splitlines() if x]


# ------------------------------------------------------------------------------------------------ arguments / inputs


def test_p01_usage_exact(tmp_path):
    # kills: S0007 S0009 S0011 S0012 S0053
    r = Rig(tmp_path)
    proc = r.run(args=[str(r.repo)])
    assert proc.returncode == 2
    assert proc.stderr == "container_check: usage: container_check.sh <repo-dir> <policy.py>\n"
    assert proc.stdout == ""
    assert r.calls() == []


@pytest.mark.parametrize("case", ["no_policy", "no_repo"])
def test_p02_unreadable_input_exact(tmp_path, case):
    # kills: S0019 S0022 S0024 S0026 S0027
    r = Rig(tmp_path)
    args = (
        [str(r.repo), str(tmp_path / "nope.py")] if case == "no_policy" else [str(tmp_path / "norepo"), str(r.policy)]
    )
    proc = r.run(args=args)
    assert proc.returncode == 2
    assert proc.stderr == "container_check: repo directory or policy unreadable\n"
    assert r.calls() == []


# ------------------------------------------------------------------------------------------------ candidate lists


MISSING_MSG = "container_check: docker, python3 (>= 3.12) or /usr/bin/timeout missing\n"


@pytest.mark.parametrize("which", ["docker", "python", "python_too_old"])
def test_p03_prerequisite_missing_is_rc3(tmp_path, which):
    # kills: S0028 S0037 S0042 S0054 S0055 S0058 S0060 S0061 S0062 S0063
    r = Rig(tmp_path)
    if which == "docker":
        proc = r.run(docker=tmp_path / "no-docker")
    elif which == "python":
        proc = r.run(py=tmp_path / "no-python")
    else:  # present and executable, but fails the >= 3.12 probe
        old = tmp_path / "python-old"
        write_exec(old, "#!/bin/sh\nexit 1\n")
        proc = r.run(py=old)
    assert (proc.returncode, proc.stderr, proc.stdout) == (3, MISSING_MSG, "")
    assert r.calls() == []


def test_p04_first_docker_candidate_wins(tmp_path):
    # kills: S0036 S0041
    r = Rig(tmp_path)
    second = tmp_path / "docker2"
    write_exec(second, f'#!/bin/sh\necho "SECOND $*" >> "{r.log}"\nexit 1\n')
    # the rewritten loop lists both; the first (working) one must be used and the loop must stop at it
    proc = r.run(docker=f"{r.docker} {second}")
    assert proc.returncode == 0, proc.stderr
    assert not any(x.startswith("SECOND") for x in r.lines())


def test_p05_first_python_candidate_wins(tmp_path):
    # kills: S0047
    r = Rig(tmp_path)
    for name in ("pyA", "pyB"):
        write_exec(
            tmp_path / name, f'#!/bin/sh\necho "{name}" >> "{tmp_path / "py.log"}"\nexec {sys.executable} "$@"\n'
        )
    proc = r.run(py=f"{tmp_path / 'pyA'} {tmp_path / 'pyB'}")
    assert proc.returncode == 0, proc.stderr
    used = (tmp_path / "py.log").read_text(encoding="utf-8").split()
    assert "pyA" in used
    assert "pyB" not in used


# ------------------------------------------------------------------------------------------------ pre-flight


@pytest.mark.parametrize(
    "query", ["compose.project=moss", "name=moss_moss-data", "name=moss_default", "moss-check=ref"]
)
def test_p06_preflight_query_failure_is_rc3_and_cleans_tmp(tmp_path, query):
    # kills: S0133 S0196 S0213 S0223 S0224 S0234 S0235
    r = Rig(tmp_path, fail=query)
    proc = r.run()
    assert proc.returncode == 3
    assert proc.stderr == "container_check: pre-flight query failed\n"
    assert list(r.scratch.iterdir()) == [], "the temp dir must be removed on every exit"
    assert not any("rm -f" in c or "volume rm" in c for c in r.calls()), (
        "nothing is deleted before the pre-flight passed"
    )


@pytest.mark.parametrize("which", ["q1", "q2", "q3", "q4"])
def test_p07_preflight_finding_is_rc4_and_deletes_nothing(tmp_path, which):
    # kills: S0244 S0247 S0251 S0254 S0264
    vals = {"q1": "aaa111", "q2": "moss_moss-data", "q3": "moss_default", "q4": "bbb222"}
    r = Rig(tmp_path, **{which: vals[which]})
    proc = r.run()
    assert proc.returncode == 4
    assert (
        proc.stderr == "container_check: moss project or moss-check reference already exists on this daemon, refusing\n"
    )
    assert not any(c.startswith(("rm ", "volume rm", "network rm")) for c in r.calls())
    assert list(r.scratch.iterdir()) == []


# ------------------------------------------------------------------------------------------------ policy steps (worst-o


@pytest.mark.parametrize(
    ("rc", "want"),
    [
        ({"files": 1}, 1),
        ({"dockerfile": 1}, 1),
        ({"dockerignore": 1}, 1),
        ({"files": 2}, 2),
        ({"files": 2, "dockerfile": 1}, 2),
        ({"files": 1, "dockerfile": 2}, 2),
        ({"dockerfile": 1, "dockerignore": 1}, 1),
        ({"files": 3}, 2),
    ],
)
def test_p08_worst_policy_rc_wins_and_stops_before_docker_work(tmp_path, rc, want):
    # kills: S0312 S0314 S0317 S0319 S0325
    r = Rig(tmp_path, rc=rc)
    proc = r.run()
    assert proc.returncode == want, proc.stderr
    assert not any(c.startswith(("build", "create")) or " config " in c for c in r.calls()), (
        "step 1 failure must stop here"
    )
    assert any(line.endswith(": unexpected") for line in proc.stdout.splitlines())


def test_p09_errexit_missing_compose_file_stops(tmp_path):
    # kills: S0292
    r = Rig(tmp_path, repo_compose=False)
    proc = r.run()
    assert proc.returncode == 1
    assert not any(c.startswith("build") for c in r.calls())


# ------------------------------------------------------------------------------------------------ happy path + timeouts


def test_p10_happy_path_ok_cleanup_quiet_and_umask(tmp_path):
    # kills: S0064 S0077 S0079 S0080 S0112 S0186
    r = Rig(tmp_path)
    proc = r.run()
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "container_check: OK\n"
    assert proc.stderr == "container_check: cleanup\n"
    calls = r.calls()
    assert not any(c in ("version", "compose version") for c in calls), "no diagnostics dump on success"
    assert in_order(
        calls,
        [
            "rm -f def456def456",
            "rm -f abc123",
            "ps -aq --filter label=com.docker.compose.project=moss",
            "rm -f ghi789",
            "volume rm moss_moss-data",
            "network rm moss_default",
        ],
    )
    assert "P 600" in r.lines(), "files in the temp dir are created with umask 077"
    assert list(r.scratch.iterdir()) == []
    # timeouts: pair every `T <secs>` line with the docker call that follows it
    lines = r.lines()
    pairs = [
        (lines[i][2:], lines[i + 1][2:])
        for i in range(len(lines) - 1)
        if lines[i].startswith("T ") and lines[i + 1].startswith("D ")
    ]
    want = {" create": "120", "build ": "1500", "wait abc123": "120", " config ": "60", "start abc123": "60"}
    for needle, secs in want.items():
        got = [t for t, d in pairs if needle in d]
        assert got == [secs], (needle, got)


# ------------------------------------------------------------ failures after the pre-flight


STEPS = [
    ("build ", "container_check: build failed"),
    ("image inspect --format {{.Id}}", "container_check: image inspect failed"),
    ("image inspect --format {{json .}}", "container_check: image inspect failed"),
    (" create", "container_check: compose create failed"),
    ("-p moss ps -aq", "container_check: compose ps failed"),
    ("create --label moss-check=ref", "container_check: reference create failed"),
    ("start abc123", "container_check: container start failed"),
    ("wait abc123", "container_check: container wait failed"),
    ("logs abc123", "container_check: container logs failed"),
]


@pytest.mark.parametrize(("fail", "msg"), STEPS)
def test_p11_docker_step_failure_is_rc3_with_message_and_cleanup(tmp_path, fail, msg):
    # kills: S0083 S0084 S0086 S0089 S0090 S0092 S0097 S0110 S0371 S0378 S0379 S0380 S0381 S0382 S0383 S0389 S0391
    # S0392 S0393 S0394 S0395 S0396 S0405 S0407 S0410 S0431 S0433 S0434 S0435 S0436 S0437 S0438 S0446 S0449 S0450
    # S0451 S0462 S0463 S0473 S0475 S0476 S0477 S0478 S0547 S0548 S0555 S0557 S0558 S0559 S0560 S0561 S0562 S0568
    # S0570 S0571 S0572 S0573 S0574 S0575 S0584 S0586 S0587 S0588 S0589
    # `fail` also matches "compose ... create": the compose create line is the one containing " create" and "-p moss"
    r = Rig(tmp_path, fail=fail, VERRC=1, RMRC=1)
    proc = r.run()
    assert proc.returncode == 3, proc.stderr
    assert msg in proc.stderr.splitlines()
    assert "container_check: cleanup" in proc.stderr.splitlines()
    calls = r.calls()
    # the diagnostics dump runs on a failure, a failing `version`/`rm` must not stop the cleanup
    assert in_order(
        calls,
        [
            "version",
            "compose version",
            "ps -aq --filter label=com.docker.compose.project=moss",
            "rm -f ghi789",
            "volume rm moss_moss-data",
            "network rm moss_default",
        ],
    )
    assert list(r.scratch.iterdir()) == []


def test_p12_build_failure_prints_escaped_tail(tmp_path):
    # kills: S0373
    r = Rig(tmp_path, fail="build ")
    # a failing build prints nothing through the fake; use a build that prints then fails
    shim = r.docker.read_text(encoding="utf-8").replace('"build "*) printf', '"build "*) printf')
    r.docker.write_text(
        shim.replace(
            'echo "D $*" >> ',
            'case "$*" in "build "*) printf "line one\\nbad::line\\n" ; exit 1 ;; esac\necho "D $*" >> ',
            1,
        ),
        encoding="utf-8",
    )
    proc = r.run()
    assert proc.returncode == 3
    assert "build| line one" in proc.stderr
    assert "build| bad:\\:line" in proc.stderr


def test_p13_cleanup_rm_of_recorded_ids_survives_failing_rm(tmp_path):
    # kills: S0600
    r = Rig(tmp_path, RMRC=1, VERRC=1, WRC="1")  # smoke mismatch (rc 5) after both ids are recorded
    proc = r.run()
    assert proc.returncode == 5
    assert in_order(
        r.calls(),
        [
            "rm -f def456def456",
            "rm -f abc123",
            "ps -aq --filter label=com.docker.compose.project=moss",
            "rm -f ghi789",
            "volume rm moss_moss-data",
            "network rm moss_default",
        ],
    )


def test_p14_compose_ps_without_single_id_is_rc3(tmp_path):
    # kills: S0455 S0457 S0458 S0459 S0460 S0461
    r = Rig(tmp_path, CID="not-an-id")
    proc = r.run()
    assert proc.returncode == 3
    assert "container_check: compose ps gave no single container id" in proc.stderr.splitlines()
    assert not any(c.startswith("create --label") for c in r.calls())
    # the garbage is not handed to `rm`
    assert not any("rm -f not-an-id" in c for c in r.calls())


# ------------------------------------------------------------ policy on image / container


@pytest.mark.parametrize(
    ("rc", "want"), [({"image": 1}, 1), ({"image": 2}, 2), ({"container": 1}, 1), ({"container": 2}, 2)]
)
def test_p15_image_and_container_policy_rc_is_the_exit_code(tmp_path, rc, want):
    # kills: S0411 S0414 S0418 S0421 S0516 S0537 S0541 S0544
    r = Rig(tmp_path, rc=rc)
    proc = r.run()
    assert proc.returncode == want, proc.stderr
    assert not any(c.startswith("start") for c in r.calls())
    assert any(line.endswith(": unexpected") for line in proc.stdout.splitlines())


def test_p16_image_id_differs_is_rc1(tmp_path):
    # kills: S0526 S0528 S0529 S0530 S0534
    r = Rig(tmp_path, CIMG="sha256:other")
    proc = r.run()
    assert proc.returncode == 1
    assert "container_check: image id differs" in proc.stdout.splitlines()
    assert not any(c.startswith("start") for c in r.calls())


def test_p17_image_id_differs_keeps_policy_rc2(tmp_path):
    # kills: S0535
    r = Rig(tmp_path, CIMG="sha256:other", rc={"container": 2})
    proc = r.run()
    assert proc.returncode == 2
    assert "container_check: image id differs" in proc.stdout.splitlines()


@pytest.mark.parametrize(
    "fail",
    [
        "inspect --format {{json .}} abc123",
        "inspect --format {{json .}} def456def456",
        "inspect --format {{.Image}} abc123",
    ],
)
def test_p18_inspect_failure_is_rc3(tmp_path, fail):
    # kills: S0480 S0483 S0484 S0485 S0493 S0496 S0497 S0498 S0506 S0510 S0511
    r = Rig(tmp_path, fail=fail)
    proc = r.run()
    assert proc.returncode == 3
    assert not any(c.startswith("start") for c in r.calls())


# ------------------------------------------------------------------------------------------------ smoke


def test_p19_smoke_needs_exit_code_3_and_exact_stderr(tmp_path):
    r = Rig(tmp_path, WRC="1")
    proc = r.run()
    assert proc.returncode == 5
    assert "container_check: smoke mismatch rc=1 stderr=moss: database missing" in proc.stderr.splitlines()


def test_p20_smoke_stdout_must_be_empty(tmp_path):
    r = Rig(tmp_path, SOUT="x")
    assert r.run().returncode == 5


def test_p21_smoke_non_numeric_wait_result_is_minus_one(tmp_path):
    # kills: S0613
    r = Rig(tmp_path, WRC="oops")
    proc = r.run()
    assert proc.returncode == 5
    assert "container_check: smoke mismatch rc=-1 stderr=moss: database missing" in proc.stderr.splitlines()


# ------------------------------------------------------------------------------------------------ signals


@pytest.mark.parametrize(("sig", "rc"), [(signal.SIGINT, 130), (signal.SIGTERM, 143), (signal.SIGHUP, 129)])
def test_p22_signal_exit_codes_and_cleanup(tmp_path, sig, rc):
    # kills: S0139 S0140 S0141 S0142 S0143 S0144 S0145 S0146 S0147 S0148 S0149 S0150
    r = Rig(tmp_path, BS=3)
    argv = ["/bin/sh", str(r.script()), str(r.repo), str(r.policy)]
    env = {"PATH": "/usr/bin:/bin", "TMPDIR": str(r.scratch)}
    proc = subprocess.Popen(  # noqa: S603
        argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True
    )
    try:
        for _ in range(100):
            if any(c.startswith("build") for c in r.calls()):
                break
            time.sleep(0.1)
        os.kill(proc.pid, sig)  # only the shell; the trap runs when the (3 s) build call returns
        out, err = proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
    assert proc.returncode == rc, err
    assert "container_check: cleanup" in err.splitlines()
    assert in_order(r.calls(), ["rm -f ghi789", "volume rm moss_moss-data", "network rm moss_default"])
    assert list(r.scratch.iterdir()) == []


@pytest.mark.parametrize("rc", [1, 2])
def test_p23_compose_policy_rc_is_passed_through(tmp_path, rc):
    # kills: S0357
    proc = Rig(tmp_path, rc={"compose": rc}).run()
    assert proc.returncode == rc


def test_p24_compose_ps_failure_stops_at_its_own_message(tmp_path):
    # kills: S0448
    proc = Rig(tmp_path, fail="-p moss ps -aq").run()
    assert proc.returncode == 3
    assert "container_check: compose ps failed" in proc.stderr
    assert "no single container id" not in proc.stderr


# ------------------------------------------------------------ environment-dependent rows


@pytest.mark.skipif(os.geteuid() == 0, reason="root passes every -w test, so the rows cannot tell -r from -w")
def test_p25_policy_readable_but_not_writable_is_accepted(tmp_path):
    # kills: S0018
    r = Rig(tmp_path)
    r.policy.chmod(0o444)
    proc = r.run()
    assert proc.returncode == 0, proc.stderr


def test_p26_non_executable_docker_candidate_is_skipped(tmp_path):
    # kills: S0033
    r = Rig(tmp_path)
    plain = tmp_path / "docker-plain"
    plain.write_text(f'#!/bin/sh\necho "PLAIN $*" >> "{r.log}"\n', encoding="utf-8")
    plain.chmod(0o666)  # writable, not executable: only an -x test skips it, as root and as any other user
    proc = r.run(docker=f"{plain} {r.docker}")
    assert proc.returncode == 0, proc.stderr
    assert not any(x.startswith("PLAIN") for x in r.lines())


def test_p27_non_executable_cli_plugin_is_not_linked(tmp_path):
    # kills: S0170
    r = Rig(tmp_path)  # both plugin files exist with mode 0644: writable, not executable
    proc = r.run()
    assert proc.returncode == 0, proc.stderr
    assert "PL " in r.lines(), "the fake docker listed the plugin dir of the temp Docker config"


def test_p28_mktemp_failure_stops_with_rc1(tmp_path):
    # kills: S0001
    r = Rig(tmp_path)
    proc = r.run(tmpdir=tmp_path / "no-such-dir")
    assert proc.returncode == 1, proc.stderr
    assert r.calls() == []


def test_p29_second_signal_during_cleanup_is_not_trapped(tmp_path):
    # kills: S0071
    r = Rig(tmp_path, BS=3, RS=3)
    argv = ["/bin/sh", str(r.script()), str(r.repo), str(r.policy)]
    env = {"PATH": "/usr/bin:/bin", "TMPDIR": str(r.scratch)}
    proc = subprocess.Popen(  # noqa: S603
        argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True
    )
    try:
        for _ in range(100):
            if any(c.startswith("build") for c in r.calls()):
                break
            time.sleep(0.1)
        os.kill(proc.pid, signal.SIGTERM)  # the trap runs when the (3 s) build call returns
        for _ in range(200):
            if any(c.startswith("rm -f") for c in r.calls()):
                break
            time.sleep(0.1)
        os.kill(proc.pid, signal.SIGHUP)  # cleanup is now inside a (3 s) `rm`: the traps are cleared, default action
        proc.communicate(timeout=60)
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGKILL)
    assert proc.returncode == -signal.SIGHUP


# ------------------------------------------------------------ fix round 5: pins from the r4 co-gate


@pytest.mark.parametrize(("rc", "want"), [({}, 0), ({"container": 1}, 1)])
def test_p30_cleanup_goes_on_when_its_own_ps_fails(tmp_path, rc, want):
    # kills: S0105 (`|| true` -> `&& true`) and the removal of `|| true` after the cleanup `ps -aq`
    # a failing `ps` in the cleanup (dead daemon, timeout) must not stop `volume rm` / `network rm`
    r = Rig(tmp_path, rc=rc, PSFAIL=1)
    proc = r.run()
    assert proc.returncode == want, proc.stderr
    calls = r.calls()
    assert in_order(
        calls,
        [
            "rm -f def456def456",
            "rm -f abc123",
            "ps -aq --filter label=com.docker.compose.project=moss",
            "volume rm moss_moss-data",
            "network rm moss_default",
        ],
    )
    assert "rm -f ghi789" not in calls
    assert list(r.scratch.iterdir()) == []


HEX12 = "0123456789ab"

# (printed output, is it a valid container id): shared by the failed-create (p31) and the successful-create (p36) rows
ID_ROWS = [
    (HEX12, True),  # 12 = lower bound
    ("a1" * 32, True),  # 64 = upper bound
    ("0123456789abcdef" * 4, True),  # all 16 hex digits, 64 characters (`f` is the top of the range)
    ("ffffffffffff", True),  # 12 characters, only `f`
    ("0123456789a", False),  # 11
    ("a" * 65, False),  # 65
    ("def456", False),  # hex but short
    ("", False),
    ("Error response from daemon: boom", False),
    ("0123456789ab\n0123456789cd", False),  # two lines
    ("0123456789AB", False),  # upper case is not a container id
    ("0123456789ab; touch x", False),
    ("ghijklmnopqr", False),  # 12 characters, letters just past the hex range
]


@pytest.mark.parametrize(("out", "kept"), ID_ROWS)
def test_p31_failed_reference_create_keeps_only_a_valid_printed_id(tmp_path, out, kept):
    # kills: S0472 (`refid=""` removed -> the printed id is lost) and the mutants of its replacement: no validation
    # (garbage reaches `rm -f`), the hex range cut (`a-e`, `a-z`), `-ge 12`/`-le 64` changed, `&&` -> `||` in the bounds
    r = Rig(tmp_path, REFOUT=out, REFRC=1)
    proc = r.run()
    assert proc.returncode == 3, proc.stderr
    assert "container_check: reference create failed" in proc.stderr.splitlines()
    removed = [c for c in r.calls() if c.startswith("rm -f")]
    assert removed == ([f"rm -f {out}"] if kept else []) + ["rm -f abc123", "rm -f ghi789"]
    assert list(r.scratch.iterdir()) == []


HOSTILE = {
    "DOCKER_CONTEXT": "evil",
    "LD_PRELOAD": "/nonexistent/hostile.so",
    "BASH_ENV": "/nonexistent/hostile-env",
    "ENV": "/nonexistent/hostile-env",
    "DOCKER_HOST_EXTRA": "x",
    "DOCKER_CERT_PATH": "/nonexistent",
    "DOCKER_TLS_VERIFY": "1",
    "DOCKER_API_VERSION": "1.0",
    "XDG_CONFIG_HOME": "/nonexistent",
    "SECRET_TOKEN": "synthetic",
    "HOME": "/nonexistent-home",
    "DOCKER_CONFIG": "/nonexistent-docker-config",
}
SHELL_NOISE = {"PWD", "OLDPWD", "SHLVL", "_"}  # some /bin/sh add these themselves


@pytest.mark.parametrize("host", [None, "tcp://127.0.0.1:2375", ""])
def test_p32_dk_passes_exactly_the_allowed_environment(tmp_path, host):
    # kills: `env -i` removed, `PATH=/usr/bin:/bin` -> `PATH="$PATH"`, HOME / DOCKER_CONFIG dropped or changed,
    # `${DOCKER_HOST:+` -> `${DOCKER_HOST+` (empty DOCKER_HOST must not be passed), DOCKER_HOST dropped
    r = Rig(tmp_path)
    extra = {**HOSTILE, "PATH": "/usr/bin:/bin:/opt/hostile-bin"}
    if host is not None:
        extra["DOCKER_HOST"] = host
    # no rc check: on Linux the dynamic loader may print its warning for the hostile LD_PRELOAD into the smoke stderr
    r.run(env_extra=extra)
    envs = r.envs()
    assert len(envs) > 10
    want = {"PATH", "HOME", "DOCKER_CONFIG"} | ({"DOCKER_HOST"} if host else set())
    for env in envs:
        seen = {k: v for k, v in env.items() if k not in SHELL_NOISE}
        assert set(seen) == want, seen
        assert seen["PATH"] == "/usr/bin:/bin"
        assert seen["HOME"].startswith("/") and seen["HOME"] != HOSTILE["HOME"]  # the script's own temp dir
        assert seen["DOCKER_CONFIG"] == f"{seen['HOME']}/docker"
        if host:
            assert seen["DOCKER_HOST"] == host


@pytest.mark.parametrize(
    "serr",
    [
        "moss: database missing\nextra\n",
        "moss: database missing",
        "extra\nmoss: database missing\n",
        "moss: database missing\n\n",
    ],
)
def test_p33_smoke_stderr_is_exactly_one_line(tmp_path, serr):
    # kills: `cmp -s` replaced by a looser test (grep for the text, first line only, no trailing newline)
    r = Rig(tmp_path, SERR=serr)
    proc = r.run()
    assert proc.returncode == 5, proc.stdout
    assert "container_check: OK" not in proc.stdout
    assert any(x.startswith("container_check: smoke mismatch rc=3 stderr=") for x in proc.stderr.splitlines())


def test_p34_build_and_compose_config_flags(tmp_path):
    # kills: `--no-cache` / `--pull=false` dropped from the build, `--no-interpolate` / `--no-env-resolution` dropped
    r = Rig(tmp_path)
    assert r.run().returncode == 0
    builds = [c for c in r.calls() if c.startswith("build")]
    assert builds == [f"build --no-cache --pull=false -t moss:local {r.repo}"]
    configs = [c for c in r.calls() if " config " in c]
    assert len(configs) == 1
    assert configs[0].startswith("compose -f ")
    assert configs[0].endswith(" --profile * config --format json --no-interpolate --no-env-resolution")


def test_p35_executable_cli_plugins_are_linked_into_the_temp_docker_config(tmp_path):
    # kills: S0172 (`ln -s` removed) and a link to the wrong target
    r = Rig(tmp_path, plugins_exec=True)
    assert r.run().returncode == 0
    lines = r.lines()
    assert "PL docker-buildx docker-compose " in lines
    assert f"PLL docker-compose {r.plugins}/docker-compose" in lines
    assert f"PLL docker-buildx {r.plugins}/docker-buildx" in lines


# ------------------------------------------------------------ fix round 6: reference id on success, python isolation


@pytest.mark.parametrize(("out", "valid"), ID_ROWS)
def test_p36_successful_reference_create_must_print_a_valid_id(tmp_path, out, valid):
    # kills: the new check after a successful create removed / negated / left out, `refid=""` before the exit removed,
    # its message or rc changed, and the shared `valid_id` bounds and hex range (same rows as p31)
    r = Rig(tmp_path, REFOUT=out, REFRC=0)
    proc = r.run()
    removed = [c for c in r.calls() if c.startswith("rm -f")]
    if valid:
        assert proc.returncode == 0, proc.stderr
        assert "container_check: OK" in proc.stdout
        assert removed == [f"rm -f {out}", "rm -f abc123", "rm -f ghi789"]
        assert f"inspect --format {{{{json .}}}} {out}" in r.calls()
    else:
        assert proc.returncode == 3, proc.stderr
        assert "container_check: reference create gave no valid container id" in proc.stderr.splitlines()
        assert "container_check: reference create failed" not in proc.stderr
        assert removed == ["rm -f abc123", "rm -f ghi789"]
        assert not any(c.startswith(("inspect", "start")) for c in r.calls())
    assert list(r.scratch.iterdir()) == []


HOOK = """import os, sys
with open(os.environ["PLANT_MARKER"], "a", encoding="utf-8") as f:
    f.write(" ".join(sys.orig_argv) + "\\n")
"""


def test_p37_every_python_call_runs_isolated(tmp_path):
    # kills: `-I` dropped from the version probe, the policy run, or the smoke-line filter. A `sitecustomize.py` on
    # PYTHONPATH writes a marker (with the python command line) when a python starts without `-I`.
    plant = tmp_path / "plant"
    plant.mkdir()
    (plant / "sitecustomize.py").write_text(HOOK, encoding="utf-8")
    control = tmp_path / "control-marker"
    subprocess.run(  # noqa: S603
        [sys.executable, "-c", "pass"],
        env={"PYTHONPATH": str(plant), "PLANT_MARKER": str(control)},
        check=True,
        timeout=60,
    )
    assert control.exists(), "wrong-reason guard: the planted hook must run for a python without -I"
    marker = tmp_path / "marker"
    # a smoke mismatch (rc 5) reaches all three python calls: probe, policy steps, smoke-line filter
    r = Rig(tmp_path, SERR="other\n")
    proc = r.run(env_extra={"PYTHONPATH": str(plant), "PLANT_MARKER": str(marker)})
    assert proc.returncode == 5, proc.stderr
    assert any(x.startswith("container_check: smoke mismatch rc=3 stderr=other") for x in proc.stderr.splitlines())
    assert not marker.exists(), marker.read_text(encoding="utf-8") if marker.exists() else ""


# ------------------------------------------------------------ part 0k-1: pins from the sweep re-run on b4d28fc
# Equivalent survivors of that sweep (no pin, proof in the report): S0069 `imgid=""` (read only after its assignment),
# S0085 S0091 S0098 S0111 S0119 S0127 (`|| true` -> `&& true`: errexit ignores a failing non-final member of an AND-OR
# list and `true` cannot fail), S0135 (`exit "$status"` in the EXIT trap: a trap without `exit` keeps the status),
# S0562 (a failing sole `[ ]` under `set -e` exits 1, the same value the right branch assigned).


@pytest.mark.parametrize("fail", ["volume rm", "network rm"])
def test_p38_cleanup_goes_on_when_volume_or_network_rm_fails(tmp_path, fail):
    # kills: S0118 S0126 (`|| true` removed after the cleanup `volume rm` / `network rm`)
    r = Rig(tmp_path, fail=fail)
    proc = r.run()
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "container_check: OK\n"
    assert in_order(r.calls(), ["volume rm moss_moss-data", "network rm moss_default"])
    assert list(r.scratch.iterdir()) == [], "the temp dir is removed although the last docker call failed"


def test_p39_only_the_first_executable_plugin_dir_is_linked(tmp_path):
    # kills: S0176 (`break` removed: a second `ln -s` onto the existing link fails under `set -e`)
    r = Rig(tmp_path, plugins_exec=True)
    second = tmp_path / "plugins2"
    second.mkdir()
    for name in ("docker-compose", "docker-buildx"):
        write_exec(second / name, "#!/bin/sh\n")
    r.more_plugin_dirs = [second]
    proc = r.run()
    assert proc.returncode == 0, proc.stderr
    lines = r.lines()
    assert f"PLL docker-compose {r.plugins}/docker-compose" in lines
    assert f"PLL docker-buildx {r.plugins}/docker-buildx" in lines


COMPOSE_CALLS = [
    r"compose -f (?P<t>\S+)/compose\.yaml --project-directory (?P=t) --profile \* config --format json "
    r"--no-interpolate --no-env-resolution",
    r"compose -f (?P<t>\S+)/compose\.yaml --project-directory (?P=t) -p moss --progress quiet create",
    r"compose -f (?P<t>\S+)/compose\.yaml --project-directory (?P=t) -p moss ps -aq",
]


def test_p40_compose_calls_have_exactly_the_expected_arguments(tmp_path):
    # kills: S0187 (`shift` removed in `dkc`: the timeout number leaks into the compose arguments); also N18/N19 of the
    # 0h gate (`-f` and `--project-directory` both point at the one temp copy, never at the repo)
    r = Rig(tmp_path)
    assert r.run().returncode == 0
    got = [c for c in r.calls() if c.startswith("compose -f ")]
    assert len(got) == len(COMPOSE_CALLS), got
    for call, pattern in zip(got, COMPOSE_CALLS, strict=True):
        assert re.fullmatch(pattern, call), call
    assert not any(str(r.repo) in c for c in got)


def test_p41_policy_output_is_printed_only_on_a_deviation(tmp_path):
    # kills: S0316 (`[ "$prc" -eq 0 ] ||` removed: the policy's own lines are printed on success as well)
    r = Rig(tmp_path)
    r.policy.write_text("import sys\nprint(f'{sys.argv[1]}: noise')\n", encoding="utf-8")
    proc = r.run()
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == "container_check: OK\n"


def test_p42_compose_config_failure_is_rc3_with_message_before_the_build(tmp_path):
    # kills: S0361 (message removed), S0363 (`exit 3` removed), S0364 S0365 S0366 (`exit 3` -> 0 / 4 / 2)
    r = Rig(tmp_path, fail=" config ")
    proc = r.run()
    assert proc.returncode == 3, proc.stderr
    assert "container_check: compose config failed" in proc.stderr.splitlines()
    assert not any(c.startswith(("build", "create")) for c in r.calls())
    assert list(r.scratch.iterdir()) == []
