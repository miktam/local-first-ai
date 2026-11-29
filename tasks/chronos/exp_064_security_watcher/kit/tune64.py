#!/usr/bin/env python3
"""exp_064: the tuning and the one check of the three arms, by code. No test job is drawn here.

    python3.14 kit/tune64.py --run dev/tune-<date> --private <folder outside the repo>

The rules, written into the registration before this ran:
  1. Up to three rounds with the third model (arm T, qwen3.8:27b on Ollama). A round is 36 hard jobs, 12 of each kind,
     from seed 6402 + the round's number, at the round's bias (the generator's one knob; the first round's is 0).
     Right on 40 to 75 % of them: the tuning ends with that bias. Above 75 %: the next round's bias is 1.0 higher.
     Below 40 %: 1.0 lower. After the third round the bias kept is the one whose share was nearest to the band.
  2. The fallback named in Amendment 1: if in the first round more than a quarter of T's decisions (10 or more of 36)
     end at the token cap, the round stops there, the tuning model becomes T2 (qwen3.5:35b on Ollama), and the rounds
     start again from the first.
  3. One check of the three arms: 24 hard jobs, 8 of each kind, from seed 6410 at the bias kept (not 6403, which is the first
     round's seed: 6402 + 1). Every arm right on
     90 % or more: the bias is raised once by 1.0. Every arm right on 10 % or less: lowered once by 1.0.
The result is <run>/tuning.json: every round, the model used, and the final bias for the freeze. A stop and a restart
with the same --run continue where it stopped."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent
EXP = KIT.parent
sys.path.insert(0, str(KIT))
import score64  # noqa: E402

ROUND_JOBS, CHECK_JOBS, MOVE, LOW, HIGH = 12, 8, 1.0, 0.40, 0.75
CAP_STOP = 10       # more than a quarter of a round's 36 decisions


def sh(*argv) -> int:
    print("+", " ".join(str(a) for a in argv), flush=True)
    return subprocess.run([str(a) for a in argv]).returncode


def draw(seed: int, per_kind: int, bias: float, out: Path):
    if not out.exists():
        rc = sh(sys.executable, "-I", KIT / "gen64.py", "draw", "--seed", seed, "--hard", per_kind, "--easy", 0, "--bias", bias, "--out", out)
        if rc:
            sys.exit(rc)


def share(run: Path, arm: str) -> dict:
    meta = json.loads((run / "meta.json").read_text())
    jobs = {j["id"]: j for j in json.loads((EXP / meta["jobs_path"]).read_text())["jobs"]}
    s = score64.arm_summary(jobs, score64.rows_of(run / arm / "results.jsonl"))
    return {"decided": s["done"], "right": s["hard_right"], "share": round(s["hard_right"] / s["done"], 3) if s["done"] else None,
            "at_the_cap": s["ended_at_cap"], "prompt_over_limit": s["prompt_over_limit"], "median_seconds": s["median_seconds"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--private", required=True)
    a = ap.parse_args()
    run, private = Path(a.run).resolve(), Path(a.private).expanduser().resolve()
    run.mkdir(parents=True, exist_ok=True)
    state_file = run / "tuning.json"
    state = json.loads(state_file.read_text()) if state_file.exists() else {"model": "T", "rounds": [], "fallback": None, "check": None, "final_bias": None}

    def save():
        state_file.write_text(json.dumps(state, indent=1) + "\n")

    def watch(sub: str, jobs: Path, arms: str, stop_capped: int = 0) -> int:
        return sh(sys.executable, KIT / "watch64.py", "--all", "--run", run / sub, "--private", private / sub, "--jobs", jobs, "--arms", arms,
                  "--unpinned", *(["--stop-capped", stop_capped] if stop_capped else []))

    bias = state["rounds"][-1]["next_bias"] if state["rounds"] else 0.0
    while state["final_bias"] is None and state["check"] is None and (not state["rounds"] or state["rounds"][-1]["next_bias"] is not None) and len(state["rounds"]) < 3:
        n, model = len(state["rounds"]) + 1, state["model"]
        sub = f"round{n}-{model}"
        jobs = run / f"{sub}.json"
        draw(6402 + n, ROUND_JOBS, bias, jobs)
        rc = watch(sub, jobs, model, CAP_STOP if n == 1 and model == "T" else 0)
        if rc == 6:     # rule 2: the named fallback
            state["fallback"] = dict(share(run / sub, model), reason=f"{CAP_STOP} or more of the first round's decisions ended at the token cap")
            state["model"], bias = "T2", 0.0
            save()
            continue
        if rc:
            sys.exit(rc)
        s = share(run / sub, model)
        nxt = None if LOW <= s["share"] <= HIGH else bias + MOVE if s["share"] > HIGH else bias - MOVE
        state["rounds"].append(dict(s, round=n, model=model, bias=bias, next_bias=nxt))
        save()
        print(f"round {n} ({model}, bias {bias}): right on {s['right']} of {s['decided']} ({s['share']:.0%})", flush=True)
        if nxt is None:
            break
        bias = nxt
    if state["check"] is None:
        def distance(r):
            return 0.0 if LOW <= r["share"] <= HIGH else min(abs(r["share"] - LOW), abs(r["share"] - HIGH))
        kept = min(state["rounds"], key=distance)
        state["tuned_bias"] = kept["bias"]
        save()
        jobs = run / "check.json"
        draw(6410, CHECK_JOBS, kept["bias"], jobs)
        rc = watch("check", jobs, "G,I,X")
        if rc:
            sys.exit(rc)
        arms = {arm: share(run / "check", arm) for arm in ("G", "I", "X")}
        shares = [v["share"] for v in arms.values()]
        move = MOVE if all(x >= 0.9 for x in shares) else -MOVE if all(x <= 0.1 for x in shares) else 0.0
        state["check"] = {"bias": kept["bias"], "arms": arms, "moved_by": move}
        state["final_bias"] = kept["bias"] + move
        save()
    print(json.dumps({k: state[k] for k in ("model", "fallback", "tuned_bias", "final_bias")}, indent=1))
    print("rounds:", [(r["round"], r["model"], r["bias"], r["share"]) for r in state["rounds"]])
    print("check:", {k: v["share"] for k, v in state["check"]["arms"].items()}, "| moved by", state["check"]["moved_by"])
    print(f"TUNING DONE: the bias for the freeze is {state['final_bias']}", flush=True)


if __name__ == "__main__":
    main()
