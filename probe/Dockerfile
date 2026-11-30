# Curator-only feasibility probe image (not a task environment).
FROM python:3.12-slim-trixie@sha256:09f7da3bc104798d0afb40bc08d23ab2da20a76130cec1f2ef170848f5d85217
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake ninja-build git ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*
ARG BASE=951d465f5c7c16fb486ff45bb14d99984e68c6db
RUN git init -q /src && cd /src && git remote add origin https://github.com/ggml-org/llama.cpp.git \
 && git fetch -q --depth 1 origin $BASE && git checkout -q FETCH_HEAD
COPY patches /patches
RUN cd /src && mkdir -p /opt/bin && start=$(date +%s) \
 && cmake -S . -B /build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF \
      -DLLAMA_CURL=OFF -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_UI=OFF > /tmp/cmake.log 2>&1 || { tail -40 /tmp/cmake.log; exit 1; }; true \
 && ninja -C /build llama-server >/dev/null && cp /build/bin/llama-server /opt/bin/llama-server-base \
 && echo "full_build_s=$(( $(date +%s) - start ))" | tee /opt/build-times.txt \
 && for v in fix factor-only shared-only hash-dedupe; do \
      git checkout -q -- src && git apply /patches/$v.patch && s=$(date +%s) \
      && ninja -C /build llama-server >/dev/null && cp /build/bin/llama-server /opt/bin/llama-server-$v \
      && echo "rebuild_${v}_s=$(( $(date +%s) - s ))" | tee -a /opt/build-times.txt; done \
 && git checkout -q -- src && cp /opt/bin/llama-server-base /opt/bin/llama-server-base2 && nproc >> /opt/build-times.txt
RUN mkdir -p /models && curl -sfL -o /models/tinygemma3-Q8_0.gguf https://huggingface.co/ggml-org/tinygemma3-GGUF/resolve/main/tinygemma3-Q8_0.gguf \
 && curl -sfL -o /models/stories260K.gguf https://huggingface.co/ggml-org-dev/stories260K/resolve/main/stories260K.gguf
COPY probe.py /probe.py
