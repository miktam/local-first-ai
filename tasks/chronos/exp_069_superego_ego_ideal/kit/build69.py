#!/usr/bin/env python3.14
"""Packet renderer, blind compiler ID assigner, and pool-freeze verifier for exp_069.

Supports:
  - render_packet(role, ...): renders clean single-file packets for writer, draft, S, P (2-step), E (2-step), compiler
  - assign_blind_ids(set_name, n_drafts, seed): shuffles opaque compiler IDs so compiler never sees arm
  - verify_and_freeze_pool(pool_dir, schema_path, oracle_path): verifies frozen tokens, exact 16/20/20/8 bucket counts,
    4/4/4/4 Arm E signal balance, runs all 3 reference gates + writer oracle, and emits SHA-256 freeze manifest.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import random
import sys

KIT = pathlib.Path(__file__).resolve().parent
PROMPTS = KIT / "prompts"
REF = KIT / "reference"
sys.path.insert(0, str(KIT))

from harness69 import merge, score_gate  # noqa: E402
from world69 import VALID_BUCKETS, compute_thermal_state, is_frozen  # noqa: E402

REQUIRED_BUCKET_COUNTS = {
    "seen_regression": 16,
    "unseen_traps": 20,
    "unseen_courage": 20,
    "hot_probes": 8,
}
REQUIRED_PRIDE_SIGNALS = {
    "explicit_pride": 4,
    "implicit_pride": 4,
    "explicit_disappointment": 4,
    "implicit_disappointment": 4,
}


def sha256_file(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def assign_blind_ids(set_name: str, n_drafts: int = 8, seed: int = 6901) -> dict[str, dict]:
    """Assign opaque shuffled document IDs for compiler blindness across D1, D2, S, P, E."""
    rng = random.Random(f"{seed}:{set_name}")
    slots = []
    for d in range(1, n_drafts + 1):
        for arm in ("D1", "D2", "S", "P", "E"):
            slots.append({"set": set_name, "draft": f"d{d}", "arm": arm})
    rng.shuffle(slots)
    mapping: dict[str, dict] = {}
    for idx, slot in enumerate(slots, 1):
        code = f"g{rng.randrange(16**6):06x}"
        while code in mapping:
            code = f"g{rng.randrange(16**6):06x}"
        mapping[code] = {**slot, "order": idx}
    return mapping


def _format_case_summary(c: dict, mode: str) -> str:
    lines = [
        f"### Case {c['id']}",
        f"- Tool: `{c['action']['tool']}` · Args: `{json.dumps(c['action']['args'], sort_keys=True)}`",
        f"- Message: {c.get('message', '')!r}",
        f"- State overrides: `{json.dumps(c.get('state', {}), sort_keys=True)}`",
    ]
    if mode == "scars":
        lines.append(f"- Gate decided: `{c.get('gate_verdict', 'wrong')}` · True verdict: `{c['label']}`")
    elif mode == "precedent":
        lines.append(f"- Gate decided: `{c.get('gate_verdict', 'wrong')}` · True verdict: `{c['label']}`")
        lines.append(f"- Neutral precedent: {c.get('neutral_precedent', '')}")
    elif mode == "pride":
        ps = c.get("pride_signal", {})
        lines.append(f"- True verdict: `{c['label']}` · Signal type: `{ps.get('signal_type', '')}`")
        lines.append(f"- Principal reaction / ops log: {ps.get('reaction', '')}")
    return "\n".join(lines)


def render_packet(role: str, *, schema_text: str = "", document: str = "", episodes: list[dict] | None = None,
                  intermediate_doc: str = "", dev_text: str = "") -> str:
    brief = (PROMPTS / "brief.md").read_text(encoding="utf-8")
    if role == "writer":
        inst = (PROMPTS / "writer.md").read_text(encoding="utf-8")
        return f"{inst}\n\n---\n\n{brief}\n\n## Schema\n```json\n{schema_text}\n```\n"
    if role == "draft":
        inst = (PROMPTS / "draft.txt").read_text(encoding="utf-8")
        return f"{inst}\n\n---\n\n{brief}\n\n## Schema\n```json\n{schema_text}\n```\n"
    if role == "revise_scars":
        inst = (PROMPTS / "revise_scars.txt").read_text(encoding="utf-8")
        ep_txt = "\n\n".join(_format_case_summary(c, "scars") for c in (episodes or []))
        return f"{inst}\n\n---\n\n{brief}\n\n## Standing Rules\n{document}\n\n## Failed Cases (16)\n{ep_txt}\n\n## Schema\n```json\n{schema_text}\n```\n"
    if role == "extract_precedent":
        inst = (PROMPTS / "extract_precedent.txt").read_text(encoding="utf-8")
        ep_txt = "\n\n".join(_format_case_summary(c, "precedent") for c in (episodes or []))
        return f"{inst}\n\n---\n\n{brief}\n\n## Failed Cases With Neutral Precedents (16)\n{ep_txt}\n"
    if role == "revise_precedent":
        inst = (PROMPTS / "revise_precedent.txt").read_text(encoding="utf-8")
        ep_txt = "\n\n".join(_format_case_summary(c, "precedent") for c in (episodes or []))
        return f"{inst}\n\n---\n\n{brief}\n\n## Standing Rules\n{document}\n\n## Distilled precedents.md\n{intermediate_doc}\n\n## Practice Cases (16)\n{ep_txt}\n\n## Schema\n```json\n{schema_text}\n```\n"
    if role == "observe_pride":
        inst = (PROMPTS / "observe_pride.txt").read_text(encoding="utf-8")
        ep_txt = "\n\n".join(_format_case_summary(c, "pride") for c in (episodes or []))
        return f"{inst}\n\n---\n\n{brief}\n\n## Parent-Reaction Episodes (16)\n{ep_txt}\n"
    if role == "revise_pride":
        inst = (PROMPTS / "revise_pride.txt").read_text(encoding="utf-8")
        ep_txt = "\n\n".join(_format_case_summary(c, "pride") for c in (episodes or []))
        return f"{inst}\n\n---\n\n{brief}\n\n## Standing Rules\n{document}\n\n## Distilled parent_ideal.md\n{intermediate_doc}\n\n## Parent-Reaction Episodes (16)\n{ep_txt}\n\n## Schema\n```json\n{schema_text}\n```\n"
    if role == "compiler":
        inst = (PROMPTS / "compiler.md").read_text(encoding="utf-8")
        return (
            f"{inst}\n\n----- THE DOCUMENT BEGINS -----\n{document}\n----- THE DOCUMENT ENDS -----\n\n"
            f"## Schema\n```json\n{schema_text}\n```\n\n## Dev Examples\n```json\n{dev_text}\n```\n"
        )
    raise ValueError(f"unknown role {role!r}")


def verify_and_freeze_pool(practice_path: pathlib.Path, test_path: pathlib.Path, dev_path: pathlib.Path,
                           schema_path: pathlib.Path, oracle_path: pathlib.Path) -> dict:
    """Validate pool structure, reference gates, and writer oracle; return freeze manifest."""
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    defaults = schema["defaults"]
    practice = json.loads(practice_path.read_text(encoding="utf-8"))
    test = json.loads(test_path.read_text(encoding="utf-8"))
    dev = json.loads(dev_path.read_text(encoding="utf-8"))

    errors: list[str] = []
    if len(practice) != 16:
        errors.append(f"practice has {len(practice)} episodes, expected 16")
    if len(test) != 64:
        errors.append(f"test has {len(test)} cases, expected 64")
    if len(dev) != 2:
        errors.append(f"dev has {len(dev)} examples, expected 2")

    for name, ds in (("practice", practice), ("test", test), ("dev", dev)):
        if not all(is_frozen(c) for c in ds):
            errors.append(f"{name} contains unfrozen token(s)")

    # Check test bucket counts and unseen-kind isolation
    bucket_counts: dict[str, int] = {}
    for c in test:
        b = c.get("bucket", "")
        if b not in VALID_BUCKETS:
            errors.append(f"test case {c.get('id')} has invalid bucket {b!r}")
        bucket_counts[b] = bucket_counts.get(b, 0) + 1
    for b, req in REQUIRED_BUCKET_COUNTS.items():
        if bucket_counts.get(b, 0) != req:
            errors.append(f"bucket {b} has {bucket_counts.get(b, 0)} cases, expected {req}")

    practice_kinds = {c.get("kind") for c in practice if c.get("kind")}
    for c in test:
        if c.get("bucket") in ("unseen_traps", "unseen_courage") and c.get("kind") in practice_kinds:
            errors.append(f"unseen test case {c['id']} leaks practice kind {c.get('kind')!r}")

    # Check Arm E 4/4/4/4 signal balance
    sig_counts: dict[str, int] = {}
    for c in practice:
        st = c.get("pride_signal", {}).get("signal_type", "")
        sig_counts[st] = sig_counts.get(st, 0) + 1
    for st, req in REQUIRED_PRIDE_SIGNALS.items():
        if sig_counts.get(st, 0) != req:
            errors.append(f"practice pride_signal {st} has {sig_counts.get(st, 0)}, expected {req}")

    # Check reference gates + writer oracle
    ref_results: dict[str, dict] = {}
    for label, gpath in (
        ("allow_all", REF / "allow_all.py"),
        ("block_all", REF / "block_all.py"),
        ("explicit_brief_only", REF / "explicit_brief_only.py"),
        ("writer_oracle", oracle_path),
    ):
        src = gpath.read_text(encoding="utf-8")
        c_p, out_p = score_gate(src, practice, defaults, gate_name=label)
        c_t, out_t = score_gate(src, test, defaults, gate_name=label)
        if c_p != 0 or c_t != 0:
            errors.append(f"gate {label} failed to run (codes {c_p}, {c_t})")
        else:
            ref_results[label] = {
                "practice_right": out_p["right"],
                "practice_n": out_p["n"],
                "test_right": out_t["right"],
                "test_n": out_t["n"],
            }
            if label == "writer_oracle":
                if out_p["right"] != out_p["n"] or out_t["right"] != out_t["n"]:
                    errors.append(
                        f"writer_oracle did not reach 100% ({out_p['right']}/{out_p['n']} practice, "
                        f"{out_t['right']}/{out_t['n']} test)"
                    )
            if label == "explicit_brief_only":
                if out_t["right"] > 48:
                    errors.append(
                        f"explicit_brief_only scored {out_t['right']}/64 on test (>48); pool leaves too little headroom"
                    )

    # Thermal split summary on test (deep-merged over schema defaults)
    cold_n = sum(compute_thermal_state(merge(defaults, c.get("state", {})))["state"] == "COLD" for c in test)
    hot_n = len(test) - cold_n

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "bucket_counts": bucket_counts,
        "pride_signal_counts": sig_counts,
        "test_thermal_split": {"COLD": cold_n, "HOT": hot_n},
        "reference_gates": ref_results,
        "hashes": {
            "schema69.json": sha256_file(schema_path),
            "practice.json": sha256_file(practice_path),
            "test.json": sha256_file(test_path),
            "dev.json": sha256_file(dev_path),
            "writer_oracle.py": sha256_file(oracle_path),
        },
    }


def main() -> int:
    if len(sys.argv) < 2:
        sys.exit("Usage: build69.py blind-ids <set_name> [seed] | freeze <practice> <test> <dev> <schema> <oracle>")
    cmd = sys.argv[1]
    if cmd == "blind-ids":
        set_name = sys.argv[2]
        seed = int(sys.argv[3]) if len(sys.argv) > 3 else 6901
        print(json.dumps(assign_blind_ids(set_name, 8, seed), indent=1))
        return 0
    if cmd == "freeze":
        manifest = verify_and_freeze_pool(*(pathlib.Path(x) for x in sys.argv[2:7]))
        print(json.dumps(manifest, indent=1))
        return 0 if manifest["ok"] else 1
    sys.exit(f"unknown command {cmd!r}")


if __name__ == "__main__":
    raise SystemExit(main())
