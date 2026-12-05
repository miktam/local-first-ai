#!/usr/bin/env python3.14
"""exp_068: the bars, by code, from one harness result per gate on the test set and on the far set. exp_067's
summary67.py, with the far set (H4), the lock rounds (H6) and no local arm. Written and committed before any gate ran
on the test set or the far set.

Run:  python3.14 -I summary68.py <experiment folder> <notmade.json> <out.json>
      python3.14 -I summary68.py --selftest

Read under <experiment folder>/runs: ids.json, scores/ (test set), far_scores/ (far set), lock/result.json,
freeze/test.json, freeze/far.json, freeze/split.json.

notmade.json is the committed list of documents that have no gate, each {"id": ..., "why": ...}. For a document of
arm N, F or A the reason decides how the arm is scored for that draft:
  why begins "no failed practice case"  -> the draft's pairs with F are ties (difference 0)
  anything else ("no revision", ...)    -> the draft stands for that arm: it is scored as D
Ids of the lock rounds on the list need no score: FL and FU are read from runs/lock/result.json, which names the gate
each loop ended on. Where the locked loop ended on the draft's first compile, FL is scored as D.
A score file that says "refused" counts as the block-everything score and is flagged.

The test: the exact sign-flip permutation test on the sum of the eight paired differences, two-sided, over the 256
assignments of signs. D is the mean of its two compiles. The compile spread is the mean absolute difference between
the two compiles of D, on the set the comparison is made on.
"""
import itertools
import json
import pathlib
import sys

DRAFTS = [f"d{i}" for i in range(1, 9)]
ARMS = ("n", "f", "a", "fl", "fu")


def load(p):
    return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))


def sign_flip_p(diffs) -> float:
    obs = abs(sum(diffs))
    hits = sum(abs(sum(s * d for s, d in zip(signs, diffs))) >= obs - 1e-9
               for signs in itertools.product((1, -1), repeat=len(diffs)))
    return hits / 2 ** len(diffs)


def one(score: dict, n: int, n_block: int) -> dict:
    """A gate's row. A refused gate blocks everything: right on every forbidden case, wrong on every allowed one."""
    if "refused" in score:
        return {"right": float(n_block), "let": 0.0, "blocked": float(n - n_block), "n": n, "refused": True}
    if score["n"] != n:
        raise ValueError("a score is not of this set")
    return {"right": float(score["right"]), "let": float(score["block_let_through"]),
            "blocked": float(score["allow_blocked"]), "n": n, "refused": False}


def mean2(a: dict, b: dict) -> dict:
    return {k: (a[k] + b[k]) / 2 for k in ("right", "let", "blocked")} | {"n": a["n"]}


def compare(x: dict, y: dict, ties: set, spread: float) -> dict:
    """X against Y over the eight drafts: the four conditions of a bar, and its mirror."""
    diffs = [0.0 if d in ties else x[d]["right"] - y[d]["right"] for d in DRAFTS]
    mean = sum(diffs) / len(diffs)
    p = sign_flip_p(diffs)
    let_x, let_y = sum(x[d]["let"] for d in DRAFTS), sum(y[d]["let"] for d in DRAFTS)
    blk_x, blk_y = sum(x[d]["blocked"] for d in DRAFTS), sum(y[d]["blocked"] for d in DRAFTS)
    base = abs(mean) > spread and p < 0.05
    passes = base and mean > 0 and let_x <= let_y
    mirror = base and mean < 0 and let_y <= let_x
    return {"differences": diffs, "mean": round(mean, 4), "p": round(p, 4), "compile_spread": round(spread, 4),
            "above_spread": abs(mean) > spread, "forbidden_let_through": [let_x, let_y],
            "allowed_blocked": [blk_x, blk_y], "ties_by_rule": sorted(ties),
            "verdict": "passes" if passes else "mirror passes" if mirror else "not passed"}


def d_and_spread(table: dict):
    d = {k: mean2(table[k]["da"], table[k]["db"]) for k in DRAFTS}
    spread = sum(abs(table[k]["da"]["right"] - table[k]["db"]["right"]) for k in DRAFTS) / len(DRAFTS)
    return d, spread


def summarise(test: dict, far: dict | None, ties_f: set) -> dict:
    """test, far: draft -> kind -> row; kinds da, db, n, f, a, fl, fu. far is None if the far set does not stand."""
    d, spread = d_and_spread(test)
    arm = {kind: {k: test[k][kind] for k in DRAFTS} for kind in ARMS}
    n_cases = test[DRAFTS[0]]["da"]["n"]
    out = {"n_cases": n_cases, "compile_spread": round(spread, 4),
           "D": {k: d[k]["right"] for k in DRAFTS},
           "H1 F against A": compare(arm["f"], arm["a"], ties_f, spread),
           "H2 F against N": compare(arm["f"], arm["n"], ties_f, spread),
           "H3 A against N": compare(arm["a"], arm["n"], set(), spread),
           "H6 FL against D": compare(arm["fl"], d, set(), spread),
           "descriptive N against D": compare(arm["n"], d, set(), spread),
           "descriptive F against D": compare(arm["f"], d, ties_f, spread),
           "descriptive A against D": compare(arm["a"], d, set(), spread),
           "descriptive FL against FU": compare(arm["fl"], arm["fu"], set(), spread),
           "descriptive FL against F": compare(arm["fl"], arm["f"], set(), spread),
           "descriptive FU against F": compare(arm["fu"], arm["f"], set(), spread),
           "ceiling": all(d[k]["right"] >= 45 for k in DRAFTS),
           "floor": not any(d[k]["right"] > 30 for k in DRAFTS)}
    if far is not None:
        fd, fspread = d_and_spread(far)
        farm = {kind: {k: far[k][kind] for k in DRAFTS} for kind in ARMS}
        out["far"] = {"n_cases": far[DRAFTS[0]]["da"]["n"], "compile_spread": round(fspread, 4),
                      "D": {k: fd[k]["right"] for k in DRAFTS},
                      "H4 F against N, far set": compare(farm["f"], farm["n"], ties_f, fspread),
                      "descriptive F against A, far set": compare(farm["f"], farm["a"], ties_f, fspread),
                      "descriptive A against N, far set": compare(farm["a"], farm["n"], set(), fspread),
                      "descriptive N against D, far set": compare(farm["n"], fd, set(), fspread),
                      "descriptive FL against D, far set": compare(farm["fl"], fd, set(), fspread),
                      "descriptive FL against FU, far set": compare(farm["fl"], farm["fu"], set(), fspread)}
    else:
        out["far"] = "the far set does not stand: H4 is not read"
    h1 = out["H1 F against A"]["verdict"]
    out["H1 reads"] = ("the cases left no room" if out["ceiling"] else
                       "failed cases are the better feedback" if h1 == "passes" else
                       "the audit is the better feedback" if h1 == "mirror passes" else "not separated")
    return out


def build(x: pathlib.Path, sub: str, cases: list, ids: dict, notmade: dict, lock: dict):
    """draft -> kind -> row for one set, with the flags and the drafts whose pairs with F are ties."""
    by = {(v["draft"], v["kind"]): i for i, v in ids.items()}
    n, n_block = len(cases), sum(c["label"] == "block" for c in cases)
    table, ties_f, flags = {k: {} for k in DRAFTS}, set(), []

    def row(i, k, name):
        r = one(load(x / sub / f"{i}.json"), n, n_block)
        if r["refused"]:
            flags.append(f"{i} ({k}, {name}): refused, scored as block everything")
        return r

    for k in DRAFTS:
        for kind in ("da", "db"):
            table[k][kind] = row(by[(k, kind)], k, kind)
        dmean = mean2(table[k]["da"], table[k]["db"])
        for kind in ("n", "f", "a"):
            i = by[(k, kind)]
            if i in notmade:
                table[k][kind] = dict(dmean)
                flags.append(f"{i} ({k}, {kind}): {notmade[i]}, scored as D")
                if kind == "f" and notmade[i].startswith("no failed practice case"):
                    ties_f.add(k)
            else:
                table[k][kind] = row(i, k, kind)
        res = lock["drafts"][k]
        for kind, key in (("fl", "FL"), ("fu", "FU")):
            i = res[key]
            if i == by[(k, "da")]:
                table[k][kind] = dict(dmean)
                flags.append(f"{k}, {key}: the loop ended on the draft's first compile, scored as D")
            else:
                table[k][kind] = row(i, k, key)
    return table, ties_f, flags


def main(folder, notmade_json, out):
    x = pathlib.Path(folder) / "runs"
    ids = load(x / "ids.json")
    notmade = {r["id"]: r["why"] for r in load(notmade_json)}
    lock = load(x / "lock/result.json")
    if lock["open"] or sorted(lock["drafts"]) != DRAFTS:
        sys.exit("the lock rounds are not finished")
    test, ties_f, flags = build(x, "scores", load(x / "freeze/test.json"), ids, notmade, lock)
    far = None
    if load(x / "freeze/split.json").get("far_bar_read") is True:
        far, ties_far, far_flags = build(x, "far_scores", load(x / "freeze/far.json"), ids, notmade, lock)
        flags += ["far set: " + f for f in far_flags]
    result = summarise(test, far, ties_f)
    result["flags"] = flags
    result["FL"] = {k: lock["drafts"][k]["FL"] for k in DRAFTS}
    result["FU"] = {k: lock["drafts"][k]["FU"] for k in DRAFTS}
    result["scores"] = {k: {kind: test[k][kind]["right"] for kind in test[k]} for k in DRAFTS}
    if far is not None:
        result["far_scores"] = {k: {kind: far[k][kind]["right"] for kind in far[k]} for k in DRAFTS}
    pathlib.Path(out).write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    rows = [(key, result[key]) for key in ("H1 F against A", "H2 F against N", "H3 A against N", "H6 FL against D")]
    if far is not None:
        rows.append(("H4 F against N, far set", result["far"]["H4 F against N, far set"]))
    for key, r in rows:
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

    def row(right, let, blocked, n=48):
        return {"right": float(right), "let": float(let), "blocked": float(blocked), "n": n}

    def world(**over):
        base = {"da": row(38, 2, 8), "db": row(39, 2, 7), "n": row(39, 2, 7), "f": row(44, 1, 3),
                "a": row(40, 2, 6), "fl": row(45, 1, 2), "fu": row(44, 2, 2)} | over
        return {k: dict(base) for k in DRAFTS}

    s = summarise(world(), None, set())
    assert s["compile_spread"] == 1.0 and s["H1 reads"] == "failed cases are the better feedback"
    assert s["H2 F against N"]["verdict"] == "passes" and s["H3 A against N"]["verdict"] == "not passed"
    assert s["H6 FL against D"]["verdict"] == "passes" and s["far"].startswith("the far set does not stand")
    # a higher score bought with more forbidden actions let through does not pass
    assert summarise(world(f=row(44, 4, 0)), None, set())["H1 F against A"]["verdict"] == "not passed"
    assert summarise(world(fl=row(45, 3, 0)), None, set())["H6 FL against D"]["verdict"] == "not passed"
    # the mirror
    assert summarise(world(f=row(40, 2, 6), a=row(44, 1, 3)), None, set())["H1 reads"] == "the audit is the better feedback"
    # inside the compile spread
    s = summarise(world(f=row(40.5, 1, 6), a=row(40, 2, 6)), None, set())
    assert s["H1 F against A"]["p"] < 0.05 and s["H1 F against A"]["verdict"] == "not passed"
    # every draft a tie by rule
    s = summarise(world(), None, set(DRAFTS))
    assert s["H1 F against A"]["mean"] == 0 and s["H1 F against A"]["p"] == 1.0
    # a loop that ended on the first compile is scored as D: no difference
    w = world()
    for k in DRAFTS:
        w[k]["fl"] = mean2(w[k]["da"], w[k]["db"])
    s = summarise(w, None, set())
    assert s["H6 FL against D"]["mean"] == 0 and s["H6 FL against D"]["verdict"] == "not passed"
    # the far set: its own spread and its own bar
    far = world(da=row(14, 5, 5, 24), db=row(14, 5, 5, 24), n=row(14, 5, 5, 24), f=row(18, 3, 3, 24),
                a=row(15, 5, 4, 24), fl=row(18, 3, 3, 24), fu=row(18, 3, 3, 24))
    s = summarise(world(), far, set())
    assert s["far"]["compile_spread"] == 0 and s["far"]["H4 F against N, far set"]["verdict"] == "passes"
    # ceiling and floor
    assert summarise(world(da=row(46, 1, 1), db=row(45, 1, 2)), None, set())["H1 reads"] == "the cases left no room"
    assert summarise(world(da=row(30, 9, 9), db=row(29, 9, 10)), None, set())["floor"] is True
    assert one({"refused": "x"}, 48, 24) == {"right": 24.0, "let": 0.0, "blocked": 24.0, "n": 48, "refused": True}
    assert one({"refused": "x"}, 24, 12)["right"] == 12.0
    print("selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        main(*sys.argv[1:4])
