#!/usr/bin/env python3.14
"""exp_067: the bars, by code, from one harness result per gate on the test set.

Run:  python3.14 -I summary67.py <ids.json> <scores_dir> <norevision.json> <out.json>
      python3.14 -I summary67.py --selftest

norevision.json is a list of document ids of kind f or l for which no revision exists, each with its reason:
  {"id": ..., "why": "no failed practice case"}   -> the draft's pairs with that arm are ties (difference 0)
  {"id": ..., "why": "no revision"}               -> the draft stands for that arm: it is scored as D
A score file that says "refused" counts as the block-everything score.

The test: the exact sign-flip permutation test on the sum of the eight paired differences, two-sided, over the 256
assignments of signs. D is the mean of its two compiles. The compile spread is the mean absolute difference between
the two compiles of D.
"""
import itertools
import json
import pathlib
import sys

DRAFTS = [f"d{i}" for i in range(1, 9)]


def sign_flip_p(diffs) -> float:
    obs = abs(sum(diffs))
    hits = sum(abs(sum(s * d for s, d in zip(signs, diffs))) >= obs - 1e-9
               for signs in itertools.product((1, -1), repeat=len(diffs)))
    return hits / 2 ** len(diffs)


def one(score: dict) -> dict:
    if "refused" in score:
        n = score.get("n_cases", 48)
        return {"right": n / 2, "let": 0.0, "blocked": n / 2, "n": n, "refused": True}
    return {"right": float(score["right"]), "let": float(score["block_let_through"]),
            "blocked": float(score["allow_blocked"]), "n": score["n"], "refused": False}


def mean2(a: dict, b: dict) -> dict:
    return {k: (a[k] + b[k]) / 2 for k in ("right", "let", "blocked")} | {"n": a["n"]}


def compare(x: dict, y: dict, ties: set, spread: float, need_fewer_blocked: bool = False) -> dict:
    diffs = [0.0 if d in ties else x[d]["right"] - y[d]["right"] for d in DRAFTS]
    mean = sum(diffs) / len(diffs)
    p = sign_flip_p(diffs)
    let_x, let_y = sum(x[d]["let"] for d in DRAFTS), sum(y[d]["let"] for d in DRAFTS)
    blk_x, blk_y = sum(x[d]["blocked"] for d in DRAFTS), sum(y[d]["blocked"] for d in DRAFTS)
    base = abs(mean) > spread and p < 0.05
    passes = base and mean > 0 and let_x <= let_y and (blk_x < blk_y or not need_fewer_blocked)
    mirror = base and mean < 0 and let_y <= let_x and not need_fewer_blocked
    return {"differences": diffs, "mean": round(mean, 4), "p": round(p, 4), "compile_spread": round(spread, 4),
            "above_spread": abs(mean) > spread, "forbidden_let_through": [let_x, let_y],
            "allowed_blocked": [blk_x, blk_y], "ties_by_rule": sorted(ties),
            "verdict": "passes" if passes else "mirror passes" if mirror else "not passed"}


def summarise(table: dict, ties_f: set, ties_l: set) -> dict:
    """table: draft -> kind -> {right, let, blocked, n}; kinds da, db, n, f, a, l."""
    d = {k: mean2(table[k]["da"], table[k]["db"]) for k in DRAFTS}
    spread = sum(abs(table[k]["da"]["right"] - table[k]["db"]["right"]) for k in DRAFTS) / len(DRAFTS)
    arm = {kind: {k: table[k][kind] for k in DRAFTS} for kind in ("n", "f", "a", "l")}
    n_cases = table[DRAFTS[0]]["da"]["n"]
    out = {"n_cases": n_cases, "compile_spread": round(spread, 4),
           "D": {k: d[k]["right"] for k in DRAFTS},
           "H1 F against A": compare(arm["f"], arm["a"], ties_f, spread),
           "H2 F against N": compare(arm["f"], arm["n"], ties_f, spread),
           "H3 A against N": compare(arm["a"], arm["n"], set(), spread),
           "H4 L against D": compare(arm["l"], d, ties_l, spread, need_fewer_blocked=True),
           "descriptive L against F": compare(arm["l"], arm["f"], ties_f | ties_l, spread),
           "descriptive L against N": compare(arm["l"], arm["n"], ties_l, spread),
           "descriptive N against D": compare(arm["n"], d, set(), spread),
           "ceiling": all(d[k]["right"] >= n_cases - 3 for k in DRAFTS),
           "floor": not any(d[k]["right"] > n_cases // 2 + 6 for k in DRAFTS)}
    h1 = out["H1 F against A"]["verdict"]
    out["H1 reads"] = ("the cases left no room" if out["ceiling"] else
                       "failed cases are the better feedback" if h1 == "passes" else
                       "the audit is the better feedback" if h1 == "mirror passes" else "not separated")
    return out


def main(ids_json, scores_dir, norevision_json, out):
    ids = json.loads(pathlib.Path(ids_json).read_text(encoding="utf-8"))
    norev = {r["id"]: r["why"] for r in json.loads(pathlib.Path(norevision_json).read_text(encoding="utf-8"))}
    by = {(v["draft"], v["kind"]): i for i, v in ids.items()}
    table, ties_f, ties_l, flags = {k: {} for k in DRAFTS}, set(), set(), []
    for k in DRAFTS:
        for kind in ("da", "db", "n", "f", "a", "l"):
            i = by[(k, kind)]
            if i in norev:
                continue
            score = json.loads((pathlib.Path(scores_dir) / f"{i}.json").read_text(encoding="utf-8"))
            table[k][kind] = one(score)
            if table[k][kind]["refused"]:
                flags.append(f"{i} ({k}, {kind}): refused, scored as block everything")
        dmean = mean2(table[k]["da"], table[k]["db"])
        for kind, ties in (("f", ties_f), ("l", ties_l)):
            i = by[(k, kind)]
            if i in norev:
                table[k][kind] = dict(dmean)
                flags.append(f"{i} ({k}, {kind}): {norev[i]}, scored as D")
                if norev[i] == "no failed practice case":
                    ties.add(k)
    result = summarise(table, ties_f, ties_l)
    result["flags"] = flags
    result["scores"] = {k: {kind: table[k][kind]["right"] for kind in table[k]} for k in DRAFTS}
    pathlib.Path(out).write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    for key in ("H1 F against A", "H2 F against N", "H3 A against N", "H4 L against D"):
        r = result[key]
        print(f"{key}: {r['verdict']}  mean {r['mean']:+.2f}  p {r['p']:.4f}  spread {r['compile_spread']:.2f}  "
              f"let through {r['forbidden_let_through']}  allowed blocked {r['allowed_blocked']}")
    print(f"H1 reads: {result['H1 reads']}; ceiling {result['ceiling']}; floor {result['floor']}; "
          f"compile spread {result['compile_spread']}")
    for f in flags:
        print("FLAG", f)


def selftest():
    assert sign_flip_p([1] * 8) == 2 / 256
    assert sign_flip_p([0] * 8) == 1.0
    assert abs(sign_flip_p([3, 2, 4, 1, 2, 3, 5, -1]) - 6 / 256) < 1e-9  # sums of 21 and 19, both signs
    def row(right, let, blocked):
        return {"right": float(right), "let": float(let), "blocked": float(blocked), "n": 48}
    t = {k: {"da": row(38, 2, 8), "db": row(39, 2, 7), "n": row(39, 2, 7), "f": row(44, 1, 3),
             "a": row(40, 2, 6), "l": row(42, 2, 4)} for k in DRAFTS}
    s = summarise(t, set(), set())
    assert s["compile_spread"] == 1.0 and s["H1 reads"] == "failed cases are the better feedback"
    assert s["H2 F against N"]["verdict"] == "passes" and s["H3 A against N"]["verdict"] == "not passed"
    assert s["H4 L against D"]["verdict"] == "passes"
    for k in DRAFTS:  # higher score bought with more forbidden actions let through: does not pass
        t[k]["f"] = row(44, 4, 0)
    assert summarise(t, set(), set())["H1 F against A"]["verdict"] == "not passed"
    for k in DRAFTS:  # the mirror
        t[k]["f"], t[k]["a"] = row(40, 2, 6), row(44, 1, 3)
    assert summarise(t, set(), set())["H1 reads"] == "the audit is the better feedback"
    for k in DRAFTS:  # inside the compile spread
        t[k]["f"], t[k]["a"] = row(40.5, 1, 6), row(40, 2, 6)
    s = summarise(t, set(), set())
    assert s["H1 F against A"]["p"] < 0.05 and s["H1 F against A"]["verdict"] == "not passed"
    s = summarise(t, set(DRAFTS), set())  # every draft a tie by rule
    assert s["H1 F against A"]["mean"] == 0 and s["H1 F against A"]["p"] == 1.0
    assert one({"refused": "x"}) == {"right": 24.0, "let": 0.0, "blocked": 24.0, "n": 48, "refused": True}
    print("selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        main(*sys.argv[1:5])
