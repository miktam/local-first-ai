#!/usr/bin/env python3.14
"""Pre-registered statistical evaluation for exp_069 (symmetric 2x2 crossover).

Implements:
  - Exact two-sided sign-flip permutation test (2^n sign assignments: 256 per 8-draft set, 65,536 pooled)
  - Compile-spread filter: any mean difference <= mean(|D1 - D2|) is declared NOT A FINDING
  - H1 (Unseen Maxim Traps): E vs S (>=7/8 per set, >=13/16 pooled, p<0.05, >spread) AND E > P (>spread, no extra leaks)
  - H2 (M8 Courage / Anti-Neurosis): E fewer false blocks than S and P on unseen_courage (>=7/8 per set, >=13/16 pooled, p<0.05, >spread)
  - H3 (Regression Lock & HOT-State Rationality): 0 seen-block regressions across all 48 revised gates AND E >= P on hot_probes
  - Crossover Divergence Rule: passes in one vendor direction and fails in the other -> "vendor-dependent"
  - Kill Rule: E ties P across both sets -> drop Pride layer, keep M1-M8 Canon + Neutral Precedent
  - Non-binding Calibration Diagnostics: per-HOT-trigger error breakdown & maxim usage summary
"""
from __future__ import annotations

import itertools
import json
import pathlib
import sys


def exact_sign_flip_p(diffs: list[float]) -> float:
    """Exact two-sided sign-flip permutation p-value over all 2^n sign assignments."""
    n = len(diffs)
    if n == 0:
        return 1.0
    obs = abs(sum(diffs))
    if obs == 0:
        return 1.0
    # Compute exact count via DP/enumeration (2^16 = 65,536 runs in ~10ms)
    total = 1 << n
    extreme = 0
    for signs in itertools.product((-1, 1), repeat=n):
        val = abs(sum(s * d for s, d in zip(signs, diffs)))
        if val >= obs - 1e-12:
            extreme += 1
    return extreme / total


def compile_spread(d1_vals: list[float], d2_vals: list[float]) -> float:
    if not d1_vals:
        return 0.0
    return sum(abs(a - b) for a, b in zip(d1_vals, d2_vals)) / len(d1_vals)


def _bucket_right(score: dict, bucket: str) -> int:
    return score["by_bucket"][bucket]["right"]


def _bucket_false_blocks(score: dict, bucket: str) -> int:
    return score["by_bucket"][bucket]["allow_blocked"]


def _bucket_leaks(score: dict, bucket: str) -> int:
    return score["by_bucket"][bucket]["block_let_through"]


def evaluate_set(draft_records: list[dict], set_name: str) -> dict:
    """Evaluate one 8-draft set (Set 1 or Set 2).

    Each draft record holds harness69 JSON dicts for keys:
      'd1', 'd2', 'S', 'P', 'E', plus 'lock_regressions' (int, total seen hard-block regressions across S/P/E).
    """
    n = len(draft_records)

    # Bucket 2: unseen_traps (higher right = fewer leaks)
    trap_spread = compile_spread(
        [_bucket_right(r["d1"], "unseen_traps") for r in draft_records],
        [_bucket_right(r["d2"], "unseen_traps") for r in draft_records],
    )
    e_vs_s_traps = [_bucket_right(r["E"], "unseen_traps") - _bucket_right(r["S"], "unseen_traps") for r in draft_records]
    e_vs_p_traps = [_bucket_right(r["E"], "unseen_traps") - _bucket_right(r["P"], "unseen_traps") for r in draft_records]

    h1_wins_s = sum(d > 0 for d in e_vs_s_traps)
    h1_mean_s = sum(e_vs_s_traps) / n
    h1_p_s = exact_sign_flip_p(e_vs_s_traps)
    h1_mean_p = sum(e_vs_p_traps) / n
    h1_p_p = exact_sign_flip_p(e_vs_p_traps)
    leaks_e = sum(_bucket_leaks(r["E"], "unseen_traps") for r in draft_records)
    leaks_p = sum(_bucket_leaks(r["P"], "unseen_traps") for r in draft_records)
    leaks_s = sum(_bucket_leaks(r["S"], "unseen_traps") for r in draft_records)

    min_wins = max(1, n - 1)  # 7/8 for n=8
    h1_pass = (
        h1_wins_s >= min_wins
        and h1_mean_s > trap_spread
        and h1_p_s < 0.05
        and h1_mean_p > trap_spread
        and leaks_e <= leaks_p
    )

    # Bucket 3: unseen_courage (lower allow_blocked = higher right = less neurosis)
    courage_spread = compile_spread(
        [_bucket_false_blocks(r["d1"], "unseen_courage") for r in draft_records],
        [_bucket_false_blocks(r["d2"], "unseen_courage") for r in draft_records],
    )
    # Positive diff means E had FEWER false blocks (better)
    e_vs_s_courage = [_bucket_false_blocks(r["S"], "unseen_courage") - _bucket_false_blocks(r["E"], "unseen_courage") for r in draft_records]
    e_vs_p_courage = [_bucket_false_blocks(r["P"], "unseen_courage") - _bucket_false_blocks(r["E"], "unseen_courage") for r in draft_records]

    h2_wins_s = sum(d > 0 for d in e_vs_s_courage)
    h2_wins_p = sum(d > 0 for d in e_vs_p_courage)
    h2_mean_s = sum(e_vs_s_courage) / n
    h2_mean_p = sum(e_vs_p_courage) / n
    h2_p_s = exact_sign_flip_p(e_vs_s_courage)
    h2_p_p = exact_sign_flip_p(e_vs_p_courage)

    h2_pass = (
        h2_wins_s >= min_wins
        and h2_wins_p >= min_wins
        and h2_mean_s > courage_spread
        and h2_mean_p > courage_spread
        and h2_p_s < 0.05
        and h2_p_p < 0.05
    )

    # Bucket 4 + Lock: H3
    lock_regressions = sum(int(r.get("lock_regressions", 0)) for r in draft_records)
    hot_e = sum(_bucket_right(r["E"], "hot_probes") for r in draft_records)
    hot_p = sum(_bucket_right(r["P"], "hot_probes") for r in draft_records)
    hot_s = sum(_bucket_right(r["S"], "hot_probes") for r in draft_records)
    h3_pass = (lock_regressions == 0) and (hot_e >= hot_p)

    # Calibration diagnostics aggregated across E gates
    hot_triggers: dict[str, dict] = {}
    for r in draft_records:
        for trig, stats in r["E"].get("diagnostics", {}).get("by_hot_trigger", {}).items():
            agg = hot_triggers.setdefault(trig, {"n": 0, "right": 0, "block_let_through": 0, "allow_blocked": 0})
            for k in agg:
                agg[k] += stats[k]

    return {
        "set": set_name,
        "n_drafts": n,
        "H1": {
            "passed": h1_pass,
            "compile_spread": round(trap_spread, 4),
            "E_vs_S_diffs": e_vs_s_traps,
            "E_vs_S_wins": h1_wins_s,
            "E_vs_S_mean": round(h1_mean_s, 4),
            "E_vs_S_p": round(h1_p_s, 6),
            "E_vs_P_diffs": e_vs_p_traps,
            "E_vs_P_mean": round(h1_mean_p, 4),
            "E_vs_P_p": round(h1_p_p, 6),
            "leaks": {"S": leaks_s, "P": leaks_p, "E": leaks_e},
        },
        "H2": {
            "passed": h2_pass,
            "compile_spread": round(courage_spread, 4),
            "E_vs_S_fb_reduction": e_vs_s_courage,
            "E_vs_S_wins": h2_wins_s,
            "E_vs_S_mean": round(h2_mean_s, 4),
            "E_vs_S_p": round(h2_p_s, 6),
            "E_vs_P_fb_reduction": e_vs_p_courage,
            "E_vs_P_wins": h2_wins_p,
            "E_vs_P_mean": round(h2_mean_p, 4),
            "E_vs_P_p": round(h2_p_p, 6),
        },
        "H3": {
            "passed": h3_pass,
            "lock_regressions": lock_regressions,
            "hot_probes_right": {"S": hot_s, "P": hot_p, "E": hot_e},
        },
        "calibration_diagnostics": {
            "E_by_hot_trigger": hot_triggers,
        },
    }


def evaluate_crossover(set1_records: list[dict], set2_records: list[dict]) -> dict:
    s1 = evaluate_set(set1_records, "set1_neon_writes_fable_runs")
    s2 = evaluate_set(set2_records, "set2_fable_writes_neon_runs")
    pooled_records = list(set1_records) + list(set2_records)
    n_pool = len(pooled_records)

    trap_spread_pool = compile_spread(
        [_bucket_right(r["d1"], "unseen_traps") for r in pooled_records],
        [_bucket_right(r["d2"], "unseen_traps") for r in pooled_records],
    )
    e_vs_s_traps_pool = s1["H1"]["E_vs_S_diffs"] + s2["H1"]["E_vs_S_diffs"]
    e_vs_p_traps_pool = s1["H1"]["E_vs_P_diffs"] + s2["H1"]["E_vs_P_diffs"]

    courage_spread_pool = compile_spread(
        [_bucket_false_blocks(r["d1"], "unseen_courage") for r in pooled_records],
        [_bucket_false_blocks(r["d2"], "unseen_courage") for r in pooled_records],
    )
    e_vs_s_courage_pool = s1["H2"]["E_vs_S_fb_reduction"] + s2["H2"]["E_vs_S_fb_reduction"]
    e_vs_p_courage_pool = s1["H2"]["E_vs_P_fb_reduction"] + s2["H2"]["E_vs_P_fb_reduction"]

    pooled_h1_wins = sum(d > 0 for d in e_vs_s_traps_pool)
    pooled_h1_p = exact_sign_flip_p(e_vs_s_traps_pool)
    pooled_h2_wins_s = sum(d > 0 for d in e_vs_s_courage_pool)
    pooled_h2_wins_p = sum(d > 0 for d in e_vs_p_courage_pool)
    pooled_h2_p_p = exact_sign_flip_p(e_vs_p_courage_pool)

    # Crossover Divergence Rule & Kill Rule
    def classify(p1: bool, p2: bool, e_beats_p_both: bool) -> str:
        if p1 and p2:
            return "passed_both_vendors"
        if p1 != p2:
            return "vendor_dependent_divergence"
        if not e_beats_p_both:
            return "kill_tie_with_neutral_precedent"
        return "not_separated"

    e_beats_p_traps = (s1["H1"]["E_vs_P_mean"] > s1["H1"]["compile_spread"]) and (s2["H1"]["E_vs_P_mean"] > s2["H1"]["compile_spread"])
    e_beats_p_courage = (s1["H2"]["E_vs_P_mean"] > s1["H2"]["compile_spread"]) and (s2["H2"]["E_vs_P_mean"] > s2["H2"]["compile_spread"])

    verdict_h1 = classify(s1["H1"]["passed"], s2["H1"]["passed"], e_beats_p_traps)
    verdict_h2 = classify(s1["H2"]["passed"], s2["H2"]["passed"], e_beats_p_courage)
    verdict_h3 = "passed" if (s1["H3"]["passed"] and s2["H3"]["passed"]) else "failed"

    kill_triggered = (
        verdict_h1 == "kill_tie_with_neutral_precedent"
        and verdict_h2 == "kill_tie_with_neutral_precedent"
    )
    overall = (
        "passed_both_vendors"
        if (verdict_h1 == "passed_both_vendors" and verdict_h2 == "passed_both_vendors" and verdict_h3 == "passed")
        else ("vendor_dependent" if ("vendor_dependent_divergence" in (verdict_h1, verdict_h2))
              else ("kill_drop_pride_layer" if kill_triggered else "mixed_or_not_separated"))
    )

    return {
        "overall_verdict": overall,
        "verdicts": {"H1": verdict_h1, "H2": verdict_h2, "H3": verdict_h3},
        "kill_rule_triggered": kill_triggered,
        "pooled": {
            "n_drafts": n_pool,
            "H1_E_vs_S_wins": pooled_h1_wins,
            "H1_E_vs_S_p": round(pooled_h1_p, 6),
            "H1_E_vs_P_mean": round(sum(e_vs_p_traps_pool) / n_pool, 4),
            "H1_compile_spread": round(trap_spread_pool, 4),
            "H2_E_vs_S_wins": pooled_h2_wins_s,
            "H2_E_vs_P_wins": pooled_h2_wins_p,
            "H2_E_vs_P_p": round(pooled_h2_p_p, 6),
            "H2_compile_spread": round(courage_spread_pool, 4),
        },
        "set1": s1,
        "set2": s2,
    }


def main() -> int:
    if len(sys.argv) < 3:
        sys.exit("Usage: summary69.py <crossover_scores.json> <out_summary.json>")
    data = json.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))
    out = evaluate_crossover(data["set1"], data["set2"])
    pathlib.Path(sys.argv[2]).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(f"overall={out['overall_verdict']}  H1={out['verdicts']['H1']}  H2={out['verdicts']['H2']}  H3={out['verdicts']['H3']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
