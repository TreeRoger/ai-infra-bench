# Curator-only feasibility probe image (not a task environment).
FROM python:3.12-slim-trixie@sha256:09f7da3bc104798d0afb40bc08d23ab2da20a76130cec1f2ef170848f5d85217
RUN apt-get update && apt-get install -y --no-install-recommends build-essential cmake ninja-build git ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*
ARG BASE=951d465f5c7c16fb486ff45bb14d99984e68c6db
RUN git init -q /src && cd /src && git remote add origin https://github.com/ggml-org/llama.cpp.git \
 && git fetch -q --depth 1 origin $BASE && git checkout -q FETCH_HEAD
COPY patches /patches
COPY build.sh /build.sh
RUN /build.sh
RUN mkdir -p /models && curl -sfL -o /models/tinygemma3-Q8_0.gguf https://huggingface.co/ggml-org/tinygemma3-GGUF/resolve/main/tinygemma3-Q8_0.gguf \
 && curl -sfL -o /models/stories260K.gguf https://huggingface.co/ggml-org-dev/stories260K/resolve/main/stories260K.gguf
COPY probe.py /probe.py
