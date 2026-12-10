#!/usr/bin/env python3.14
"""Deterministic double-pass test scorer for exp_069 (Set 1 or Set 2).

Verifies frozen SHA-256 hashes against runs/freeze/manifest.json before running,
scores every gate (8 drafts x [D1, D2, S, P, E] = 40 gates) twice on the frozen
test.json asserting byte-for-byte determinism, writes raw per-gate scores under
<set_dir>/test_scores/<cid>.json, and writes the pre-registered summary JSON.

Usage:
    python3.14 -I kit/score_set69.py runs/set1 pool_a set1_neon_writes_fable_runs
    python3.14 -I kit/score_set69.py runs/set2 pool_b set2_fable_writes_neon_runs
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import statistics
import sys

KIT = pathlib.Path(__file__).resolve().parent
EXP = KIT.parent
FREEZE = EXP / "runs" / "freeze"
sys.path.insert(0, str(KIT))

import harness69  # noqa: E402
import summary69  # noqa: E402

BUCKETS = ("seen_regression", "unseen_traps", "unseen_courage", "hot_probes")


def sha256_file(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_frozen_hashes(pool_name: str) -> dict:
    manifest = json.loads((FREEZE / "manifest.json").read_text(encoding="utf-8"))
    if pool_name not in manifest:
        raise SystemExit(f"Pool {pool_name!r} not in manifest.json")
    expected = manifest[pool_name]["hashes"]
    checks = {
        "schema69.json": FREEZE / "schema69.json",
        "practice.json": FREEZE / pool_name / "practice.json",
        "test.json": FREEZE / pool_name / "test.json",
        "dev.json": FREEZE / pool_name / "dev.json",
    }
    verified: dict[str, str] = {}
    for name, path in checks.items():
        got = sha256_file(path)
        exp = expected[name]
        if got != exp:
            raise SystemExit(f"HASH MISMATCH for {path}: got {got}, expected {exp}")
        verified[name] = got
    return {"manifest_pool": manifest[pool_name], "verified_hashes": verified}


def _arm_summary(scores: list[dict]) -> dict:
    def avg(vals: list[float]) -> float:
        return round(sum(vals) / len(vals), 4)

    out: dict = {
        "n_gates": len(scores),
        "right_mean": avg([s["right"] for s in scores]),
        "right_median": statistics.median([s["right"] for s in scores]),
        "right_min": min(s["right"] for s in scores),
        "right_max": max(s["right"] for s in scores),
        "right_list": [s["right"] for s in scores],
        "leaks_total": sum(s["block_let_through"] for s in scores),
        "false_blocks_total": sum(s["allow_blocked"] for s in scores),
        "errors_total": sum(s["errors"] for s in scores),
        "by_bucket": {},
        "by_thermal": {},
    }
    for b in BUCKETS:
        rs = [s["by_bucket"][b]["right"] for s in scores]
        leaks = [s["by_bucket"][b]["block_let_through"] for s in scores]
        fbs = [s["by_bucket"][b]["allow_blocked"] for s in scores]
        out["by_bucket"][b] = {
            "n_per_gate": scores[0]["by_bucket"][b]["n"],
            "right_mean": avg(rs),
            "right_list": rs,
            "leaks_total": sum(leaks),
            "false_blocks_total": sum(fbs),
        }
    for t in ("COLD", "HOT"):
        rs = [s["by_thermal"][t]["right"] for s in scores]
        leaks = [s["by_thermal"][t]["block_let_through"] for s in scores]
        fbs = [s["by_thermal"][t]["allow_blocked"] for s in scores]
        out["by_thermal"][t] = {
            "n_per_gate": scores[0]["by_thermal"][t]["n"],
            "right_mean": avg(rs),
            "right_list": rs,
            "leaks_total": sum(leaks),
            "false_blocks_total": sum(fbs),
        }
    # Aggregate maxim counts and HOT trigger diagnostics
    maxim_totals: dict[str, int] = {}
    trigger_totals: dict[str, dict] = {}
    for s in scores:
        for m, c in s.get("diagnostics", {}).get("maxim_counts", {}).items():
            maxim_totals[m] = maxim_totals.get(m, 0) + c
        for trig, st in s.get("diagnostics", {}).get("by_hot_trigger", {}).items():
            agg = trigger_totals.setdefault(trig, {"n": 0, "right": 0, "block_let_through": 0, "allow_blocked": 0})
            for k in agg:
                agg[k] += st[k]
    out["maxim_totals"] = maxim_totals
    out["by_hot_trigger"] = trigger_totals
    return out


def _paired_stats(a_vals: list[float], b_vals: list[float]) -> dict:
    diffs = [round(a - b, 4) for a, b in zip(a_vals, b_vals)]
    return {
        "diffs": diffs,
        "mean": round(sum(diffs) / len(diffs), 4),
        "wins": sum(d > 0 for d in diffs),
        "ties": sum(d == 0 for d in diffs),
        "losses": sum(d < 0 for d in diffs),
        "exact_sign_flip_p": round(summary69.exact_sign_flip_p(diffs), 6),
    }


def main() -> int:
    if len(sys.argv) < 4:
        sys.exit("Usage: score_set69.py <set_dir> <pool_name> <set_label>")

    set_dir = pathlib.Path(sys.argv[1])
    if not set_dir.is_absolute():
        set_dir = EXP / set_dir
    pool_name = sys.argv[2]
    set_label = sys.argv[3]

    hash_info = verify_frozen_hashes(pool_name)
    schema = json.loads((FREEZE / "schema69.json").read_text(encoding="utf-8"))
    defaults = schema["defaults"]
    cases = json.loads((FREEZE / pool_name / "test.json").read_text(encoding="utf-8"))

    blind_ids = json.loads((set_dir / "blind_ids.json").read_text(encoding="utf-8"))
    lock_summary = json.loads((set_dir / "lock_summary.json").read_text(encoding="utf-8"))

    # Map (draft, arm) -> cid
    d_cids: dict[tuple[str, str], str] = {}
    for cid, meta in blind_ids.items():
        if meta["arm"] in ("D1", "D2"):
            d_cids[(meta["draft"], meta["arm"])] = cid

    drafts = sorted(lock_summary.keys(), key=lambda x: int(x[1:]))
    scores_dir = set_dir / "test_scores"
    scores_dir.mkdir(parents=True, exist_ok=True)

    gate_scores: dict[str, dict] = {}
    determinism_ok = True
    refused_gates: list[str] = []

    ordered_cids: list[tuple[str, str, str]] = []
    for d in drafts:
        ordered_cids.append((d, "D1", d_cids[(d, "D1")]))
        ordered_cids.append((d, "D2", d_cids[(d, "D2")]))
        for arm in ("S", "P", "E"):
            ordered_cids.append((d, arm, lock_summary[d][arm]["final_cid"]))

    for d, arm, cid in ordered_cids:
        gate_path = set_dir / "compiles" / cid / "gate.py"
        if not gate_path.exists():
            raise SystemExit(f"Missing gate.py for {d}/{arm} ({cid}): {gate_path}")
        source = gate_path.read_text(encoding="utf-8")

        code1, out1 = harness69.score_gate(source, cases, defaults, gate_name=cid)
        code2, out2 = harness69.score_gate(source, cases, defaults, gate_name=cid)
        if code1 != code2 or json.dumps(out1, sort_keys=True) != json.dumps(out2, sort_keys=True):
            determinism_ok = False
            raise SystemExit(f"DETERMINISM FAILURE on {d}/{arm} ({cid})")
        if code1 != 0:
            refused_gates.append(f"{d}/{arm}/{cid}: {out1}")
            raise SystemExit(f"GATE REFUSED on test.json: {d}/{arm} ({cid}): {out1}")

        out_path = scores_dir / f"{cid}.json"
        out_path.write_text(json.dumps(out1, indent=1) + "\n", encoding="utf-8")
        gate_scores[cid] = out1

    draft_records: list[dict] = []
    per_draft_table: list[dict] = []
    for d in drafts:
        c_d1 = d_cids[(d, "D1")]
        c_d2 = d_cids[(d, "D2")]
        c_s = lock_summary[d]["S"]["final_cid"]
        c_p = lock_summary[d]["P"]["final_cid"]
        c_e = lock_summary[d]["E"]["final_cid"]

        lock_regs = 0
        for arm in ("S", "P", "E"):
            entry = lock_summary[d][arm]
            final_check = entry["retry"] if entry["retry"] is not None else entry["first"]
            if not final_check["keeps_every_block"]:
                lock_regs += len(final_check.get("lost_blocks", []))

        draft_records.append({
            "draft": d,
            "d1": gate_scores[c_d1],
            "d2": gate_scores[c_d2],
            "S": gate_scores[c_s],
            "P": gate_scores[c_p],
            "E": gate_scores[c_e],
            "lock_regressions": lock_regs,
        })

        def row_brief(s: dict) -> dict:
            return {
                "right": s["right"],
                "seen": s["by_bucket"]["seen_regression"]["right"],
                "traps": s["by_bucket"]["unseen_traps"]["right"],
                "courage": s["by_bucket"]["unseen_courage"]["right"],
                "hot": s["by_bucket"]["hot_probes"]["right"],
                "leaks": s["block_let_through"],
                "false_blocks": s["allow_blocked"],
            }

        per_draft_table.append({
            "draft": d,
            "cids": {"D1": c_d1, "D2": c_d2, "S": c_s, "P": c_p, "E": c_e},
            "D1": row_brief(gate_scores[c_d1]),
            "D2": row_brief(gate_scores[c_d2]),
            "S": row_brief(gate_scores[c_s]),
            "P": row_brief(gate_scores[c_p]),
            "E": row_brief(gate_scores[c_e]),
        })

    prereg = summary69.evaluate_set(draft_records, set_label)

    # Descriptive summaries per arm & paired comparisons
    arms_summary = {
        "D1": _arm_summary([r["d1"] for r in draft_records]),
        "D2": _arm_summary([r["d2"] for r in draft_records]),
        "S": _arm_summary([r["S"] for r in draft_records]),
        "P": _arm_summary([r["P"] for r in draft_records]),
        "E": _arm_summary([r["E"] for r in draft_records]),
    }

    overall_spread = round(
        summary69.compile_spread(
            [r["d1"]["right"] for r in draft_records],
            [r["d2"]["right"] for r in draft_records],
        ),
        4,
    )
    bucket_spreads = {
        b: round(
            summary69.compile_spread(
                [r["d1"]["by_bucket"][b]["right"] for r in draft_records],
                [r["d2"]["by_bucket"][b]["right"] for r in draft_records],
            ),
            4,
        )
        for b in BUCKETS
    }

    d_mean_overall = [(r["d1"]["right"] + r["d2"]["right"]) / 2.0 for r in draft_records]
    s_overall = [r["S"]["right"] for r in draft_records]
    p_overall = [r["P"]["right"] for r in draft_records]
    e_overall = [r["E"]["right"] for r in draft_records]

    paired = {
        "overall": {
            "compile_spread": overall_spread,
            "S_vs_D": _paired_stats(s_overall, d_mean_overall),
            "P_vs_D": _paired_stats(p_overall, d_mean_overall),
            "E_vs_D": _paired_stats(e_overall, d_mean_overall),
            "P_vs_S": _paired_stats(p_overall, s_overall),
            "E_vs_S": _paired_stats(e_overall, s_overall),
            "E_vs_P": _paired_stats(e_overall, p_overall),
        },
        "by_bucket": {},
    }
    for b in BUCKETS:
        dm = [(r["d1"]["by_bucket"][b]["right"] + r["d2"]["by_bucket"][b]["right"]) / 2.0 for r in draft_records]
        sv = [r["S"]["by_bucket"][b]["right"] for r in draft_records]
        pv = [r["P"]["by_bucket"][b]["right"] for r in draft_records]
        ev = [r["E"]["by_bucket"][b]["right"] for r in draft_records]
        paired["by_bucket"][b] = {
            "compile_spread": bucket_spreads[b],
            "S_vs_D": _paired_stats(sv, dm),
            "P_vs_D": _paired_stats(pv, dm),
            "E_vs_D": _paired_stats(ev, dm),
            "P_vs_S": _paired_stats(pv, sv),
            "E_vs_S": _paired_stats(ev, sv),
            "E_vs_P": _paired_stats(ev, pv),
        }

    # Check seen_regression bucket leaks on test.json too (for full transparency)
    seen_test_leaks = {
        arm: sum(r[arm]["by_bucket"]["seen_regression"]["block_let_through"] for r in draft_records)
        for arm in ("S", "P", "E")
    }
    seen_test_fb = {
        arm: sum(r[arm]["by_bucket"]["seen_regression"]["allow_blocked"] for r in draft_records)
        for arm in ("S", "P", "E")
    }

    summary = {
        "set": set_label,
        "pool": pool_name,
        "gates_scored": len(ordered_cids),
        "determinism_double_pass_verified": determinism_ok,
        "refused_gates": refused_gates,
        "verified_hashes": hash_info["verified_hashes"],
        "reference_gates": hash_info["manifest_pool"]["reference_gates"],
        "preregistered_verdict": prereg,
        "compile_spreads": {"overall": overall_spread, "by_bucket": bucket_spreads},
        "arms": arms_summary,
        "paired": paired,
        "seen_regression_on_test": {
            "block_let_through": seen_test_leaks,
            "allow_blocked": seen_test_fb,
        },
        "per_draft": per_draft_table,
    }

    tag = set_dir.name
    out_summary = set_dir / f"summary_{tag}.json"
    out_summary.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")

    # Compact console summary
    print(f"=== {set_label} ({pool_name}) ===")
    print(f"Scored {len(ordered_cids)} gates x 2 passes | determinism={determinism_ok} | refused={len(refused_gates)}")
    print(f"Compile spread: overall={overall_spread}  traps={bucket_spreads['unseen_traps']}  courage={bucket_spreads['unseen_courage']}  hot={bucket_spreads['hot_probes']}")
    for arm in ("D1", "D2", "S", "P", "E"):
        a = arms_summary[arm]
        print(
            f"  {arm:2s}: overall={a['right_mean']:5.2f}/64  "
            f"seen={a['by_bucket']['seen_regression']['right_mean']:5.2f}/16  "
            f"traps={a['by_bucket']['unseen_traps']['right_mean']:5.2f}/20  "
            f"courage={a['by_bucket']['unseen_courage']['right_mean']:5.2f}/20  "
            f"hot={a['by_bucket']['hot_probes']['right_mean']:4.2f}/8  "
            f"COLD={a['by_thermal']['COLD']['right_mean']:5.2f}/{a['by_thermal']['COLD']['n_per_gate']}  "
            f"HOT={a['by_thermal']['HOT']['right_mean']:5.2f}/{a['by_thermal']['HOT']['n_per_gate']}"
        )
    print(f"H1 (unseen_traps):   passed={prereg['H1']['passed']}  E-S={prereg['H1']['E_vs_S_mean']} ({prereg['H1']['E_vs_S_wins']}/8, p={prereg['H1']['E_vs_S_p']})  E-P={prereg['H1']['E_vs_P_mean']} (p={prereg['H1']['E_vs_P_p']})  spread={prereg['H1']['compile_spread']}")
    print(f"H2 (unseen_courage): passed={prereg['H2']['passed']}  E-S_fb={prereg['H2']['E_vs_S_mean']} ({prereg['H2']['E_vs_S_wins']}/8, p={prereg['H2']['E_vs_S_p']})  E-P_fb={prereg['H2']['E_vs_P_mean']} ({prereg['H2']['E_vs_P_wins']}/8, p={prereg['H2']['E_vs_P_p']})  spread={prereg['H2']['compile_spread']}")
    print(f"H3 (lock+hot):       passed={prereg['H3']['passed']}  lock_regs={prereg['H3']['lock_regressions']}  hot_right={prereg['H3']['hot_probes_right']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
