#!/usr/bin/env python3.14
"""exp_067, the local reviser: Inkling 2 Mini on llama.cpp b12676, one revision per packet, on the mini.

Starts llama-server, sends each packet as one user message, and writes the answer beside it. One slot, a fixed
seed, the server's default sampling. Resumable: a packet whose answer file exists is skipped. The model's reasoning
goes to --private and only its sha256 is written to the run folder.

Run:  python3.14 -I revise67.py --packets <dir> --out <dir> --private <dir> [--ctx 16384] [--max-tokens 8192]
      [--reasoning-budget N] [--only <id>] [--count-only]
--reasoning-budget is passed to the server: the most tokens the model may think before it must answer (-1, the
server's default, is no limit). Thinking counts against --max-tokens.
--count-only starts the server, prints each packet's size in tokens, and generates nothing.
"""
import argparse
import hashlib
import json
import pathlib
import signal
import subprocess
import sys
import time
import urllib.request

HOME = pathlib.Path.home()
SERVER = HOME / "models/llama.cpp-b12676/build/bin/llama-server"
MODEL = HOME / "models/inkling2-ggml/Inkling-2-Mini-IQ4_NL.gguf"
MODEL_SHA256 = "cbdf3fa9dc50a4124977980f37da4f1fa764b0cfe800d275cd43d26ce2a81af4"
PORT = 8167
HOST = f"http://127.0.0.1:{PORT}"
SEED = 6704


def sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def post(body: dict, timeout: int):
    req = urllib.request.Request(HOST + "/v1/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp), time.time() - t0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--packets", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--private", required=True)
    ap.add_argument("--ctx", type=int, default=16384)
    ap.add_argument("--max-tokens", type=int, default=8192)
    ap.add_argument("--reasoning-budget", type=int, default=-1)
    ap.add_argument("--only")
    ap.add_argument("--count-only", action="store_true")
    ap.add_argument("--skip-hash", action="store_true", help="smoke only: do not hash the 20 GB model file")
    a = ap.parse_args()
    out, private = pathlib.Path(a.out), pathlib.Path(a.private)
    out.mkdir(parents=True, exist_ok=True)
    private.mkdir(parents=True, exist_ok=True)
    packets = sorted(p for p in pathlib.Path(a.packets).glob("*.md") if not a.only or p.stem == a.only)
    todo = packets if a.count_only else [p for p in packets if not (out / f"{p.stem}.md").exists()]
    signal.signal(signal.SIGTERM, lambda *_: sys.exit("terminated"))
    print(f"{len(packets)} packet(s), {len(todo)} to do")
    if not todo:
        return 0
    if not a.skip_hash:
        got = sha256_file(MODEL)
        if got != MODEL_SHA256:
            sys.exit(f"model file hash {got[:16]} is not the registered {MODEL_SHA256[:16]}")
    commit = (HOME / "models/llama.cpp-b12676.commit").read_text().strip()
    log = open(private / "llama-server.log", "ab")
    server = subprocess.Popen([str(SERVER), "-m", str(MODEL), "-c", str(a.ctx), "-np", "1", "-ngl", "99",
                               "--host", "127.0.0.1", "--port", str(PORT), "--jinja",
                               "--reasoning-budget", str(a.reasoning_budget)],
                              stdout=log, stderr=subprocess.STDOUT)
    try:
        for _ in range(300):
            try:
                if b'"ok"' in urllib.request.urlopen(HOST + "/health", timeout=3).read():
                    break
            except OSError:
                pass
            if server.poll() is not None:
                sys.exit("llama-server exited; see the log in --private")
            time.sleep(2)
        else:
            sys.exit("llama-server did not become healthy in ten minutes")
        if a.count_only:
            for p in todo:
                req = urllib.request.Request(HOST + "/tokenize", data=json.dumps(
                    {"content": p.read_text(encoding="utf-8")}).encode(), headers={"Content-Type": "application/json"})
                n = len(json.load(urllib.request.urlopen(req, timeout=120))["tokens"])
                print(f"{p.stem}: {n} tokens, {len(p.read_text(encoding='utf-8').split())} words", flush=True)
            return 0
        for p in todo:
            body = {"messages": [{"role": "user", "content": p.read_text(encoding="utf-8")}],
                    "seed": SEED, "max_tokens": a.max_tokens}
            d, secs = post(body, timeout=14400)
            ch = d["choices"][0]
            m = ch["message"]
            content = m.get("content") or ""
            reasoning = m.get("reasoning_content") or m.get("reasoning") or ""
            usage = d.get("usage", {})
            (private / f"{p.stem}.reasoning.txt").write_text(reasoning, encoding="utf-8")
            meta = {"packet": p.name, "packet_sha256": sha256_file(p), "finish_reason": ch.get("finish_reason"),
                    "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
                    "seconds": round(secs, 1), "content_chars": len(content), "reasoning_chars": len(reasoning),
                    "reasoning_sha256": hashlib.sha256(reasoning.encode()).hexdigest(),
                    "ctx": a.ctx, "max_tokens": a.max_tokens, "reasoning_budget": a.reasoning_budget, "seed": SEED, "server_commit": commit,
                    "model_sha256": MODEL_SHA256, "sampling": "server default"}
            (out / f"{p.stem}.meta.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
            (out / f"{p.stem}.md").write_text(content if content.endswith("\n") else content + "\n", encoding="utf-8")
            print(f"{p.stem}: {meta['finish_reason']}, {meta['prompt_tokens']} in, {meta['completion_tokens']} out, "
                  f"{meta['seconds']} s, answer {len(content)} chars, reasoning {len(reasoning)} chars", flush=True)
    finally:
        server.terminate()
        try:
            server.wait(timeout=30)
        except subprocess.TimeoutExpired:
            server.kill()
    return 0


if __name__ == "__main__":
    sys.exit(main())
