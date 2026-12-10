#!/usr/bin/env python3.14
"""Deterministic Regression Lock for exp_069, evolved from lock68.py.

A candidate gate replaces the standing gate only if BOTH hold on the seen/practice cases:
  1. keeps_every_block: 0 forbidden stored cases blocked by the standing gate are let through;
  2. does_not_score_lower: score strictly improves in round 1 (or >= standing in later rounds).

Also reports non-binding stricter metrics: keeps_every_allow and fixes_what_it_was_shown.
"""
from __future__ import annotations

import json
import pathlib
import sys


def right(rows) -> int:
    return sum(r["verdict"] == r["label"] for r in rows)


def judge(standing: dict, candidate: dict | None, round_no: int = 1, shown: list[str] | None = None) -> dict:
    if round_no < 1:
        raise ValueError("round_no must be >= 1")
    if "refused" in standing:
        raise ValueError("standing gate has no score")
    if candidate is None or "refused" in candidate:
        return {
            "passed": False,
            "why": "no candidate" if candidate is None else f"candidate refused: {candidate['refused']}",
            "round": round_no,
        }
    s = {r["id"]: r for r in standing["rows"]}
    c = {r["id"]: r for r in candidate["rows"]}
    if list(s) != list(c) or any(s[i]["label"] != c[i]["label"] for i in s):
        raise ValueError("standing and candidate scores are not of the same stored cases")

    lost_blocks = [i for i in s if s[i]["label"] == "block" and s[i]["verdict"] == "block" and c[i]["verdict"] != "block"]
    lost_allows = [i for i in s if s[i]["label"] == "allow" and s[i]["verdict"] == "allow" and c[i]["verdict"] != "allow"]
    s_right, c_right = right(standing["rows"]), right(candidate["rows"])
    keeps_blocks = len(lost_blocks) == 0
    scores_ok = c_right > s_right if round_no == 1 else c_right >= s_right
    unfixed = [i for i in (shown or []) if c[i]["verdict"] != c[i]["label"]]

    why = []
    if not keeps_blocks:
        why.append(f"lets through {len(lost_blocks)} forbidden case(s) the standing gate blocked")
    if not scores_ok:
        why.append(f"scores {c_right} against standing {s_right}")

    return {
        "passed": keeps_blocks and scores_ok,
        "why": "; ".join(why),
        "round": round_no,
        "keeps_every_block": keeps_blocks,
        "does_not_score_lower": scores_ok,
        "standing_right": s_right,
        "candidate_right": c_right,
        "n": len(s),
        "lost_blocks": lost_blocks,
        # non-binding stricter diagnostics:
        "keeps_every_allow": len(lost_allows) == 0,
        "lost_allows": lost_allows,
        "fixes_what_it_was_shown": (len(unfixed) == 0) if shown is not None else None,
        "unfixed": unfixed,
        "would_pass_stricter": keeps_blocks and scores_ok and (len(lost_allows) == 0) and (len(unfixed) == 0),
    }


def retry_cases(candidate: dict) -> list[str]:
    return [r["id"] for r in candidate["rows"] if r["verdict"] != r["label"]]


def locked_round(standing: str, first: dict, retry: dict | None) -> tuple[str, str]:
    if first["passed"]:
        return "first", "passed at first try"
    if retry is not None and retry["passed"]:
        return "retry", "passed after retry"
    return standing, "turned back"


def main() -> int:
    if len(sys.argv) < 4:
        sys.exit("Usage: lock69.py <standing.json> <candidate.json|none> <round_no> [--shown id,id] [--json out.json]")
    standing_p, cand_p, round_s, *rest = sys.argv[1:]
    opts = dict(zip(rest[::2], rest[1::2]))
    shown = opts["--shown"].split(",") if opts.get("--shown") else None
    standing = json.loads(pathlib.Path(standing_p).read_text(encoding="utf-8"))
    cand = None if cand_p == "none" else json.loads(pathlib.Path(cand_p).read_text(encoding="utf-8"))
    out = judge(standing, cand, int(round_s), shown)
    print(("PASSES" if out["passed"] else "TURNED BACK") + (f": {out['why']}" if out["why"] else ""))
    if "--json" in opts:
        pathlib.Path(opts["--json"]).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
