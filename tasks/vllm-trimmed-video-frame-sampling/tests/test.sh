#!/usr/bin/env bash
# Verifier for vllm-trimmed-video-frame-sampling.
# The parent (root) builds fixtures with the ffmpeg CLI, extracts Base from the
# checkout's Git objects, and judges results; it never imports vLLM. Candidate
# and Base vLLM code run only in worker subprocesses as "nobody", which cannot
# modify the root-owned fixtures or verifier code. Each worker's process group
# is killed before pytest writes the JUnit report and before this script writes
# the reward, and every process of that user is killed after each worker (even
# ones that left the group). Base runs first and its output is sealed root-owned
# before candidate code runs. Status and JUnit stay in the root-owned work dir
# until grading ends, and during grading only the parent writes
# /logs/verifier; that directory is agent-writable before grading, which is
# what the cleanup below handles (issue #128).
# Before anything else, every process the agent left running is killed (all
# processes except this script's own ancestors and the container's keepalive,
# i.e. processes started within 2 s of PID 1), then any planted
# reward or result paths are removed, whatever their type, and reward 0 is
# written, so no later failure can leave a planted reward in place.
# Not protected: the agent runs as root in this same container before grading,
# so it could alter what the parent itself relies on (the Python installation
# and its .pth/sitecustomize hooks, the ffmpeg binaries, or the Git objects Base
# is extracted from). That is inherent to grading inside the agent's container.
# Also not protected: a planted /logs/verifier/test-stdout.txt that stops Harbor
# from starting this script at all (issue #128); no task file can prevent that.
set -uo pipefail
LOGS=/logs/verifier

# Kill leftover agent processes. Only builtins run inside the loop, so the
# script never kills a helper of its own; zombies are already dead. Harbor's
# keepalive is `sh -c "sleep infinity"`: PID 1 is sh and the sleep is its child,
# so killing that child would stop the container. Processes that started within
# 2 s of PID 1 are spared; the agent phase starts later, and no process can
# predate its own start.
clk_tck=$(getconf CLK_TCK 2>/dev/null || echo 100)
start_ticks() {  # $1 = pid; prints field 22 (starttime) of /proc/$1/stat
  local line rest f
  read -r line 2>/dev/null < "/proc/$1/stat" || return 1
  rest=${line##*) }
  read -r -a f <<< "$rest"
  printf '%s' "${f[19]}"
}
keepalive_until=$(( $(start_ticks 1) + 2 * clk_tck ))
protected=" 1 "
pid=$$
while [ "$pid" -gt 1 ] 2>/dev/null; do
  protected+="$pid "
  ppid=0
  while read -r key val; do
    [ "$key" = PPid: ] && { ppid=$val; break; }
  done 2>/dev/null < "/proc/$pid/status"
  pid=$ppid
done
kill_leftovers() {
  local round d p line rest state signalled fields
  for round in {1..50}; do
    signalled=0
    for d in /proc/[0-9]*; do
      p=${d#/proc/}
      case "$protected" in *" $p "*) continue ;; esac
      read -r line 2>/dev/null < "$d/stat" || continue
      rest=${line##*) }
      state=${rest%% *}
      [ "$state" = Z ] && continue
      read -r -a fields <<< "$rest"
      [ "${fields[19]}" -le "$keepalive_until" ] 2>/dev/null && continue
      kill -KILL "$p" 2>/dev/null && signalled=1
    done
    [ "$signalled" = 0 ] && return 0
  done
  return 1
}
leftovers_rc=0
kill_leftovers || leftovers_rc=$?

# Remove planted reward/result paths (directories and symlinks included), then
# write reward 0 so a failure at any later point scores 0.
mkdir -p "$LOGS"
rm -rf "$LOGS"/reward.txt "$LOGS"/reward.json "$LOGS"/result.txt "$LOGS"/junit.xml \
  "$LOGS"/status.json "$LOGS"/pytest.log "$LOGS"/worker-*.log
printf '0\n' > "$LOGS/reward.txt"
printf '{"reward":0}\n' > "$LOGS/reward.json"
BASE_COMMIT=11baa0ebd88480b0a3e30138e4ee189420cd33be
REPO=/workspace/vllm
WORK=$(mktemp -d /tmp/trimmed-video-verifier.XXXXXX)
chmod 755 "$WORK"
# Status lives in the root-owned work dir until grading ends, then is copied out.
STATUS="$WORK/status.json"
export VERIFIER_WORK="$WORK" VERIFIER_STATUS="$STATUS"

finish() {
  # $1 reward, $2 classification
  # Harbor parses every reward.json value as a number; the text label goes to result.txt.
  # Exit codes are -1 when that step did not run.
  local behavior=0 infra=0
  [ "$2" = behavior_failure ] && behavior=1
  [ "$2" = infrastructure_error ] && infra=1
  printf '%s\n' "$1" > "$LOGS/reward.txt"
  printf '%s\n' "$2" > "$LOGS/result.txt"
  printf '{"reward":%s,"behavior_failure":%s,"infrastructure_error":%s,"pytest_exit_code":%s,"junit_exit_code":%s}\n' \
    "$1" "$behavior" "$infra" "${pytest_rc:--1}" "${junit_rc:--1}" > "$LOGS/reward.json"
  cp "$STATUS" "$LOGS/status.json" 2>/dev/null || true
  cp "$WORK/junit.xml" "$LOGS/junit.xml" 2>/dev/null || true
  cp "$WORK"/worker-*.log "$LOGS"/ 2>/dev/null || true
  chmod -R a+rX "$LOGS" 2>/dev/null || true
  exit 0
}

if [ "$leftovers_rc" -ne 0 ]; then
  printf '{"infrastructure_error":"agent processes still running after 50 kill rounds"}\n' > "$STATUS"
  finish 0 infrastructure_error
fi

# Pristine Base for differential references, from content-addressed objects.
BASE_ROOT="$WORK/base-vllm"
mkdir -p "$BASE_ROOT"
if ! GIT_NO_REPLACE_OBJECTS=1 GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 \
    git -C "$REPO" -c safe.directory="$REPO" archive --format=tar "$BASE_COMMIT" vllm \
    | tar -x -C "$BASE_ROOT"; then
  printf '{"infrastructure_error":"Base commit objects unavailable in %s"}\n' "$REPO" > "$STATUS"
  finish 0 infrastructure_error
fi
chmod -R a+rX "$BASE_ROOT"
export BASE_VLLM_ROOT="$BASE_ROOT" CANDIDATE_VLLM_ROOT="$REPO"

if command -v setpriv >/dev/null && id nobody >/dev/null 2>&1; then
  export WORKER_PREFIX="setpriv --reuid=nobody --regid=nogroup --clear-groups --inh-caps=-all --"
else
  printf '{"infrastructure_error":"setpriv or user nobody unavailable"}\n' > "$STATUS"
  finish 0 infrastructure_error
fi

cp /tests/*.py "$WORK"/ && chmod 644 "$WORK"/*.py
pytest_rc=0
(cd "$WORK" && PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTHONPATH="$WORK" timeout 5400 \
  python -P -m pytest --noconftest -c /dev/null --rootdir="$WORK" -p no:cacheprovider \
    -q -rfE --junitxml="$WORK/junit.xml" "$WORK/test_trimmed_video.py") \
  > "$LOGS/pytest.log" 2>&1 || pytest_rc=$?
tail -n 60 "$LOGS/pytest.log"
junit_rc=0
python -P "$WORK/check_junit.py" "$WORK/junit.xml" || junit_rc=$?

if [ "$pytest_rc" -eq 0 ] && [ "$junit_rc" -eq 0 ]; then
  finish 1 passed
fi
if [ -f "$STATUS" ] && grep -q '"infrastructure_error"' "$STATUS"; then
  finish 0 infrastructure_error
fi
finish 0 behavior_failure
