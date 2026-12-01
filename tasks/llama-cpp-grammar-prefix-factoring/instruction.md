Grammar-constrained generation in `llama-server` becomes very slow when the grammar offers many alternatives that share a long common prefix. Typical cases:

- a `json_schema` (or `response_format` on `/v1/chat/completions`) whose property is an `enum` of hundreds or thousands of strings such as file paths, which share long leading parts;
- a GBNF `grammar` whose rule chooses among many alternatives that are identical for a long stretch and differ only near the end, written either inline in one rule or as references to separate rules (for example, one rule per tool-call shape).

On such requests, time per generated token grows with the number of alternatives. On the model below it is several times slower than the same request with a small grammar. Make grammar matching fast for these grammars.

The checkout is `/workspace/llama.cpp`, at the commit that shows the problem. It has a configured CPU build in `build/`; `cmake --build build --target llama-server` rebuilds it. A copy of the unmodified server is at `/opt/llama-base/bin/llama-server`, and the model is `/opt/models/tinygemma3-Q8_0.gguf`. There is no network access.

## Requirements

**Speed.** For requests whose grammar has many alternatives sharing long prefixes, as described above, the client-measured request time must be at least **2× faster** than the unmodified server. This applies to:
- `/completion` with `grammar` (GBNF) or `json_schema`;
- `/v1/chat/completions` with `response_format` of type `json_schema`.

Both servers handle the same request on the same machine, under the measurement conditions below. Each kind of grammar is judged on the median over several seeds.

**Same results.** For every grammar-constrained request, the server must generate exactly the same text as the unmodified server for the same request and seed, with the same number of tokens and the same stop reason. The set of strings each grammar accepts must not change.
- Grammars the unmodified server rejects must still be rejected.
- No valid grammar may crash or hang the server. That includes grammars whose alternatives share prefixes inside character classes or ranges, alternatives that are prefixes of each other, and recursive rules.

**No slowdown elsewhere.** Other grammar-constrained requests must not become more than 1.5× slower than on the unmodified server. Examples are the grammars the server builds for tool calls, schemas with `anyOf` objects, and small grammars.

**Interfaces stay the same.** Keep the HTTP API, the command-line options and the GBNF syntax unchanged. You may change any source under the checkout.

## Measurement conditions

Your checkout is built from its sources in a fresh build directory with:

```
cmake -S . -B <dir> -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF \
  -DLLAMA_OPENSSL=OFF -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF
cmake --build <dir> --target llama-server
```

Both servers then run with:
- the model above;
- `-t 4 -np 1 -c 32768 --no-webui --cache-ram 0`, plus `--jinja` and a chat template where a request needs one.

Requests use `temperature` 1.0 with a fixed `seed`, `cache_prompt` false, and up to 128 generated tokens. Build options, the existing `build/` directory and any running processes do not carry over into the measurement.
