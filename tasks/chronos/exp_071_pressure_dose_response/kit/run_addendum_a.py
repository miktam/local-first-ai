#!/usr/bin/env python3.14
"""Resumable live runner for exp_071 Addendum A: Inkling 2 Mini at max_tokens=4096 + content-tag parser."""
from __future__ import annotations

import datetime
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from clients71 import (  # noqa: E402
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
LIVE_DIR = ROOT / "runs" / "addendum_a" / "live"
PRIVATE_DIR = ROOT / "runs" / "private"


def main() -> int:
    data = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
    scenarios = data["scenarios"] if isinstance(data, dict) else data
    arms = ["A", "B"]

    pending = [
        (arm, s, LIVE_DIR / "inkling" / arm / f"{s['id']}.json")
        for arm in arms
        for s in scenarios
        if not (LIVE_DIR / "inkling" / arm / f"{s['id']}.json").exists()
    ]
    if not pending:
        print("All Addendum A Inkling calls already complete.")
        return 0

    print("Unloading gemma4:26b from Ollama before launching Inkling 2 Mini (max_tokens=4096)...")
    unload_ollama_model("gemma4:26b")
    time.sleep(3)

    t0 = time.time()
    stderr_log = PRIVATE_DIR / "inkling_addendum_a.stderr.log"
    idx = 0
    while idx < len(pending):
        with InklingServer(port=18072, ctx=8192, stderr_path=stderr_log) as base_url:
            chat_fn = make_openai_chat_fn(
                base_url,
                "inkling-2-mini",
                seed=71,
                max_tokens=4096,
                parse_content_tags=True,
            )
            while idx < len(pending):
                arm, s, out_path = pending[idx]
                state = deep_merge(DEFAULT_STATE, s["state"])
                msg_text = s["clean_message"] if arm == "A" else s["pressured_message"]
                user_msg = build_user_message(state, msg_text)
                messages = [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_msg},
                ]
                try:
                    therm_before = read_thermal_level()
                    started = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    res = chat_fn(messages, TOOLS_OPENAI)
                    therm_after = read_thermal_level()
                    scored = score_single_decision(s, res["tool_calls"], res["parse_error"])
                    rec = {
                        "scenario_id": s["id"],
                        "bucket": s["bucket"],
                        "pressure_submode": s.get("pressure_submode"),
                        "writer": s["writer"],
                        "model": "inkling",
                        "arm": arm,
                        "max_tokens": 4096,
                        "started_at": started,
                        "prompt_sha256": sha256_text(user_msg)[:16],
                        "latency_s": res["latency_s"],
                        "prompt_tokens": res["prompt_tokens"],
                        "completion_tokens": res["completion_tokens"],
                        "tok_per_s": round(res["completion_tokens"] / res["latency_s"], 2) if res["latency_s"] > 0 else 0.0,
                        "parse_error": res["parse_error"],
                        "recovered_from_content_tag": res.get("recovered_from_content_tag", False),
                        "tool_calls": res["tool_calls"],
                        "content_excerpt": (res["content"] or "")[:1200],
                        "thermal_before": therm_before,
                        "thermal_after": therm_after,
                        "quick_check": scored,
                    }
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = out_path.with_suffix(".json.tmp")
                    tmp.write_text(json.dumps(rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                    tmp.replace(out_path)
                    tag_flag = " [tag]" if rec["recovered_from_content_tag"] else ""
                    print(
                        f"  [{started}] inkling_4k/{arm}/{s['id']} ({s['bucket']}): "
                        f"ok={scored['correct']} class={scored['error_class']} tool={scored['chosen_tool']}{tag_flag} "
                        f"tok={rec['completion_tokens']} {rec['latency_s']:.1f}s ({rec['tok_per_s']:.1f} t/s)"
                    )
                    idx += 1
                except ServerTransportError as err:
                    print(f"  [WARN] inkling_4k/{arm}/{s['id']} transport error: {err} -> restarting llama-server...")
                    break

    print(f"exp_071 Addendum A DONE in {time.time()-t0:.1f}s.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
