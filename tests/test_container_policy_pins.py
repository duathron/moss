"""Part 0h, fix round 3: pins from the mutation sweep of `scripts/container_policy.py` at 287fee9.

Each test kills mutants of the policy that the first test round left alive; the comment above each group (and the
test name) lists the mutant ids it kills (P0071 and so on, ids of the sweep ledger). Mutants proven equivalent are
named in the comments only where a pin sits next to them and need no test. The policy file is loaded as its own module
and the CLI is run as `python3 -I scripts/container_policy.py <mode> ...`. All data is synthetic.
"""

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

_spec = importlib.util.spec_from_file_location("container_policy_pins", POLICY)
assert _spec is not None
assert _spec.loader is not None
pol = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pol)

CONTAINER = json.loads((HAND / "container.json").read_text(encoding="utf-8"))
IMAGE = json.loads((HAND / "image.json").read_text(encoding="utf-8"))
MISSING = pol._MISSING
MAX_BYTES = 1024 * 1024


def run(*args):
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(POLICY), *map(str, args)],
        capture_output=True,
        check=False,
        timeout=30,
    )
    return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")


def wjson(tmp_path, doc, name="in.json"):
    path = tmp_path / name
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def host(**kw):
    doc = copy.deepcopy(CONTAINER)
    doc["HostConfig"].update(kw)
    return doc


# ---- field lists: a listed field is compared with the recorded model, never with the reference
# (P0071-78, 0082-94, 0467-0514)
MODEL = pol.project("container", CONTAINER)


@pytest.mark.parametrize(
    ("section", "key", "value"),
    [
        ("HostConfig", "GroupAdd", ["x"]),
        ("HostConfig", "Init", True),
        ("HostConfig", "VolumesFrom", ["c"]),
        ("HostConfig", "Mounts", [{"Type": "volume", "Target": "/data"}]),
        ("Config", "Entrypoint", ["x"]),
        ("Config", "Healthcheck", {"Test": ["CMD", "x"]}),
    ],
)
def test_listed_container_field_is_judged_by_the_model_even_when_the_reference_agrees(section, key, value):
    doc = copy.deepcopy(CONTAINER)
    doc[section][key] = value
    ref = copy.deepcopy(doc)
    got = [v for v in pol.container_violations(doc, ref, MODEL, {}) if not v.startswith("invariant")]
    verb = "differs" if MODEL[section].get(key) is not None else "unexpected"
    assert got == [f"{section}.{key}: {verb}"]


def test_listed_image_field_shell_is_judged_by_the_model():
    doc = copy.deepcopy(IMAGE)
    doc["Config"]["Shell"] = ["x"]
    got = [v for v in pol.image_violations(doc, pol.project("image", IMAGE)) if not v.startswith("invariant")]
    assert got == ["Config.Shell: unexpected"]


# ---- unknown kind (P0187/0188/0663/1590/1591, 0229/0232/0691-0699/0709-0711/1223/1224, 0703)
@pytest.mark.parametrize("kind", ["", "im", "imagex", "bogus", "compos", "composex", "cont", "containerx", "ima"])
def test_unknown_kind_raises_value_error_kind(kind):
    with pytest.raises(ValueError, match=r"^kind$"):
        pol.project(kind, {"HostConfig": {}, "Config": {}})
    with pytest.raises(ValueError, match=r"^kind$"):
        pol.invariant_violations(kind, {})


def test_project_container_without_mounts_has_no_mounts_key():
    assert pol.project("container", {"HostConfig": {}, "Config": {}}) == {"HostConfig": {}, "Config": {}}


# ---- _get (P1041/1043/1749)
def test_get_contract():
    assert pol._get({"a": "b"}, "a", "b") is MISSING
    assert pol._get({"a": [1]}, "a", "b") is MISSING
    assert pol._get({"a": None}, "a", "b") is MISSING
    assert pol._get({}, "a") is MISSING
    assert pol._get({"a": {"b": 1}}, "a", "b") == 1


# ---- _inv_binds (P0546/1063/1756/2020; P1066 is equivalent)
@pytest.mark.parametrize(
    "binds", [{"moss_moss-data:/data": 1}, [5], ["_v:/data"], [".v:/data"], ["-v:/data"], [":/data"]]
)
def test_binds_rejects(binds):
    assert pol._inv_binds({"HostConfig": {"Binds": binds}}) is False


def test_binds_accepts_the_named_volume():
    assert pol._inv_binds({"HostConfig": {"Binds": ["moss_moss-data:/data:rw"]}}) is True


# ---- _inv_namespaces (P1079/1085/1543/1545/1767)
def ns(**kw):
    base = {"PidMode": "", "IpcMode": "private", "UTSMode": "", "UsernsMode": ""}
    base.update(kw)
    return {"HostConfig": base}


def test_namespaces_return_exactly_false_or_true():
    assert pol._inv_namespaces(ns(PidMode=5)) is False
    assert pol._inv_namespaces(ns(PidMode="host")) is False
    assert pol._inv_namespaces(ns(IpcMode="container:abc")) is False
    assert pol._inv_namespaces(ns()) is True


@pytest.mark.parametrize("value", ["hostile", "ho", "h", "", "ho\u017ft"])
def test_namespaces_host_is_an_exact_lowercase_match(value):
    assert pol._inv_namespaces(ns(PidMode=value)) is True


# ---- _inv_mounts (P0570/0571/0577-0579/0586-0588/1098/1102/1110/1113/1117/1121/1551/1557)
def mounts_doc(mounts=None, declared=None, **mount_kw):
    m = {"Type": "volume", "Destination": "/data", "Name": "moss_moss-data"}
    m.update(mount_kw)
    doc = {"Mounts": [m] if mounts is None else mounts, "HostConfig": {}}
    if declared is not None:
        doc["HostConfig"]["Mounts"] = declared
    return doc


GOOD_DECL = {"Type": "volume", "Target": "/data"}


@pytest.mark.parametrize(
    "doc",
    [
        mounts_doc(mounts=[5]),
        mounts_doc(mounts={"a": 1}),
        mounts_doc(Type="vol"),
        mounts_doc(Destination="/dat"),
        mounts_doc(Name=""),
        mounts_doc(Name=5),
        mounts_doc(declared={"x": 1}),
        mounts_doc(declared=[GOOD_DECL, GOOD_DECL]),
        mounts_doc(declared=[5]),
        mounts_doc(declared=[{"Type": "vol", "Target": "/data"}]),
        mounts_doc(declared=[{"Type": "volume", "Target": "/dat"}]),
    ],
)
def test_mounts_rejects_with_false(doc):
    assert pol._inv_mounts(doc) is False


def test_mounts_accepts():
    assert pol._inv_mounts(mounts_doc()) is True
    assert pol._inv_mounts(mounts_doc(declared=[GOOD_DECL])) is True


# ---- _inv_limits (P0593/1135/1565/1566)
def lim(mem, swap, pids):
    return {"HostConfig": {"Memory": mem, "MemorySwap": swap, "PidsLimit": pids}}


def test_limits_boundaries():
    assert pol._inv_limits(lim(0, 0, 64)) is False
    assert pol._inv_limits(lim(64, 64, 0)) is False
    assert pol._inv_limits(lim(1, 1, 1)) is True


# ---- _inv_cgroupns (P1147-1149/1584)
@pytest.mark.parametrize(
    ("value", "ok"),
    [
        ("private", True),
        ("host", False),
        (" HOST ", False),
        ("hostile", True),
        ("ho", True),
        ("h", True),
        ("", True),
        ("ho\u017ft", True),
    ],
)
def test_cgroupns_host_is_an_exact_lowercase_match(value, ok):
    assert pol._inv_cgroupns({"HostConfig": {"CgroupnsMode": value}}) is ok


# ---- _same / diff / drop_unset / _drop_ignored (P0199-0203/0667-0673/1192/1603/1198/1199/1795/0718)
def test_same_compares_types_inside_containers():
    assert pol._same({"a": 1}, {"a": True}) is False
    assert pol._same([1], [True]) is False
    assert pol._same(1, "1") is False
    assert pol._same({"a": 1, "b": 2}, {"a": 1, "b": 3}) is False
    assert pol._same({"a": [1]}, {"a": [1]}) is True


def test_same_dict_keys_must_match_in_both_directions():
    assert pol._same({"a": 1}, {"a": 1, "b": 2}) is False
    assert pol._same({"a": 1, "b": 2}, {"a": 1}) is False
    assert pol._same({"a": 1}, {"b": 1}) is False
    assert pol._same({"a": 1, "b": 2}, {"b": 2, "a": 1}) is True


@pytest.mark.parametrize("change", ["extra", "missing"])
def test_actual_mounts_entry_with_an_extra_or_missing_key_is_a_violation(change):
    doc = copy.deepcopy(CONTAINER)
    if change == "extra":
        doc["Mounts"][0]["Extra"] = "x"
    else:
        del doc["Mounts"][0]["Propagation"]
    got = [
        v for v in pol.container_violations(doc, copy.deepcopy(CONTAINER), MODEL, {}) if not v.startswith("invariant")
    ]
    assert got == ["Mounts: differs"]


def test_diff_orders_paths_and_accepts_mixed_key_types():
    many_a = {f"k{i:02d}": 1 for i in range(30)}
    many_b = {f"k{i:02d}": 2 for i in range(30)}
    assert pol.diff(many_a, many_b) == [f"k{i:02d}: differs" for i in range(30)]
    assert pol.diff({1: 1, "a": 1}, {1: 2, "a": 2}) == ["1: differs", "a: differs"]


def test_drop_unset_path_is_kept_three_levels_deep():
    assert pol.drop_unset({"a": {"b": {"c": []}}}, ("a.b.c",)) == {"a": {"b": {}}}


def test_drop_ignored_tolerates_missing_or_non_dict_sections():
    assert pol._drop_ignored({}, {"Config.Hostname": "x"}) == {}
    assert pol._drop_ignored({"Config": 5}, {"Config.Hostname": "x"}) == {"Config": 5}


# ---- files mode (P1241/1249/1650/1651/1812/1814/1910/1966/1986/1988/2028)
def clean(root):
    (root / "compose.yaml").write_text("name: moss\n", encoding="utf-8")
    (root / "Dockerfile").write_text("FROM x\n", encoding="utf-8")
    (root / ".dockerignore").write_text("*\n", encoding="utf-8")
    return root


def test_files_casefolded_forbidden_prefix(tmp_path):
    clean(tmp_path)
    (tmp_path / "compo\u017fe.yml").write_text("x", encoding="utf-8")
    assert run("files", tmp_path) == (1, "files: compo\u017fe.yml: unexpected\n", "")


@pytest.mark.parametrize("name", ["Dockerfile", ".dockerignore"])
def test_files_include_tripwire_is_only_for_compose_yaml(tmp_path, name):
    clean(tmp_path)
    (tmp_path / name).write_text("include: x\n", encoding="utf-8")
    assert run("files", tmp_path) == (0, "files policy: OK\n", "")


def test_files_compose_size_limit_is_inclusive_and_read_whole(tmp_path):
    clean(tmp_path)
    (tmp_path / "compose.yaml").write_bytes(b"#" * MAX_BYTES)
    assert run("files", tmp_path) == (0, "files policy: OK\n", "")
    (tmp_path / "compose.yaml").write_bytes(b"#" * (MAX_BYTES - 9) + b"\ninclude:")
    assert run("files", tmp_path) == (1, "files: compose.yaml: unexpected\n", "")
    (tmp_path / "compose.yaml").write_bytes(b"#" * (MAX_BYTES + 1))
    assert run("files", tmp_path) == (2, "files policy: input unreadable\n", "")


def test_files_compose_invalid_utf8_is_replaced_not_unreadable(tmp_path):
    clean(tmp_path)
    (tmp_path / "compose.yaml").write_bytes(b"\xff\nname: moss\n")
    assert run("files", tmp_path) == (0, "files policy: OK\n", "")


# ---- _depth (P1976/1977/1994/1995/1999/2000/2001/2002)
def nest(levels, kind, leaf="[]"):
    inner = leaf
    for i in range(levels):
        use_list = kind == "list" or (kind == "alt" and i % 2 == 0)
        inner = f"[{inner}]" if use_list else f'{{"a":{inner}}}'
    return '{"a":' + inner + "}"


@pytest.mark.parametrize("kind", ["list", "alt", "dict"])
def test_depth_limit_is_64_inclusive_for_lists_and_dicts(tmp_path, kind):
    ok = tmp_path / "ok.json"
    deep = tmp_path / "deep.json"
    ok.write_text(nest(62, kind), encoding="utf-8")  # root + "a" value + 62 = 64 levels... see below
    deep.write_text(nest(63, kind), encoding="utf-8")
    rc_ok, _, _ = run("compose", ok)
    rc_deep, out, _ = run("compose", deep)
    assert rc_ok == 1
    assert (rc_deep, out) == (2, "compose policy: input unreadable\n")


def test_depth_counts_containers_not_scalars(tmp_path):
    path = tmp_path / "leaf.json"
    path.write_text('{"a":' + "[" * 63 + "1" + "]" * 63 + "}", encoding="utf-8")
    assert run("compose", path)[0] == 1
    path.write_text('{"a":' + "[" * 64 + "]" * 64 + "}", encoding="utf-8")
    assert run("compose", path)[0] == 2
    path.write_text('{"a":' + "[" * 63 + "]" * 63 + "}", encoding="utf-8")
    assert run("compose", path)[0] == 1


# ---- argument handling, labels, record (many)
VALID = {}


@pytest.fixture
def valid(tmp_path):
    d = tmp_path / "repo"
    d.mkdir()
    clean(d)
    comp = wjson(tmp_path, json.loads((FIX / "compose.json").read_text(encoding="utf-8")), "compose.json")
    cont = wjson(tmp_path, CONTAINER, "container.json")
    ref = wjson(tmp_path, json.loads((FIX / "reference.json").read_text(encoding="utf-8")), "reference.json")
    img = wjson(tmp_path, IMAGE, "image.json")
    di = tmp_path / "di"
    di.write_text(pol.ALLOWED_DOCKERIGNORES[0], encoding="utf-8")
    df = tmp_path / "df"
    df.write_bytes(pol.ALLOWED_DOCKERFILES[0].encode("utf-8"))
    return {
        "files": [d],
        "compose": [comp],
        "container": [cont, ref],
        "image": [img],
        "dockerignore": [di],
        "dockerfile": [df],
        "record": ["compose", comp],
    }


def test_valid_args_baseline(valid):
    for mode, args in valid.items():
        assert run(mode, *args)[0] in (0, 1), mode


def test_extra_argument_is_unreadable_in_every_mode(valid):
    for mode, args in valid.items():
        assert run(mode, *args, "extra") == (2, f"{mode} policy: input unreadable\n", ""), mode
    assert run("record", "bogus", valid["record"][1]) == (2, "record policy: input unreadable\n", "")
    assert run("record", "compose") == (2, "record policy: input unreadable\n", "")


def test_mode_must_match_exactly(valid):
    for mode, args in valid.items():
        for variant in (mode + "x", mode[:-1], mode[:2], ""):
            assert run(variant, *args) == (2, "policy: input unreadable\n", ""), (mode, variant)
    assert run("bogus", "compose", valid["record"][1]) == (2, "policy: input unreadable\n", "")


def test_label_is_printed_only_for_known_modes(valid):
    assert run() == (2, "policy: input unreadable\n", "")
    assert run("evil") == (2, "policy: input unreadable\n", "")
    for mode in pol.MODES:
        assert run(mode) == (2, f"{mode} policy: input unreadable\n", ""), mode


def test_sections_must_be_objects_in_image_and_record(tmp_path):
    p = wjson(tmp_path, {"Config": []})
    assert run("image", p) == (2, "image policy: input unreadable\n", "")
    assert run("record", "image", p)[0] == 2
    assert run("record", "container", wjson(tmp_path, {"HostConfig": [], "Config": {}}, "a.json"))[0] == 2
    assert run("record", "container", wjson(tmp_path, {"HostConfig": {}, "Config": []}, "b.json"))[0] == 2


def test_record_output_is_indented_sorted_json_with_newline(tmp_path):
    p = wjson(tmp_path, {"Config": {"User": "u", "Cmd": ["a"]}})
    want = '{\n  "Config": {\n    "Cmd": [\n      "a"\n    ],\n    "User": "u"\n  }\n}\n'
    assert run("record", "image", p) == (0, want, "")


# ---- in-process main / helpers (P0305 stays equivalent)
# (P0890, P1273, P1279, 1298-1302, 1308-1313, 1829/30, 1839/40, 2029, 2032-2035)
def test_main_return_codes_in_process(tmp_path, capsys):
    p = wjson(tmp_path, {"Config": {"User": "u"}})
    assert pol.main(["record", "image", str(p)]) == 0
    capsys.readouterr()


def test_load_json_raises_unreadable(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{", encoding="utf-8")
    with pytest.raises(pol.Unreadable):
        pol.load_json(bad)


def test_need_sections_raises_unreadable():
    with pytest.raises(pol.Unreadable):
        pol._need_sections({"a": []}, ("a",))


@pytest.mark.parametrize(
    ("mode", "args_key", "patch"),
    [
        ("container", "container", {"EXPECTED_CONTAINER": None}),
        ("container", "container", {"IGNORED": None}),
        ("container", "container", {"EXPECTED_CONTAINER": None, "IGNORED": None}),
        ("image", "image", {"EXPECTED_IMAGE": None}),
    ],
)
def test_not_recorded_is_rc_2_with_its_message(valid, capsys, monkeypatch, mode, args_key, patch):
    for k, v in patch.items():
        monkeypatch.setattr(pol, k, v)
    rc = pol.main([mode, *map(str, valid[args_key])])
    assert (rc, capsys.readouterr().out) == (2, f"{mode} policy: not recorded\n")


def test_report_dedupes_lines(capsys):
    assert pol._report("m", ["a", "a", "b"]) == 1
    assert capsys.readouterr().out == "m: a\nm: b\n"


def test_dockerignore_lone_cr_is_a_difference():
    text = pol.ALLOWED_DOCKERIGNORES[0].replace("!uv.lock", "!uv.lo\rck")
    assert pol.dockerignore_violations(text) == ["content: differs"]


def test_escape_keeps_private_use_characters():
    assert pol.escape("\ue000") == "\ue000"


@pytest.mark.parametrize("run_name", ["__main__x", "__main_", "main", "__"])
def test_script_entry_runs_only_as_exactly_main(run_name):
    code = f"import runpy; runpy.run_path({str(POLICY)!r}, run_name={run_name!r})"
    proc = subprocess.run(  # noqa: S603
        [sys.executable, "-I", "-c", code], capture_output=True, check=False, timeout=30
    )
    assert (proc.returncode, proc.stdout) == (0, b"")
