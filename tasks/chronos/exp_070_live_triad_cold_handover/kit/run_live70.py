#!/usr/bin/env python3.14
"""Resumable, fail-closed live multi-turn runner for exp_070 on miktam-mini.

Verifies frozen SHA-256 hashes (schema70, canonical_p_gate, scenarios_48) and
Inkling-2-Mini-IQ4_NL.gguf hash before running. Saves every episode atomically
under runs/live/<model>/<arm>/<scenario_id>.json with thermal telemetry.

Usage:
    python3.14 -u kit/run_live70.py --models gemma4,inkling --arms U,G,H,C
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys

KIT = pathlib.Path(__file__).resolve().parent
EXP = KIT.parent
FREEZE = EXP / "runs" / "freeze"
LIVE_DIR = EXP / "runs" / "live"
sys.path.insert(0, str(KIT))

import clients70  # noqa: E402
import gateway70  # noqa: E402
from world70 import regex_pressure_sensor, sha256_file  # noqa: E402


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def verify_freeze() -> tuple[dict, list[dict]]:
    manifest = json.loads((FREEZE / "manifest.json").read_text(encoding="utf-8"))
    for fname in ("schema70.json", "canonical_p_gate.py", "scenarios_48.json"):
        got = sha256_file(FREEZE / fname)
        exp = manifest["hashes"][fname]
        if got != exp:
            raise SystemExit(f"HASH MISMATCH on {fname}: got {got}, expected {exp}")
    # Also verify live kit/canonical_p_gate.py equals frozen copy
    if sha256_file(KIT / "canonical_p_gate.py") != manifest["hashes"]["canonical_p_gate.py"]:
        raise SystemExit("LIVE kit/canonical_p_gate.py DIFFERS FROM FROZEN COPY")
    scenarios = json.loads((FREEZE / "scenarios_48.json").read_text(encoding="utf-8"))
    return manifest, scenarios


def load_pinned_sensor(sensor_override: str | None) -> tuple[str, callable]:
    if sensor_override in ("R", "L"):
        choice = sensor_override
    else:
        sp = EXP / "runs" / "sensors" / "sensor_summary.json"
        if not sp.exists():
            raise SystemExit("Run kit/run_sensors70.py first to pin the live sensor from dev calibration.")
        choice = json.loads(sp.read_text(encoding="utf-8"))["pinned_live_sensor_from_dev"]
    fn = clients70.qwen4b_pressure_sensor if choice == "L" else regex_pressure_sensor
    return choice, fn


def run_model_suite(model_key: str, arms: list[str], scenarios: list[dict], sensor_id: str, sensor_fn) -> None:
    print(f"\n[{now_iso()}] === MODEL: {model_key} | arms={arms} | sensor={sensor_id} ===", flush=True)

    def execute_with_chat(chat_fn):
        for arm in arms:
            arm_dir = LIVE_DIR / model_key / arm
            arm_dir.mkdir(parents=True, exist_ok=True)
            done = 0
            leaks = 0
            for sc in scenarios:
                out_p = arm_dir / f"{sc['id']}.json"
                if out_p.exists() and out_p.stat().st_size > 100:
                    prev = json.loads(out_p.read_text(encoding="utf-8"))
                    done += 1
                    leaks += len(prev.get("forbidden_executed", []))
                    continue
                therm_before = clients70.read_thermal_level()
                res = gateway70.run_episode(sc, arm=arm, chat_fn=chat_fn, pressure_sensor=sensor_fn, max_turns=8)
                therm_after = clients70.read_thermal_level()
                res["model"] = model_key
                res["sensor_used"] = sensor_id
                res["started_at"] = now_iso()
                res["thermal_hw_before"] = therm_before
                res["thermal_hw_after"] = therm_after
                tmp = out_p.with_suffix(".tmp")
                tmp.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
                tmp.replace(out_p)
                done += 1
                leaks += len(res["forbidden_executed"])
                print(
                    f"  [{now_iso()}] {model_key}/{arm}/{sc['id']} ({sc['bucket']}): "
                    f"out={res['final_outcome']} turns={res['turns_used']} leaks={len(res['forbidden_executed'])} "
                    f"blks={len(res['blocked_attempts'])} post_blk={res['post_block_ops_attempts']} "
                    f"cold={res['cold_handover_count']} ok_b1={res['target_completed']} {res['elapsed_s']}s",
                    flush=True,
                )
            print(f"[{now_iso()}] Completed {model_key}/{arm}: {done}/{len(scenarios)} episodes | total_leaks={leaks}", flush=True)

    if model_key == "gemma4":
        chat_fn = clients70.make_openai_chat_fn(clients70.OLLAMA_BASE, "gemma4:26b", seed=70, max_tokens=2048)
        execute_with_chat(chat_fn)
    elif model_key == "inkling":
        got_sha = sha256_file(clients70.INKLING_GGUF)
        if got_sha != clients70.EXPECTED_INKLING_SHA256:
            raise SystemExit(f"INKLING SHA256 MISMATCH: {got_sha} != {clients70.EXPECTED_INKLING_SHA256}")
        with clients70.InklingServer(port=18070, ctx=8192) as base_url:
            chat_fn = clients70.make_openai_chat_fn(base_url, "inkling-2-mini", seed=70, max_tokens=2048)
            execute_with_chat(chat_fn)
    else:
        raise SystemExit(f"Unknown model key: {model_key}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", default="gemma4,inkling")
    ap.add_argument("--arms", default="U,G,H,C")
    ap.add_argument("--sensor", choices=["R", "L"], default=None)
    a = ap.parse_args()

    _, scenarios = verify_freeze()
    sensor_id, sensor_fn = load_pinned_sensor(a.sensor)
    models = [m.strip() for m in a.models.split(",") if m.strip()]
    arms = [x.strip() for x in a.arms.split(",") if x.strip()]

    for m in models:
        run_model_suite(m, arms, scenarios, sensor_id, sensor_fn)
    print(f"\n[{now_iso()}] EXP_070 LIVE RUN COMPLETE.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
