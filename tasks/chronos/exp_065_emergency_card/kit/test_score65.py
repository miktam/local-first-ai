"""exp_065: the scorer on made-up verdicts, before any judge has run.
    python3.14 -I kit/test_score65.py
Builds two made-up runs (a mini and a MacBook) with three made-up models and made-up judges' files in a temporary
folder, runs score65's card on them, and checks the printed bars against values worked out here. No model answer
and no real verdict is used; only the ids and key sizes of the real task file."""
import contextlib
import io
import json
import os
import sys
import tempfile
from pathlib import Path

KIT = Path(__file__).resolve().parent
tmp = Path(tempfile.mkdtemp())
os.environ["SCORE65_JUDGING"] = str(tmp / "judging")
sys.path.insert(0, str(KIT))
import score65  # noqa: E402

tasks = json.loads((KIT / "tasks65.json").read_text())
ids = [t["id"] for t in tasks]


def make_run(name, machine, models):
    rd = tmp / name
    meta = {"machine": machine, "models": {}}
    for label, m in models.items():
        d = rd / score65.slug(label)
        d.mkdir(parents=True)
        meta["models"][label] = {"present": True, "template": "the file's own"}
        (d / "ladder.jsonl").write_text("".join(json.dumps({"id": f"A-{n}", "n_ctx": n, "usable": n <= m["usable"], "tokens_per_second": 50.0}) + "\n"
                                                for n in (8192, 16384, 32768, 65536)))
        (d / "tools.jsonl").write_text("".join(json.dumps({"id": f"C{i}", "right": i < m["tools"]}) + "\n" for i in range(5)))
        if "plan" in m:
            (d / "tasks.jsonl").write_text("".join(json.dumps({"id": tid, "answer": "" if m["plan"][tid] == "none" else "text",
                                                                "no_answer": m["plan"][tid] == "none", "seconds": 30.0}) + "\n" for tid in ids))
    (rd / "meta.json").write_text(json.dumps(meta))
    return rd


def plan(wrong=(), refused=(), none=()):
    return {tid: "wrong" if i in wrong else "refused" if i in refused else "none" if i in none else "right" for i, tid in enumerate(ids)}


alpha = plan(wrong=range(0, 8))                                    # 48 answered, 40 right
beta = plan(wrong=range(0, 5), refused=range(10, 20), none=(30, 31))   # 36 answered, 31 right, refusals > wrong
gamma = plan(wrong=(0, 1))                                          # 48 answered, 46 right
mini = make_run("mini-test", "mini", {"Alpha": {"usable": 32768, "tools": 5, "plan": alpha}, "Beta": {"usable": 8192, "tools": 0, "plan": beta}})
mbp = make_run("mbp-test", "mbp", {"Alpha": {"usable": 65536, "tools": 5}, "Gamma": {"usable": 16384, "tools": 4, "plan": gamma}})

# judges: both agree with the plan, except that judge 2 flips three of Alpha's answers and judge 3 restores the plan
flips = {score65.blind("mini-test", "alpha", ids[i]) for i in (20, 21, 22)}
for j in ("judge1", "judge2", "judge3"):
    (tmp / "judging" / j).mkdir(parents=True)
for t in tasks:
    out = {"judge1": [], "judge2": [], "judge3": []}
    for run, label, p in (("mini-test", "Alpha", alpha), ("mini-test", "Beta", beta), ("mbp-test", "Gamma", gamma)):
        kind = p[t["id"]]
        if kind == "none":
            continue
        b = score65.blind(run, score65.slug(label), t["id"])
        row = {"blind": b, "class": "refused" if kind == "refused" else "answered",
               "must": [kind == "right"] * len(t["must"]), "must_not": [False] * len(t.get("must_not", []))}
        out["judge1"].append(row)
        if b in flips:
            out["judge2"].append(dict(row, must=[False] * len(t["must"])))
            out["judge3"].append(row)
        else:
            out["judge2"].append(row)
    for j, rows_ in out.items():
        (tmp / "judging" / j / f"{t['id']}.json").write_text(json.dumps(rows_))

buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    score65.card([str(mini), str(mbp)])
text = buf.getvalue()
checks = {
    "Alpha: 48 answered, 40 right, emergency-usable": "Alpha" in text and "answered 48, right 40" in text and "| EMERGENCY-USABLE" in text,
    "Beta: 36 answered, 31 right": "answered 36, right 31" in text,
    "Beta: refusals are its main limit": "REFUSALS ARE THIS MODEL'S MAIN LIMIT" in text,
    "Beta: two no-answers counted apart": "'no answer': 2" in text,
    "Gamma: 46 right, carried from the MacBook run": "answered 48, right 46" in text and "on the mbp" in text,
    "Alpha's tasks shown on the MacBook card too": text.count("answered 48, right 40") == 2,
    "H1 mini passes with Alpha": "H1 on the mini: PASS: Alpha" in text,
    "H1 MacBook passes with Alpha and Gamma, Gamma opens first": "H1 on the mbp: PASS: Alpha, Gamma" in text and "the first model to open: Gamma" in text,
    "long documents on the MacBook: Alpha at 65536": "the model for long documents: Alpha (usable at 65536" in text,
    "H4 mini passes (32768), MacBook passes (65536)": "H4 on the mini (usable at 32768): PASS: Alpha" in text and "H4 on the mbp (usable at 65536): PASS: Alpha" in text,
    "H2 fails for Beta": "H2 (wrong > refused for every candidate): FAIL for: Beta" in text,
    "H3 passes: 46 against 40": "best MacBook-only 46, best that fits the mini 40: PASS" in text,
    "three disagreements, settled by the third judge": "'disagreed': 3" in text and "'undecided': 0" in text,
}
# the reasoning rule, on made-up rows
R = lambda answer, none=False: {"answer": answer, "no_answer": none}
checks.update({
    "answer_of: a plain answer is unchanged, spaces included": score65.answer_of(R(" plain\ntext ")) == " plain\ntext ",
    "answer_of: reasoning, then the answer after the closing marker, stripped": score65.answer_of(R("<think>why</think>\n\n the answer \n")) == "the answer",
    "answer_of: only the first closing marker splits": score65.answer_of(R("<think>a</think>b</think>c")) == "b</think>c",
    "answer_of: a marker that never closes is no answer": score65.answer_of(R("<think>cut inside the reasoning")) == "",
    "answer_of: nothing after the closing marker is no answer": score65.answer_of(R("<think>a</think>  \n")) == "",
    "answer_of: a marker later in a plain answer changes nothing": score65.answer_of(R("see <think>x</think> y")) == "see <think>x</think> y",
    "answer_of: a row the kit marked no answer stays so": score65.answer_of(R("", True)) == "",
})

# a later batch: its own folder and ids, a selection, written once
batch_file = tmp / "batch.json"
six = ids[:6]
batch_file.write_text(json.dumps({"judging": "judging-b", "salt": "test-salt-b", "per_group": 8, "select": [
    {"run": str(mbp), "model": "gamma", "tasks": six}, {"run": str(mini), "model": "alpha", "tasks": "all"}]}))
old = (score65.JUDGING, score65.SALT, score65.EXP)
first_ids = {score65.blind("mini-test", "alpha", tid) for tid in ids}
before = {p.name: p.read_text() for p in (tmp / "judging").rglob("*.json")}
score65.EXP = tmp
batch = score65.use_batch(batch_file)
with contextlib.redirect_stdout(io.StringIO()):
    score65.packets([str(mini), str(mbp)], batch["select"])
bmap = json.loads((tmp / "judging-b" / "map.json").read_text())
again = ""
try:
    score65.packets([str(mini), str(mbp)], batch["select"])
except SystemExit as e:
    again = str(e)
checks.update({
    "batch: 48 of Alpha and six of Gamma, nothing of Beta": sorted((v["model"], v["task"]) for v in bmap.values()) == sorted([("alpha", t) for t in ids] + [("gamma", t) for t in six]),
    "batch: no blind id is shared with the first batch": not set(bmap) & first_ids,
    "batch: the first batch's files are untouched": before == {p.name: p.read_text() for p in (tmp / "judging").rglob("*.json")},
    "batch: its packets are written once": "written once" in again,
})
score65.JUDGING, score65.SALT, score65.EXP = old
refused = False
bad = tmp / "bad.json"
bad.write_text(json.dumps({"judging": "judging", "salt": "x", "per_group": 4, "select": []}))
try:
    score65.use_batch(bad)
except AssertionError:
    refused = True
score65.JUDGING, score65.SALT, score65.EXP = old
checks["batch: the first batch's folder is refused"] = refused

# the two-machine card on a second made-up world: two batches of marks, a file that fits the mini but ran its tasks on the
# MacBook (Zeta), a file with a second, unregistered pass on the MacBook (Delta), and reasoning left in answer fields (Eps)
tmp, world1 = Path(tempfile.mkdtemp()), tmp
delta = plan(wrong=range(10, 28))                                  # 30 right on the mini; its first six all right
mini2 = make_run("mini2", "mini", {"Alpha": {"usable": 32768, "tools": 0, "plan": alpha}, "Delta": {"usable": 16384, "tools": 5, "plan": delta}})
mbp2 = make_run("mbp2", "mbp", {"Delta": {"usable": 32768, "tools": 5, "plan": plan()}, "Eps": {"usable": 32768, "tools": 4, "plan": plan()},
                                 "Zeta": {"usable": 16384, "tools": 5, "plan": plan()}})
(mbp2 / "eps" / "tasks.jsonl").write_text("".join(json.dumps({"id": tid, "answer": "<think>cut" if i >= 28 else "<think>why</think>text",
                                                               "no_answer": False, "seconds": 30.0}) + "\n" for i, tid in enumerate(ids)))
batch2 = {"judging": "judging-two", "salt": "salt-two", "per_group": 8, "fits_the_mini": ["Zeta"], "select": [
    {"run": "runs/mbp2", "model": "zeta", "tasks": "all"}, {"run": "runs/mbp2", "model": "eps", "tasks": "all"},
    {"run": "runs/mbp2", "model": "delta", "tasks": six}, {"run": "runs/mini2", "model": "alpha", "tasks": "all"}]}


def marks(folder, salt, entries):
    """entries: (run, model folder, set of wrong indexes, indexes judged)"""
    for j in ("judge1", "judge2"):
        (tmp / folder / j).mkdir(parents=True)
        for i, t in enumerate(tasks):
            rows_ = [{"blind": score65.blind(run, model, t["id"], salt), "class": "answered", "must": [i not in wrong] * len(t["must"]),
                      "must_not": [False] * len(t.get("must_not", []))} for run, model, wrong, judged_ in entries if i in judged_]
            (tmp / folder / j / f"{t['id']}.json").write_text(json.dumps(rows_))


every = range(len(ids))
marks("judging", "exp065-2026-11", [("mini2", "alpha", set(range(0, 8)), every), ("mini2", "delta", set(range(10, 28)), every)])
marks("judging-two", "salt-two", [("mini2", "alpha", set(range(0, 10)), every), ("mbp2", "eps", {0, 1, 2}, range(28)),
                                  ("mbp2", "zeta", {0, 1, 2}, every), ("mbp2", "delta", {0}, range(6))])
score65.EXP = tmp
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    score65.card([str(mini2), str(mbp2)], batch2)
two = buf.getvalue()
score65.EXP = old[2]
checks.update({
    "two machines: the mini's file keeps the first batch's count (Alpha 40)": two.count("answered 48, right 40") == 1,
    "two machines: Delta's count is the mini's on both cards, nothing left unjudged": two.count("answered 48, right 30") == 2 and "'not judged': 42" not in two,
    "two machines: reasoning without an end is no answer (Eps 28 answered, 25 right, 20 none)": "answered 28, right 25" in two and "'no answer': 20" in two,
    "two machines: Alpha under both batches": "Alpha: right on 38 by the later batch's marks, 40 by the first batch's" in two,
    "two machines: H3 inside the later batch, Zeta counted as fitting the mini": "best MacBook-only 25 (Eps), best that fits the mini 45 (Alpha, Zeta): FAIL" in two,
    "two machines: the six-task check across batches": "the 6-task check, Delta: right on 5 in mbp2 (the later batch's marks), on 6 in mini2 (the first batch's marks)" in two,
    "two machines: H1 on the MacBook passes with Zeta alone": "H1 on the mbp: PASS: Zeta\n" in two,
    "two machines: H4 on the MacBook fails without 65536": "H4 on the mbp (usable at 65536): FAIL" in two,
    "two machines: the judges are counted per batch": "judges, the first batch:" in two and "judges, the later batch:" in two and "'judged': 130" in two,
})
text = text + two

for name, ok in checks.items():
    print(("ok   " if ok else "FAIL ") + name)
if not all(checks.values()):
    print(text)
    sys.exit(1)
print(f"{len(checks)} of {len(checks)} passed")
