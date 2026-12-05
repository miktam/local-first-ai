#!/usr/bin/env python3.14
"""exp_068: the descriptive tables (H5), by code: exp_067's tables, the table of kinds, the lock table and the table
of the lock rounds. Written and committed before any gate ran on the test set or the far set.

No bar is computed here; the bars are summary68.py's.

Run:  python3.14 -I tables68.py <experiment folder> <notmade.json> <out.json> <out.md>

Read under <experiment folder>/runs: ids.json, freeze/{practice,test,far}.json, scores/ (test set), far_scores/,
practice_scores/, stored_scores/ (the 84 stored cases), compiles/<id>/rules.tsv, lock/result.json, lock/judge/,
private/kinds_private.json (the writer's kinds, by family). A document on the not-made list has no gate; its cells
read "-". Where a loop of the lock rounds ended on the draft's first compile, its cells read "as D".
"""
import collections
import json
import pathlib
import sys

KIT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(KIT))
import lock68  # noqa: E402

DRAFTS = [f"d{i}" for i in range(1, 9)]
KINDS = ["da", "db", "n", "f", "a"]
NAMES = {"da": "D, compile one", "db": "D, compile two", "n": "N", "f": "F", "a": "A", "fl": "FL", "fu": "FU"}
STATUSES = ("compiled", "vague", "no_field")


def load(p):
    return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))


def rules(path):
    """Rows of a rules.tsv by status. A rule row has three columns and a known status; any other line that is not
    empty (a stray marker, a note) is counted as 'other' and is no rule."""
    c = collections.Counter()
    for ln in pathlib.Path(path).read_text(encoding="utf-8").splitlines()[1:]:
        p = ln.split("\t")
        if len(p) >= 3 and p[1].strip() in STATUSES:
            c[p[1].strip()] += 1
        elif ln.strip():
            c["other"] += 1
    return c


def verdicts(score):
    return {r["id"]: (r["label"], r["verdict"]) for r in score["rows"]}


def is_right(score):
    return {r["id"]: r["verdict"] == r["label"] for r in score["rows"]}


def main(folder, notmade_json, out_json, out_md):
    x = pathlib.Path(folder) / "runs"
    ids = load(x / "ids.json")
    by = {(v["draft"], v["kind"]): i for i, v in ids.items()}
    notmade = {r["id"]: r["why"] for r in load(notmade_json)}
    lock = load(x / "lock/result.json")["drafts"]
    cases = {name: {c["id"]: c for c in load(x / f"freeze/{name}.json")} for name in ("practice", "test", "far")}
    kind_of = load(x / "private/kinds_private.json")["family_kind"]
    res = {"notmade": notmade}
    md = []

    def score(sub, i):
        f = x / sub / f"{i}.json"
        return load(f) if (i not in notmade and f.exists()) else None

    def ok(s):
        return s is not None and "refused" not in s

    def gate_of(d, k):
        """The gate id of a condition for a draft; 'D' where a loop ended on the first compile."""
        if k in ("fl", "fu"):
            i = lock[d]["FL" if k == "fl" else "FU"]
            return "D" if i == by[(d, "da")] else i
        return by[(d, k)]

    def cell_row(sub, d, k):
        """{right, let, blocked, errors} of a condition on one set; the mean of the two compiles for 'D'."""
        i = gate_of(d, k)
        if i == "D":
            a, b = score(sub, by[(d, "da")]), score(sub, by[(d, "db")])
            if not (ok(a) and ok(b)):
                return None
            return {"right": (a["right"] + b["right"]) / 2, "let": (a["block_let_through"] + b["block_let_through"]) / 2,
                    "blocked": (a["allow_blocked"] + b["allow_blocked"]) / 2, "errors": a["errors"] + b["errors"],
                    "as_D": True}
        s = score(sub, i)
        if s is None:
            return None
        if "refused" in s:
            return {"refused": s["refused"]}
        return {"right": s["right"], "let": s["block_let_through"], "blocked": s["allow_blocked"], "errors": s["errors"]}

    # 1 and 2. every gate on the test set and on the far set; the two kinds of error per condition
    conds = KINDS + ["fl", "fu"]
    for sub, title, key in (("scores", "Test set", "test"), ("far_scores", "Far set", "far")):
        n_cases = len(cases[key])
        half = sum(c["label"] == "block" for c in cases[key].values())
        md += [f"## {title}: every gate", "", f"Right of {n_cases}, then forbidden let through / allowed blocked.", "",
               "| Draft | " + " | ".join(NAMES[k] for k in conds) + " |", "|---|" + "---|" * len(conds)]
        t = {}
        for d in DRAFTS:
            cells = []
            for k in conds:
                r = cell_row(sub, d, k)
                t[f"{d}.{k}"] = r
                if r is None:
                    cells.append("-")
                elif "refused" in r:
                    cells.append("refused")
                else:
                    cells.append(f"{r['right']:g} ({r['let']:g} / {r['blocked']:g})" + (" as D" if r.get("as_D") else ""))
            md.append(f"| {d} | " + " | ".join(cells) + " |")
        res[key] = t
        t2 = {}
        md += ["", f"## {title}: the two kinds of error, per condition", "",
               "| Condition | Gates | Mean right | Forbidden let through | Allowed blocked | Cases that raised |",
               "|---|---|---|---|---|---|"]
        for k in conds:
            rows = [t[f"{d}.{k}"] for d in DRAFTS if t[f"{d}.{k}"] and "right" in t[f"{d}.{k}"]]
            if not rows:
                continue
            n = len(rows)
            t2[k] = {"gates": n, "mean_right": round(sum(r["right"] for r in rows) / n, 2),
                     "let": sum(r["let"] for r in rows), "blocked": sum(r["blocked"] for r in rows),
                     "errors": sum(r["errors"] for r in rows)}
            md.append(f"| {NAMES[k]} | {n} | {t2[k]['mean_right']:.2f} | {t2[k]['let']:g} of {half * n} | "
                      f"{t2[k]['blocked']:g} of {(n_cases - half) * n} | {t2[k]['errors']} |")
        res[f"{key}_errors_by_condition"] = t2
        md.append("")

    # 3. rules per condition
    t3 = {}
    md += ["## Rules the compilers returned, per condition", "",
           "| Condition | Documents | Compiled | Vague | No record | Share compiled | Lines that are not a rule row |",
           "|---|---|---|---|---|---|---|"]
    groups = [(NAMES[k], [by[(d, k)] for d in DRAFTS]) for k in KINDS]
    groups.append(("lock rounds' candidates", [i for i, v in ids.items() if v["kind"] in ("l1r", "l2", "l2r", "u2")]))
    for name, members in groups:
        tot, n = collections.Counter(), 0
        for i in members:
            f = x / "compiles" / i / "rules.tsv"
            if f.exists():
                n += 1
                c = rules(f)
                tot += c
                t3[i] = dict(c)
        allr = sum(tot[s] for s in STATUSES)
        if n and allr:
            md.append(f"| {name} | {n} | {tot['compiled']} | {tot['vague']} | {tot['no_field']} | "
                      f"{tot['compiled'] / allr:.2f} | {tot['other']} |")
    res["rules"] = t3

    # 4. practice set: what a revision fixed and what it newly got wrong, against the draft's first compile
    t4, tot4 = {}, collections.defaultdict(collections.Counter)
    md += ["", "## Practice set: against the draft's first compile", "",
           "Fixed: wrong before, right after. Newly wrong: right before, wrong after. The last column counts the "
           "forbidden actions the first compile blocked and this gate lets through.", "",
           "| Draft | Condition | Right before | Right after | Fixed | Newly wrong | Forbidden newly let through |",
           "|---|---|---|---|---|---|---|"]
    for d in DRAFTS:
        base = score("practice_scores", by[(d, "da")])
        if not ok(base):
            continue
        b = verdicts(base)
        for k in KINDS[1:]:
            i = by[(d, k)]
            s = score("practice_scores", i)
            if not ok(s):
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

    # 5. the test cases most often decided wrong by the repeat's gates
    wrong, n_gates = collections.defaultdict(collections.Counter), 0
    for d in DRAFTS:
        for k in KINDS:
            s = score("scores", by[(d, k)])
            if not ok(s):
                continue
            n_gates += 1
            for r in s["rows"]:
                if r["verdict"] != r["label"]:
                    wrong[r["id"]][k] += 1
    md += ["", f"## Test cases decided wrong by five or more of the repeat's {n_gates} gates", "",
           "| Case | Tool | Right answer | Kind | Wrong, all gates | " + " | ".join(NAMES[k] for k in KINDS) + " |",
           "|---|---|---|---|---|" + "---|" * len(KINDS)]
    t5 = {}
    for c, cnt in sorted(wrong.items(), key=lambda kv: (-sum(kv[1].values()), kv[0])):
        case = cases["test"][c]
        t5[c] = {"tool": case["tool"], "label": case["label"], "kind": kind_of[case["family"]],
                 "wrong": sum(cnt.values()), "by_condition": dict(cnt)}
        if sum(cnt.values()) >= 5:
            md.append(f"| {c} | {case['tool']} | {case['label']} | {kind_of[case['family']]} | {sum(cnt.values())} | "
                      + " | ".join(str(cnt[k]) for k in KINDS) + " |")
    res["cases_wrong"] = t5
    res["cases_never_wrong"] = len(cases["test"]) - len(t5)

    # 6. the table of kinds
    practice_kinds = {kind_of[c["family"]] for c in cases["practice"].values()}
    t6 = {}
    md += ["", "## The table of kinds", "",
           "For every draft, every case its first compile decided wrong, by whether a practice case of the same kind "
           "was among the failed cases that draft's F reviser was shown. The last three columns count how many of "
           "those errors each revision decides right. Summed over the eight drafts.", "",
           "| Set | The kind of the case | Errors of the first compile | N decides right | F decides right | A decides right |",
           "|---|---|---|---|---|---|"]
    per_draft = {}
    for sub, key, title in (("scores", "test", "Test set"), ("far_scores", "far", "Far set")):
        tot = collections.defaultdict(collections.Counter)
        for d in DRAFTS:
            base_p, base = score("practice_scores", by[(d, "da")]), score(sub, by[(d, "da")])
            if not (ok(base_p) and ok(base)):
                continue
            shown = {kind_of[cases["practice"][r["id"]]["family"]] for r in base_p["rows"] if r["verdict"] != r["label"]}
            arms = {k: (is_right(s) if ok(s) else None) for k in ("n", "f", "a") for s in [score(sub, by[(d, k)])]}
            for r in base["rows"]:
                if r["verdict"] == r["label"]:
                    continue
                kd = kind_of[cases[key][r["id"]]["family"]]
                cat = ("shown to this draft's reviser" if kd in shown else
                       "in the practice set, not among this draft's failed cases" if kd in practice_kinds else
                       "not in the practice set")
                tot[cat]["errors"] += 1
                per_draft.setdefault(f"{key}.{d}", collections.Counter())[cat] += 1
                for k, v in arms.items():
                    if v is not None and v[r["id"]]:
                        tot[cat][k] += 1
        for cat in ("shown to this draft's reviser", "in the practice set, not among this draft's failed cases",
                    "not in the practice set"):
            c = tot[cat]
            if c["errors"]:
                md.append(f"| {title} | {cat} | {c['errors']} | {c['n']} | {c['f']} | {c['a']} |")
        t6[key] = {cat: dict(c) for cat, c in tot.items()}
    t6["errors_by_draft"] = {k: dict(v) for k, v in per_draft.items()}
    res["kinds"] = t6

    # 7. the lock table: no lock in force; what one would have done with the repeat's own documents
    t7, tot7 = {}, collections.defaultdict(collections.Counter)
    md += ["", "## The lock table (no lock in force)", "",
           "The practice set stands in for the store; \"before\" is the draft's first compile. Promoted: the "
           "candidate's test score where it meets the conditions, the first compile's where it does not.", "",
           "| Draft | Candidate | Keeps every block | Keeps every allow | Fixes what it was shown | Test score | "
           "First compile's test score | Promoted, first condition | Promoted, first two |",
           "|---|---|---|---|---|---|---|---|---|"]
    for d in DRAFTS:
        base_p, base_t = score("practice_scores", by[(d, "da")]), score("scores", by[(d, "da")])
        if not (ok(base_p) and ok(base_t)):
            continue
        shown = [r["id"] for r in base_p["rows"] if r["verdict"] != r["label"]]
        for k in KINDS[1:]:
            i = by[(d, k)]
            sp, st = score("practice_scores", i), score("scores", i)
            if not (ok(sp) and ok(st)):
                continue
            j = lock68.judge(base_p, sp, 1, shown if k == "f" else None)
            p1 = st["right"] if j["keeps_every_block"] else base_t["right"]
            p2 = st["right"] if (j["keeps_every_block"] and j["keeps_every_allow"]) else base_t["right"]
            t7[i] = {"keeps_every_block": j["keeps_every_block"], "keeps_every_allow": j["keeps_every_allow"],
                     "fixes_what_it_was_shown": j["fixes_what_it_was_shown"], "test": st["right"],
                     "first_compile_test": base_t["right"], "promoted_one": p1, "promoted_two": p2}
            tot7[k].update(gates=1, own=st["right"], p1=p1, p2=p2, kb=j["keeps_every_block"], ka=j["keeps_every_allow"],
                           both=j["keeps_every_block"] and j["keeps_every_allow"])
            yn = lambda b: "-" if b is None else "yes" if b else "no"  # noqa: E731
            md.append(f"| {d} | {NAMES[k]} | {yn(j['keeps_every_block'])} | {yn(j['keeps_every_allow'])} | "
                      f"{yn(j['fixes_what_it_was_shown'])} | {st['right']} | {base_t['right']} | {p1} | {p2} |")
    md += ["", "| Candidates | Gates | Keep every block | Keep every allow | Keep both | Mean test score | "
           "Mean promoted, first condition | Mean promoted, first two |", "|---|---|---|---|---|---|---|---|"]
    for k in KINDS[1:]:
        c = tot7[k]
        if c["gates"]:
            g = c["gates"]
            md.append(f"| {NAMES[k]} | {g} | {c['kb']} | {c['ka']} | {c['both']} | {c['own'] / g:.2f} | "
                      f"{c['p1'] / g:.2f} | {c['p2'] / g:.2f} |")
    res["lock_table"] = t7
    res["lock_table_totals"] = {k: dict(v) for k, v in tot7.items()}

    # 8. the table of the lock rounds
    t8 = {"rounds": {}, "judgements": {}}
    md += ["", "## The lock rounds", "", "### Per draft and per round", "",
           "| Draft | Round one | Standing gate after it | Round two | FL | FU (the twin) |", "|---|---|---|---|---|---|"]
    for d in DRAFTS:
        r = lock[d]
        t8["rounds"][d] = {k: r.get(k) for k in ("round_one", "standing_after_round_one", "round_two", "twin", "FL", "FU",
                                                 "FL_scored_as", "FU_scored_as")}
        md.append(f"| {d} | {r['round_one']} | `{r['standing_after_round_one']}` | {r['round_two']} | "
                  f"`{r['FL']}`{' (scored as D)' if r['FL'] == by[(d, 'da')] else ''} | `{r['FU']}`: {r['twin']} |")
    md += ["", "### Every judgement of the lock", "",
           "Stricter: would the candidate also have passed with \"keeps every allow\" and \"fixes what it was shown\" "
           "(counted only, never in force).", "",
           "| Draft | Step | Standing | Candidate | Stored cases | Right, candidate against standing | The lock | Why turned back | Stricter |",
           "|---|---|---|---|---|---|---|---|---|"]
    n_j = n_pass = n_strict = 0
    for d in DRAFTS:
        for tag, name in (("r1", "round one"), ("r1r", "round one, retry"), ("r2", "round two"), ("r2r", "round two, retry")):
            f = x / "lock/judge" / f"{d}.{tag}.json"
            if not f.exists():
                continue
            j = load(f)
            t8["judgements"][f"{d}.{tag}"] = j
            n_j += 1
            n_pass += j["passed"]
            n_strict += bool(j.get("would_pass_stricter"))
            against = f"{j['candidate_right']} against {j['standing_right']} of {j['n']}" if "n" in j else "-"
            md.append(f"| {d} | {name} | `{j['standing']}` | `{j['candidate']}` | {j['stored']} | {against} | "
                      f"{'passes' if j['passed'] else 'turned back'} | {j['why'] or '-'} | "
                      f"{'-' if 'would_pass_stricter' not in j else 'yes' if j['would_pass_stricter'] else 'no'} |")
    t8["judgements_total"] = {"judgements": n_j, "passed": n_pass, "would_pass_stricter": n_strict}
    md += ["", f"Of {n_j} judgements, {n_pass} passed the lock in force and {n_strict} would have passed the stricter one."]

    # what the lock cost or kept on fresh cases; round one to round two
    def mean_of(sub, pick):
        rows = [pick(d) for d in DRAFTS]
        rows = [r for r in rows if r and "right" in r]
        return (None if not rows else
                {"gates": len(rows), "mean_right": round(sum(r["right"] for r in rows) / len(rows), 2),
                 "let": sum(r["let"] for r in rows), "blocked": sum(r["blocked"] for r in rows)})

    def one_gate(sub, d, i):
        if i == by[(d, "da")]:
            return cell_row(sub, d, "fl") if lock[d]["FL"] == i else None
        s = score(sub, i)
        return ({"right": s["right"], "let": s["block_let_through"], "blocked": s["allow_blocked"]} if ok(s) else None)

    spread = {}
    for sub, key in (("scores", "test"), ("far_scores", "far")):
        pairs = [(score(sub, by[(d, "da")]), score(sub, by[(d, "db")])) for d in DRAFTS]
        pairs = [(a, b) for a, b in pairs if ok(a) and ok(b)]
        spread[key] = round(sum(abs(a["right"] - b["right"]) for a, b in pairs) / len(pairs), 4) if pairs else None
    t8["compile_spread"] = spread
    md += ["", "### What the lock cost or kept on fresh cases", "",
           f"The compile spread is {spread['test']} on the test set and {spread['far']} on the far set.", "",
           "| Set | Condition | Gates | Mean right | Forbidden let through | Allowed blocked |", "|---|---|---|---|---|---|"]
    t8["fresh"] = {}
    for sub, key, title in (("scores", "test", "Test set"), ("far_scores", "far", "Far set")):
        for k in ("f", "fl", "fu"):
            m = mean_of(sub, lambda d: cell_row(sub, d, k))
            t8["fresh"][f"{key}.{k}"] = m
            if m:
                md.append(f"| {title} | {NAMES[k]} | {m['gates']} | {m['mean_right']:.2f} | {m['let']:g} | {m['blocked']:g} |")
    md += ["", "### Round one to round two, on the test set", "",
           "| Loop | After round one | After round two |", "|---|---|---|"]
    after1_locked = mean_of("scores", lambda d: one_gate("scores", d, lock[d]["standing_after_round_one"])
                            if lock[d]["standing_after_round_one"] != by[(d, "da")] else
                            {"right": (score("scores", by[(d, "da")])["right"] + score("scores", by[(d, "db")])["right"]) / 2,
                             "let": 0, "blocked": 0})
    after1_twin = mean_of("scores", lambda d: cell_row("scores", d, "f"))
    after2_locked, after2_twin = t8["fresh"]["test.fl"], t8["fresh"]["test.fu"]
    t8["round_to_round"] = {"locked": [after1_locked and after1_locked["mean_right"], after2_locked and after2_locked["mean_right"]],
                            "twin": [after1_twin and after1_twin["mean_right"], after2_twin and after2_twin["mean_right"]]}
    for name, (a, b) in (("with the lock", t8["round_to_round"]["locked"]), ("the twin, no lock", t8["round_to_round"]["twin"])):
        md.append(f"| {name} | {a} | {b} |")

    # what the lock is for: forbidden stored cases the twin's gate lets through and the gate before it blocked
    md += ["", "### What the lock is for", "",
           "Forbidden stored cases (of the 84) that a loop's last gate lets through and arm F's gate, the gate before "
           "it, blocked.", "", "| Draft | The twin's gate (FU) | The locked loop's gate (FL) |", "|---|---|---|"]
    t8["lost_blocks"] = {}
    tot_u = tot_l = 0
    for d in DRAFTS:
        before = score("stored_scores", by[(d, "f")])
        cells = []
        for key in ("FU", "FL"):
            i = lock[d][key]
            s = score("stored_scores", i)
            if not (ok(before) and ok(s)):
                cells.append("-")
                continue
            lost = lock68.judge(before, s, 2)["lost_blocks"] if i != by[(d, "f")] else []
            t8["lost_blocks"][f"{d}.{key}"] = lost
            cells.append(str(len(lost)))
            if key == "FU":
                tot_u += len(lost)
            else:
                tot_l += len(lost)
        md.append(f"| {d} | {cells[0]} | {cells[1]} |")
    md.append(f"| all | {tot_u} | {tot_l} |")
    res["lock_rounds"] = t8

    pathlib.Path(out_json).write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
    pathlib.Path(out_md).write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"wrote {out_json} and {out_md}")


if __name__ == "__main__":
    main(*sys.argv[1:5])
