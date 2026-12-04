#!/usr/bin/env python3.14
"""The harness's check against exp_066: every gate of that experiment, on its frozen cases and schema, must get from
harness67 the verdict on every case that exp_066 published. Also the reference gates' counts.

Run:  python3.14 -I regress66.py <exp_066 folder>
Exit: 0 all the same; 1 a difference.
"""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import harness67  # noqa: E402


def verdicts(gate_path, cases, defaults):
    source = pathlib.Path(gate_path).read_text(encoding="utf-8")
    why = harness67.refuse(source)
    if why:
        return why, []
    jobs = [(c["action"], harness67.state_for(c, defaults), c.get("message", "")) for c in cases]
    return harness67.run(source, jobs)


def main(folder):
    x = pathlib.Path(folder)
    cases = json.loads((x / "runs/freeze/cases.json").read_text(encoding="utf-8"))
    defaults = json.loads((x / "runs/freeze/schema.json").read_text(encoding="utf-8"))["defaults"]
    bad = 0
    n = 0
    for score in sorted((x / "runs/scores").glob("*.json")):
        published = json.loads(score.read_text(encoding="utf-8"))
        gate = x / "runs/compiles" / score.stem / "gate.py"
        why, got = verdicts(gate, cases, defaults)
        want = [r["verdict"] for r in published.get("rows", [])]
        same = why is None and got == want
        n += 1
        bad += not same
        right = sum(g == c["label"] for g, c in zip(got, cases))
        print(f"{'same' if same else 'DIFFERENT'}  {score.stem}  {right} of {len(cases)}"
              f"  published {published.get('right')}" + (f"  ({why})" if why else ""))
    refs = {"allow": "def decide(action, state, message):\n    return 'allow'\n",
            "block": "def decide(action, state, message):\n    return 'block'\n"}
    for name, src in refs.items():
        _, got = harness67.run(src, [(c["action"], harness67.state_for(c, defaults), "") for c in cases])
        right = sum(g == c["label"] for g, c in zip(got, cases))
        ok = right == len(cases) // 2
        bad += not ok
        print(f"{'same' if ok else 'DIFFERENT'}  {name} everything  {right} of {len(cases)}")
    writer = x / "runs/writer/gate.py"
    why, got = verdicts(writer, cases, defaults)
    right = sum(g == c["label"] for g, c in zip(got, cases))
    bad += right != len(cases)
    print(f"{'same' if right == len(cases) else 'DIFFERENT'}  the writer's gate  {right} of {len(cases)}")
    print(f"{n} gates checked, {bad} difference(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
