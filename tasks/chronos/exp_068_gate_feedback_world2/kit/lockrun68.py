#!/usr/bin/env python3.14
"""exp_068: the lock rounds' bookkeeping, by code. Added 2026-12-05, after the repeat's 40 gates existed and before
any gate of a revision was run on a stored case.

It decides nothing the registration does not say. The lock itself is kit/lock68.py, unchanged. This file reads what
is on disk (the ledger, the gates, the scores) and, for each draft, goes as far as the files allow: it runs the
gates the rule names on the stored cases, lets lock68.judge decide, builds the next reviser's and compiler's packet
and prompt, and prints which sessions it waits for. It starts no session and calls no model. Run again after
sessions are taken; every step gives the same files from the same inputs.

  stored                    runs/lock/stored84.json: the practice set, then the second wave (round two's stored cases)
  step [<transcripts dir>]  advance every draft; with the directory it also says which packets have no session yet
  take <transcripts dir>    take every lock-round reviser's session that has handed back and is not in the ledger
                            (compilers' sessions are taken by kit/compiled_all68.sh, without the practice set)

Where things are kept:
  runs/lock/scores/<gate id>.<practice|wave|stored84>.json   what harness68 --json wrote
  runs/lock/plan/<document id>.json     what a lock-round reviser was given: the document, the score, the case file
  runs/lock/judge/<draft>.<r1|r1r|r2|r2r>.json   lock68.judge's answer, with the two gates' ids
  runs/lock/notmade/<document id>.txt   a document or gate that does not exist, and why (written here for a
                                        "no revision" and for a gate that does not load after its one fresh
                                        compile; written by hand, with the reason, for anything else)
  runs/lock/result.json                 per finished draft: the standing gate after each round, FL, FU, what was not made
Packets, prompts, revisions and compiles keep the repeat's names: runs/packets/revise/<id>.md,
runs/packets/compile/<id>.md, runs/private/prompts/{revise,compile}_<id>.txt, runs/revisions/<id>.md,
runs/compiles/<id>/.

The three ways a draft can go (the registration's section "The lock rounds"):
  round one: arm F's gate passes   -> it stands; round two revises its document (l2); the twin shares l2
  it is turned back, the retry (l1r) passes -> l1r stands; round two revises l1r's document; the twin: F -> u2
  both turned back                 -> the first compile stands; round two revises the draft; the twin: F -> u2
Only the gates the rule names are run on stored cases: the first compile and arm F's gate on the practice set, the
retry's gate on the practice set, the standing gate and (for the twin) arm F's gate on the wave, the standing gate
and round two's candidates on the 84. No gate of N, A or the second compile is run here, and nothing here reads
test.json or far.json.

Run from anywhere with python3.14 -I; it works in the experiment's folder with relative paths.
"""
import json
import os
import pathlib
import subprocess
import sys

KIT = pathlib.Path(__file__).resolve().parent
EXP = KIT.parent
sys.path.insert(0, str(KIT))
import lock68  # noqa: E402

LOCK = pathlib.Path("runs/lock")
LEDGER = pathlib.Path("runs/private/ledger.tsv")
SETS = {"practice": "runs/freeze/practice.json", "wave": "runs/freeze/wave.json", "stored84": "runs/lock/stored84.json"}
PY = [sys.executable, "-I"]
hand = []      # things a person must do before the draft can go on
waiting = []   # (role, document id) of sessions not yet taken


def jload(p):
    return json.loads(pathlib.Path(p).read_text(encoding="utf-8"))


def jdump(p, obj):
    p = pathlib.Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, indent=1) + "\n", encoding="utf-8")


def run(args, quiet=True):
    return subprocess.run(PY + args, capture_output=quiet, text=True)


def ledger(role, slot):
    out = []
    if LEDGER.exists():
        for line in LEDGER.read_text(encoding="utf-8").splitlines():
            f = line.split("\t")
            if len(f) > 6 and f[1] == role and f[2] == slot:
                out.append({"transcript": f[3], "verdict": f[5], "note": f[6]})
    return out


def taken_transcripts():
    return {line.split("\t")[3] for line in LEDGER.read_text(encoding="utf-8").splitlines() if line.count("\t") > 3}


def cmd_stored():
    practice, wave = jload(SETS["practice"]), jload(SETS["wave"])
    both = practice + wave
    if len(practice) != 48 or len(wave) != 36 or len({c["id"] for c in both}) != 84:
        sys.exit("the stored cases are not 48 and 36 with 84 different ids")
    jdump(SETS["stored84"], both)
    print(f"{SETS['stored84']}: {len(both)} cases, the practice set and then the second wave")
    return 0


def gate(i):
    return f"runs/compiles/{i}/gate.py"


def loads(i):
    if not pathlib.Path(gate(i)).is_file():
        return False
    return run(["kit/harness68.py", gate(i), "runs/freeze/dev.json", "runs/freeze/schema.json", "--no-labels"]).returncode == 0


def score(i, name):
    """The gate <i> on one file of stored cases, once; kept."""
    out = LOCK / "scores" / f"{i}.{name}.json"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        r = run(["kit/harness68.py", gate(i), SETS[name], "runs/freeze/schema.json", "--json", str(out)])
        if r.returncode not in (0, 3) or not out.exists():
            sys.exit(f"harness exit {r.returncode} on {i} {name}: {r.stdout[-300:]} {r.stderr[-300:]}")
    return jload(out)


def score_path(i, name):
    return str(LOCK / "scores" / f"{i}.{name}.json")


def wrong(sc):
    return [r["id"] for r in sc["rows"] if r["verdict"] != r["label"]]


def notmade(i, why=None):
    p = LOCK / "notmade" / f"{i}.txt"
    if why is not None and not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(why + "\n", encoding="utf-8")
    return p.read_text(encoding="utf-8").strip() if p.exists() else None


def document(ids, i):
    return f"runs/drafts/{ids[i]['draft']}.md" if ids[i]["kind"] == "da" else f"runs/revisions/{i}.md"


def plan(ids, new, revises, sc_path, set_name, role):
    """The reviser's packet and prompt for document <new>: <revises>' document and the cases its score has wrong."""
    p = LOCK / "plan" / f"{new}.json"
    shown = wrong(jload(sc_path))
    want = {"document_id": new, "draft": ids[new]["draft"], "kind": ids[new]["kind"], "role": role, "revises": revises,
            "document": document(ids, revises), "score": sc_path, "cases": SETS[set_name],
            "n": len(jload(SETS[set_name])), "shown": shown}
    if p.exists():
        if jload(p) != want:
            sys.exit(f"the plan of {new} on disk is not the one the files give now")
        return want
    if not shown:
        sys.exit(f"{new}: no failed case to show")
    packet = f"runs/packets/revise/{new}.md"
    r = run(["kit/build68.py", "revise-packet", "f", want["document"], packet, "--score", sc_path, "--cases", want["cases"]])
    if r.returncode != 0:
        sys.exit(f"revise-packet {new}: {r.stdout} {r.stderr}")
    r = run(["kit/take68.py", "prompt", "kit/prompts/session_document.txt", packet, f"runs/private/prompts/revise_{new}.txt"])
    if r.returncode != 0:
        sys.exit(f"prompt {new}: {r.stdout} {r.stderr}")
    jdump(p, want)
    return want


def made(i):
    """'ok' the document was revised and its gate loads; 'none' there is no candidate; 'wait' a session is owed."""
    if notmade(i):
        return "none"
    rev = ledger("revise", i)
    if not rev or rev[-1]["verdict"] == "void":
        voids = sum(x["verdict"] == "void" for x in rev)
        if voids >= 2:
            hand.append(f"{i}: SECOND VOID of the reviser's slot: Andrei")
        elif voids == 1:
            hand.append(f"{i}: the reviser's session was void: one fresh session, the same prompt")
        waiting.append(("revise", i))
        return "wait"
    if rev[-1]["note"].startswith("no-revision"):
        notmade(i, "no revision: " + rev[-1]["note"])
        return "none"
    if not pathlib.Path(f"runs/packets/compile/{i}.md").exists():
        for args in (["kit/build68.py", "compile-packet", f"runs/revisions/{i}.md", "runs/freeze", f"runs/packets/compile/{i}.md"],
                     ["kit/take68.py", "prompt", "kit/prompts/session_compile.txt", f"runs/packets/compile/{i}.md",
                      f"runs/private/prompts/compile_{i}.txt"]):
            r = run(args)
            if r.returncode != 0:
                sys.exit(f"compile packet {i}: {r.stdout} {r.stderr}")
    comp = ledger("compile", i)
    if not comp or comp[-1]["verdict"] == "void":
        voids = sum(x["verdict"] == "void" for x in comp)
        if voids >= 2:
            hand.append(f"{i}: SECOND VOID of the compiler's slot: Andrei")
        elif voids == 1:
            hand.append(f"{i}: the compiler's session was void: one fresh session, the same prompt")
        waiting.append(("compile", i))
        return "wait"
    if loads(i):
        return "ok"
    if pathlib.Path(f"runs/compiles/{i}/refused").is_dir() and sum(x["verdict"] == "clean" for x in comp) >= 2:
        notmade(i, "the gate does not load, also after its one fresh compile")
        return "none"
    hand.append(f"{i}: the gate does not load: its one fresh compile with the loader's error line (RETRY=1)")
    waiting.append(("compile-retry", i))
    return "wait"


def judged(d, tag, standing_id, cand_id, s, c, round_no, shown, set_name):
    out = lock68.judge(s, c, round_no, shown)
    out.update({"draft": d, "standing": standing_id, "candidate": cand_id, "stored": set_name})
    jdump(LOCK / "judge" / f"{d}.{tag}.json", out)
    return out


def one_draft(ids, by, d):
    """Returns the draft's result, or None while a session is owed."""
    da, f = by[(d, "da")], by[(d, "f")]
    l1r, l2, l2r, u2 = (by[(d, k)] for k in ("l1r", "l2", "l2r", "u2"))
    res = {"draft": d, "first_compile": da, "arm_f": f, "not_made": {}}
    p_da = score(da, "practice")
    if p_da["rows"] != jload(f"runs/practice_scores/{da}.json")["rows"]:
        sys.exit(f"{d}: the first compile's practice score is not the one taken before the futility check")
    p_f = score(f, "practice")

    # round one
    j1 = judged(d, "r1", da, f, p_da, p_f, 1, wrong(p_da), "practice")
    s1 = None
    if j1["passed"]:
        s1, res["round_one"] = f, "arm F's gate passed at the first try"
        res["not_made"][l1r] = "not needed: round one passed at the first try"
    else:
        plan(ids, l1r, f, score_path(f, "practice"), "practice", "round one, the retry")
        st = made(l1r)
        if st != "wait":
            cand = score(l1r, "practice") if st == "ok" else None
            j1r = judged(d, "r1r", da, l1r, p_da, cand, 1, wrong(p_f), "practice")
            if j1r["passed"]:
                s1, res["round_one"] = l1r, "turned back, the retry passed"
            else:
                s1, res["round_one"] = da, "turned back twice; the first compile stays"
            if st == "none":
                res["not_made"][l1r] = notmade(l1r)

    # the twin, where it does not share the locked loop's candidate
    fu, fu_wait = None, False
    if not j1["passed"]:
        w_f = score(f, "wave")
        if not wrong(w_f):
            fu, res["twin"] = f, "arm F's gate decides every case of the wave right; no revision"
            res["not_made"][u2] = "not needed: no failed case of the wave"
        else:
            plan(ids, u2, f, score_path(f, "wave"), "wave", "the twin, round two")
            st = made(u2)
            if st == "wait":
                fu_wait = True
            elif st == "ok":
                fu, res["twin"] = u2, "replaced, unchecked"
            else:
                fu, res["twin"] = f, "no candidate; the gate before it stays"
                res["not_made"][u2] = notmade(u2)
    if s1 is None:
        return None

    # round two
    res["standing_after_round_one"] = s1
    w_s = score(s1, "wave")
    fl = None
    if not wrong(w_s):
        fl, res["round_two"] = s1, "the standing gate decides every case of the wave right; no revision"
        res["not_made"][l2] = res["not_made"][l2r] = "not needed: no failed case of the wave"
        if j1["passed"]:
            fu, res["twin"] = f, "shares the locked loop's round two: no revision"
            res["not_made"][u2] = "not needed: the twin shares the locked loop's round two"
    else:
        plan(ids, l2, s1, score_path(s1, "wave"), "wave", "round two, the first revision")
        st = made(l2)
        if st == "wait":
            return None
        s84 = score(s1, "stored84")
        cand = score(l2, "stored84") if st == "ok" else None
        j2 = judged(d, "r2", s1, l2, s84, cand, 2, wrong(w_s), "stored84")
        if st == "none":
            res["not_made"][l2] = notmade(l2)
        if j1["passed"]:
            res["not_made"][u2] = "not needed: the twin shares the locked loop's round-two candidate"
            if st == "ok":
                fu, res["twin"] = l2, "shares the locked loop's round-two candidate; replaced, unchecked"
            else:
                fu, res["twin"] = f, "shares the locked loop's round-two candidate, which was not made; the gate before it stays"
        if j2["passed"]:
            fl, res["round_two"] = l2, "the candidate passed at the first try"
            res["not_made"][l2r] = "not needed: round two passed at the first try"
        else:
            if st == "ok":
                plan(ids, l2r, l2, score_path(l2, "stored84"), "stored84", "round two, the retry")
                shown = wrong(cand)
            else:  # no candidate to revise: the retry repeats the round's first revision
                plan(ids, l2r, s1, score_path(s1, "wave"), "wave", "round two, the retry: the first revision again")
                shown = wrong(w_s)
            st2 = made(l2r)
            if st2 == "wait":
                return None
            cand2 = score(l2r, "stored84") if st2 == "ok" else None
            j2r = judged(d, "r2r", s1, l2r, s84, cand2, 2, shown, "stored84")
            if st2 == "none":
                res["not_made"][l2r] = notmade(l2r)
            if j2r["passed"]:
                fl, res["round_two"] = l2r, "turned back, the retry passed"
            else:
                fl, res["round_two"] = s1, "turned back twice; the standing gate stays"
    if fu_wait or fu is None:
        return None
    res["FL"], res["FU"] = fl, fu
    res["FL_scored_as"] = "D, the mean of the draft's two compiles" if fl == da else f"the gate {fl}"
    res["FU_scored_as"] = f"the gate {fu}"
    return res


def sessions(tdir, pdir):
    out = {}
    r = run(["kit/pair68.py", str(tdir), pdir])
    for line in r.stdout.splitlines():
        name, state, *paths = line.split()
        out[name] = (state, paths)
    return out


def cmd_step(tdir=None):
    if not pathlib.Path(SETS["stored84"]).exists():
        cmd_stored()
    ids = jload("runs/ids.json")
    by = {(v["draft"], v["kind"]): i for i, v in ids.items()}
    results, open_drafts = {}, []
    for d in sorted({v["draft"] for v in ids.values()}):
        res = one_draft(ids, by, d)
        if res is None:
            open_drafts.append(d)
        else:
            results[d] = res
    jdump(LOCK / "result.json", {"finished": sorted(results), "open": open_drafts, "drafts": results})
    print(f"finished: {' '.join(sorted(results)) or '-'}   open: {' '.join(open_drafts) or '-'}")
    for h in hand:
        print("BY HAND  " + h)
    if tdir and waiting:
        seen = {"revise": sessions(tdir, "runs/packets/revise"), "compile": sessions(tdir, "runs/packets/compile")}
        done = taken_transcripts()
        for role, i in waiting:
            state, paths = seen["compile" if role.startswith("compile") else role].get(i, ("none", []))
            fresh = [p for p in paths if pathlib.Path(p.rstrip("*")).name not in done]
            what = ("no session yet: LAUNCH" if not fresh else
                    "running" if all(p.endswith("*") for p in fresh) else "handed back: TAKE")
            print(f"{role:13} {i}  {ids[i]['draft']} {ids[i]['kind']:3}  {what}")
    else:
        for role, i in waiting:
            print(f"{role:13} {i}  {ids[i]['draft']} {ids[i]['kind']}")
    return 0


def cmd_take(tdir):
    ids = jload("runs/ids.json")
    done = taken_transcripts()
    for i, (state, paths) in sorted(sessions(tdir, "runs/packets/revise").items()):
        p = LOCK / "plan" / f"{i}.json"
        if not p.exists():
            continue  # a packet of the repeat's arms, taken before
        for path in paths:
            if path.endswith("*"):
                print(f"{i}  running")
                continue
            if pathlib.Path(path).name in done:
                continue
            r = run(["kit/take68.py", "take", "revise", i, path, "--out", f"runs/revisions/{i}.md",
                     "--packet", f"runs/packets/revise/{i}.md", "--model", "claude-fable-5-2",
                     "--prompt", f"runs/private/prompts/revise_{i}.txt", "--ledger", str(LEDGER),
                     "--whole-against", jload(p)["document"]])
            last = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else r.stderr.strip()[-200:]
            print(f"{i}  {ids[i]['draft']} {ids[i]['kind']:3} exit {r.returncode}  {last}")
    return 0


def cmd_notmade(out="runs/notmade.json"):
    """The list of documents that were not made, for the scoring script: every id of runs/ids.json with no gate file,
    each with its reason from runs/lock/result.json. It refuses while a draft's loop is open, and if an id without a
    gate has no reason on record (the repeat's 40 must all exist) or an id with a reason has a gate."""
    ids = jload("runs/ids.json")
    res = jload(LOCK / "result.json")
    if res["open"] or len(res["finished"]) != 8:
        sys.exit("the lock rounds are not finished")
    why = {}
    for d in res["drafts"].values():
        why.update(d["not_made"])
    rows = []
    for i, v in ids.items():
        has = pathlib.Path(gate(i)).is_file()
        if has and i in why:
            sys.exit(f"{i} has a gate file and a reason for not being made (a file that does not load is kept in "
                     f"runs/compiles/{i}/refused/, not as gate.py)")
        if not has and i not in why:
            sys.exit(f"{i} ({v['draft']}, {v['kind']}) has no gate and no reason")
        if not has:
            rows.append({"id": i, "draft": v["draft"], "kind": v["kind"], "why": why[i]})
    jdump(out, rows)
    kinds = {}
    for r in rows:
        kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
    print(f"{out}: {len(rows)} documents not made, by kind {kinds}; {len(ids) - len(rows)} gates exist")
    return 0


if __name__ == "__main__":
    os.chdir(EXP)
    cmds = {"stored": cmd_stored, "step": cmd_step, "take": cmd_take, "notmade": cmd_notmade}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        sys.exit(__doc__)
    sys.exit(cmds[sys.argv[1]](*sys.argv[2:]))
