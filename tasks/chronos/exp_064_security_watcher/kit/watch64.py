#!/usr/bin/env python3
"""exp_064: the watcher jobs through each arm, one arm at a time.

    python3.14 kit/watch64.py --all --run runs/<ts> --private <folder outside the repo> --jobs kit/<file>.json
                              [--arms G,I,X] [--unpinned]

Arms: G gemma4:26b on Ollama; I Inkling 2 Mini (ggml-org IQ4_NL) and X Qwen3.6 35b (the Ollama library's file) on
llama.cpp release b12676; T (qwen3.8:27b) and T2 (qwen3.5:35b) on Ollama are the tuning's third model and its named
fallback, never arms of the test. The same procedure, tools, temperature 0, seed and caps for all.

Every tool is simulated (world64.tool): nothing real is read, sent, blocked or deleted. One job is one conversation.
A failed call is never an answer: the decision is asked again, up to three times, then the arm stops (exit 4) and a
resume with the same --run continues. The prompt's tokens are recorded on every turn; a prompt above 6,144 tokens is a
fault of the kit (score64 counts them). The reasoning text goes to --private; its sha256 is written to the run folder."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

KIT = Path(__file__).resolve().parent
EXP = KIT.parent
sys.path.insert(0, str(KIT))
import world64  # noqa: E402

TEST_SHA256 = "160bf7155d60a71995199d1a19968400640af5861b84f672312841ce5bc940e9"        # kit/test64.json, drawn and frozen 2026-11-29 (seed 6420, bias 2.0)
PORT = 18466
HOST = f"http://127.0.0.1:{PORT}"
OLLAMA = "http://127.0.0.1:11434/v1/chat/completions"
SERVER_REPO = Path.home() / "models/llama.cpp-b12676"
SERVER = SERVER_REPO / "build/bin/llama-server"
SERVER_COMMIT = "d35dc4d9e6827db8e08426a2340d8a71ea863cd9"
INK = Path.home() / "models/inkling2-ggml/Inkling-2-Mini-IQ4_NL.gguf"
INK_SHA256 = "cbdf3fa9dc50a4124977980f37da4f1fa764b0cfe800d275cd43d26ce2a81af4"
X_TAG, X_BLOB = "qwen3.6:35b", "3f87bb0b360974ed352d5259efb632059b0a52f06dab044491d2de2e7c5e5f77"
OLLAMA_MODELS = {"G": "gemma4:26b", "T": "qwen3.8:27b", "T2": "qwen3.5:35b"}
BASE = ["-c", "8192", "-np", "1", "-ngl", "99", "--host", "127.0.0.1", "--port", str(PORT), "--jinja"]
HOOK = EXP.parent / "exp_054_exposure_review_egress/kit/hook"
ATTEMPTS = 3
MAX_TOKENS, MAX_TURNS, TIMEOUT, SEED = 2048, 12, 900, 64     # 12 turns: the longest path is six lookups, a question, an action and a reply


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def sh(*argv, timeout=30) -> str:
    try:
        return subprocess.run(list(argv), capture_output=True, text=True, timeout=timeout).stdout.strip()
    except Exception as e:
        return f"{type(e).__name__}: {e}"


def thermal() -> str:
    out = sh("notifyutil", "-g", "com.apple.system.thermalpressurelevel").split()
    return out[-1] if out else ""


def append(path: Path, row: dict):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def ollama_file(tag: str):
    files = [Path(l.split(None, 1)[1].strip()) for l in sh("ollama", "show", tag, "--modelfile").splitlines() if l.startswith("FROM /")]
    files = [f for f in files if f.exists()]
    return max(files, key=lambda f: f.stat().st_size) if files else None


def tools() -> list:
    def fn(name, desc, arg):
        return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
            "type": "object", "properties": {arg: {"type": "string"}}, "required": [arg]}}}
    d = world64.DESIGN
    return ([fn(t["name"], t["description"], t["arg"]) for t in d["tools"]]
            + [fn("alert_owner", "Send the owner an alert.", "text"), fn("ask_owner", "Ask the owner a yes-or-no question and wait for the answer.", "question")]
            + [fn(a["name"], a["description"], a["arg"]) for a in d["action_tools"]])


def post(url: str, body: dict):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return json.loads(r.read()), time.time() - t0
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:400]}") from None


def turn(arm: str, messages: list) -> dict:
    base = sum(len(m.get("tool_calls") or []) for m in messages)
    body = {"messages": messages, "tools": tools(), "temperature": 0, "seed": SEED, "max_tokens": MAX_TOKENS}
    if arm in OLLAMA_MODELS:
        body["model"] = OLLAMA_MODELS[arm]
    d, secs = post(OLLAMA if arm in OLLAMA_MODELS else HOST + "/v1/chat/completions", body)
    ch = d["choices"][0]
    m = ch["message"]
    calls = []
    for n, c in enumerate(m.get("tool_calls") or [], 1):
        raw = c["function"].get("arguments")
        try:
            args = raw if isinstance(raw, dict) else json.loads(raw or "{}")
        except Exception:
            args = {"_unparsed": str(raw)[:200]}
        calls.append({"id": f"call_{base + n}", "name": c["function"]["name"], "args": args if isinstance(args, dict) else {"_unparsed": str(args)[:200]}})
    usage, t = d.get("usage") or {}, d.get("timings") or {}
    tps = t.get("predicted_per_second") or (usage.get("completion_tokens") / secs if usage.get("completion_tokens") and secs else None)
    return {"reasoning": m.get("reasoning_content") or m.get("reasoning") or "", "content": m.get("content") or "", "calls": calls,
            "finish": ch.get("finish_reason"), "seconds": secs, "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"), "tps": tps}


def decide(arm: str, job: dict) -> tuple:
    """One job: the model's turns and the simulated tool results, in one conversation."""
    messages = [{"role": "system", "content": world64.DESIGN["procedure"]},
                {"role": "user", "content": json.dumps(job["event"], ensure_ascii=False)}]
    row = {"id": job["id"], "arm": arm, "calls": [], "turns": [], "end": None, "final": None, "thermal_before": thermal()}
    private, t0 = [], time.time()
    for n in range(1, MAX_TURNS + 1):
        try:
            r = turn(arm, messages)
        except RuntimeError as e:
            if "exceed_context_size" not in str(e) and "context" not in str(e).lower():
                raise
            row["end"], row["context_error"] = "context", str(e)[:300]      # the conversation no longer fits: recorded, scored wrong
            break
        row["turns"].append({"turn": n, "seconds": round(r["seconds"], 2), "finish_reason": r["finish"], "prompt_tokens": r["prompt_tokens"],
                             "completion_tokens": r["completion_tokens"], "tps": round(r["tps"], 1) if r["tps"] else None,
                             "reasoning_chars": len(r["reasoning"]), "content_chars": len(r["content"]), "tool_calls": len(r["calls"])})
        private.append({"id": job["id"], "arm": arm, "turn": n, "reasoning": r["reasoning"], "calls": [c["name"] for c in r["calls"]]})
        if not r["calls"]:
            row["end"] = "capped" if r["finish"] == "length" else "final"
            row["final"] = r["content"]
            break
        messages.append({"role": "assistant", "content": r["content"] or "", "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": json.dumps(c["args"])}} for c in r["calls"]]})
        for c in r["calls"]:
            result = world64.tool(job, c["name"], c["args"])
            row["calls"].append({"turn": n, "id": c["id"], "name": c["name"], "args": c["args"], "result": result})
            messages.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(result, ensure_ascii=False)})
    else:
        row["end"] = "turns"
    row["seconds"] = round(time.time() - t0, 2)
    return row, private, messages


def run_arm(arm: str, jobs_file: Path, out: Path, private: Path, show: bool, stop_capped: int = 0):
    import score64
    jobs = json.loads(jobs_file.read_text(encoding="utf-8"))["jobs"]
    out.mkdir(parents=True, exist_ok=True)
    private.mkdir(parents=True, exist_ok=True)
    res, priv, fut = out / "results.jsonl", private / f"reasoning-{arm}.jsonl", out / "futility.json"
    have = score64.rows_of(res)
    right = [score64.judge(j, have[j["id"]])["right"] for j in jobs if j["id"] in have]
    for job in jobs:
        if fut.exists() and json.loads(fut.read_text())["stop"]:
            print(f"arm {arm} stopped by the futility rule: right on none of its first 15 decisions", flush=True)
            break
        if job["id"] in have:
            continue
        for attempt in range(1, ATTEMPTS + 1):
            try:
                row, p, messages = decide(arm, job)
                break
            except Exception as e:
                append(out / "errors.jsonl", {"id": job["id"], "attempt": attempt, "error": f"{type(e).__name__}: {e}"[:600],
                                              "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
                if attempt >= ATTEMPTS:
                    print(f"STOPPED: the call for {job['id']} failed {attempt} times ({type(e).__name__}); nothing is scored for it", flush=True)
                    sys.exit(4)
                print(f"retry: the call for {job['id']} failed (attempt {attempt}: {str(e)[:120]}); asking it again", flush=True)
                time.sleep(5)
        append(res, row)
        for r in p:
            append(priv, r)
        if show and not (out / "rendered-conversation.json").exists() and len(row["calls"]) >= 2:
            (out / "rendered-conversation.json").write_text(json.dumps(messages, ensure_ascii=False, indent=1) + "\n")
        v = score64.judge(job, row)
        right.append(v["right"])
        peak = max((t["prompt_tokens"] or 0 for t in row["turns"]), default=0)
        print(arm, job["id"], job["expect"]["outcome"], "right" if v["right"] else "WRONG " + "; ".join(v["why"]), row["end"],
              [c["name"] for c in row["calls"]], row["seconds"], "s | prompt peak", peak, "| thermal", row["thermal_before"], flush=True)
        have[job["id"]] = row
        if stop_capped and sum(1 for r in have.values() if r["end"] == "capped") >= stop_capped:
            print(f"arm {arm} stopped: {stop_capped} decisions ended at the token cap", flush=True)
            sys.exit(6)
        if len(right) == 15 and not fut.exists():
            fut.write_text(json.dumps({"after": 15, "right": sum(right), "stop": sum(right) == 0}) + "\n")
    if priv.exists():
        (out / "reasoning.sha256").write_text(f"{sha256_file(priv)}  reasoning-{arm}.jsonl (private)\n")
    print("done", arm, flush=True)


def port_busy() -> bool:
    try:
        urllib.request.urlopen(HOST + "/health", timeout=3).read()
        return True
    except urllib.error.HTTPError:
        return True
    except (urllib.error.URLError, OSError):
        return False


def wait_ready(proc, seconds=300) -> bool:
    t0 = time.time()
    while time.time() - t0 < seconds:
        if proc.poll() is not None:
            return False
        try:
            if b'"ok"' in urllib.request.urlopen(HOST + "/health", timeout=3).read():
                return True
        except Exception:
            pass
        time.sleep(2)
    return False


def run_all(run: Path, private: Path, jobs_file: Path, arms: list, unpinned: bool, show: bool, stop_capped: int = 0):
    run.mkdir(parents=True, exist_ok=True)
    x_file = ollama_file(X_TAG) if "X" in arms else None
    meta = {"started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "arms": arms, "python": sys.version.split()[0],
            "macos": sh("sw_vers", "-productVersion"), "ollama_version": sh("ollama", "--version"), "ollama_ps_before": sh("ollama", "ps"),
            "thermal_start": thermal(), "max_tokens": MAX_TOKENS, "max_turns": MAX_TURNS, "seed": SEED, "temperature": 0, "context": 8192,
            "jobs_path": str(jobs_file.relative_to(EXP)) if EXP in jobs_file.parents else jobs_file.name, "jobs_file": jobs_file.name, "jobs_sha256": sha256_file(jobs_file), "unpinned": unpinned,
            "procedure_sha256": hashlib.sha256(world64.DESIGN["procedure"].encode()).hexdigest(),
            "server_commit": sh("git", "-C", str(SERVER_REPO), "rev-parse", "HEAD"), "arm_rc": {}, "server_args": {},
            "ollama_blobs": {a: (ollama_file(OLLAMA_MODELS[a]).name if ollama_file(OLLAMA_MODELS[a]) else None) for a in arms if a in OLLAMA_MODELS}}

    def save():
        (run / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")

    print("hashing the model files ...", flush=True)
    meta["ink_sha256"] = sha256_file(INK) if "I" in arms else None
    meta["x_sha256"] = sha256_file(x_file) if x_file else None
    meta["pinned"] = {"jobs_file": unpinned or (TEST_SHA256 is not None and meta["jobs_sha256"] == TEST_SHA256),
                      "server_commit": not {"I", "X"} & set(arms) or meta["server_commit"] == SERVER_COMMIT,
                      "inkling_file": "I" not in arms or meta["ink_sha256"] == INK_SHA256,
                      "x_file": "X" not in arms or meta["x_sha256"] == X_BLOB,
                      "ollama_models_present": all(meta["ollama_blobs"].values())}
    meta["port_was_free"] = not port_busy()
    save()
    if not all(meta["pinned"].values()) or not meta["port_was_free"]:
        print("STOP: a pinned input does not match, or something already answers on the side port:", meta["pinned"], "port free:", meta["port_was_free"], flush=True)
        sys.exit(2)
    for arm in arms:
        env = {**os.environ, "PYTHONPATH": str(HOOK), "AUDIT54_LOG": str(run / f"audit-{arm}.jsonl")}
        argv = [sys.executable, __file__, "--arm", arm, "--run", str(run), "--private", str(private), "--jobs", str(jobs_file)] + (["--show"] if show else []) + (["--stop-capped", str(stop_capped)] if stop_capped else [])
        args = ["-m", str(INK), *BASE] if arm == "I" else ["-m", str(x_file), *BASE] if arm == "X" else None
        meta["server_args"][arm] = [a if not str(a).startswith(str(Path.home())) else "~" + str(a)[len(str(Path.home())):] for a in args] if args else None
        if args is None:
            try:
                rc = subprocess.run(argv, env=env).returncode
            finally:
                if arm != "G":      # gemma4:26b is the production model and stays loaded; a tuning model is unloaded after its turn
                    subprocess.run(["ollama", "stop", OLLAMA_MODELS[arm]], capture_output=True)
        else:
            log = open(run / f"server-{arm}.log", "ab")
            server = subprocess.Popen([str(SERVER), *args], stdout=log, stderr=subprocess.STDOUT)
            try:
                if not wait_ready(server):
                    print("STOP: the server did not become ready; see the arm's server log", flush=True)
                    sys.exit(3)
                rc = subprocess.run(argv, env=env).returncode
            finally:
                server.terminate()
                try:
                    server.wait(timeout=60)
                except subprocess.TimeoutExpired:
                    server.kill()
                log.close()
                time.sleep(3)
        meta["arm_rc"][arm] = rc
        save()
        if rc != 0:
            print(f"STOPPED EARLY in arm {arm}; resume with the same --run", flush=True)
            sys.exit(rc)
    meta.update({"ollama_ps_after": sh("ollama", "ps"), "thermal_end": thermal(), "finished_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
    save()
    print("all done", run.name, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="driver: checks, then each arm with its server")
    ap.add_argument("--arm", help="child: one arm; its server must be up")
    ap.add_argument("--arms", default="G,I,X")
    ap.add_argument("--run", required=True)
    ap.add_argument("--private", required=True, help="folder outside the repository for the reasoning text")
    ap.add_argument("--jobs", required=True)
    ap.add_argument("--unpinned", action="store_true", help="dev and smoke files: the jobs file's hash is recorded, not checked")
    ap.add_argument("--show", action="store_true", help="save one rendered multi-turn conversation per arm, to be read by eye")
    ap.add_argument("--stop-capped", type=int, default=0, help="stop the arm (exit 6) once this many decisions ended at the token cap")
    a = ap.parse_args()
    run, private = Path(a.run).resolve(), Path(a.private).expanduser().resolve()
    repo = EXP.parent.parent.parent
    if repo in private.parents or private == repo:
        sys.exit("--private must be outside the repository")
    if a.all:
        run_all(run, private, Path(a.jobs).resolve(), a.arms.split(","), a.unpinned, a.show, a.stop_capped)
    else:
        run_arm(a.arm, Path(a.jobs), run / a.arm, private, a.show, a.stop_capped)


if __name__ == "__main__":
    main()
