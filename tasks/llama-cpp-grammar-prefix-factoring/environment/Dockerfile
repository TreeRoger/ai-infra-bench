# syntax=docker/dockerfile:1
# llama.cpp at the pinned Base with a prebuilt CPU build of llama-server and the
# grammar tests, a small pinned GGUF model, and pinned build/test tools. The
# agent works as the unprivileged `agent` user, which owns the checkout and its
# build directory; the toolchain, model and the reference Base server binary
# are root-owned. The agent phase and the verifier run with no network.

ARG LLAMA_BASE_SHA=951d465f5c7c16fb486ff45bb14d99984e68c6db
ARG LLAMA_DEPENDENCY_CUTOFF=2026-11-13T10:48:29Z
ARG LLAMA_REPO=https://github.com/ggml-org/llama.cpp.git
# ggml-org/tinygemma3-GGUF, created 2025-05-06; revision and file hash pinned.
ARG MODEL_REVISION=c287502cd9e278dac8eed805c112cce5d0081e0b
ARG MODEL_SHA256=7566ae7219c93ea2ecc692a931ee122d30c55261d0e2c3347acb8b939d2e9abd

######################### PINNED SOURCE #########################
FROM alpine:3.20@sha256:d9e853e87e55526f6b2917df91a2115c36dd7c696a35be12163d44e6e2a4b6bc AS source
SHELL ["/bin/sh", "-euc"]
ARG LLAMA_BASE_SHA
ARG LLAMA_REPO
RUN apk add --no-cache ca-certificates git \
 && mkdir -p /src/llama.cpp \
 && git -C /src/llama.cpp init -q \
 && git -C /src/llama.cpp config core.logAllRefUpdates false \
 && git -C /src/llama.cpp remote add origin "$LLAMA_REPO" \
 && git -C /src/llama.cpp fetch -q --no-tags origin "$LLAMA_BASE_SHA" \
 && git -C /src/llama.cpp checkout -q -b master "$LLAMA_BASE_SHA" \
 && git -C /src/llama.cpp remote remove origin \
 && rm -rf /src/llama.cpp/.git/logs \
 && rm -f /src/llama.cpp/.git/FETCH_HEAD /src/llama.cpp/.git/ORIG_HEAD \
 && git -C /src/llama.cpp gc -q --prune=now \
 && test "$(git -C /src/llama.cpp rev-parse HEAD)" = "$LLAMA_BASE_SHA" \
 && test "$(git -C /src/llama.cpp rev-list --all --count)" -gt 1 \
 && test ! -e /src/llama.cpp/.git/shallow \
 && test -z "$(git -C /src/llama.cpp remote)" \
 && test -z "$(git -C /src/llama.cpp for-each-ref --format='%(refname)' refs/remotes refs/tags)" \
 && test -z "$(git -C /src/llama.cpp fsck --full --no-reflogs --unreachable --no-progress 2>/dev/null)" \
 && test -z "$(git -C /src/llama.cpp status --porcelain)"

######################### PINNED MODEL #########################
FROM alpine:3.20@sha256:d9e853e87e55526f6b2917df91a2115c36dd7c696a35be12163d44e6e2a4b6bc AS model
SHELL ["/bin/sh", "-euc"]
ARG MODEL_REVISION
ARG MODEL_SHA256
RUN apk add --no-cache ca-certificates curl \
 && mkdir -p /models \
 && curl -fsSL --retry 10 --retry-all-errors --connect-timeout 30 --max-time 900 \
      -o /models/tinygemma3-Q8_0.gguf \
      "https://huggingface.co/ggml-org/tinygemma3-GGUF/resolve/$MODEL_REVISION/tinygemma3-Q8_0.gguf" \
 && echo "$MODEL_SHA256  /models/tinygemma3-Q8_0.gguf" | sha256sum -c -

######################### CPU ENVIRONMENT #########################
FROM python:3.12-slim-trixie@sha256:09f7da3bc104798d0afb40bc08d23ab2da20a76130cec1f2ef170848f5d85217
SHELL ["/bin/bash", "-euo", "pipefail", "-c"]
ARG LLAMA_BASE_SHA
ARG LLAMA_DEPENDENCY_CUTOFF
ENV DEBIAN_FRONTEND=noninteractive \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    CC=/usr/bin/gcc \
    CXX=/usr/bin/g++

# Compilers and OS tools (exempt from the cutoff; effective versions are
# recorded in the build log by the check below).
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      build-essential ca-certificates curl git jq less procps \
 && rm -rf /var/lib/apt/lists/* \
 && gcc --version | head -1 && g++ --version | head -1

# cmake, ninja and pytest from the hashed lock.
COPY lock/requirements.txt /opt/llama-task/requirements.txt
RUN pip install --require-hashes -r /opt/llama-task/requirements.txt \
 && cmake --version | head -1 && ninja --version && python -m pytest --version

RUN useradd --create-home --uid 1000 --shell /bin/bash agent \
 && mkdir -p /workspace \
 && chown agent:agent /workspace

COPY --from=source --chown=agent:agent /src/llama.cpp/ /workspace/llama.cpp/
COPY --from=model --chown=root:root /models/ /opt/models/
RUN chmod 0755 /opt/models && chmod 0444 /opt/models/*.gguf

# Prebuilt CPU build, configured and built as the agent so it can rebuild
# incrementally with `cmake --build build`. The web UI is disabled because its
# default build downloads prebuilt assets, and there is no network at runtime.
USER agent
WORKDIR /workspace/llama.cpp
RUN cmake -S . -B build -G Ninja \
      -DCMAKE_BUILD_TYPE=Release \
      -DBUILD_SHARED_LIBS=OFF \
      -DGGML_NATIVE=OFF \
      -DLLAMA_OPENSSL=OFF \
      -DLLAMA_BUILD_UI=OFF \
      -DLLAMA_USE_PREBUILT_UI=OFF \
 && cmake --build build -j "$(nproc)" --target \
      llama-server test-grammar-parser test-grammar-integration \
      test-llama-grammar test-json-schema-to-grammar \
 && for t in test-grammar-parser test-grammar-integration test-llama-grammar; do \
      ./build/bin/$t > /tmp/$t.log 2>&1 || { tail -50 /tmp/$t.log; exit 1; }; \
    done \
 && rm -f /tmp/test-*.log
USER root

# Root-owned copy of the Base server for the verifier's same-run comparison.
RUN install -d -m 0755 /opt/llama-base/bin \
 && install -m 0555 -o root -g root /workspace/llama.cpp/build/bin/llama-server /opt/llama-base/bin/llama-server

# Smoke test: Base serves a grammar-constrained request on the pinned model.
RUN su agent -s /bin/bash -c 'setsid -f /opt/llama-base/bin/llama-server -m /opt/models/tinygemma3-Q8_0.gguf \
      --host 127.0.0.1 --port 18080 -np 1 -c 4096 -t 2 --no-webui > /tmp/smoke-server.log 2>&1' \
 && for _ in $(seq 1 120); do curl -sf http://127.0.0.1:18080/health >/dev/null && break; sleep 0.5; done \
 && out=$(curl -sf http://127.0.0.1:18080/completion -H 'Content-Type: application/json' \
      -d '{"prompt":"Pick one.","n_predict":16,"seed":1,"grammar":"root ::= \"yes\" | \"no\""}' | jq -r .content) \
 && pkill -u agent llama-server \
 && echo "smoke output: $out" \
 && { [ "$out" = yes ] || [ "$out" = no ]; } \
 && rm -f /tmp/smoke-server.log

# Keep .git with every commit reachable from Base on local master; no remotes,
# tags, reflogs, fetch metadata or unreachable objects.
RUN cd /workspace/llama.cpp \
 && g() { git -c safe.directory=/workspace/llama.cpp "$@"; } \
 && test "$(g rev-parse HEAD)" = "$LLAMA_BASE_SHA" \
 && test "$(g branch --show-current)" = master \
 && test "$(g rev-list --all --count)" -gt 1 \
 && test ! -e .git/shallow \
 && test -z "$(g remote)" \
 && test -z "$(g for-each-ref --format='%(refname)' refs/remotes refs/tags)" \
 && test ! -e .git/logs \
 && test ! -e .git/FETCH_HEAD \
 && test ! -e .git/ORIG_HEAD \
 && test -z "$(g fsck --full --no-reflogs --unreachable --no-progress 2>/dev/null)" \
 && test -z "$(g status --porcelain)" \
 && test "$(stat -c %U /workspace/llama.cpp /workspace/llama.cpp/build | sort -u)" = agent

LABEL ai.infra.bench.base-commit=$LLAMA_BASE_SHA \
      ai.infra.bench.dependency-cutoff=$LLAMA_DEPENDENCY_CUTOFF
WORKDIR /workspace/llama.cpp
ENTRYPOINT []
CMD ["sleep", "infinity"]
