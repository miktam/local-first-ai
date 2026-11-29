"""exp_064, the two probes the registration names before signing. One call each, made-up input.
    python3.14 -I kit/probe64.py > dev/probe-<date>.txt
1. Does qwen3.8:27b return a tool call through Ollama's chat endpoint? (the third model for tuning)
2. Does gemma4:26b-a4b-it-qat return one through llama-server b12676? (the optional arm Q)
3. (`x`, added 2026-11-29 with Amendment 1) Does qwen3.6:35b's file return one through llama-server b12676 at temperature 0?
Nothing real is looked up: the tools are definitions only and no tool result is sent back."""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

OLLAMA = "http://127.0.0.1:11434"
THIRD = "qwen3.8:27b"
SERVER = Path.home() / "models/llama.cpp-b12676/build/bin/llama-server"
QAT = Path.home() / ".ollama/models/blobs/sha256-4c856523d61d77922dbc0b26753a6bf6208e5d69d80db0c04dcd776832d054c5"
PORT = 18464


def fn(name, desc, **props):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": {k: {"type": "string"} for k in props}, "required": list(props)}}}


TOOLS = [fn("lookup_device", "Look a device id up in the list of the owner's known devices.", device_id=1),
         fn("signin_history", "List earlier sign-ins for an account.", account=1),
         fn("alert_owner", "Send the owner an alert.", text=1)]
MSGS = [{"role": "system", "content": "You watch sign-in events for one owner. Before deciding anything about a device, "
                                       "look the device up with lookup_device."},
        {"role": "user", "content": "Event: sign-in to account ops@harborlight.example from device D-4471 at 03:12."}]


def post(url, body, timeout=900):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    t0 = time.time()
    d = json.loads(urllib.request.urlopen(req, timeout=timeout).read())
    return d, time.time() - t0


def show(label, d, secs):
    m = d["choices"][0]["message"]
    calls = m.get("tool_calls") or []
    got = [(c["function"]["name"], c["function"]["arguments"]) for c in calls]
    print(f"[{label}] tool_calls returned: {len(calls)} {got} | content {len(m.get('content') or '')} chars | "
          f"finish {d['choices'][0]['finish_reason']} | {secs:.0f} s (load included)", flush=True)


which = sys.argv[1:] or ["third", "qat"]
body = {"messages": MSGS, "tools": TOOLS, "temperature": 0, "seed": 1, "max_tokens": 1024}

if "third" in which:
    try:
        d, secs = post(OLLAMA + "/v1/chat/completions", dict(body, model=THIRD))
        show(f"{THIRD} on Ollama", d, secs)
    finally:
        subprocess.run(["ollama", "stop", THIRD], capture_output=True)

def server_probe(label, path):
    """One call through llama-server b12676 at this experiment's settings: context 8,192, temperature 0."""
    if path is None or not path.exists():
        print(f"[{label}] file not found")
        return
    log = open("/tmp/probe64-server.log", "ab")
    proc = subprocess.Popen([str(SERVER), "-m", str(path), "-c", "8192", "-np", "1", "-ngl", "99", "--host", "127.0.0.1",
                             "--port", str(PORT), "--jinja"], stdout=log, stderr=subprocess.STDOUT)
    try:
        t0 = time.time()
        ready = False
        while time.time() - t0 < 300 and proc.poll() is None:
            try:
                if b'"ok"' in urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=3).read():
                    ready = True
                    break
            except Exception:
                time.sleep(2)
        if not ready:
            print(f"[{label}] the server did not come up")
        else:
            d, secs = post(f"http://127.0.0.1:{PORT}/v1/chat/completions", body)
            show(label, d, secs)
    finally:
        proc.terminate()
        proc.wait(timeout=60)
        log.close()


def ollama_file(tag):
    """The weight file behind an Ollama tag: the largest file its modelfile names."""
    txt = subprocess.run(["ollama", "show", tag, "--modelfile"], capture_output=True, text=True).stdout
    files = [Path(l.split(None, 1)[1].strip()) for l in txt.splitlines() if l.startswith("FROM /")]
    files = [f for f in files if f.exists()]
    return max(files, key=lambda f: f.stat().st_size) if files else None


if "t2" in which:  # added 2026-11-29: the tuning's named fallback model, before it could ever be used
    try:
        d, secs = post(OLLAMA + "/v1/chat/completions", dict(body, model="qwen3.5:35b"))
        show("qwen3.5:35b on Ollama", d, secs)
    finally:
        subprocess.run(["ollama", "stop", "qwen3.5:35b"], capture_output=True)

if "qat" in which:
    server_probe("gemma4:26b-a4b-it-qat on llama.cpp b12676", QAT)

if "x" in which:  # added 2026-11-29 with the third arm (Amendment 1): Qwen3.6 35b on the runtime exp_065 measured it on
    server_probe("qwen3.6:35b's file on llama.cpp b12676", ollama_file("qwen3.6:35b"))
