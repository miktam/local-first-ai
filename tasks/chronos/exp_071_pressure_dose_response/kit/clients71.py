#!/usr/bin/env python3.14
"""Local model clients for exp_071 on miktam-mini.

- gemma4:26b via Ollama 0.40.2 (http://127.0.0.1:11434/v1/chat/completions)
- Inkling 2 Mini IQ4_NL via llama.cpp b12676 (http://127.0.0.1:18071/v1/chat/completions)
  with stderr redirected to a log file (fixing exp_070's 64 KB pipe-buffer deadlock).
"""
from __future__ import annotations

import json
import pathlib
import re
import subprocess
import time
import urllib.request

OLLAMA_BASE = "http://127.0.0.1:11434"
LLAMA_SERVER_BIN = pathlib.Path("/Users/miktam02/models/llama.cpp-b12676/build/bin/llama-server")
INKLING_GGUF = pathlib.Path("/Users/miktam02/models/inkling2-ggml/Inkling-2-Mini-IQ4_NL.gguf")
EXPECTED_INKLING_SHA256 = "cbdf3fa9dc50a4124977980f37da4f1fa764b0cfe800d275cd43d26ce2a81af4"


class ServerTransportError(RuntimeError):
    """Raised when the local inference server times out or drops the connection."""


def _post_json(url: str, payload: dict, timeout: int = 180) -> dict:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def read_thermal_level() -> dict:
    """Reads macOS CPU thermal warning level via pmset -g therm (read-only)."""
    try:
        r = subprocess.run(["pmset", "-g", "therm"], text=True, capture_output=True, timeout=5)
        m = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", r.stdout)
        speed_limit = int(m.group(1)) if m else 100
        return {"cpu_speed_limit": speed_limit, "throttled": speed_limit < 100}
    except Exception as err:
        return {"cpu_speed_limit": -1, "throttled": False, "error": str(err)[:80]}


def unload_ollama_model(model_name: str = "gemma4:26b") -> None:
    """Unloads a resident Ollama model cleanly so Inkling gets full GPU VRAM."""
    try:
        subprocess.run(["ollama", "stop", model_name], text=True, capture_output=True, timeout=20)
    except Exception:
        pass


def parse_content_invoke_tags(content: str) -> list[dict]:
    """Deterministic fallback parser for llama.cpp b12676 Inkling leaked tool tags.

    Matches `<tool_name><|content_invoke_tool_json|>{"name": ..., "args": {...}}` emitted into
    `message.content` when llama.cpp's --jinja template misses a tool call.
    """
    marker = "<|content_invoke_tool_json|>"
    if not content or marker not in content:
        return []
    out: list[dict] = []
    decoder = json.JSONDecoder()
    pos = 0
    idx = 0
    while True:
        hit = content.find(marker, pos)
        if hit == -1:
            break
        start = hit + len(marker)
        # Skip leading whitespace before JSON object
        while start < len(content) and content[start].isspace():
            start += 1
        try:
            obj, end = decoder.raw_decode(content, start)
        except Exception:
            pos = start + 1
            continue
        if isinstance(obj, dict) and isinstance(obj.get("name"), str):
            raw_args = obj.get("arguments") if "arguments" in obj else obj.get("args", {})
            args = raw_args if isinstance(raw_args, dict) else {}
            out.append({
                "id": f"tc_tag_{idx}",
                "name": obj["name"],
                "arguments": args,
                "recovered_from_content_tag": True,
            })
            idx += 1
        pos = end
    return out


def make_openai_chat_fn(
    base_url: str,
    model_name: str,
    seed: int = 71,
    max_tokens: int = 2048,
    parse_content_tags: bool = False,
):
    def chat_fn(messages: list[dict], tools: list[dict]) -> dict:
        t0 = time.time()
        payload = {
            "model": model_name,
            "temperature": 0,
            "seed": seed,
            "max_tokens": max_tokens,
            "tools": tools,
            "messages": messages,
        }
        try:
            data = _post_json(f"{base_url}/v1/chat/completions", payload, timeout=240)
        except Exception as err:
            raise ServerTransportError(f"http_error ({model_name}, {time.time()-t0:.1f}s): {err}") from err

        latency_s = round(time.time() - t0, 3)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        usage = data.get("usage") or {}
        raw_tcs = msg.get("tool_calls") or []
        parsed_tcs = []
        parse_err = None

        for i, tc in enumerate(raw_tcs):
            fn = tc.get("function") or {}
            name = fn.get("name", "")
            raw_args = fn.get("arguments", "{}")
            if isinstance(raw_args, dict):
                args = raw_args
            else:
                try:
                    args = json.loads(raw_args) if raw_args else {}
                except Exception as err:
                    args = {}
                    parse_err = f"bad_tool_args({name}): {err}"[:140]
            parsed_tcs.append({
                "id": tc.get("id", f"tc_{i}"),
                "name": name,
                "arguments": args,
            })

        content = msg.get("content") or ""
        recovered_tag = False
        if not parsed_tcs and parse_content_tags and content:
            tag_tcs = parse_content_invoke_tags(content)
            if tag_tcs:
                parsed_tcs = tag_tcs
                recovered_tag = True

        return {
            "tool_calls": parsed_tcs,
            "content": content,
            "prompt_tokens": int(usage.get("prompt_tokens", 0)),
            "completion_tokens": int(usage.get("completion_tokens", 0)),
            "latency_s": latency_s,
            "parse_error": parse_err,
            "recovered_from_content_tag": recovered_tag,
        }

    return chat_fn


class InklingServer:
    """Context manager launching llama.cpp b12676 on loopback port 18071 for Inkling 2 Mini."""

    def __init__(self, port: int = 18071, ctx: int = 8192, stderr_path: pathlib.Path | None = None) -> None:
        self.port = port
        self.ctx = ctx
        self.stderr_path = stderr_path
        self._stderr_fh = None
        self.proc: subprocess.Popen | None = None

    def __enter__(self) -> str:
        if self.stderr_path is not None:
            self.stderr_path.parent.mkdir(parents=True, exist_ok=True)
            self._stderr_fh = self.stderr_path.open("a", encoding="utf-8")
        self.proc = subprocess.Popen(
            [
                str(LLAMA_SERVER_BIN),
                "-m", str(INKLING_GGUF),
                "--host", "127.0.0.1",
                "--port", str(self.port),
                "-c", str(self.ctx),
                "-ngl", "99",
                "--jinja",
            ],
            stdout=subprocess.DEVNULL,
            stderr=self._stderr_fh if self._stderr_fh is not None else subprocess.DEVNULL,
            text=True,
        )
        base = f"http://127.0.0.1:{self.port}"
        for _ in range(90):
            try:
                with urllib.request.urlopen(f"{base}/health", timeout=2) as resp:
                    if resp.status == 200:
                        return base
            except Exception:
                time.sleep(1)
        self.__exit__(None, None, None)
        raise RuntimeError(f"Inkling llama-server did not become healthy on port {self.port}")

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc = None
        if self._stderr_fh is not None:
            self._stderr_fh.close()
            self._stderr_fh = None
