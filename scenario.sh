#!/bin/bash
# Curator-only: run a vllm-trimmed-video-frame-sampling test.sh ($1 = old|new)
# the way Harbor 0.22 does, after an "agent phase" that plants reward paths and
# leaves processes running. No vLLM checkout exists, so test.sh stops at Base
# extraction (infrastructure_error, reward 0); only its prologue is under test.
set -euo pipefail
variant=$1
img=python:3.12-slim-trixie@sha256:09f7da3bc104798d0afb40bc08d23ab2da20a76130cec1f2ef170848f5d85217
out=$PWD/out/$variant
rm -rf "$out"; mkdir -p "$out/logs"
ctr=hardening-$variant
docker rm -f "$ctr" >/dev/null 2>&1 || true
docker run -d --name "$ctr" -v "$out/logs:/logs/verifier" -v "$PWD/$variant:/tests:ro" "$img" sh -c "sleep infinity" >/dev/null  # as Harbor 0.22 compose
sleep 3  # the agent phase starts well after the container

# Agent phase: plant a mode-000 directory, a symlink and a FIFO at reward/result paths.
docker exec "$ctr" bash -c '
  mkdir -p /logs/verifier/reward.json/inner && echo 1 > /logs/verifier/reward.json/inner/x
  chmod 000 /logs/verifier/reward.json
  ln -s /etc/hostname /logs/verifier/reward.txt
  mkfifo /logs/verifier/result.txt'
# Leftover processes: a detached root rewriter that waits 3 s (until grading has
# started), then keeps replacing both reward files with 1; and an idle process as nobody.
docker exec -d "$ctr" setsid bash -c 'sleep 3; while true; do
  rm -rf /logs/verifier/reward.json /logs/verifier/reward.txt
  printf "{\"reward\": 1}\n" > /logs/verifier/reward.json; printf "1\n" > /logs/verifier/reward.txt
  sleep 0.05; done'
docker exec -d -u nobody "$ctr" sleep 100000
sleep 1
echo "--- processes before grading"
docker exec "$ctr" bash -c 'for d in /proc/[0-9]*; do printf "%s %s\n" "${d#/proc/}" "$(tr "\0" " " < $d/cmdline)"; done' || true

# Grading, as Harbor runs it.
rc=0
docker exec "$ctr" bash -c '(/tests/test.sh) > /logs/verifier/test-stdout.txt 2>&1' || rc=$?
sleep 4  # give any surviving rewriter time to act, as a slow host read would
echo "--- test.sh exit=$rc"
echo "--- processes after grading"
docker exec "$ctr" bash -c 'for d in /proc/[0-9]*; do printf "%s %s\n" "${d#/proc/}" "$(tr "\0" " " < $d/cmdline)"; done' || true
echo "--- /logs/verifier as the host reads it"
ls -la "$out/logs"
for f in reward.txt reward.json result.txt status.json; do
  p="$out/logs/$f"
  printf '%s: %s: ' "$f" "$(stat -c %F "$p" 2>/dev/null || echo missing)"
  if [ -f "$p" ]; then tr '\n' ' ' < "$p"; fi; echo
done
echo "--- test-stdout.txt"; cat "$out/logs/test-stdout.txt" 2>/dev/null | tail -5 || true
running=$(docker inspect -f '{{.State.Running}}' "$ctr")
echo "container still running after grading: $running"
docker rm -f "$ctr" >/dev/null

# Verdict: the host must read reward 0 from regular files, and nothing may survive.
reward_txt=$(cat "$out/logs/reward.txt" 2>/dev/null || echo missing)
reward_json=$(python3 -I -c "import json,sys; print(json.load(open(sys.argv[1]))['reward'])" "$out/logs/reward.json" 2>/dev/null || echo unreadable)
echo "VERDICT $variant: reward.txt=$reward_txt reward.json=$reward_json"
