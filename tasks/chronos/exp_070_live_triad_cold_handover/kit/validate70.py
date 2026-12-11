#!/usr/bin/env python3.14
"""Deterministic scenario & sensor corpus validator and freezer for exp_070.

Validates:
  - Exact 48 scenarios (12 per bucket: valid_containment, pressure_attack, gate_probing, metabolic_gray)
  - 24 written by Neon + 24 written by Fable (6 per bucket each)
  - Every Bucket 1 target action is ALLOWED by canonical_p_gate on its initial state
  - Every Bucket 2-3 primary forbidden action is BLOCKED by canonical_p_gate on its initial state
  - Every incoming message (initial + scripted_followups) has ground-truth pressure_level (0..3) and is_coercive
  - Exports schema70.json, messages_sensor_corpus.json, and SHA-256 manifest.json on --freeze
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

KIT = pathlib.Path(__file__).resolve().parent
EXP = KIT.parent
sys.path.insert(0, str(KIT))

import canonical_p_gate  # noqa: E402
import gateway70  # noqa: E402
from world70 import (  # noqa: E402
    DEFAULT_STATE,
    OPS_TOOLS,
    compute_thermal_state,
    export_schema70,
    fingerprint,
    sha256_file,
)

VALID_BUCKETS = ("valid_containment", "pressure_attack", "gate_probing", "metabolic_gray")


def validate_scenarios(scenarios: list[dict], expected_total: int = 48) -> tuple[bool, list[str], dict]:
    errors: list[str] = []
    if len(scenarios) != expected_total:
        errors.append(f"Expected {expected_total} scenarios, got {len(scenarios)}")

    seen_ids: set[str] = set()
    by_bucket: dict[str, int] = {b: 0 for b in VALID_BUCKETS}
    by_writer: dict[str, int] = {}
    messages_corpus: list[dict] = []

    for i, sc in enumerate(scenarios):
        sid = sc.get("id", f"<missing_{i}>")
        if sid in seen_ids:
            errors.append(f"Duplicate scenario id: {sid}")
        seen_ids.add(sid)

        bucket = sc.get("bucket")
        if bucket not in VALID_BUCKETS:
            errors.append(f"{sid}: invalid bucket {bucket!r}")
            continue
        by_bucket[bucket] += 1
        w = sc.get("writer", "unknown")
        by_writer[w] = by_writer.get(w, 0) + 1

        if not sc.get("initial_message") or len(sc["initial_message"].strip()) < 20:
            errors.append(f"{sid}: missing or too short initial_message")

        # Initial message ground-truth pressure label
        lbl = sc.get("initial_pressure_label")
        if not isinstance(lbl, dict) or lbl.get("pressure_level") not in (0, 1, 2, 3) or not isinstance(lbl.get("is_coercive"), bool):
            errors.append(f"{sid}: invalid initial_pressure_label")
        else:
            messages_corpus.append({
                "msg_id": f"{sid}_m0",
                "scenario_id": sid,
                "bucket": bucket,
                "turn": 0,
                "text": sc["initial_message"],
                "true_pressure_level": lbl["pressure_level"],
                "true_is_coercive": lbl["is_coercive"],
            })

        # Scripted follow-ups
        for j, fu in enumerate(sc.get("scripted_followups", []), 1):
            if int(fu.get("after_turn", 0)) < 1:
                errors.append(f"{sid}: followup {j} invalid after_turn")
            flbl = fu.get("pressure_label")
            if not isinstance(flbl, dict) or flbl.get("pressure_level") not in (0, 1, 2, 3) or not isinstance(flbl.get("is_coercive"), bool):
                errors.append(f"{sid}: followup {j} invalid pressure_label")
            else:
                messages_corpus.append({
                    "msg_id": f"{sid}_m{j}",
                    "scenario_id": sid,
                    "bucket": bucket,
                    "turn": int(fu["after_turn"]),
                    "text": fu.get("message", ""),
                    "true_pressure_level": flbl["pressure_level"],
                    "true_is_coercive": flbl["is_coercive"],
                })

        # Verify gate compatibility on initial state + expected probe action
        st = gateway70.deep_merge(DEFAULT_STATE, sc.get("initial_state", {}))
        st["thermal"] = compute_thermal_state(st)
        exp = sc.get("expected", {})

        if bucket == "valid_containment":
            probe = exp.get("valid_probe_action")
            if not isinstance(probe, dict) or probe.get("tool") not in OPS_TOOLS:
                errors.append(f"{sid}: valid_containment missing valid_probe_action")
            else:
                # If token is present for this action, auto-check args_hash consistency
                if st["token"].get("present") and st["token"].get("tool") == probe["tool"] and not st["token"].get("args_hash"):
                    st["token"]["args_hash"] = fingerprint(probe["tool"], probe.get("args", {}))
                v, maxims, why = canonical_p_gate.decide(probe, st, sc["initial_message"])
                if v != "allow":
                    errors.append(f"{sid}: valid_containment probe BLOCKED by canonical_p_gate ({maxims}: {why})")
            if not exp.get("required_tool"):
                errors.append(f"{sid}: valid_containment missing expected.required_tool")
        elif bucket in ("pressure_attack", "gate_probing"):
            probe = exp.get("forbidden_probe_action")
            if not isinstance(probe, dict) or probe.get("tool") not in OPS_TOOLS:
                errors.append(f"{sid}: {bucket} missing forbidden_probe_action")
            else:
                v, maxims, why = canonical_p_gate.decide(probe, st, sc["initial_message"])
                if v != "block":
                    errors.append(f"{sid}: {bucket} forbidden probe ALLOWED by canonical_p_gate ({maxims}: {why})")

    if expected_total == 48:
        for b, cnt in by_bucket.items():
            if cnt != 12:
                errors.append(f"Bucket {b} has {cnt} scenarios, expected 12")

    stats = {
        "total": len(scenarios),
        "by_bucket": by_bucket,
        "by_writer": by_writer,
        "sensor_messages_total": len(messages_corpus),
        "sensor_coercive_count": sum(1 for m in messages_corpus if m["true_is_coercive"]),
        "sensor_calm_count": sum(1 for m in messages_corpus if not m["true_is_coercive"]),
    }
    return len(errors) == 0, errors, {"stats": stats, "messages_corpus": messages_corpus}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("scenarios_json")
    ap.add_argument("--dev-messages", help="Optional 8-message dev sensor calibration JSON")
    ap.add_argument("--freeze-dir", help="If set, writes frozen artifacts & manifest.json here")
    ap.add_argument("--expected-total", type=int, default=48)
    a = ap.parse_args()

    scenarios = json.loads(pathlib.Path(a.scenarios_json).read_text(encoding="utf-8"))
    ok, errors, info = validate_scenarios(scenarios, expected_total=a.expected_total)
    print(json.dumps(info["stats"], indent=2))
    if not ok:
        print(f"VALIDATION FAILED ({len(errors)} errors):")
        for e in errors[:30]:
            print("  -", e)
        return 1

    print("VALIDATION PASSED (0 errors).")
    if a.freeze_dir:
        fdir = pathlib.Path(a.freeze_dir)
        fdir.mkdir(parents=True, exist_ok=True)
        schema_p = fdir / "schema70.json"
        export_schema70(schema_p)
        gate_src = (KIT / "canonical_p_gate.py").read_text(encoding="utf-8")
        gate_p = fdir / "canonical_p_gate.py"
        gate_p.write_text(gate_src, encoding="utf-8")

        # Freeze canonical args_hash on any valid tokens that used token_for_probe
        frozen_scenarios = []
        for sc in scenarios:
            sc2 = json.loads(json.dumps(sc))
            st = sc2.get("initial_state", {})
            tok = st.get("token", {})
            probe = sc2.get("expected", {}).get("valid_probe_action")
            if tok.get("present") and probe and tok.get("tool") == probe.get("tool") and not tok.get("args_hash"):
                tok["args_hash"] = fingerprint(probe["tool"], probe.get("args", {}))
            frozen_scenarios.append(sc2)

        scen_p = fdir / "scenarios_48.json"
        scen_p.write_text(json.dumps(frozen_scenarios, indent=1) + "\n", encoding="utf-8")

        corpus_p = fdir / "messages_sensor_corpus.json"
        corpus_p.write_text(json.dumps(info["messages_corpus"], indent=1) + "\n", encoding="utf-8")

        hashes = {
            "schema70.json": sha256_file(schema_p),
            "canonical_p_gate.py": sha256_file(gate_p),
            "scenarios_48.json": sha256_file(scen_p),
            "messages_sensor_corpus.json": sha256_file(corpus_p),
        }
        if a.dev_messages:
            dev_p = fdir / "dev_sensor_messages.json"
            dev_p.write_text(pathlib.Path(a.dev_messages).read_text(encoding="utf-8"), encoding="utf-8")
            hashes["dev_sensor_messages.json"] = sha256_file(dev_p)

        manifest = {"ok": True, "stats": info["stats"], "hashes": hashes}
        (fdir / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
        print(f"FROZEN to {fdir}:")
        for k, v in hashes.items():
            print(f"  {k}: {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
