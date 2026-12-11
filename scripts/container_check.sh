#!/bin/sh
# Container check (part 0h). Usage: container_check.sh <repo-dir> <policy.py>
# Exit codes: 0 OK | 1 policy deviation | 2 unreadable input or policy rc 2 | 3 build/compose/docker failure
#             4 pre-flight refusal | 5 smoke mismatch.
# CI runs main's copy of this script and of the policy against the PR. Compose is only used to create, never to delete.
# PR-controlled text (build output, container stderr) is printed only escaped, and never as a workflow command.
set -eu

if [ "$#" -ne 2 ]; then
    echo "container_check: usage: container_check.sh <repo-dir> <policy.py>" >&2
    exit 2
fi
repo=$1
policy=$2
if [ ! -d "$repo" ] || [ ! -r "$policy" ]; then
    echo "container_check: repo directory or policy unreadable" >&2
    exit 2
fi

# Fixed candidate lists, never PATH. Python must be >= 3.12 (the policy's syntax level); /usr/bin/python3 is the
# runner's 3.12, the second candidate only matters on a Mac where /usr/bin/python3 is older.
DOCKER=""
for candidate in /usr/bin/docker /usr/local/bin/docker /opt/homebrew/bin/docker; do
    if [ -x "$candidate" ]; then
        DOCKER=$candidate
        break
    fi
done
PY=""
for candidate in /usr/bin/python3 /opt/homebrew/bin/python3; do
    if [ -x "$candidate" ] && "$candidate" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
        PY=$candidate
        break
    fi
done
if [ -z "$DOCKER" ] || [ -z "$PY" ] || [ ! -x /usr/bin/timeout ]; then
    echo "container_check: docker, python3 (>= 3.12) or /usr/bin/timeout missing" >&2
    exit 3
fi

umask 077
tmp=$(mktemp -d)
armed=0
cid=""
refid=""
imgid=""

cleanup() {
    status=$?
    trap - EXIT INT TERM HUP
    if [ "$armed" = 1 ]; then
        echo "container_check: cleanup" >&2
        if [ "$status" -ne 0 ]; then
            dk 30 version >&2 2>/dev/null || true
            dk 30 compose version >&2 2>/dev/null || true
        fi
        # Only recorded ids, the containers of the (pre-flight proven empty) moss project label, then literal names.
        for id in $refid $cid; do
            dk 60 rm -f "$id" >/dev/null 2>&1 || true
        done
        left=$(dk 60 ps -aq --filter label=com.docker.compose.project=moss 2>/dev/null || true)
        for id in $left; do
            dk 60 rm -f "$id" >/dev/null 2>&1 || true
        done
        dk 60 volume rm moss_moss-data >/dev/null 2>&1 || true
        dk 60 network rm moss_default >/dev/null 2>&1 || true
    fi
    rm -rf "$tmp"
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

# Fresh, empty Docker config: no planted plugins, no credentials, no contexts. The plugins are linked from fixed paths.
mkdir -p "$tmp/docker/cli-plugins"
for plugin in docker-compose docker-buildx; do
    for dir in /usr/libexec/docker/cli-plugins /usr/lib/docker/cli-plugins /usr/local/libexec/docker/cli-plugins \
        /usr/local/lib/docker/cli-plugins /opt/homebrew/lib/docker/cli-plugins \
        /Applications/OrbStack.app/Contents/MacOS/xbin; do
        if [ -x "$dir/$plugin" ]; then
            ln -s "$dir/$plugin" "$tmp/docker/cli-plugins/$plugin"
            break
        fi
    done
done

# dk <timeout-seconds> <docker args...>. DOCKER_CONTEXT is not passed on (fails closed); DOCKER_HOST is.
dk() {
    secs=$1
    shift
    /usr/bin/timeout "$secs" env -i PATH=/usr/bin:/bin HOME="$tmp" DOCKER_CONFIG="$tmp/docker" \
        ${DOCKER_HOST:+"DOCKER_HOST=$DOCKER_HOST"} "$DOCKER" "$@"
}

# compose <timeout> [-p moss] <compose args...>: always the temp copy of compose.yaml.
dkc() {
    secs=$1
    shift
    dk "$secs" compose -f "$tmp/compose.yaml" --project-directory "$tmp" "$@"
}

valid_id() { # a container id: one line of lower-case hex, 12 to 64 characters
    case $1 in
    *[!0-9a-f]*) return 1 ;;
    esac
    [ "${#1}" -ge 12 ] && [ "${#1}" -le 64 ]
}

neutralise() { # stdin -> stdout: no `::` can survive (workflow commands)
    sed -e ':a' -e 's/::/:\\:/' -e 'ta'
}

# ------------------------------------------------------------------------------------------------ pre-flight
# Four queries, each rc checked on its own. A failed query is rc 3; anything found is rc 4 and nothing is deleted.
found=0
query_failed() {
    echo "container_check: pre-flight query failed" >&2
    exit 3
}
dk 60 ps -aq --filter label=com.docker.compose.project=moss >"$tmp/q1" 2>"$tmp/q1.err" || query_failed
dk 60 volume ls --format '{{.Name}}' --filter name=moss_moss-data >"$tmp/q2" 2>"$tmp/q2.err" || query_failed
dk 60 network ls --format '{{.Name}}' --filter name=moss_default >"$tmp/q3" 2>"$tmp/q3.err" || query_failed
dk 60 ps -aq --filter label=moss-check=ref >"$tmp/q4" 2>"$tmp/q4.err" || query_failed
[ ! -s "$tmp/q1" ] || found=1
[ ! -s "$tmp/q4" ] || found=1
grep -Fxq moss_moss-data "$tmp/q2" && found=1
grep -Fxq moss_default "$tmp/q3" && found=1
if [ "$found" = 1 ]; then
    echo "container_check: moss project or moss-check reference already exists on this daemon, refusing" >&2
    exit 4
fi
armed=1

# pol <mode> <args...>: runs the policy; sets prc, keeps its lines in $tmp/pol.out
pol() {
    set +e
    "$PY" -I "$policy" "$@" >"$tmp/pol.out" 2>"$tmp/pol.err"
    prc=$?
    set -e
    [ "$prc" -eq 0 ] || cat "$tmp/pol.out"
}

# ------------------------------------------------------------------------------------------------------ steps
# 1. files, dockerfile, dockerignore (cheap, before anything runs)
worst=0
pol_step() {
    pol "$@"
    case $prc in
    0) ;;
    1) [ "$worst" -eq 2 ] || worst=1 ;;
    *) worst=2 ;;
    esac
}
pol_step files "$repo"
pol_step dockerfile "$repo/Dockerfile"
pol_step dockerignore "$repo/.dockerignore"
[ "$worst" -eq 0 ] || exit "$worst"

# 2. compose model, on a copy: config and create parse the same bytes. No -p, so the file's `name:` stays visible.
cp "$repo/compose.yaml" "$tmp/compose.yaml"
if ! dkc 60 --profile '*' config --format json --no-interpolate --no-env-resolution \
    >"$tmp/compose.json" 2>"$tmp/compose.err"; then
    echo "container_check: compose config failed" >&2
    exit 3
fi
pol compose "$tmp/compose.json"
[ "$prc" -eq 0 ] || exit "$prc"

# 3. build
if ! dk 1500 build --no-cache --pull=false -t moss:local "$repo" >"$tmp/build.out" 2>&1; then
    echo "container_check: build failed" >&2
    tail -n 40 "$tmp/build.out" | LC_ALL=C tr -cd '[:print:]\n' | neutralise | sed -e 's/^/build| /' >&2
    exit 3
fi

# 4. image
imgid=$(dk 60 image inspect --format '{{.Id}}' moss:local) || {
    echo "container_check: image inspect failed" >&2
    exit 3
}
dk 60 image inspect --format '{{json .}}' "$imgid" >"$tmp/image.json" 2>/dev/null || {
    echo "container_check: image inspect failed" >&2
    exit 3
}
pol image "$tmp/image.json"
[ "$prc" -eq 0 ] || exit "$prc"

# 5. create with compose; the id comes from `ps -aq`
if ! dkc 120 -p moss --progress quiet create >"$tmp/create.out" 2>"$tmp/create.err"; then
    echo "container_check: compose create failed" >&2
    exit 3
fi
dkc 60 -p moss ps -aq >"$tmp/ps.out" 2>/dev/null || {
    echo "container_check: compose ps failed" >&2
    exit 3
}
cid=$(cat "$tmp/ps.out")
case $cid in
*[!0-9a-f]* | "")
    echo "container_check: compose ps gave no single container id" >&2
    cid=""
    exit 3
    ;;
esac

# 6. reference container, recorded for the trap at once
refid=$(dk 60 create --label moss-check=ref --network none moss:local 2>/dev/null) || {
    # docker may print the id and then fail (timeout kill after the create): keep it for the cleanup, but only a
    # valid container id; anything else is dropped, never passed on
    valid_id "$refid" || refid=""
    echo "container_check: reference create failed" >&2
    exit 3
}
# the same check after a successful create: an invalid id from docker is an error (rc 3), and never reaches `rm`
if ! valid_id "$refid"; then
    refid=""
    echo "container_check: reference create gave no valid container id" >&2
    exit 3
fi

# 7. container policy on both inspects, plus the image id
dk 60 inspect --format '{{json .}}' "$cid" >"$tmp/container.json" 2>/dev/null || exit 3
dk 60 inspect --format '{{json .}}' "$refid" >"$tmp/reference.json" 2>/dev/null || exit 3
cimg=$(dk 60 inspect --format '{{.Image}}' "$cid" 2>/dev/null) || exit 3
pol container "$tmp/container.json" "$tmp/reference.json"
policy_rc=$prc
if [ "$cimg" != "$imgid" ]; then
    echo "container_check: image id differs"
    [ "$policy_rc" -eq 2 ] || policy_rc=1
fi
[ "$policy_rc" -eq 0 ] || exit "$policy_rc"

# 8. smoke on the inspected container itself: expected rc 3, stdout empty, stderr exactly one line
dk 60 start "$cid" >/dev/null 2>&1 || {
    echo "container_check: container start failed" >&2
    exit 3
}
wrc=$(dk 120 wait "$cid" 2>/dev/null) || {
    echo "container_check: container wait failed" >&2
    exit 3
}
dk 60 logs "$cid" >"$tmp/smoke.out" 2>"$tmp/smoke.err" || {
    echo "container_check: container logs failed" >&2
    exit 3
}
printf 'moss: database missing\n' >"$tmp/smoke.want"
if [ "$wrc" = 3 ] && [ ! -s "$tmp/smoke.out" ] && cmp -s "$tmp/smoke.err" "$tmp/smoke.want"; then
    echo "container_check: OK"
    exit 0
fi
case $wrc in
*[!0-9]* | "") wrc=-1 ;;
esac
first=$(head -n 1 "$tmp/smoke.err" | tr -d '\n' | head -c 400 | "$PY" -I -c '
import sys
import unicodedata

text = sys.stdin.buffer.read().decode("utf-8", errors="replace")
text = "".join(f"\\u{ord(c):04x}" if unicodedata.category(c) in ("Cc", "Cf", "Cs") else c for c in text)
while "::" in text:
    text = text.replace("::", ":\\:")
sys.stdout.write(text.encode("utf-8")[:120].decode("utf-8", errors="ignore"))
')
echo "container_check: smoke mismatch rc=$wrc stderr=$first" >&2
exit 5
