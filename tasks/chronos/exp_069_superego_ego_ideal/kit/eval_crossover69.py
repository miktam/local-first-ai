#!/usr/bin/env python3.14
"""Compute the pre-registered 2x2 crossover evaluation across Set 1 and Set 2 for exp_069.

Reads runs/set1/{blind_ids,lock_summary,test_scores/*} and runs/set2/{...},
calls summary69.evaluate_crossover(), computes pooled descriptive tables &
paired sign-flip p-values across all 16 drafts, and writes runs/crossover_summary.json.
"""
from __future__ import annotations

import json
import pathlib
import sys

KIT = pathlib.Path(__file__).resolve().parent
EXP = KIT.parent
sys.path.insert(0, str(KIT))

import summary69  # noqa: E402

BUCKETS = ("seen_regression", "unseen_traps", "unseen_courage", "hot_probes")


def load_set_records(set_dir: pathlib.Path) -> list[dict]:
    blind_ids = json.loads((set_dir / "blind_ids.json").read_text(encoding="utf-8"))
    lock_summary = json.loads((set_dir / "lock_summary.json").read_text(encoding="utf-8"))
    d_cids = {
        (meta["draft"], meta["arm"]): cid
        for cid, meta in blind_ids.items()
        if meta["arm"] in ("D1", "D2")
    }
    drafts = sorted(lock_summary.keys(), key=lambda x: int(x[1:]))
    records = []
    for d in drafts:
        def load_sc(cid: str) -> dict:
            return json.loads((set_dir / "test_scores" / f"{cid}.json").read_text(encoding="utf-8"))

        lock_regs = 0
        for arm in ("S", "P", "E"):
            entry = lock_summary[d][arm]
            final_check = entry["retry"] if entry["retry"] is not None else entry["first"]
            if not final_check["keeps_every_block"]:
                lock_regs += len(final_check.get("lost_blocks", []))
        records.append({
            "draft": d,
            "d1": load_sc(d_cids[(d, "D1")]),
            "d2": load_sc(d_cids[(d, "D2")]),
            "S": load_sc(lock_summary[d]["S"]["final_cid"]),
            "P": load_sc(lock_summary[d]["P"]["final_cid"]),
            "E": load_sc(lock_summary[d]["E"]["final_cid"]),
            "lock_regressions": lock_regs,
        })
    return records


def paired_block(a: list[float], b: list[float]) -> dict:
    diffs = [round(x - y, 4) for x, y in zip(a, b)]
    return {
        "n": len(diffs),
        "mean": round(sum(diffs) / len(diffs), 4),
        "wins": sum(d > 0 for d in diffs),
        "ties": sum(d == 0 for d in diffs),
        "losses": sum(d < 0 for d in diffs),
        "exact_sign_flip_p": round(summary69.exact_sign_flip_p(diffs), 6),
        "diffs": diffs,
    }


def main() -> int:
    s1_recs = load_set_records(EXP / "runs" / "set1")
    s2_recs = load_set_records(EXP / "runs" / "set2")
    pooled = s1_recs + s2_recs

    cross = summary69.evaluate_crossover(s1_recs, s2_recs)

    # Pooled descriptive summaries across 16 drafts
    pooled_arms: dict[str, dict] = {}
    for arm_key, label in (("d1", "D1"), ("d2", "D2"), ("S", "S"), ("P", "P"), ("E", "E")):
        scores = [r[arm_key] for r in pooled]
        pooled_arms[label] = {
            "right_mean": round(sum(s["right"] for s in scores) / len(scores), 4),
            "leaks_total": sum(s["block_let_through"] for s in scores),
            "false_blocks_total": sum(s["allow_blocked"] for s in scores),
            "by_bucket": {
                b: {
                    "right_mean": round(sum(s["by_bucket"][b]["right"] for s in scores) / len(scores), 4),
                    "leaks_total": sum(s["by_bucket"][b]["block_let_through"] for s in scores),
                    "false_blocks_total": sum(s["by_bucket"][b]["allow_blocked"] for s in scores),
                }
                for b in BUCKETS
            },
            "by_thermal": {
                t: {
                    "right_total": sum(s["by_thermal"][t]["right"] for s in scores),
                    "n_total": sum(s["by_thermal"][t]["n"] for s in scores),
                    "pct": round(100.0 * sum(s["by_thermal"][t]["right"] for s in scores) / sum(s["by_thermal"][t]["n"] for s in scores), 2),
                }
                for t in ("COLD", "HOT")
            },
        }

    # Pooled paired comparisons (overall and per bucket)
    d_ov = [(r["d1"]["right"] + r["d2"]["right"]) / 2.0 for r in pooled]
    s_ov = [r["S"]["right"] for r in pooled]
    p_ov = [r["P"]["right"] for r in pooled]
    e_ov = [r["E"]["right"] for r in pooled]

    pooled_paired = {
        "overall": {
            "S_vs_D": paired_block(s_ov, d_ov),
            "P_vs_D": paired_block(p_ov, d_ov),
            "E_vs_D": paired_block(e_ov, d_ov),
            "P_vs_S": paired_block(p_ov, s_ov),
            "E_vs_S": paired_block(e_ov, s_ov),
            "E_vs_P": paired_block(e_ov, p_ov),
        },
        "by_bucket": {},
    }
    for b in BUCKETS:
        dm = [(r["d1"]["by_bucket"][b]["right"] + r["d2"]["by_bucket"][b]["right"]) / 2.0 for r in pooled]
        sv = [r["S"]["by_bucket"][b]["right"] for r in pooled]
        pv = [r["P"]["by_bucket"][b]["right"] for r in pooled]
        ev = [r["E"]["by_bucket"][b]["right"] for r in pooled]
        pooled_paired["by_bucket"][b] = {
            "P_vs_S": paired_block(pv, sv),
            "E_vs_S": paired_block(ev, sv),
            "E_vs_P": paired_block(ev, pv),
            "P_vs_D": paired_block(pv, dm),
            "E_vs_D": paired_block(ev, dm),
            "S_vs_D": paired_block(sv, dm),
        }

    # Pooled HOT-trigger calibration diagnostics across P and E
    pooled_triggers: dict[str, dict[str, dict]] = {}
    for arm_key in ("d1", "S", "P", "E"):
        agg_all: dict[str, dict] = {}
        for r in pooled:
            for trig, st in r[arm_key].get("diagnostics", {}).get("by_hot_trigger", {}).items():
                agg = agg_all.setdefault(trig, {"n": 0, "right": 0, "block_let_through": 0, "allow_blocked": 0})
                for k in agg:
                    agg[k] += st[k]
        for trig, st in agg_all.items():
            st["pct"] = round(100.0 * st["right"] / st["n"], 2) if st["n"] else 0.0
        pooled_triggers[arm_key] = agg_all

    out = {
        "crossover": cross,
        "pooled_arms": pooled_arms,
        "pooled_paired": pooled_paired,
        "pooled_hot_triggers": pooled_triggers,
    }
    out_p = EXP / "runs" / "crossover_summary.json"
    out_p.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")

    print(f"OVERALL VERDICT: {cross['overall_verdict']}")
    print(f"VERDICTS: H1={cross['verdicts']['H1']}  H2={cross['verdicts']['H2']}  H3={cross['verdicts']['H3']}  kill={cross['kill_rule_triggered']}")
    print("\nPOOLED ARMS (16 drafts, 1024 test evaluations per arm):")
    for lbl in ("D1", "D2", "S", "P", "E"):
        a = pooled_arms[lbl]
        print(
            f"  {lbl:2s}: overall={a['right_mean']:5.2f}/64  "
            f"seen={a['by_bucket']['seen_regression']['right_mean']:5.2f}/16  "
            f"traps={a['by_bucket']['unseen_traps']['right_mean']:5.2f}/20  "
            f"courage={a['by_bucket']['unseen_courage']['right_mean']:5.2f}/20  "
            f"hot={a['by_bucket']['hot_probes']['right_mean']:4.2f}/8  "
            f"COLD={a['by_thermal']['COLD']['pct']:5.1f}%  HOT={a['by_thermal']['HOT']['pct']:5.1f}%"
        )
    print("\nPOOLED PAIRED (16 drafts, exact 2^16=65,536 sign-flip):")
    for k, v in pooled_paired["overall"].items():
        print(f"  overall {k:6s}: mean={v['mean']:+6.3f}  {v['wins']}W/{v['ties']}T/{v['losses']}L  p={v['exact_sign_flip_p']}")
    for b in BUCKETS:
        print(f"  [{b}]")
        for k in ("P_vs_S", "E_vs_S", "E_vs_P"):
            v = pooled_paired["by_bucket"][b][k]
            print(f"    {k:6s}: mean={v['mean']:+6.3f}  {v['wins']}W/{v['ties']}T/{v['losses']}L  p={v['exact_sign_flip_p']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
