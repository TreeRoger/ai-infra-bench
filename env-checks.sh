#!/bin/bash
# Curator-only checks of the llama.cpp task image, run in a fresh container as
# the agent user with --network none and the CI resource limits.
set -euo pipefail
BASE=951d465f5c7c16fb486ff45bb14d99984e68c6db
FIX=108f73adfe607a035ffa9d5996545c669a5decdf
step() { printf '\n=== %s\n' "$*"; }

step identity
id
test "$(whoami)" = agent
nproc

step checkout
cd /workspace/llama.cpp
test "$(git rev-parse HEAD)" = "$BASE"
test -z "$(git status --porcelain)"
git branch -a
echo "commits reachable: $(git rev-list --all --count)"
echo "objects: $(git cat-file --batch-all-objects --batch-check | wc -l)"
if git cat-file -e "$FIX^{commit}" 2>/dev/null; then echo "FAIL: fix commit present"; exit 1; fi
test -z "$(git rev-list --all --since=2026-11-13T10:48:30Z)" || { echo "FAIL: commits after Base"; exit 1; }
echo "newest commit: $(git log -1 --format=%cI --all)"

step "no task material"
for p in /tests /solution /validation /oracle; do test ! -e "$p" || { echo "FAIL: $p exists"; exit 1; }; done
find / -xdev \( -path /proc -o -path /sys \) -prune -o \( -iname '*oracle*' -o -iname '*.patch' -o -iname 'ci-cases.json' \) -print 2>/dev/null > /tmp/found.txt || true
head -20 /tmp/found.txt; echo "matches: $(wc -l < /tmp/found.txt)"

step "agent cannot write root-owned assets"
for d in /opt/llama-base/bin /opt/models /usr/local/lib/python3.12/site-packages /usr/local/bin /opt/llama-task; do
  if touch "$d/.probe" 2>/dev/null; then echo "FAIL: $d writable"; exit 1; fi
  echo "read-only for agent: $d"
done
ls -l /opt/llama-base/bin /opt/models

step "no network"
if curl -sS --max-time 10 -o /dev/null https://huggingface.co 2>/dev/null; then echo "FAIL: network reachable"; exit 1; fi
echo "network unreachable as expected"

step "tool versions"
gcc --version | head -1; cmake --version | head -1; ninja --version; python --version; python -m pytest --version

step "incremental rebuild after touching the grammar source"
touch src/llama-grammar.cpp
s=$(date +%s)
cmake --build build --target llama-server test-grammar-integration test-llama-grammar test-grammar-parser 2>&1 | tail -3
echo "incremental_rebuild_s=$(( $(date +%s) - s ))"
for t in test-grammar-parser test-grammar-integration test-llama-grammar; do
  ./build/bin/$t > "/tmp/$t.log" 2>&1 && echo "$t ok" || { tail -30 "/tmp/$t.log"; exit 1; }
done
test -z "$(git status --porcelain)"
cmp build/bin/llama-server /opt/llama-base/bin/llama-server && echo "rebuilt server identical to the reference Base binary" || echo "note: rebuilt server differs bytewise from the reference Base binary"

step "Base slowdown reproduces in the image (enum of 2000 shared-prefix paths)"
python - <<'EOF'
import json, socket, subprocess, time, urllib.request
def port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p
vals = [f"src/services/module_{i // 25}/handlers/file_{i % 25}.py" for i in range(2000)]
schema = {"type": "object", "properties": {"path": {"enum": vals}, "reason": {"type": "string"}},
          "required": ["path", "reason"], "additionalProperties": False}
for binary in ["/opt/llama-base/bin/llama-server", "/workspace/llama.cpp/build/bin/llama-server"]:
    for seed in (1234, 1235):
        p = port()
        srv = subprocess.Popen([binary, "-m", "/opt/models/tinygemma3-Q8_0.gguf", "--host", "127.0.0.1", "--port", str(p),
                                "-np", "1", "-c", "4096", "-t", "4", "--no-webui", "--cache-ram", "0"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(240):
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{p}/health", timeout=2); break
                except Exception:
                    time.sleep(0.5)
            body = {"prompt": "Pick a file.", "n_predict": 128, "temperature": 1.0, "seed": seed,
                    "cache_prompt": False, "json_schema": schema}
            req = urllib.request.Request(f"http://127.0.0.1:{p}/completion", json.dumps(body).encode(),
                                         {"Content-Type": "application/json"})
            r = json.load(urllib.request.urlopen(req, timeout=900))
            t = r["timings"]
            print(f"{binary:45s} seed={seed} tokens={t['predicted_n']} ms/token={t['predicted_ms'] / t['predicted_n']:.1f} "
                  f"output={r['content'][:60]!r}")
        finally:
            srv.terminate(); srv.wait(10)
EOF
echo; echo "ALL CHECKS PASSED"
