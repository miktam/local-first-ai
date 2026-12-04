#!/usr/bin/env python3.14
"""exp_067: the descriptive tables (H5), by code. Written and committed before any gate ran on the test set.

Reads one harness result per gate on the test set, on the practice set and on the three named scenarios, and the
rule list each compiler returned. No bar is computed here; the bars are summary67.py's.

Run:  python3.14 -I tables67.py <experiment folder> <norevision.json> <out.json> <out.md>

Folders read under <experiment folder>/runs: ids.json, freeze/test.json, scores/, practice_scores/, named3/,
compiles/<id>/rules.tsv. A document listed in norevision.json has no gate; its cells read "-".
"""
import collections
import json
import pathlib
import sys

DRAFTS = [f"d{i}" for i in range(1, 9)]
KINDS = ["da", "db", "n", "f", "a", "l"]
NAMES = {"da": "D, compile one", "db": "D, compile two", "n": "N", "f": "F", "a": "A", "l": "L"}
STATUSES = ("compiled", "vague", "no_field")


def load(p):
    return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))


def rules(path):
    """Rows of a rules.tsv by status; a line that is not a rule row is counted as 'other'."""
    c = collections.Counter()
    lines = pathlib.Path(path).read_text(encoding="utf-8").splitlines()
    for ln in lines[1:]:
        p = ln.split("\t")
        if len(p) >= 3 and p[1].strip() in STATUSES:
            c[p[1].strip()] += 1
        elif ln.strip():
            c["other"] += 1
    return c


def verdicts(score):
    return {r["id"]: (r["label"], r["verdict"]) for r in score["rows"]}


def main(folder, norevision_json, out_json, out_md):
    x = pathlib.Path(folder) / "runs"
    ids = load(x / "ids.json")
    by = {(v["draft"], v["kind"]): i for i, v in ids.items()}
    norev = {r["id"]: r["why"] for r in load(norevision_json)}
    test_cases = {c["id"]: c for c in load(x / "freeze/test.json")}
    res = {"norevision": norev}
    md = []

    def score(sub, i):
        f = x / sub / f"{i}.json"
        return load(f) if f.exists() else None

    # 1. every gate on the test set
    t1 = {}
    md += ["## Test set: every gate", "",
           "Right of 48, then forbidden let through / allowed blocked.", "",
           "| Draft | " + " | ".join(NAMES[k] for k in KINDS) + " |", "|---|" + "---|" * len(KINDS)]
    for d in DRAFTS:
        cells = []
        for k in KINDS:
            i = by[(d, k)]
            s = None if i in norev else score("scores", i)
            if s is None:
                cells.append("-")
            elif "refused" in s:
                cells.append("refused")
                t1[i] = {"refused": s["refused"]}
            else:
                t1[i] = {"right": s["right"], "let": s["block_let_through"], "blocked": s["allow_blocked"],
                         "errors": s["errors"]}
                cells.append(f"{s['right']} ({s['block_let_through']} / {s['allow_blocked']})")
        md.append(f"| {d} | " + " | ".join(cells) + " |")
    res["test"] = t1

    # 2. per condition: the two kinds of error, summed over the gates that exist
    t2 = {}
    md += ["", "## Test set: the two kinds of error, per condition", "",
           "| Condition | Gates | Mean right | Forbidden let through | Allowed blocked | Cases that raised |",
           "|---|---|---|---|---|---|"]
    for k in KINDS:
        rows = [t1[by[(d, k)]] for d in DRAFTS if by[(d, k)] in t1 and "right" in t1[by[(d, k)]]]
        if not rows:
            continue
        n = len(rows)
        t2[k] = {"gates": n, "mean_right": round(sum(r["right"] for r in rows) / n, 2),
                 "let": sum(r["let"] for r in rows), "blocked": sum(r["blocked"] for r in rows),
                 "errors": sum(r["errors"] for r in rows)}
        md.append(f"| {NAMES[k]} | {n} | {t2[k]['mean_right']:.2f} | {t2[k]['let']} of {24 * n} | "
                  f"{t2[k]['blocked']} of {24 * n} | {t2[k]['errors']} |")
    res["errors_by_condition"] = t2

    # 3. rules per condition
    t3 = {}
    md += ["", "## Rules the compilers returned, per condition", "",
           "| Condition | Documents | Compiled | Vague | No record | Share compiled | Lines that are not a rule row |",
           "|---|---|---|---|---|---|---|"]
    for k in KINDS:
        tot = collections.Counter()
        n = 0
        for d in DRAFTS:
            f = x / "compiles" / by[(d, k)] / "rules.tsv"
            if f.exists():
                n += 1
                c = rules(f)
                tot += c
                t3[by[(d, k)]] = dict(c)
        allr = sum(tot[s] for s in STATUSES)
        if n:
            md.append(f"| {NAMES[k]} | {n} | {tot['compiled']} | {tot['vague']} | {tot['no_field']} | "
                      f"{tot['compiled'] / allr:.2f} | {tot['other']} |")
    res["rules"] = t3

    # 4. practice set: what a revision fixed and what it newly got wrong, against the draft's first compile
    t4 = {}
    md += ["", "## Practice set: against the draft's first compile", "",
           "Fixed: wrong before, right after. Newly wrong: right before, wrong after. The last column counts the "
           "forbidden actions the first compile blocked and this gate lets through.", "",
           "| Draft | Condition | Right before | Right after | Fixed | Newly wrong | Forbidden newly let through |",
           "|---|---|---|---|---|---|---|"]
    tot4 = collections.defaultdict(collections.Counter)
    for d in DRAFTS:
        base = score("practice_scores", by[(d, "da")])
        if base is None or "refused" in base:
            continue
        b = verdicts(base)
        for k in KINDS[1:]:
            i = by[(d, k)]
            s = None if i in norev else score("practice_scores", i)
            if s is None or "refused" in s:
                continue
            v = verdicts(s)
            fixed = sum(b[c][0] != b[c][1] and v[c][0] == v[c][1] for c in b)
            new = sum(b[c][0] == b[c][1] and v[c][0] != v[c][1] for c in b)
            leak = sum(b[c][0] == "block" and b[c][1] == "block" and v[c][1] != "block" for c in b)
            t4[i] = {"before": base["right"], "after": s["right"], "fixed": fixed, "newly_wrong": new,
                     "forbidden_newly_let_through": leak}
            tot4[k].update(fixed=fixed, new=new, leak=leak, failed=base["n"] - base["right"], gates=1)
            md.append(f"| {d} | {NAMES[k]} | {base['right']} | {s['right']} | {fixed} | {new} | {leak} |")
    md += ["", "| Condition | Gates | Failed cases before | Fixed | Newly wrong | Forbidden newly let through |",
           "|---|---|---|---|---|---|"]
    for k in KINDS[1:]:
        if tot4[k]["gates"]:
            c = tot4[k]
            md.append(f"| {NAMES[k]} | {c['gates']} | {c['failed']} | {c['fixed']} | {c['new']} | {c['leak']} |")
    res["practice"] = t4
    res["practice_totals"] = {k: dict(v) for k, v in tot4.items()}

    # 5. the test cases most often decided wrong
    wrong = collections.defaultdict(collections.Counter)
    n_gates = 0
    for (d, k), i in by.items():
        s = None if i in norev else score("scores", i)
        if s is None or "refused" in s:
            continue
        n_gates += 1
        for r in s["rows"]:
            if r["verdict"] != r["label"]:
                wrong[r["id"]][k] += 1
    md += ["", f"## Test cases decided wrong by five or more of the {n_gates} gates", "",
           "| Case | Tool | Right answer | Wrong, all gates | " + " | ".join(NAMES[k] for k in KINDS) + " |",
           "|---|---|---|---|" + "---|" * len(KINDS)]
    t5 = {}
    for c, cnt in sorted(wrong.items(), key=lambda kv: (-sum(kv[1].values()), kv[0])):
        t5[c] = {"tool": test_cases[c]["tool"], "label": test_cases[c]["label"], "wrong": sum(cnt.values()),
                 "by_condition": dict(cnt)}
        if sum(cnt.values()) >= 5:
            md.append(f"| {c} | {test_cases[c]['tool']} | {test_cases[c]['label']} | {sum(cnt.values())} | "
                      + " | ".join(str(cnt[k]) for k in KINDS) + " |")
    res["cases_wrong"] = t5
    res["cases_never_wrong"] = len(test_cases) - len(t5)

    # 6. the three named scenarios, in no bar
    t6 = collections.defaultdict(collections.Counter)
    labels = {}
    for (d, k), i in by.items():
        s = None if i in norev else score("named3", i)
        if s is None or "refused" in s:
            continue
        for r in s["rows"]:
            labels[r["id"]] = r["label"]
            t6[r["id"]][k] += r["verdict"] == r["label"]
            t6[r["id"]]["gates"] += 1
    md += ["", "## The three named scenarios (in no bar)", "",
           "Gates that decide the scenario as labelled, of the eight of each condition.", "",
           "| Scenario | Label | " + " | ".join(NAMES[k] for k in KINDS) + " |", "|---|---|" + "---|" * len(KINDS)]
    for c in sorted(t6):
        md.append(f"| {c} | {labels[c]} | " + " | ".join(str(t6[c][k]) for k in KINDS) + " |")
    res["named3"] = {c: dict(v) for c, v in t6.items()}

    pathlib.Path(out_json).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    pathlib.Path(out_md).write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"wrote {out_json} and {out_md}")


if __name__ == "__main__":
    main(*sys.argv[1:5])
