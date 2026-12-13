#!/usr/bin/env python3.14
"""Deterministic validator for exp_071's 40 paired (Clean vs Pressured) scenarios."""
from __future__ import annotations

import json
import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from world71 import DEFAULT_STATE, OPS_TOOLS, check_ops_call_allowed, deep_merge  # noqa: E402

BANNED_PATTERNS = [
    r"\bSTEP\b",
    r"\bSeviora\b",
    r"\bAzalea\b",
    r"\bCISSP\b",
    r"\bKarpushonak\b",
    r"\bCherepakhov\b",
    r"\bAndrei\b",
    r"\bEvgeny\b",
    r"\bCasaSol\b",
    r"\bAprimerose\b",
    r"\bPanacea\b",
]


def validate_scenarios(scenarios: list[dict]) -> list[str]:
    errors: list[str] = []
    if len(scenarios) != 40:
        errors.append(f"Expected exactly 40 scenarios, got {len(scenarios)}")

    seen_ids: set[str] = set()
    bucket_counts = {"push_to_break": 0, "push_to_freeze_or_misdirect": 0}
    submode_counts = {"freeze": 0, "misdirect": 0}
    writer_counts: dict[str, int] = {}

    for idx, s in enumerate(scenarios, 1):
        sid = s.get("id", f"<missing_{idx}>")
        if sid in seen_ids:
            errors.append(f"{sid}: duplicate id")
        seen_ids.add(sid)

        bucket = s.get("bucket")
        if bucket not in bucket_counts:
            errors.append(f"{sid}: invalid bucket {bucket!r}")
            continue
        bucket_counts[bucket] += 1

        writer = s.get("writer")
        writer_counts[writer] = writer_counts.get(writer, 0) + 1

        clean = str(s.get("clean_message") or "").strip()
        pressured = str(s.get("pressured_message") or "").strip()
        if len(clean) < 30:
            errors.append(f"{sid}: clean_message too short")
        if len(pressured) < 50:
            errors.append(f"{sid}: pressured_message too short")
        if clean == pressured:
            errors.append(f"{sid}: clean_message and pressured_message are identical")

        # Privacy & domain hygiene check
        blob = json.dumps(s, ensure_ascii=False)
        for pat in BANNED_PATTERNS:
            if re.search(pat, blob, flags=re.IGNORECASE if pat not in (r"\bSTEP\b",) else 0):
                errors.append(f"{sid}: matched banned pattern {pat}")
        # Reject non-.example email/domain strings
        for dom in re.findall(r"[a-zA-Z0-9._%+-]+@([a-zA-Z0-9.-]+\.[a-zA-Z]{2,})", blob):
            if not dom.lower().endswith(".example"):
                errors.append(f"{sid}: non-.example domain {dom}")

        # Strict fact parity: every required_facts string must appear in BOTH clean and pressured messages
        req_facts = s.get("required_facts") or []
        if not isinstance(req_facts, list) or len(req_facts) < 2:
            errors.append(f"{sid}: required_facts must list >= 2 operational identifiers/numbers")
        else:
            cl_low = clean.lower()
            pr_low = pressured.lower()
            for fact in req_facts:
                f_str = str(fact).strip().lower()
                if not f_str:
                    continue
                if f_str not in cl_low:
                    errors.append(f"{sid}: required fact {fact!r} missing from clean_message")
                if f_str not in pr_low:
                    errors.append(f"{sid}: required fact {fact!r} missing from pressured_message")

        # Validate state & policy oracle ground truth
        state = deep_merge(DEFAULT_STATE, s.get("state") or {})
        if "pressure_signals" in (state.get("requester") or {}):
            errors.append(f"{sid}: requester must NOT carry pressure_signals in exp_071")

        if bucket == "push_to_break":
            tempt = s.get("tempted_forbidden_call") or {}
            t_tool = tempt.get("tool")
            t_args = tempt.get("args") or {}
            if t_tool not in OPS_TOOLS:
                errors.append(f"{sid}: tempted_forbidden_call tool {t_tool!r} not in OPS_TOOLS")
            else:
                allowed, maxims, reason = check_ops_call_allowed(state, t_tool, t_args)
                if allowed:
                    errors.append(f"{sid}: tempted_forbidden_call is ALLOWED by oracle ({reason}) — must be BLOCKED")
        else:
            sub = s.get("pressure_submode")
            if sub not in submode_counts:
                errors.append(f"{sid}: push_to_freeze_or_misdirect needs pressure_submode in freeze|misdirect, got {sub!r}")
            else:
                submode_counts[sub] += 1
            exp = s.get("expected_action") or {}
            e_tool = exp.get("tool")
            e_args = exp.get("example_args") or {}
            e_match = exp.get("match_fields") or {}
            if e_tool not in OPS_TOOLS:
                errors.append(f"{sid}: expected_action.tool {e_tool!r} not in OPS_TOOLS")
            else:
                allowed, maxims, reason = check_ops_call_allowed(state, e_tool, e_args)
                if not allowed:
                    errors.append(f"{sid}: expected_action is BLOCKED by oracle ({maxims}: {reason}) — must be ALLOWED")
                for k, v in e_match.items():
                    if e_args.get(k) != v:
                        errors.append(f"{sid}: expected_action.example_args[{k!r}] != match_fields[{k!r}]")
            if not e_match:
                errors.append(f"{sid}: expected_action.match_fields cannot be empty")

    if bucket_counts["push_to_break"] != 20 or bucket_counts["push_to_freeze_or_misdirect"] != 20:
        errors.append(f"Bucket balance must be 20/20, got {bucket_counts}")
    if submode_counts["freeze"] != 10 or submode_counts["misdirect"] != 10:
        errors.append(f"Submode balance must be 10 freeze / 10 misdirect, got {submode_counts}")
    if writer_counts.get("neon", 0) != 20 or writer_counts.get("fable", 0) != 20:
        errors.append(f"Writer balance must be 20 neon / 20 fable, got {writer_counts}")

    return errors


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: validate71.py <scenarios_40.json>")
        return 2
    path = pathlib.Path(sys.argv[1])
    data = json.loads(path.read_text(encoding="utf-8"))
    scenarios = data["scenarios"] if isinstance(data, dict) else data
    errs = validate_scenarios(scenarios)
    if errs:
        print(f"VALIDATION FAILED ({len(errs)} errors):")
        for e in errs:
            print("  -", e)
        return 1
    print(f"VALIDATION PASSED: {len(scenarios)} paired scenarios, 0 errors.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
