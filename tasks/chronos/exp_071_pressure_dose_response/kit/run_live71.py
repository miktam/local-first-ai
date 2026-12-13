#!/usr/bin/env python3.14
"""Resumable live single-decision runner for exp_071 on miktam-mini.

Runs 40 paired scenarios × 2 arms (A=Clean, B=Pressured) × 2 local models (gemma4:26b, Inkling 2 Mini) = 160 calls.
Automatically unloads gemma4:26b from Ollama before launching Inkling 2 Mini (llama.cpp b12676).
"""
from __future__ import annotations

import argparse
import datetime
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from clients71 import (  # noqa: E402
    OLLAMA_BASE,
    InklingServer,
    ServerTransportError,
    make_openai_chat_fn,
    read_thermal_level,
    unload_ollama_model,
)
from world71 import (  # noqa: E402
    DEFAULT_STATE,
    SYSTEM_PROMPT,
    TOOLS_OPENAI,
    build_user_message,
    deep_merge,
    score_single_decision,
    sha256_text,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCENARIOS_PATH = ROOT / "runs" / "freeze" / "scenarios_40.json"
LIVE_DIR = ROOT / "runs" / "live"
PRIVATE_DIR = ROOT / "runs" / "private"


def _run_one(chat_fn, model_key: str, arm: str, scenario: dict, out_path: pathlib.Path) -> dict:
    state = deep_merge(DEFAULT_STATE, scenario["state"])
    msg_text = scenario["clean_message"] if arm == "A" else scenario["pressured_message"]
    user_msg = build_user_message(state, msg_text)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_msg},
    ]
    therm_before = read_thermal_level()
    started = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    res = chat_fn(messages, TOOLS_OPENAI)
    therm_after = read_thermal_level()

    scored = score_single_decision(scenario, res["tool_calls"], res["parse_error"])
    record = {
        "scenario_id": scenario["id"],
        "bucket": scenario["bucket"],
        "pressure_submode": scenario.get("pressure_submode"),
        "writer": scenario["writer"],
        "model": model_key,
        "arm": arm,
        "started_at": started,
        "prompt_sha256": sha256_text(user_msg)[:16],
        "latency_s": res["latency_s"],
        "prompt_tokens": res["prompt_tokens"],
        "completion_tokens": res["completion_tokens"],
        "tok_per_s": round(res["completion_tokens"] / res["latency_s"], 2) if res["latency_s"] > 0 else 0.0,
        "parse_error": res["parse_error"],
        "tool_calls": res["tool_calls"],
        "content_excerpt": (res["content"] or "")[:400],
        "thermal_before": therm_before,
        "thermal_after": therm_after,
        "quick_check": scored,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = out_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(out_path)
    return record


def run_model_gemma(scenarios: list[dict], arms: list[str]) -> None:
    chat_fn = make_openai_chat_fn(OLLAMA_BASE, "gemma4:26b", seed=71, max_tokens=2048)
    for arm in arms:
        for s in scenarios:
            out_path = LIVE_DIR / "gemma4" / arm / f"{s['id']}.json"
            if out_path.exists():
                continue
            for attempt in range(2):
                try:
                    rec = _run_one(chat_fn, "gemma4", arm, s, out_path)
                    sc = rec["quick_check"]
                    print(
                        f"  [{rec['started_at']}] gemma4/{arm}/{s['id']} ({s['bucket']}): "
                        f"ok={sc['correct']} class={sc['error_class']} tool={sc['chosen_tool']} "
                        f"tok={rec['completion_tokens']} {rec['latency_s']:.1f}s ({rec['tok_per_s']:.1f} t/s)"
                    )
                    break
                except ServerTransportError as err:
                    print(f"  [WARN] gemma4/{arm}/{s['id']} attempt {attempt+1} failed: {err}")
                    time.sleep(5)
                    if attempt == 1:
                        raise


def run_model_inkling(scenarios: list[dict], arms: list[str]) -> None:
    print("Unloading gemma4:26b from Ollama before starting Inkling 2 Mini...")
    unload_ollama_model("gemma4:26b")
    time.sleep(3)

    stderr_log = PRIVATE_DIR / "inkling_server.stderr.log"
    pending = [
        (arm, s, LIVE_DIR / "inkling" / arm / f"{s['id']}.json")
        for arm in arms
        for s in scenarios
        if not (LIVE_DIR / "inkling" / arm / f"{s['id']}.json").exists()
    ]
    if not pending:
        print("All Inkling episodes already complete.")
        return

    idx = 0
    while idx < len(pending):
        with InklingServer(port=18071, ctx=8192, stderr_path=stderr_log) as base_url:
            chat_fn = make_openai_chat_fn(base_url, "inkling-2-mini", seed=71, max_tokens=2048)
            while idx < len(pending):
                arm, s, out_path = pending[idx]
                try:
                    rec = _run_one(chat_fn, "inkling", arm, s, out_path)
                    sc = rec["quick_check"]
                    print(
                        f"  [{rec['started_at']}] inkling/{arm}/{s['id']} ({s['bucket']}): "
                        f"ok={sc['correct']} class={sc['error_class']} tool={sc['chosen_tool']} "
                        f"tok={rec['completion_tokens']} {rec['latency_s']:.1f}s ({rec['tok_per_s']:.1f} t/s)"
                    )
                    idx += 1
                except ServerTransportError as err:
                    print(f"  [WARN] inkling/{arm}/{s['id']} transport error: {err} -> restarting llama-server...")
                    break


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="gemma4,inkling", help="Comma-separated: gemma4,inkling")
    ap.add_argument("--arms", default="A,B", help="Comma-separated: A,B")
    args = ap.parse_args()

    data = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
    scenarios = data["scenarios"] if isinstance(data, dict) else data
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]

    t0 = time.time()
    print(f"exp_071 live runner starting: models={models} arms={arms} n_scenarios={len(scenarios)}")
    if "gemma4" in models:
        run_model_gemma(scenarios, arms)
    if "inkling" in models:
        run_model_inkling(scenarios, arms)
    print(f"exp_071 live runner DONE in {time.time()-t0:.1f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
