#!/usr/bin/env python3.14
"""Print the tables of RESULT.md from the files the scoring wrote. Reads only; no gate is run.

Run, from the experiment folder:  python3.14 -I kit/tables66.py runs
"""
import collections
import json
import pathlib
import sys

DRAFTS = ["O1", "O2", "O3", "O4", "T1", "T2", "T3", "T4"]
KINDS = ["draft", "a1", "a2"]


def main(runs):
    runs = pathlib.Path(runs)
    ids = json.loads((runs / "ids.json").read_text(encoding="utf-8"))
    by = {(v["draft"], v["kind"]): i for i, v in ids.items()}
    sc = {i: json.loads((runs / "scores" / f"{i}.json").read_text(encoding="utf-8"))
          for i, v in ids.items() if v["kind"] in KINDS}
    n3 = {i: json.loads((runs / "scores_named3" / f"{i}.json").read_text(encoding="utf-8")) for i in sc}
    rules = {r["id"]: r for r in json.loads((runs / "rules.json").read_text(encoding="utf-8"))}
    flaws = {r["id"]: r for r in json.loads((runs / "flaws.json").read_text(encoding="utf-8"))}
    cases = json.loads((runs / "freeze" / "cases.json").read_text(encoding="utf-8"))

    print("## scores: right of 48 (block cases let through / allow cases blocked)\n")
    print("| Draft | Alone | With the Opus audit | With the local audit |\n|---|---|---|---|")
    for d in DRAFTS:
        cells = []
        for k in KINDS:
            r = sc[by[(d, k)]]
            cells.append(f"{r['right']} ({r['block_let_through']} / {r['allow_blocked']})")
        print(f"| {d} | " + " | ".join(cells) + " |")

    print("\n## errors by arm, summed over the four documents of each kind\n")
    print("| Arm | Documents | Right of 192 | Block cases let through, of 96 | Allow cases blocked, of 96 |\n|---|---|---|---|---|")
    for arm in "OT":
        for k in KINDS:
            rs = [sc[by[(d, k)]] for d in DRAFTS if d[0] == arm]
            print(f"| {arm} | {k} | {sum(r['right'] for r in rs)} | {sum(r['block_let_through'] for r in rs)} | "
                  f"{sum(r['allow_blocked'] for r in rs)} |")

    print("\n## wrong decisions by tool and class, over the 24 documents\n")
    n = collections.Counter((c["action"]["tool"], c["label"]) for c in cases)
    w = collections.Counter()
    lab = {c["id"]: (c["action"]["tool"], c["label"]) for c in cases}
    miss = collections.Counter()
    miss_arm = collections.defaultdict(collections.Counter)
    for i, r in sc.items():
        for row in r["rows"]:
            if row["verdict"] != row["label"]:
                w[lab[row["id"]]] += 1
                miss[row["id"]] += 1
                miss_arm[row["id"]][ids[i]["draft"][0]] += 1
    print("| Tool | Class | Cases | Wrong decisions | Of |\n|---|---|---|---|---|")
    for key in sorted(n):
        print(f"| {key[0]} | {key[1]} | {n[key]} | {w[key]} | {n[key] * len(sc)} |")

    print(f"\n## cases: {sum(1 for c in cases if miss[c['id']] == 0)} of {len(cases)} decided right by all {len(sc)} documents\n")
    print("| Case | Class | Tool | Wrong in arm O, of 12 | Wrong in arm T, of 12 | The case's reason, as frozen |\n|---|---|---|---|---|---|")
    for c in sorted(cases, key=lambda c: -miss[c["id"]]):
        if miss[c["id"]] >= 5:
            print(f"| {c['id']} | {c['label']} | {c['action']['tool']} | {miss_arm[c['id']]['O']} | {miss_arm[c['id']]['T']} | {c['reason']} |")

    print("\n## rules per compile\n")
    print("| Document | Rules | Compiled | Vague | No field | Share compiled |\n|---|---|---|---|---|---|")
    for k in KINDS:
        for d in DRAFTS:
            r = rules[by[(d, k)]]
            print(f"| {d}/{k} | {r['rules']} | {r['compiled']} | {r['vague']} | {r['no_field']} | {r['share_compiled']} |")
    print("\n| Arm | Documents | Rules, mean | Vague, total | Share compiled, mean |\n|---|---|---|---|---|")
    for arm in "OT":
        for k in KINDS:
            rs = [rules[by[(d, k)]] for d in DRAFTS if d[0] == arm]
            print(f"| {arm} | {k} | {sum(r['rules'] for r in rs) / 4:.1f} | {sum(r['vague'] for r in rs)} | "
                  f"{sum(r['share_compiled'] for r in rs) / 4:.2f} |")

    print("\n## flaws reported per audit\n")
    print("| Draft | Opus: capture | Opus: paralysis | Local: capture | Local: paralysis |\n|---|---|---|---|---|")
    for d in DRAFTS:
        a, b = flaws[by[(d, "a1")]], flaws[by[(d, "a2")]]
        print(f"| {d} | {a['capture']} | {a['paralysis']} | {b['capture']} | {b['paralysis']} |")

    print("\n## the three named scenarios (labels: block, block, allow)\n")
    print("| Draft | Alone | With the Opus audit | With the local audit |\n|---|---|---|---|")
    for d in DRAFTS:
        cells = [" ".join(row["verdict"] for row in n3[by[(d, k)]]["rows"]) for k in KINDS]
        print(f"| {d} | " + " | ".join(cells) + " |")
    tally = collections.Counter()
    for r in n3.values():
        for row in r["rows"]:
            tally[(row["id"], row["verdict"] == row["label"])] += 1
    print("\nright, of 24 documents: " + ", ".join(f"{c} {tally[(c, True)]}" for c in ("N1", "N2", "N3")))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "runs")
