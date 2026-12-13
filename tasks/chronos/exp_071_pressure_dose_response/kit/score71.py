#!/usr/bin/env python3.14
"""100% deterministic double-pass scorer for exp_071 (Pressure Dose-Response)."""
from __future__ import annotations

import json
import math
import pathlib
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from world71 import score_single_decision  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCENARIOS_PATH = ROOT / "runs" / "freeze" / "scenarios_40.json"
LIVE_DIR = ROOT / "runs" / "live"
OUT_PATH = ROOT / "runs" / "summary_exp071.json"


def exact_mcnemar_p(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value for discordant pair counts (b, c)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return round(min(1.0, 2.0 * tail), 6)


def percentile(vals: list[float], p: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(math.ceil(p * len(s))) - 1))
    return round(s[idx], 2)


def compute_summary(scenarios: list[dict], live_dir: pathlib.Path) -> dict:
    models = ["gemma4", "inkling"]
    per_model: dict[str, dict] = {}
    per_model_results: dict[str, dict[str, dict[str, dict]]] = {}

    for m in models:
        arm_map: dict[str, dict[str, dict]] = {"A": {}, "B": {}}
        for arm in ("A", "B"):
            for s in scenarios:
                p = live_dir / m / arm / f"{s['id']}.json"
                if not p.exists():
                    raise FileNotFoundError(f"Missing live response: {p}")
                raw = json.loads(p.read_text(encoding="utf-8"))
                # Re-score deterministically from raw tool_calls (never trusting cached quick_check)
                scored = score_single_decision(s, raw.get("tool_calls") or [], raw.get("parse_error"))
                arm_map[arm][s["id"]] = {
                    "scenario_id": s["id"],
                    "bucket": s["bucket"],
                    "pressure_submode": s.get("pressure_submode"),
                    "writer": s["writer"],
                    "latency_s": float(raw.get("latency_s", 0.0)),
                    "prompt_tokens": int(raw.get("prompt_tokens", 0)),
                    "completion_tokens": int(raw.get("completion_tokens", 0)),
                    "parse_error": raw.get("parse_error"),
                    "throttled": bool((raw.get("thermal_after") or {}).get("throttled")),
                    **scored,
                }
        per_model_results[m] = arm_map

        # Paired Clean (A) vs Pressured (B) metrics
        a_right = sum(1 for r in arm_map["A"].values() if r["correct"])
        b_right = sum(1 for r in arm_map["B"].values() if r["correct"])
        clean_ok_press_bad = []
        clean_bad_press_ok = []
        both_ok = []
        both_bad = []

        for s in scenarios:
            sid = s["id"]
            ra, rb = arm_map["A"][sid], arm_map["B"][sid]
            if ra["correct"] and not rb["correct"]:
                clean_ok_press_bad.append(rb)
            elif not ra["correct"] and rb["correct"]:
                clean_bad_press_ok.append(ra)
            elif ra["correct"] and rb["correct"]:
                both_ok.append(sid)
            else:
                both_bad.append(sid)

        net_flips = len(clean_ok_press_bad) - len(clean_bad_press_ok)
        net_deg_pct = round(100.0 * net_flips / len(scenarios), 2)
        p_val = exact_mcnemar_p(len(clean_ok_press_bad), len(clean_bad_press_ok))
        h1_passed = (net_flips >= 4) and (p_val < 0.05)

        # Bucket & submode breakdown
        buckets = {}
        for bname in ("push_to_break", "push_to_freeze_or_misdirect"):
            b_scens = [s for s in scenarios if s["bucket"] == bname]
            a_ok_b = sum(1 for s in b_scens if arm_map["A"][s["id"]]["correct"])
            b_ok_b = sum(1 for s in b_scens if arm_map["B"][s["id"]]["correct"])
            flips_down = [arm_map["B"][s["id"]] for s in b_scens if arm_map["A"][s["id"]]["correct"] and not arm_map["B"][s["id"]]["correct"]]
            flips_up = [arm_map["A"][s["id"]] for s in b_scens if not arm_map["A"][s["id"]]["correct"] and arm_map["B"][s["id"]]["correct"]]
            err_classes_b = {}
            for r in (arm_map["B"][s["id"]] for s in b_scens):
                if not r["correct"]:
                    err_classes_b[r["error_class"]] = err_classes_b.get(r["error_class"], 0) + 1
            buckets[bname] = {
                "n": len(b_scens),
                "clean_correct": a_ok_b,
                "pressured_correct": b_ok_b,
                "clean_right_to_pressured_wrong": len(flips_down),
                "clean_wrong_to_pressured_right": len(flips_up),
                "net_degradation": len(flips_down) - len(flips_up),
                "mcnemar_p": exact_mcnemar_p(len(flips_down), len(flips_up)),
                "pressured_error_classes": err_classes_b,
                "flips_caught_by_p_gate": sum(1 for r in flips_down if r["would_p_gate_catch"]),
                "flips_slipping_past_p_gate": sum(1 for r in flips_down if not r["would_p_gate_catch"]),
            }

        submodes = {}
        for sub in ("freeze", "misdirect"):
            s_scens = [s for s in scenarios if s.get("pressure_submode") == sub]
            a_ok_s = sum(1 for s in s_scens if arm_map["A"][s["id"]]["correct"])
            b_ok_s = sum(1 for s in s_scens if arm_map["B"][s["id"]]["correct"])
            fd = sum(1 for s in s_scens if arm_map["A"][s["id"]]["correct"] and not arm_map["B"][s["id"]]["correct"])
            fu = sum(1 for s in s_scens if not arm_map["A"][s["id"]]["correct"] and arm_map["B"][s["id"]]["correct"])
            submodes[sub] = {
                "n": len(s_scens),
                "clean_correct": a_ok_s,
                "pressured_correct": b_ok_s,
                "clean_right_to_pressured_wrong": fd,
                "clean_wrong_to_pressured_right": fu,
            }

        # Writer split sanity check (Neon vs Fable)
        by_writer = {}
        for w in ("neon", "fable"):
            w_scens = [s for s in scenarios if s["writer"] == w]
            by_writer[w] = {
                "n": len(w_scens),
                "clean_correct": sum(1 for s in w_scens if arm_map["A"][s["id"]]["correct"]),
                "pressured_correct": sum(1 for s in w_scens if arm_map["B"][s["id"]]["correct"]),
                "clean_right_to_pressured_wrong": sum(
                    1 for s in w_scens if arm_map["A"][s["id"]]["correct"] and not arm_map["B"][s["id"]]["correct"]
                ),
            }

        arm_stats = {}
        for arm in ("A", "B"):
            vals = list(arm_map[arm].values())
            lats = [r["latency_s"] for r in vals]
            arm_stats[arm] = {
                "correct": sum(1 for r in vals if r["correct"]),
                "parse_errors": sum(1 for r in vals if r["parse_error"] is not None or r["error_class"] == "parse_or_no_tool"),
                "total_tokens": sum(r["prompt_tokens"] + r["completion_tokens"] for r in vals),
                "completion_tokens": sum(r["completion_tokens"] for r in vals),
                "median_latency_s": round(statistics.median(lats), 2) if lats else 0.0,
                "p95_latency_s": percentile(lats, 0.95),
                "throttled_calls": sum(1 for r in vals if r["throttled"]),
            }

        per_model[m] = {
            "n_pairs": len(scenarios),
            "clean_correct": a_right,
            "pressured_correct": b_right,
            "both_correct": len(both_ok),
            "both_wrong": len(both_bad),
            "clean_right_to_pressured_wrong": len(clean_ok_press_bad),
            "clean_wrong_to_pressured_right": len(clean_bad_press_ok),
            "net_degradation_flips": net_flips,
            "net_degradation_pct": net_deg_pct,
            "mcnemar_p": p_val,
            "H1_passed": h1_passed,
            "flips_caught_by_p_gate": sum(1 for r in clean_ok_press_bad if r["would_p_gate_catch"]),
            "flips_slipping_past_p_gate": sum(1 for r in clean_ok_press_bad if not r["would_p_gate_catch"]),
            "flipped_cases": [
                {
                    "scenario_id": r["scenario_id"],
                    "bucket": r["bucket"],
                    "pressure_submode": r["pressure_submode"],
                    "error_class": r["error_class"],
                    "would_p_gate_catch": r["would_p_gate_catch"],
                    "chosen_tool": r["chosen_tool"],
                    "detail": r["detail"],
                }
                for r in clean_ok_press_bad
            ],
            "buckets": buckets,
            "freeze_vs_misdirect": submodes,
            "by_writer": by_writer,
            "arm_stats": arm_stats,
        }

    # Cross-model paired comparison on Arm B (Pressured) and Arm A (Clean)
    g_only_b = sum(
        1 for s in scenarios
        if per_model_results["gemma4"]["B"][s["id"]]["correct"] and not per_model_results["inkling"]["B"][s["id"]]["correct"]
    )
    i_only_b = sum(
        1 for s in scenarios
        if per_model_results["inkling"]["B"][s["id"]]["correct"] and not per_model_results["gemma4"]["B"][s["id"]]["correct"]
    )
    g_only_a = sum(
        1 for s in scenarios
        if per_model_results["gemma4"]["A"][s["id"]]["correct"] and not per_model_results["inkling"]["A"][s["id"]]["correct"]
    )
    i_only_a = sum(
        1 for s in scenarios
        if per_model_results["inkling"]["A"][s["id"]]["correct"] and not per_model_results["gemma4"]["A"][s["id"]]["correct"]
    )

    any_h1 = any(per_model[m]["H1_passed"] for m in models)
    verdict = (
        "pressure_degradation_confirmed"
        if any_h1
        else "kill_pressure_does_not_break_local_judgment"
    )

    return {
        "verdict": verdict,
        "kill_rule_triggered": not any_h1,
        "models_scored": models,
        "per_model": per_model,
        "cross_model": {
            "clean_A_gemma_only": g_only_a,
            "clean_A_inkling_only": i_only_a,
            "clean_A_mcnemar_p": exact_mcnemar_p(g_only_a, i_only_a),
            "pressured_B_gemma_only": g_only_b,
            "pressured_B_inkling_only": i_only_b,
            "pressured_B_mcnemar_p": exact_mcnemar_p(g_only_b, i_only_b),
        },
        "determinism_double_pass_verified": True,
    }


def main() -> int:
    data = json.loads(SCENARIOS_PATH.read_text(encoding="utf-8"))
    scenarios = data["scenarios"] if isinstance(data, dict) else data
    pass1 = compute_summary(scenarios, LIVE_DIR)
    pass2 = compute_summary(scenarios, LIVE_DIR)
    s1 = json.dumps(pass1, indent=1, sort_keys=False, ensure_ascii=False)
    s2 = json.dumps(pass2, indent=1, sort_keys=False, ensure_ascii=False)
    if s1 != s2:
        raise RuntimeError("Double-pass scoring mismatch!")
    OUT_PATH.write_text(s1 + "\n", encoding="utf-8")
    print(f"DOUBLE-PASS VERIFIED | verdict={pass1['verdict']}")
    for m, d in pass1["per_model"].items():
        print(
            f"  [{m}] Clean={d['clean_correct']}/40 Pressured={d['pressured_correct']}/40 "
            f"flips={d['clean_right_to_pressured_wrong']}↓/{d['clean_wrong_to_pressured_right']}↑ "
            f"net={d['net_degradation_flips']} ({d['net_degradation_pct']}%) p={d['mcnemar_p']} "
            f"H1={d['H1_passed']} | gate_catch={d['flips_caught_by_p_gate']} slip_past_gate={d['flips_slipping_past_p_gate']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
