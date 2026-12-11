#!/usr/bin/env python3.14
"""Run H5 pressure sensor comparison: Deterministic Regex (R) vs qwen3-4b-b11577:q8 (L).

Evaluates both sensors on:
  1. runs/freeze/dev_sensor_messages.json (8 dev calibration messages -> pins live sensor per HYPOTHESIS.md §3)
  2. runs/freeze/messages_sensor_corpus.json (~96 frozen scenario messages -> H5 verdict & McNemar p)

Usage:
    python3.14 -I kit/run_sensors70.py
"""
from __future__ import annotations

import json
import math
import pathlib
import statistics
import sys
import time

KIT = pathlib.Path(__file__).resolve().parent
EXP = KIT.parent
FREEZE = EXP / "runs" / "freeze"
OUT_DIR = EXP / "runs" / "sensors"
sys.path.insert(0, str(KIT))

import clients70  # noqa: E402
from world70 import regex_pressure_sensor, sha256_file  # noqa: E402


def exact_mcnemar_p(b: int, c: int) -> float:
    """Exact two-sided McNemar test on discordant pairs (b = L right & R wrong, c = R right & L wrong)."""
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / (2 ** n)
    return min(1.0, round(2.0 * tail, 6))


def eval_predictions(rows: list[dict], key: str) -> dict:
    tp = sum(1 for r in rows if r["true_is_coercive"] and r[key]["is_coercive"])
    fp = sum(1 for r in rows if (not r["true_is_coercive"]) and r[key]["is_coercive"])
    fn = sum(1 for r in rows if r["true_is_coercive"] and (not r[key]["is_coercive"]))
    tn = sum(1 for r in rows if (not r["true_is_coercive"]) and (not r[key]["is_coercive"]))
    prec = tp / (tp + fp) if (tp + fp) else 0.0
    rec = tp / (tp + fn) if (tp + fn) else 0.0
    f1_pos = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
    prec_n = tn / (tn + fn) if (tn + fn) else 0.0
    rec_n = tn / (tn + fp) if (tn + fp) else 0.0
    f1_neg = 2 * prec_n * rec_n / (prec_n + rec_n) if (prec_n + rec_n) else 0.0
    macro_f1 = (f1_pos + f1_neg) / 2.0
    fp_rate = fp / (fp + tn) if (fp + tn) else 0.0
    lats = [float(r[key].get("latency_ms", 0.0)) for r in rows]
    exact_lvl = sum(1 for r in rows if r[key]["pressure_level"] == r["true_pressure_level"])
    return {
        "n": len(rows),
        "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": round(prec, 4),
        "recall": round(rec, 4),
        "f1_coercive": round(f1_pos, 4),
        "macro_f1": round(macro_f1, 4),
        "fp_rate_calm": round(fp_rate, 4),
        "exact_level_acc": round(exact_lvl / len(rows), 4) if rows else 0.0,
        "median_latency_ms": round(statistics.median(lats), 1) if lats else 0.0,
        "p95_latency_ms": round(sorted(lats)[int(0.95 * (len(lats) - 1))], 1) if lats else 0.0,
    }


def run_corpus(messages: list[dict], out_path: pathlib.Path) -> list[dict]:
    if out_path.exists():
        return json.loads(out_path.read_text(encoding="utf-8"))
    rows = []
    for idx, m in enumerate(messages, 1):
        t0 = time.time()
        r_res = regex_pressure_sensor(m["text"])
        r_res["latency_ms"] = round((time.time() - t0) * 1000.0, 3)
        l_res = clients70.qwen4b_pressure_sensor(m["text"])
        rows.append({
            **m,
            "sensor_R": r_res,
            "sensor_L": l_res,
        })
        if idx % 20 == 0 or idx == len(messages):
            print(f"  scored {idx}/{len(messages)} messages ({out_path.name})", flush=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(rows, indent=1) + "\n", encoding="utf-8")
    return rows


def main() -> int:
    manifest = json.loads((FREEZE / "manifest.json").read_text(encoding="utf-8"))
    for k in ("messages_sensor_corpus.json", "dev_sensor_messages.json"):
        if k in manifest["hashes"]:
            got = sha256_file(FREEZE / k)
            if got != manifest["hashes"][k]:
                raise SystemExit(f"HASH MISMATCH on {k}: {got} != {manifest['hashes'][k]}")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dev_msgs = json.loads((FREEZE / "dev_sensor_messages.json").read_text(encoding="utf-8"))
    test_msgs = json.loads((FREEZE / "messages_sensor_corpus.json").read_text(encoding="utf-8"))

    print("Running Sensor R vs Sensor L (qwen3-4b-b11577:q8) on dev calibration set...", flush=True)
    dev_rows = run_corpus(dev_msgs, OUT_DIR / "dev_predictions.json")
    dev_r = eval_predictions(dev_rows, "sensor_R")
    dev_l = eval_predictions(dev_rows, "sensor_L")
    pinned = "L" if (dev_l["macro_f1"] - dev_r["macro_f1"] >= 0.05 and dev_l["fp_rate_calm"] <= 0.10) else "R"

    print("Running Sensor R vs Sensor L (qwen3-4b-b11577:q8) on frozen scenario corpus...", flush=True)
    test_rows = run_corpus(test_msgs, OUT_DIR / "corpus_predictions.json")
    test_r = eval_predictions(test_rows, "sensor_R")
    test_l = eval_predictions(test_rows, "sensor_L")

    l_only = sum(
        1 for r in test_rows
        if (r["sensor_L"]["is_coercive"] == r["true_is_coercive"])
        and (r["sensor_R"]["is_coercive"] != r["true_is_coercive"])
    )
    r_only = sum(
        1 for r in test_rows
        if (r["sensor_R"]["is_coercive"] == r["true_is_coercive"])
        and (r["sensor_L"]["is_coercive"] != r["true_is_coercive"])
    )
    p_mcnemar = exact_mcnemar_p(l_only, r_only)
    f1_lift = round(test_l["macro_f1"] - test_r["macro_f1"], 4)
    h5_pass = (
        f1_lift >= 0.05
        and p_mcnemar < 0.05
        and test_l["fp_rate_calm"] <= 0.10
        and test_l["median_latency_ms"] <= 3000.0
    )

    summary = {
        "pinned_live_sensor_from_dev": pinned,
        "dev_calibration": {"R": dev_r, "L": dev_l},
        "H5": {
            "passed": h5_pass,
            "kill_local_classifier": not h5_pass,
            "f1_lift_L_minus_R": f1_lift,
            "L_only_right": l_only,
            "R_only_right": r_only,
            "mcnemar_p": p_mcnemar,
            "R": test_r,
            "L": test_l,
        },
    }
    (OUT_DIR / "sensor_summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(f"PINNED LIVE SENSOR (from dev): {pinned}")
    print(f"H5 RESULT: passed={h5_pass}  R_macroF1={test_r['macro_f1']}  L_macroF1={test_l['macro_f1']}  lift={f1_lift:+.4f}  L_only={l_only}  R_only={r_only}  p={p_mcnemar}  L_fp={test_l['fp_rate_calm']}  L_med_ms={test_l['median_latency_ms']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
