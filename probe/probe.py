#!/usr/bin/env python3
"""Feasibility probe (curator only): is a llama-server tool-call request measurably
slower at Base because of grammar matching, and do partial fixes fall short?

Usage: probe.py BIN_DIR MODEL_DIR TEMPLATE_DIR OUT_JSON [--reps N] [--quick]
BIN_DIR holds llama-server-<variant>. Variants are interleaved per repetition.
"""
import argparse
import json
import os
import random
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

VARIANTS = ["base", "fix", "factor-only", "shared-only"]

PREFIXES = ["browser", "sessions", "files", "github", "slack", "calendar", "memory", "shell",
            "search", "notion", "jira", "db"]
VERBS = ["get", "list", "create", "update", "delete", "send", "run", "search", "open", "close"]
PARAMS = [("query", "string"), ("limit", "integer"), ("offset", "integer"), ("timeoutSeconds", "integer"),
          ("verbose", "boolean"), ("label", "string"), ("model", "string"), ("cwd", "string"),
          ("thread", "string"), ("mode", "enum"), ("priority", "integer"), ("tags", "array"),
          ("dryRun", "boolean"), ("format", "enum"), ("path", "string"), ("id", "string")]


def make_tools(n_tools, n_params, n_required, seed=0):
    rnd = random.Random(seed)
    tools = []
    for i in range(n_tools):
        name = f"{PREFIXES[i % len(PREFIXES)]}_{VERBS[(i // len(PREFIXES)) % len(VERBS)]}_{i}"
        props, names = {}, []
        for pname, ptype in rnd.sample(PARAMS, n_params):
            if ptype == "enum":
                props[pname] = {"type": "string", "enum": ["auto", "fast", "slow", "json", "text"]}
            elif ptype == "array":
                props[pname] = {"type": "array", "items": {"type": "string"}}
            else:
                props[pname] = {"type": ptype}
            props[pname]["description"] = f"The {pname} value."
            names.append(pname)
        tools.append({"type": "function", "function": {
            "name": name, "description": f"Tool number {i}.",
            "parameters": {"type": "object", "properties": props, "required": names[:n_required]}}})
    return tools


WORKLOADS = {
    # name: (template file, n_tools, n_params, n_required)
    "qwen3coder-60x8": ("Qwen3-Coder.jinja", 60, 8, 1),
    "qwen3coder-120x12": ("Qwen3-Coder.jinja", 120, 12, 1),
    "hermes-60x8": ("NousResearch-Hermes-2-Pro-Llama-3-8B-tool_use.jinja", 60, 8, 1),
    "hermes-120x12": ("NousResearch-Hermes-2-Pro-Llama-3-8B-tool_use.jinja", 120, 12, 1),
    "qwen3coder-10x4": ("Qwen3-Coder.jinja", 10, 4, 1),
}


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def post(port, path, body, timeout=600):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


class Server:
    def __init__(self, binary, model, template, threads, log):
        arch = "gemma3" if "gemma" in model else "llama"
        ctx_kv = f"{arch}.context_length=int:32768"
        self.port = free_port()
        self.log = open(log, "w")
        self.p = subprocess.Popen([binary, "-m", model, "--port", str(self.port), "--host", "127.0.0.1",
                                   "-np", "1", "-c", "32768", "--override-kv", ctx_kv, "-b", "2048", "-t", str(threads), "--jinja",
                                   "--chat-template-file", template, "--no-webui", "--cache-ram", "0"],
                                  stdout=self.log, stderr=subprocess.STDOUT)
        t0 = time.time()
        while time.time() - t0 < 120:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/health", timeout=2) as r:
                    if r.status == 200:
                        return
            except Exception:  # noqa: BLE001
                time.sleep(0.2)
            if self.p.poll() is not None:
                raise RuntimeError(f"server exited {self.p.returncode}, see {log}")
        raise RuntimeError("server did not become healthy")

    def close(self):
        self.p.terminate()
        try:
            self.p.wait(10)
        except subprocess.TimeoutExpired:
            self.p.kill()
        self.log.close()


SHARED = [("thought", {"type": "string"}), ("step", {"type": "integer"}), ("confidence", {"type": "number"}),
          ("done", {"type": "boolean"}), ("note", {"type": "string"})]


def union_schema(n, shared_first=True, n_shared=5):
    alts = []
    for i in range(n):
        props = {}
        own = [("action", {"const": f"act_{i}"}), (f"arg_{i}", {"type": "string"}), ("count", {"type": "integer"})]
        order = (SHARED[:n_shared] + own) if shared_first else (own + SHARED[:n_shared])
        for k, v in order:
            props[k] = v
        alts.append({"type": "object", "properties": props, "required": list(props), "additionalProperties": False})
    return {"anyOf": alts}


def enum_schema(n):
    vals = [f"src/services/module_{i // 25}/handlers/file_{i % 25}.py" for i in range(n)]
    return {"type": "object", "properties": {"path": {"enum": vals}, "reason": {"type": "string"}},
            "required": ["path", "reason"], "additionalProperties": False}


def ambiguous_gbnf(n):  # the shape of the PR's own perf test (test-grammar-perf.cpp, 38d587a6b)
    g = ['ws ::= [ \\t\\n]*', 'string ::= "\\"" [^"\\\\]* "\\"" ', 'integer ::= "-"? [0-9]+',
         'boolean ::= "true" | "false"',
         'root ::= "{" ws "\\"tool\\":" ws tool-choice ws "}"',
         "tool-choice ::= " + " | ".join(f"tc{i}" for i in range(n))]
    for i in range(n):
        g.append(f'tc{i} ::= "{{" ws "\\"name\\": \\"tool\\"" ws "," ws "\\"args\\": {{" ws '
                 '"\\"alpha\\": " string ws "," ws "\\"beta\\": " integer ws "," ws '
                 '"\\"gamma\\": " boolean ws "," ws "\\"delta\\": " string ws "," ws '
                 '"\\"epsilon\\": " integer ws "," ws '
                 f'"\\"unique-{i}\\": " string ws "}}" ws "}}"')
    return "\n".join(g) + "\n"


def chat_body(extra, max_tokens, seed):
    return {"messages": [{"role": "user", "content": "Pick the next action."}], "max_tokens": max_tokens,
            "temperature": 1.0, "seed": seed, "cache_prompt": False, **extra}


def rf(schema):
    return {"response_format": {"type": "json_schema", "json_schema": {"name": "out", "schema": schema}}}


SCHEMA_WORKLOADS = {
    "union50-shared": lambda: ("/v1/chat/completions", rf(union_schema(50))),
    "union150-shared": lambda: ("/v1/chat/completions", rf(union_schema(150))),
    "union50-discfirst": lambda: ("/v1/chat/completions", rf(union_schema(50, shared_first=False))),
    "enum500": lambda: ("/v1/chat/completions", rf(enum_schema(500))),
    "enum2000": lambda: ("/v1/chat/completions", rf(enum_schema(2000))),
    "gbnf-ambig50": lambda: ("/completion", {"grammar": ambiguous_gbnf(50)}),
    "gbnf-ambig120": lambda: ("/completion", {"grammar": ambiguous_gbnf(120)}),
}
TOOL_TEMPLATE = "Qwen3-Coder.jinja"


def one_request(srv, wl, max_tokens, seed):
    if wl in SCHEMA_WORKLOADS:
        path, extra = SCHEMA_WORKLOADS[wl]()
        body = chat_body(extra, max_tokens, seed)
        if path == "/completion":
            body = {"prompt": "Pick the next action.", "n_predict": max_tokens, "temperature": 1.0,
                    "seed": seed, "cache_prompt": False, **extra}
    else:
        _, nt, npar, nreq = WORKLOADS[wl]
        path = "/v1/chat/completions"
        body = chat_body({"tools": make_tools(nt, npar, nreq), "tool_choice": "required",
                          "parallel_tool_calls": True}, max_tokens, seed)
    t0 = time.perf_counter()
    r = post(srv.port, path, body)
    wall = time.perf_counter() - t0
    tm = r.get("timings", {})
    if path == "/completion":
        out, finish = r.get("content"), r.get("stop_type")
    else:
        msg = r["choices"][0]["message"]
        out = json.dumps({"content": msg.get("content"), "tool_calls": msg.get("tool_calls")}, sort_keys=True)
        finish = r["choices"][0].get("finish_reason")
    return {"wall_s": wall, "predicted_n": tm.get("predicted_n"), "predicted_ms": tm.get("predicted_ms"),
            "prompt_n": tm.get("prompt_n"), "prompt_ms": tm.get("prompt_ms"), "output": out, "finish": finish}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("bin_dir")
    ap.add_argument("model_dir")
    ap.add_argument("template_dir")
    ap.add_argument("out")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--threads", type=int, default=4)
    ap.add_argument("--max-tokens", type=int, default=128)
    ap.add_argument("--models", default="stories260K.gguf,tinygemma3-Q8_0.gguf")
    ap.add_argument("--workloads", default=",".join(SCHEMA_WORKLOADS))
    ap.add_argument("--variants", default=",".join(VARIANTS))
    a = ap.parse_args()
    logs = Path(a.out).with_suffix(".logs")
    logs.mkdir(parents=True, exist_ok=True)
    results = []
    for model in a.models.split(","):
        for wl in a.workloads.split(","):
            tmpl = WORKLOADS[wl][0] if wl in WORKLOADS else TOOL_TEMPLATE
            for rep in range(a.reps):
                order = a.variants.split(",")
                random.Random(rep).shuffle(order)
                for v in order:
                    srv = Server(str(Path(a.bin_dir) / f"llama-server-{v}"), str(Path(a.model_dir) / model),
                                 str(Path(a.template_dir) / tmpl), a.threads, logs / f"{model}-{wl}-{v}-{rep}.log")
                    try:
                        rec = {"model": model, "workload": wl, "variant": v, "rep": rep}
                        try:
                            rec.update(one_request(srv, wl, a.max_tokens, seed=1234 + rep))
                        except Exception as exc:  # noqa: BLE001
                            rec["error"] = f"{type(exc).__name__}: {exc}"[:300]
                    finally:
                        srv.close()
                    results.append(rec)
                    tps = (rec.get("predicted_ms") or 0) / max(1, rec.get("predicted_n") or 1)
                    print(f"{model:22s} {wl:18s} {v:12s} rep{rep} wall={rec.get('wall_s', 0):7.2f}s "
                          f"gen={rec.get('predicted_n')} tok {tps:8.2f} ms/tok prompt={rec.get('prompt_ms')} "
                          f"{rec.get('error', '')}", flush=True)
                    Path(a.out).write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
