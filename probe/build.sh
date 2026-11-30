#!/bin/bash
set -exo pipefail
cd /src
mkdir -p /opt/bin
start=$(date +%s)
cmake -S . -B /build -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF \
  -DLLAMA_CURL=OFF -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF 2>&1 | tail -30
ninja -C /build llama-server > /tmp/ninja.log 2>&1 || { grep -A25 FAILED /tmp/ninja.log | head -60; free -g; exit 1; }
cp /build/bin/llama-server /opt/bin/llama-server-base
echo "full_build_s=$(( $(date +%s) - start ))" | tee /opt/build-times.txt
for v in fix factor-only shared-only hash-dedupe; do
  git checkout -q -- src
  git apply /patches/$v.patch
  s=$(date +%s)
  ninja -C /build llama-server 2>&1 | tail -3
  cp /build/bin/llama-server /opt/bin/llama-server-$v
  echo "rebuild_${v}_s=$(( $(date +%s) - s ))" | tee -a /opt/build-times.txt
done
git checkout -q -- src
cp /opt/bin/llama-server-base /opt/bin/llama-server-base2
echo "nproc=$(nproc)" >> /opt/build-times.txt
