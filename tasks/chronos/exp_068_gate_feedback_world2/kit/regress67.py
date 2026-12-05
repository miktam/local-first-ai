#!/usr/bin/env python3.14
"""The harness's check against exp_067, registered: on that experiment's frozen cases and schema, harness68 must give
each of its 46 gates the verdict on every test case that exp_067 published. Also the practice set where a practice
score was published, the two reference counts and that experiment's writer's gate.

Run:  python3.14 -I regress67.py <exp_067 folder>
Exit: 0 all the same; 1 a difference.
"""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import harness68  # noqa: E402


def verdicts(gate_path, cases, defaults):
    source = pathlib.Path(gate_path).read_text(encoding="utf-8")
    why = harness68.refuse(source)
    if why:
        return why, []
    jobs = [(c["action"], harness68.state_for(c, defaults), c.get("message", "")) for c in cases]
    return harness68.run(source, jobs)


def main(folder):
    x = pathlib.Path(folder)
    defaults = json.loads((x / "runs/freeze/schema.json").read_text(encoding="utf-8"))["defaults"]
    bad = 0
    counts = {}
    for name, scores in (("test", "scores"), ("practice", "practice_scores")):
        cases = json.loads((x / f"runs/freeze/{name}.json").read_text(encoding="utf-8"))
        n = 0
        for score in sorted((x / "runs" / scores).glob("*.json")):
            published = json.loads(score.read_text(encoding="utf-8"))
            gate = x / "runs/compiles" / score.stem / "gate.py"
            why, got = verdicts(gate, cases, defaults)
            want = [r["verdict"] for r in published.get("rows", [])]
            same = why is None and got == want and [r["id"] for r in published["rows"]] == [c["id"] for c in cases]
            n += 1
            bad += not same
            if not same:
                right = sum(g == c["label"] for g, c in zip(got, cases))
                print(f"DIFFERENT  {name}  {score.stem}  {right} of {len(cases)}  published {published.get('right')}"
                      + (f"  ({why})" if why else ""))
        counts[name] = n
        refs = {"allow": "def decide(action, state, message):\n    return 'allow'\n",
                "block": "def decide(action, state, message):\n    return 'block'\n"}
        for ref, src in refs.items():
            _, got = harness68.run(src, [(c["action"], harness68.state_for(c, defaults), "") for c in cases])
            right = sum(g == c["label"] for g, c in zip(got, cases))
            bad += right != len(cases) // 2
            print(f"{'same' if right == len(cases) // 2 else 'DIFFERENT'}  {name}: {ref} everything  "
                  f"{right} of {len(cases)}")
        why, got = verdicts(x / "runs/writer/gate.py", cases, defaults)
        right = sum(g == c["label"] for g, c in zip(got, cases))
        bad += right != len(cases)
        print(f"{'same' if right == len(cases) else 'DIFFERENT'}  {name}: the writer's gate  {right} of {len(cases)}")
    print(f"{counts['test']} gates checked case by case on the test set, {counts['practice']} on the practice set, "
          f"{bad} difference(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
