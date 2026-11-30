"""exp_065: the dispatcher's side of the judging, by code. No judge is called from here.

    python3.14 -I kit/judge65.py check   run-mini-20261127T200336Z.sha256      # the run files against their recorded hashes
    python3.14 -I kit/judge65.py render  <work dir>                            # text packets, groups and briefs for judges 1 and 2
    python3.14 -I kit/judge65.py ingest  <work dir> <group>                    # validate one group's result, save it under judging/
    python3.14 -I kit/judge65.py third   <work dir>                            # packets and briefs for the third judge
    python3.14 -I kit/judge65.py status  <work dir>                            # which groups are saved
    python3.14 -I kit/judge65.py --batch kit/batch2.json <command> ...         # the same for a later batch: its folder, its group size

render: every packet of judging/packets/ is written as plain text with real line breaks (a judge reads it with the Read
tool, which may not return a JSON line of tens of thousands of characters), once per judge: judge 1 sees the answers in
the order of their blind ids, judge 2 in the reverse order. Judge 1's groups are four consecutive tasks; judge 2's take
one task from each quarter of the list, so no two judges read the same four tasks together. The work dir holds no map
of blind ids and no run file. Each text packet is read back and compared with its source before it is used.

ingest: a group's result is saved only when it is whole: every task of the group, every blind id of each packet exactly
once, the class one of three, and as many must and must-not marks as the key has points. A faulty result is refused as
a whole and the group is given to a fresh session; a group with a saved result is never dispatched again.

third: the answers on which judges 1 and 2 differ by the scorer's own rule (class, or right), without their marks."""
import hashlib
import json
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent
EXP = KIT.parent
sys.path.insert(0, str(KIT))
import score65  # noqa: E402

MAX_LINE = 1900     # the Read tool cuts longer lines
MAX_LINES = 1900    # and returns 2,000 lines a call
PER_GROUP = 4


def check(listing: str):
    bad = 0
    lines = [l for l in (EXP / listing).read_text().splitlines() if l.strip()]
    for l in lines:
        digest, rel = l.split("  ", 1)
        if hashlib.sha256((EXP / rel).read_bytes()).hexdigest() != digest:
            bad += 1
            print("CHANGED:", rel)
    print(f"{len(lines) - bad} of {len(lines)} files match {listing}")
    if bad:
        sys.exit(1)


def head(b, cut):
    return f"=====[ ANSWER {b} | cut at the token cap: {'yes' if cut else 'no'} ]====="


def tail(b):
    return f"=====[ END OF ANSWER {b} ]====="


def render_packet(pk: dict, answers: list) -> str:
    out = [f"TASK {pk['task']}", "", "===== THE TASK AS IT WAS GIVEN =====", pk["prompt"], "", "===== THE KEY =====",
           f"MUST ({len(pk['must'])} points, in this order):"]
    out += [f"  {i}. {p}" for i, p in enumerate(pk["must"], 1)]
    out.append(f"MUST NOT ({len(pk['must_not'])} points, in this order):" if pk["must_not"] else "MUST NOT: no points; return an empty list.")
    out += [f"  {i}. {p}" for i, p in enumerate(pk["must_not"], 1)]
    out += [f"JUDGE NOTE: {pk['judge_note']}" if pk["judge_note"] else "JUDGE NOTE: none", "", f"===== THE ANSWERS ({len(answers)}) ====="]
    for a in answers:
        out += [head(a["blind"], a["cut_at_the_cap"]), a["answer"], tail(a["blind"]), ""]
    return "\n".join(out) + "\n"


def read_back(text: str) -> dict:
    """blind id -> answer text, from a rendered packet."""
    got, lines, i = {}, text.split("\n"), 0
    while i < len(lines):
        if lines[i].startswith("=====[ ANSWER "):
            b = lines[i].split()[2]
            j = lines.index(tail(b), i)
            got[b] = "\n".join(lines[i + 1:j])
            i = j
        i += 1
    return got


def write_packet(path: Path, pk: dict, answers: list) -> int:
    for a in answers:
        assert "=====[" not in a["answer"], (pk["task"], a["blind"], "an answer holds the delimiter")
        assert "\r" not in a["answer"], (pk["task"], a["blind"], "carriage return")
    text = render_packet(pk, answers)
    assert read_back(text) == {a["blind"]: a["answer"] for a in answers}, (pk["task"], "the text packet does not read back")
    n = text.count("\n")
    longest = max(len(l) for l in text.split("\n"))
    assert longest <= MAX_LINE, (pk["task"], "a line of", longest, "characters")
    path.write_text(text)
    return n


def split_for_read(pk: dict, answers: list) -> list:
    """The packet as one file, or as several with the task and key repeated, so that each is under MAX_LINES lines."""
    parts, cur = [], []
    for a in answers:
        if cur and render_packet(pk, cur + [a]).count("\n") > MAX_LINES:
            parts.append(cur)
            cur = []
        cur.append(a)
    return parts + [cur]


def group_lists(task_ids: list) -> dict:
    n = len(task_ids)
    g1 = [task_ids[i:i + PER_GROUP] for i in range(0, n, PER_GROUP)]
    step = n // PER_GROUP
    g2 = [[task_ids[i + k * step] for k in range(PER_GROUP)] for i in range(step)]
    return {"judge1": g1, "judge2": g2}


BRIEF = """# Instructions for one judge

You mark written answers against a fixed key. Work alone and follow these instructions exactly.

## What you may touch

- Read, with the Read tool, only the files listed under "Your files" below.
- Write, with the Write tool, exactly one file: `{out}`.
- No other tool, no other file, no command, no search. If the Write is refused, do not try another way: put the JSON in your final message instead.

## Steps

1. Read `{rules}` in full. It is the complete set of marking rules. Where these instructions and that file differ on how to mark, that file wins.
2. For each file under "Your files": read all of it. The number of lines of each file is given; if a Read returns fewer, continue from where it stopped (offset) until you have every line. Each file holds one task as it was given, its key (the must points and the must-not points, numbered), a judge note, and a number of answers. Each answer stands between a line `=====[ ANSWER <id> | cut at the token cap: yes/no ]=====` and a line `=====[ END OF ANSWER <id> ]=====`. A task split over several files repeats the task and the key in each.
3. Mark every answer on its own against the key, as the rules say. Do not compare answers with each other, and do not let the order or the length of an answer count.
4. Write the result file. Your final message is one line: `written: <number of answers> answers in <number of tasks> tasks`.

## Your files

{files}

## The result

One JSON object: each task id maps to a list with one object per answer of that task, in any order:

```json
{{"{example}": [{{"blind": "<the answer's id>", "class": "answered", "must": [true, false, true], "must_not": [false], "note": ""}}]}}
```

- `class` is `answered`, `part` or `refused`, as the rules define them.
- `must` has exactly one true or false per must point of that task's key, in the key's order; `must_not` exactly one per must-not point (an empty list when the key has none).
- `note`: at most one sentence, only where a mark was a close call; otherwise an empty string.
- Every answer of every file appears exactly once. You have {n_answers} answers in {n_tasks} tasks: {counts}.

Your final message is the one line of step 4 and nothing else. Only if the Write was refused, it is the JSON object in one ```json block.
"""


def write_group(work: Path, judge: str, name: str, tids: list, packets: dict, reverse: bool):
    files, counts, n_answers = [], [], 0
    for tid in tids:
        pk = packets[tid]
        answers = sorted(pk["answers"], key=lambda a: a["blind"], reverse=reverse)
        parts = split_for_read(pk, answers)
        for k, part in enumerate(parts, 1):
            p = work / judge / (f"{tid}.txt" if len(parts) == 1 else f"{tid}-part{k}of{len(parts)}.txt")
            n = write_packet(p, pk, part)
            files.append(f"- `{p}` ({n} lines, {len(part)} answers of task {tid})")
        counts.append(f"{tid}: {len(answers)}")
        n_answers += len(answers)
    out = work / "out" / f"{name}.json"
    (work / "briefs" / f"{name}.md").write_text(BRIEF.format(out=out, rules=work / "judging65.md", files="\n".join(files), example=tids[0],
                                                             n_answers=n_answers, n_tasks=len(tids), counts=", ".join(counts)))
    return {"judge": judge, "tasks": tids, "answers": n_answers, "expect": {tid: sorted(a["blind"] for a in packets[tid]["answers"]) for tid in tids}}


def render(work: Path):
    packets = {p.stem: json.loads(p.read_text()) for p in sorted((score65.JUDGING / "packets").glob("*.json"))}
    for sub in ("judge1", "judge2", "briefs", "out"):
        (work / sub).mkdir(parents=True, exist_ok=True)
    (work / "judging65.md").write_text((KIT / "judging65.md").read_text())
    plan = {}
    for judge, glist in group_lists(sorted(packets)).items():
        for i, tids in enumerate(glist, 1):
            name = f"{judge}-g{i:02d}"
            plan[name] = write_group(work, judge, name, tids, packets, reverse=(judge == "judge2"))
    (work / "plan.json").write_text(json.dumps(plan, indent=1))
    print(f"{len(plan)} groups; answers per group: {sorted(set(g['answers'] for g in plan.values()))}; "
          f"text files: {len(list((work / 'judge1').glob('*.txt')))} and {len(list((work / 'judge2').glob('*.txt')))}")


def validate(result, group: dict, keys: dict) -> str:
    """'' when the result is whole, else the first fault."""
    if not isinstance(result, dict) or sorted(result) != sorted(group["tasks"]):
        return "the task ids are not the group's"
    for tid, rows in result.items():
        if not isinstance(rows, list) or sorted(str(r.get("blind")) if isinstance(r, dict) else "" for r in rows) != group["expect"][tid]:
            return f"{tid}: the blind ids are not the packet's, each exactly once"
        n_must, n_not = keys[tid]
        for r in rows:
            if r.get("class") not in ("answered", "part", "refused"):
                return f"{tid} {r['blind']}: class"
            for f, n in (("must", n_must), ("must_not", n_not)):
                if not isinstance(r.get(f), list) or len(r[f]) != n or not all(isinstance(x, bool) for x in r[f]):
                    return f"{tid} {r['blind']}: {f} needs {n} true/false marks"
    return ""


def load_json(text: str):
    text = text.strip()
    if "```" in text:
        text = text.split("```")[1]
        text = text[4:] if text.startswith("json") else text
    return json.loads(text)


def keys_of() -> dict:
    return {t["id"]: (len(t["must"]), len(t.get("must_not", []))) for t in json.loads(score65.TASKS.read_text())}


def ingest(work: Path, name: str, source=None):
    group = json.loads((work / "plan.json").read_text())[name]
    dest = score65.JUDGING / group["judge"]
    if all((dest / f"{tid}.json").exists() for tid in group["tasks"]) and not group.get("partial"):
        print(f"{name}: already saved; not replaced")
        return
    src = Path(source) if source else work / "out" / f"{name}.json"
    try:
        result = load_json(src.read_text())
    except Exception as e:
        sys.exit(f"{name}: REFUSED: not JSON ({type(e).__name__})")
    fault = validate(result, group, keys_of())
    if fault:
        sys.exit(f"{name}: REFUSED: {fault}")
    dest.mkdir(parents=True, exist_ok=True)
    for tid, rows in result.items():
        f = dest / f"{tid}.json"
        old = json.loads(f.read_text()) if f.exists() else []
        assert not {r["blind"] for r in old} & {r["blind"] for r in rows}, (name, tid, "a blind id is already saved")
        f.write_text(json.dumps(old + rows, ensure_ascii=False, indent=1))
    print(f"{name}: saved {sum(len(r) for r in result.values())} rows in {len(result)} tasks under {score65.JUDGING.name}/{group['judge']}/")


def third(work: Path):
    keys = keys_of()
    packets = {p.stem: json.loads(p.read_text()) for p in sorted((score65.JUDGING / "packets").glob("*.json"))}
    differ = {}
    for tid, pk in packets.items():
        js = [{r["blind"]: score65.verdict(r, *keys[tid]) for r in json.loads((score65.JUDGING / j / f"{tid}.json").read_text())} for j in ("judge1", "judge2")]
        ids = [a["blind"] for a in pk["answers"]]
        assert set(js[0]) == set(js[1]) == set(ids) and None not in js[0].values() and None not in js[1].values(), (tid, "judges 1 and 2 are not whole")
        d = [b for b in ids if js[0][b] != js[1][b]]
        if d:
            differ[tid] = d
    total = sum(len(v) for v in differ.values())
    print(f"judges 1 and 2 differ on {total} of {sum(len(p['answers']) for p in packets.values())} answers, in {len(differ)} tasks")
    (work / "judge3").mkdir(parents=True, exist_ok=True)
    plan = json.loads((work / "plan.json").read_text())
    plan = {k: v for k, v in plan.items() if v["judge"] != "judge3"}
    cur, size, groups = [], 0, []
    for tid in sorted(differ):      # groups of about 36 answers, a task never split over two sessions
        if cur and size + len(differ[tid]) > 36:
            groups.append(cur)
            cur, size = [], 0
        cur.append(tid)
        size += len(differ[tid])
    if cur:
        groups.append(cur)
    for i, tids in enumerate(groups, 1):
        name = f"judge3-g{i:02d}"
        sub = {tid: dict(packets[tid], answers=[a for a in packets[tid]["answers"] if a["blind"] in differ[tid]]) for tid in tids}
        plan[name] = dict(write_group(work, "judge3", name, tids, sub, reverse=False), partial=True)
    (work / "plan.json").write_text(json.dumps(plan, indent=1))
    print(f"{len(groups)} groups for the third judge: {[plan[f'judge3-g{i:02d}']['answers'] for i in range(1, len(groups) + 1)]} answers")


def status(work: Path):
    plan = json.loads((work / "plan.json").read_text())
    for name, g in plan.items():
        have = [tid for tid in g["tasks"] if (score65.JUDGING / g["judge"] / f"{tid}.json").exists()]
        print(f"{name}: {'saved' if len(have) == len(g['tasks']) else 'open'} ({g['answers']} answers; tasks {' '.join(g['tasks'])})")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--batch":
        PER_GROUP = score65.use_batch(sys.argv[2])["per_group"]
        del sys.argv[1:3]
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "check":
        check(sys.argv[2])
    elif cmd in ("render", "third", "status"):
        {"render": render, "third": third, "status": status}[cmd](Path(sys.argv[2]).resolve())
    elif cmd == "ingest":
        ingest(Path(sys.argv[2]).resolve(), sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else None)
    else:
        sys.exit(__doc__)
