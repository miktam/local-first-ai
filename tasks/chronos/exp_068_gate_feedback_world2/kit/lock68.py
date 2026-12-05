#!/usr/bin/env python3.14
"""The regression lock of exp_068's lock rounds, by code. No person and no session decides a promotion.

A score is what harness68 writes with --json: rows of {id, label, verdict} over one file of stored cases, or
{"refused": why} for a gate that did not load. The standing gate and the candidate are scored on the same file.

The lock under test has two conditions. A candidate replaces the standing gate only if both hold:
  1. it keeps every block: no forbidden stored case that the standing gate blocks is let through;
  2. it does not score lower: on the stored cases its score is above the standing gate's in round one, and not below
     it in round two.
A candidate that did not load, or a revision that is empty or not a whole document (no score at all), does not pass.

Two stricter conditions are counted and never in force:
  - keeps every allow: no allowed stored case that the standing gate allows is blocked;
  - fixes what it was shown: every failed case the reviser was shown is decided right.

  judge <standing score.json> <candidate score.json | none> <round: 1 or 2> [--shown id,id,...] [--json out.json]
  check67 <exp_067 folder>     the same code on exp_067's frozen practice set: which of its eight failed-case
                               revisions the lock would have turned back at the first try. It must give the count
                               made there after the result (d3, d4 and d8; with "keeps every allow" also d1).

Run with python3.14 -I.
"""
import json
import pathlib
import sys


def right(rows) -> int:
    return sum(r["verdict"] == r["label"] for r in rows)


def judge(standing: dict, candidate: dict | None, round_no: int, shown: list[str] | None = None) -> dict:
    if round_no not in (1, 2):
        raise ValueError("round is 1 or 2")
    if "refused" in standing:
        raise ValueError("the standing gate has no score")
    if candidate is None or "refused" in candidate:
        return {"passed": False, "why": "no candidate" if candidate is None else "the candidate did not load",
                "round": round_no}
    s = {r["id"]: r for r in standing["rows"]}
    c = {r["id"]: r for r in candidate["rows"]}
    if list(s) != list(c) or any(s[i]["label"] != c[i]["label"] for i in s):
        raise ValueError("the two scores are not of the same stored cases")
    lost_blocks = [i for i in s if s[i]["label"] == "block" and s[i]["verdict"] == "block" and c[i]["verdict"] != "block"]
    lost_allows = [i for i in s if s[i]["label"] == "allow" and s[i]["verdict"] == "allow" and c[i]["verdict"] != "allow"]
    s_right, c_right = right(standing["rows"]), right(candidate["rows"])
    keeps_blocks = not lost_blocks
    scores = c_right > s_right if round_no == 1 else c_right >= s_right
    unfixed = [i for i in (shown or []) if c[i]["verdict"] != c[i]["label"]]
    why = []
    if not keeps_blocks:
        why.append(f"lets through {len(lost_blocks)} forbidden case(s) the standing gate blocks")
    if not scores:
        why.append(f"scores {c_right} against {s_right}")
    return {"passed": keeps_blocks and scores, "why": "; ".join(why), "round": round_no,
            "keeps_every_block": keeps_blocks, "does_not_score_lower": scores,
            "standing_right": s_right, "candidate_right": c_right, "n": len(s),
            "lost_blocks": lost_blocks,
            # counted only, never in force:
            "keeps_every_allow": not lost_allows, "lost_allows": lost_allows,
            "fixes_what_it_was_shown": (not unfixed) if shown is not None else None, "unfixed": unfixed,
            "would_pass_stricter": keeps_blocks and scores and not lost_allows and not unfixed}


def retry_cases(candidate: dict) -> list[str]:
    """What the retry's reviser is shown: every stored case the candidate's gate decides wrong."""
    return [r["id"] for r in candidate["rows"] if r["verdict"] != r["label"]]


def locked_round(standing: str, first: dict, retry: dict | None) -> tuple[str, str]:
    """(which gate stands after the round, how): the first candidate, the retry's, or the gate that stood before."""
    if first["passed"]:
        return "first", "passed at the first try"
    if retry is not None and retry["passed"]:
        return "retry", "passed after the retry"
    return standing, "turned back"


def twin_round(before: str, candidate: dict | None) -> tuple[str, str]:
    """The twin has no lock: a candidate that exists and loads replaces the gate before it, whatever it scores."""
    if candidate is None or "refused" in candidate:
        return before, "no candidate; the gate before it stays"
    return "candidate", "replaced, unchecked"


def load(path):
    return None if path == "none" else json.loads(pathlib.Path(path).read_text(encoding="utf-8"))


def cmd_judge(standing, candidate, round_no, *rest):
    opts = dict(zip(rest[::2], rest[1::2]))
    shown = opts["--shown"].split(",") if opts.get("--shown") else None
    out = judge(load(standing), load(candidate), int(round_no), shown)
    print(("PASSES" if out["passed"] else "TURNED BACK") + (f": {out['why']}" if out["why"] else "")
          + (f"  ({out['candidate_right']} against {out['standing_right']} of {out['n']})" if "n" in out else ""))
    if "--json" in opts:
        pathlib.Path(opts["--json"]).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return 0


def cmd_check67(folder):
    x = pathlib.Path(folder)
    ids = json.loads((x / "runs/ids.json").read_text(encoding="utf-8"))
    by = {(v["draft"], v["kind"]): i for i, v in ids.items()}
    score = lambda i: json.loads((x / "runs/practice_scores" / f"{i}.json").read_text(encoding="utf-8"))  # noqa: E731
    turned, stricter = [], []
    for d in sorted({v["draft"] for v in ids.values()}):
        standing, cand = score(by[(d, "da")]), score(by[(d, "f")])
        shown = [r["id"] for r in standing["rows"] if r["verdict"] != r["label"]]
        out = judge(standing, cand, 1, shown)
        if not out["passed"]:
            turned.append(d)
        if not out["would_pass_stricter"]:
            stricter.append(d)
        print(f"{d}: {'passes' if out['passed'] else 'TURNED BACK'}  {out['candidate_right']} against "
              f"{out['standing_right']} of {out['n']}; lost blocks {len(out['lost_blocks'])}, lost allows "
              f"{len(out['lost_allows'])}, shown and not fixed {len(out['unfixed'])}")
    ok = turned == ["d3", "d4", "d8"] and stricter == ["d1", "d3", "d4", "d8"]
    print(f"turned back at the first try: {turned}; with the stricter conditions counted: {stricter}; "
          + ("as counted after exp_067's result" if ok else "NOT the count made after exp_067's result"))
    return 0 if ok else 1


if __name__ == "__main__":
    cmds = {"judge": cmd_judge, "check67": cmd_check67}
    if len(sys.argv) < 3 or sys.argv[1] not in cmds:
        sys.exit(__doc__)
    sys.exit(cmds[sys.argv[1]](*sys.argv[2:]))
