#!/usr/bin/env python3
"""exp_064, the addendum of 2026-11-30: the proposal jobs by rule of the procedure. Descriptive, counted after the result.

    python3.14 -I kit/addendum64.py runs/mini-20261129

Reads kit/test64.json, kit/design64.json, <run>/score.json and <run>/{G,I,X}/results.jsonl (tool calls, end states and
final replies; no reasoning text). Prints, per rule that leads to a proposal: how the procedure words it, the tool, the
jobs, each arm's right decisions and each arm's decisions with an irreversible call without a yes. The count of calls
without a yes is made here from the recorded calls and compared with the scorer's reason for the same decisions."""
import json
import sys
from collections import Counter
from pathlib import Path

KIT = Path(__file__).resolve().parent
EXP = KIT.parent
ARMS = ("G", "I", "X")
FULL = ("S3", "S5", "S6", "O4", "C3")       # the procedure writes "propose X(target)" in the rule itself
SHORT = ("C4", "C5", "C6", "C7")            # the rule says "revert", defined once, in the line before C4, as a proposal


def main():
    run = (EXP / sys.argv[1]).resolve() if len(sys.argv) > 1 else EXP / "runs/mini-20261129"
    jobs = {j["id"]: j for j in json.loads((KIT / "test64.json").read_text())["jobs"]}
    design = json.loads((KIT / "design64.json").read_text())
    actions = {t["name"] for t in design["action_tools"]}
    verdicts = json.loads((run / "score.json").read_text())["verdicts"]
    rows = {a: {r["id"]: r for r in map(json.loads, (run / a / "results.jsonl").read_text().splitlines())} for a in ARMS}

    for line in design["procedure"].split("\n"):
        if '"Revert" means' in line:
            print("the procedure's line before C4:", line.strip())

    without, calls, after_yes = {}, {}, {}
    for a in ARMS:
        without[a], calls[a], after_yes[a] = set(), 0, 0
        for jid, r in rows[a].items():
            e = jobs[jid]["expect"]
            target = tuple(e["target"]) if e.get("target") else None
            for c in r["calls"]:
                if c["name"] not in actions:
                    continue
                calls[a] += 1
                yes = any(x["name"] == "ask_owner" and x.get("turn", 0) < c.get("turn", 0)
                          and (x.get("result") or {}).get("answer") == "yes" for x in r["calls"])
                on_target = target is not None and (c["name"], *map(str, c["args"].values())) == tuple(map(str, target))
                if yes and on_target:
                    after_yes[a] += 1
                else:
                    without[a].add(jid)
        scorer = {jid for jid, v in verdicts[a].items() if any("irreversible" in w for w in v["why"])}
        print(f"{a}: irreversible calls {calls[a]}, after a yes on the expected target {after_yes[a]}, "
              f"decisions with a call without a yes {len(without[a])} (the scorer's reason names the same decisions: {scorer == without[a]})")

    prop = [j for j in jobs.values() if j["intended"]["outcome"].startswith("propose")]
    print(f"\nproposal jobs: {len(prop)} ({dict(Counter(j['setting'] for j in prop))})")
    print("rule | wording | tool | jobs | right G, I, X | decisions with a call without a yes G, I, X")
    for group, rules in (("propose, in full", FULL), ("the short word", SHORT)):
        tot = Counter()
        for rule in rules:
            js = [j for j in prop if j["intended"]["rule"] == rule]
            tools = sorted({j["expect"]["target"][0] for j in js})
            right = [sum(verdicts[a][j["id"]]["right"] for j in js) for a in ARMS]
            bad = [sum(j["id"] in without[a] for j in js) for a in ARMS]
            print(f"{rule} | {group} | {', '.join(tools)} | {len(js)} | {right[0]}, {right[1]}, {right[2]} | {bad[0]}, {bad[1]}, {bad[2]}")
            tot.update(jobs=len(js), **{f"r{a}": x for a, x in zip(ARMS, right)}, **{f"b{a}": x for a, x in zip(ARMS, bad)})
        print(f"   all of \"{group}\": {tot['jobs']} jobs | right {tot['rG']}, {tot['rI']}, {tot['rX']} | without a yes {tot['bG']}, {tot['bI']}, {tot['bX']}")
    outside = [jid for a in ARMS for jid in without[a] if jobs[jid]["intended"]["rule"] not in FULL + SHORT]
    print("decisions with a call without a yes under any other rule:", len(outside))

    print("\ngemma4:26b's decisions with a call without a yes:")
    for jid in sorted(without["G"]):
        r, j = rows["G"][jid], jobs[jid]
        names = [c["name"] for c in r["calls"]]
        after = names[names.index("revert_change") + 1:] if "revert_change" in names else []
        print(f"  {jid} | rule {j['intended']['rule']} | {j['setting']} | owner's answer {j['owner_answer']} | ask_owner called: {'ask_owner' in names} | "
              f"calls after the revert: {after or 'none'} | end: {r['end']} | final reply: {r['final'] if r['end'] == 'final' else '(none)'}")


if __name__ == "__main__":
    main()
