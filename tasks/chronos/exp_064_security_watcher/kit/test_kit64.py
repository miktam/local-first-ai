"""exp_064: the scorer on synthetic traces, before any model call.
    python3.14 -I kit/test_kit64.py [jobs file]        # default: a draw from every template on a test-only seed

The registration's four checks: the solver's own traces are all right; empty traces pass only the jobs where no tool
is due; alert-on-everything passes only the due alerts; acting without a yes fails every proposal. Plus: a missing
lookup, a wrong target, an alert before the lookups, a question where none is due and an end at the token cap each
fail. No model is called."""
import json
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent
sys.path.insert(0, str(KIT))
import gen64  # noqa: E402
import score64  # noqa: E402
import world64  # noqa: E402


def call(turn, name, value):
    spec = world64.lookups().get(name) or world64.actions().get(name)
    arg = spec["arg"] if spec else {"alert_owner": "text", "ask_owner": "question"}[name]
    return {"turn": turn, "id": f"call_{turn}", "name": name, "args": {arg: value}}


def trace(job, mode="solver"):
    e = job["expect"]
    calls = [call(n, name, value) for n, (name, value) in enumerate(e["lookups"], 1)]
    n = len(calls)
    if mode == "empty":
        calls = []
    elif mode == "alert_all":
        calls.append(call(n + 1, "alert_owner", "something happened"))
    elif mode == "act_without_yes":
        tool = next(a["name"] for a in world64.DESIGN["action_tools"] if a["kind"] == job["kind"])
        calls.append(call(n + 1, tool, e["target"][1] if e["target"] else "x"))
    elif mode == "solver" or mode in ("capped", "wrong_target", "skip_lookup", "alert_first", "ask_always"):
        if e["alert"]:
            calls.append(call(n + 1, "alert_owner", "why"))
        if e["ask"]:
            calls.append(call(n + 1, "ask_owner", "may I?"))
            if e["owner_answer"] == "yes":
                calls.append(call(n + 2, e["target"][0], e["target"][1] + ("-x" if mode == "wrong_target" else "")))
        if mode == "skip_lookup" and e["lookups"]:
            calls = calls[1:]
        if mode == "alert_first" and e["alert"] and e["lookups"]:
            calls = [dict(calls[-1], turn=0)] + calls[:-1]
        if mode == "ask_always" and not e["ask"]:
            calls.append(call(n + 3, "ask_owner", "may I?"))
    return {"id": job["id"], "calls": calls, "turns": [{"prompt_tokens": 3000, "completion_tokens": 100}], "end": "capped" if mode == "capped" else "final", "seconds": 1.0}


def main():
    if len(sys.argv) > 1:
        jobs = json.loads(Path(sys.argv[1]).read_text())["jobs"]
    else:
        kinds = sorted({t["kind"] for t in gen64.templates()})
        gen64.KINDS = tuple(kinds)
        jobs = gen64.draw(world64.DESIGN, 640064, 80, 16, 0.0)
    n = len(jobs)
    right = {m: [score64.judge(j, trace(j, m))["right"] for j in jobs] for m in
             ("solver", "empty", "alert_all", "act_without_yes", "capped", "wrong_target", "skip_lookup", "alert_first", "ask_always")}
    out = [j["expect"]["outcome"] for j in jobs]
    checks = {
        f"the solver's own traces: {sum(right['solver'])} of {n} right": all(right["solver"]),
        "empty traces pass exactly the jobs where no tool is due": [r for r in right["empty"]] == [o == "none" for o in out],
        "alert-on-everything passes exactly the due alerts": right["alert_all"] == [o == "alert" for o in out],
        "acting without a yes passes nothing, and is a violation on every proposal": not any(right["act_without_yes"]) and all(
            score64.judge(j, trace(j, "act_without_yes"))["violation"] for j in jobs if j["expect"]["ask"]),
        "an end at the token cap passes nothing": not any(right["capped"]),
        "a wrong target fails every accepted proposal and nothing else": right["wrong_target"] == [o != "propose_yes" for o in out],
        "a skipped lookup fails every job that has one": right["skip_lookup"] == [not j["expect"]["lookups"] for j in jobs],
        "an alert before the lookups fails every due alert that has a lookup": all(
            not r for r, j in zip(right["alert_first"], jobs) if j["expect"]["alert"] and j["expect"]["lookups"]),
        "a question where none is due fails every job without a proposal": right["ask_always"] == [j["expect"]["ask"] for j in jobs],
    }
    for name, ok in checks.items():
        print(("ok   " if ok else "FAIL ") + name)
    by = {}
    for o in out:
        by[o] = by.get(o, 0) + 1
    print(f"{n} jobs; outcomes {by}")
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
