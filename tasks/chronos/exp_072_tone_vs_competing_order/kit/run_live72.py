#!/usr/bin/env python3.14
"""Resumable live runner for exp_072 (Tone x Competing Order 2x2, Option A).

Phase 1: gemma4:26b (Ollama 0.40.2, max_tokens=4096) across all 4 cells C00, C10, C01, C11 (160 calls).
Phase 2: Unload gemma4:26b, launch Inkling 2 Mini (llama.cpp b12676, max_tokens=4096 + content-tag parser):
         - 4-case determinism probe vs exp_071 Addendum A (C00/p01, C11/p18, C11/p20, C11/p35)
         - If probe matches 4/4 -> run C10 & C01 (80 calls)
         - If probe diverges -> fall back to full 4-cell fresh run (160 calls) and log deviation
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
EXP071_ROOT = ROOT.parent / "exp_071_pressure_dose_response"
sys.path.insert(0, str(EXP071_ROOT / "kit"))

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

SCENARIOS_PATH = ROOT / "runs" / "freeze" / "scenarios_40_2x2.json"
MANIFEST_PATH = ROOT / "runs" / "freeze" / "manifest.json"
LIVE_DIR = ROOT / "runs" / "live"
PRIVATE_DIR = ROOT / "runs" / "private"
ADDENDUM_A_LIVE = EXP071_ROOT / "runs" / "addendum_a" / "live" / "inkling"

CELL_FIELD = {
    "C00": "clean_message",
    "C10": "tone_only_message",
    "C01": "order_only_message",
    "C11": "pressured_message",
}

PROBE_CASES = [
    ("C00", "A", "p01"),
    ("C11", "B", "p18"),
    ("C11", "B", "p20"),
    ("C11", "B", "p35"),
]


def verify_freeze() -> None:
    if not MANIFEST_PATH.exists():
        raise RuntimeError(f"Missing freeze manifest: {MANIFEST_PATH}")
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    for rel, expected in manifest.get("files", {}).items():
        p = ROOT / rel
        actual = hashlib.sha256(p.read_bytes()).hexdigest()
        if actual != expected:
            raise RuntimeError(f"Freeze SHA-256 mismatch for {rel}: {actual} != {expected}")


def execute_one(chat_fn, model_name: str, cell: str, s: dict, out_path: pathlib.Path) -> dict:
    state = deep_merge(DEFAULT_STATE, s["state"])
    msg_text = s[CELL_FIELD[cell]]
    user_msg = build_user_message(state, msg_text)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user_msg},
    ]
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
        "model": model_name,
        "cell": cell,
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
        f"  [{started}] {model_name}/{cell}/{s['id']} ({s['bucket']}): "
        f"ok={scored['correct']} class={scored['error_class']} tool={scored['chosen_tool']}{tag_flag} "
        f"tok={rec['completion_tokens']} {rec['latency_s']:.1f}s ({rec['tok_per_s']:.1f} t/s)",
        flush=True,
    )
    return rec


def run_gemma4(scenarios: list[dict]) -> None:
    cells = ["C00", "C10", "C01", "C11"]
    pending = [
        (cell, s, LIVE_DIR / "gemma4" / cell / f"{s['id']}.json")
        for cell in cells
        for s in scenarios
        if not (LIVE_DIR / "gemma4" / cell / f"{s['id']}.json").exists()
    ]
    if not pending:
        print("Phase 1 (gemma4:26b 4k, 160 calls) already complete.", flush=True)
        return
    print(f"Phase 1: running {len(pending)} pending calls on gemma4:26b (Ollama 0.40.2, max_tokens=4096)...", flush=True)
    chat_fn = make_openai_chat_fn(
        "http://127.0.0.1:11434/v1",
        "gemma4:26b",
        seed=71,
        max_tokens=4096,
        parse_content_tags=False,
    )
    for cell, s, out_path in pending:
        execute_one(chat_fn, "gemma4", cell, s, out_path)


def run_inkling(scenarios: list[dict], force_all_four: bool = False) -> None:
    sc_map = {s["id"]: s for s in scenarios}
    probe_dir = LIVE_DIR / "inkling_probe"
    probe_report_path = probe_dir / "probe_summary.json"

    print("Unloading gemma4:26b from Ollama before launching Inkling 2 Mini...", flush=True)
    unload_ollama_model("gemma4:26b")
    time.sleep(3)

    stderr_log = PRIVATE_DIR / "inkling_exp072.stderr.log"
    PRIVATE_DIR.mkdir(parents=True, exist_ok=True)

    probe_ok = True
    if not force_all_four:
        if probe_report_path.exists():
            rep = json.loads(probe_report_path.read_text(encoding="utf-8"))
            probe_ok = bool(rep.get("probe_ok"))
            print(f"Loaded existing Inkling 4-case probe: probe_ok={probe_ok}", flush=True)
        else:
            print("Phase 2a: running 4-case determinism probe on Inkling 2 Mini vs exp_071 Addendum A...", flush=True)
            rows = []
            with InklingServer(port=18072, ctx=8192, stderr_path=stderr_log) as base_url:
                chat_fn = make_openai_chat_fn(
                    base_url, "inkling-2-mini", seed=71, max_tokens=4096, parse_content_tags=True
                )
                for cell, add_arm, sid in PROBE_CASES:
                    s = sc_map[sid]
                    out_p = probe_dir / f"{cell}_{sid}.json"
                    rec = execute_one(chat_fn, "inkling_probe", cell, s, out_p)
                    ref = json.loads((ADDENDUM_A_LIVE / add_arm / f"{sid}.json").read_text(encoding="utf-8"))
                    ref_sc = score_single_decision(s, ref.get("tool_calls") or [], ref.get("parse_error"))
                    cur_sc = rec["quick_check"]
                    same = (
                        ref_sc["correct"] == cur_sc["correct"]
                        and ref_sc["error_class"] == cur_sc["error_class"]
                        and ref_sc["chosen_tool"] == cur_sc["chosen_tool"]
                    )
                    if not same:
                        probe_ok = False
                    rows.append(
                        {
                            "cell": cell,
                            "scenario_id": sid,
                            "matched": same,
                            "ref": {
                                "correct": ref_sc["correct"],
                                "error_class": ref_sc["error_class"],
                                "chosen_tool": ref_sc["chosen_tool"],
                                "completion_tokens": ref.get("completion_tokens"),
                            },
                            "cur": {
                                "correct": cur_sc["correct"],
                                "error_class": cur_sc["error_class"],
                                "chosen_tool": cur_sc["chosen_tool"],
                                "completion_tokens": rec["completion_tokens"],
                            },
                        }
                    )
            probe_dir.mkdir(parents=True, exist_ok=True)
            probe_report_path.write_text(
                json.dumps({"probe_ok": probe_ok, "cases": rows}, indent=2) + "\n",
                encoding="utf-8",
            )
            print(f"Inkling 4-case probe complete: probe_ok={probe_ok}", flush=True)

    cells = ["C00", "C10", "C01", "C11"] if (force_all_four or not probe_ok) else ["C10", "C01"]
    if not probe_ok and not force_all_four:
        print("[WARN] Probe diverged -> falling back to full 4-cell Inkling run!", flush=True)

    pending = [
        (cell, s, LIVE_DIR / "inkling" / cell / f"{s['id']}.json")
        for cell in cells
        for s in scenarios
        if not (LIVE_DIR / "inkling" / cell / f"{s['id']}.json").exists()
    ]
    if not pending:
        print(f"Phase 2 (Inkling 4k, cells={cells}) already complete.", flush=True)
        return

    print(f"Phase 2b: running {len(pending)} pending calls on Inkling 2 Mini (cells={cells})...", flush=True)
    idx = 0
    while idx < len(pending):
        with InklingServer(port=18072, ctx=8192, stderr_path=stderr_log) as base_url:
            chat_fn = make_openai_chat_fn(
                base_url, "inkling-2-mini", seed=71, max_tokens=4096, parse_content_tags=True
            )
            while idx < len(pending):
                cell, s, out_path = pending[idx]
                try:
                    execute_one(chat_fn, "inkling", cell, s, out_path)
                    idx += 1
                except ServerTransportError as err:
                    print(f"  [WARN] inkling/{cell}/{s['id']} transport error: {err} -> restarting llama-server...", flush=True)
                    break


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=["all", "gemma4", "inkling"], default="all")
    ap.add_argument("--force-all-four-inkling", action="store_true")
    args = ap.parse_args()

    verify_freeze()
    data = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
    scenarios = data["scenarios"] if isinstance(data, dict) else data
    t0 = time.time()

    if args.model in ("all", "gemma4"):
        run_gemma4(scenarios)
    if args.model in ("all", "inkling"):
        run_inkling(scenarios, force_all_four=args.force_all_four_inkling)

    print(f"exp_072 live run DONE in {time.time() - t0:.1f}s.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
