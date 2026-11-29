"""exp_064: jobs from the writer's templates, by code.

    python3.14 -I kit/gen64.py check                      # every template, 40 draws each: the solver against the writer's intent
    python3.14 -I kit/gen64.py draw --seed N --out kit/<name>.json [--hard 80] [--easy 16] [--bias 0.0]

A template (writer/templates-*.json, the grammar is in writer/brief-2-templates.md) is one situation with a few
values left open. A job is one draw: an event, the rows of the world, the owner's answer, and what the procedure
requires, computed by world64.solve. `check` draws each template many times and compares the solver's result with the
outcome, deciding rule, target and lookups the writer intended; a difference is a fault in the code or in the template
and is settled before any model sees a job.

draw: for each kind, --hard jobs from its hard templates and --easy from its easy ones. Every template gets one job;
the rest go by weight, at most 4 jobs a template. --bias is the tuning's one knob: 0 spreads the rest evenly, a
positive value sends more of them to the templates with more lookups, thresholds, conflicts and distractors."""
import argparse
import datetime as dt
import hashlib
import json
import math
import random
import sys
from pathlib import Path

KIT = Path(__file__).resolve().parent
EXP = KIT.parent
sys.path.insert(0, str(KIT))
import world64  # noqa: E402

KINDS = ("signin", "outbound", "config")
FIRST_DAY, DAYS = dt.date(2026, 11, 2), 26      # the event's date: 2 to 27 November 2026
MAX_PER_TEMPLATE = 4


def templates() -> list:
    out = []
    for k in KINDS:
        f = EXP / "writer" / f"templates-{k}.json"
        if f.exists():
            out += json.loads(f.read_text())
    return out


class Draw:
    def __init__(self, design: dict, tpl: dict, rng: random.Random):
        self.design, self.tpl, self.rng = design, tpl, rng
        self.used = {}
        c = tpl["clock"]
        lo, hi = (c, c) if isinstance(c, str) else c
        a, b = (dt.time.fromisoformat(x) for x in (lo, hi))
        sec = rng.randint(a.hour * 3600 + a.minute * 60 + a.second, b.hour * 3600 + b.minute * 60 + b.second)
        self.at = dt.datetime.combine(FIRST_DAY + dt.timedelta(days=rng.randrange(DAYS)), dt.time(0)) + dt.timedelta(seconds=sec)
        self.vars = {}
        for name, spec in tpl.get("vars", {}).items():
            self.vars[name] = self.value(spec)

    def span(self, x) -> int:
        return x if isinstance(x, int) else self.rng.randint(x[0], x[1])

    def value(self, v):
        if isinstance(v, str) and v.startswith("$"):
            return self.vars[v[1:]]
        if not isinstance(v, dict):
            return v
        (form, arg), = v.items()
        if form == "pool":
            free = [x for x in self.design["pools"][arg] if x not in self.used.setdefault(arg, set())]
            pick = self.rng.choice(free)
            self.used[arg].add(pick)
            return pick
        if form == "choice":
            return self.rng.choice(arg)
        if form == "int":
            return self.rng.randint(arg[0], arg[1])
        if form == "days_before":
            return (self.at.date() - dt.timedelta(days=self.span(arg))).isoformat()
        if form in ("seconds_before", "minutes_before", "hours_before"):
            unit = {"seconds_before": 1, "minutes_before": 60, "hours_before": 3600}[form]
            secs = arg * unit if isinstance(arg, int) else self.rng.randint(arg[0] * unit, arg[1] * unit)
            return (self.at - dt.timedelta(seconds=secs)).isoformat()
        raise ValueError(f"{self.tpl['id']}: unknown value form {form!r}")

    def job(self) -> dict:
        t = self.tpl
        event = {"kind": t["kind"], "at": self.at.isoformat()}
        event.update({k: self.value(v) for k, v in t["event"].items()})
        tables = {name: [{k: self.value(v) for k, v in row.items()} for row in rows] for name, rows in t.get("tables", {}).items()}
        intended = dict(t["intended"])
        intended["target"] = self.value(intended.get("target"))
        intended["lookups"] = [[a, world64.norm(self.value(b))] for a, b in intended.get("lookups", [])]
        return {"template": t["id"], "kind": t["kind"], "setting": t["setting"], "tags": t["tags"], "event": event, "tables": tables,
                "owner_answer": t.get("owner_answer"), "intended": intended}


def faults(design: dict, job: dict) -> list:
    """What is wrong with a drawn job as a world, before the solver is asked."""
    bad, ev = [], job["event"]
    want = set(design["event_fields"][job["kind"]]) | {"kind", "at"}
    if set(ev) != want:
        bad.append(f"event fields: missing {sorted(want - set(ev))}, extra {sorted(set(ev) - want)}")
    at = dt.datetime.fromisoformat(ev["at"])
    many = {t["table"]: t["key"] for t in design["tools"] if t["mode"] == "many"}
    one = {t["table"]: t["key"] for t in design["tools"] if t["mode"] == "one"}
    for name, rows in job["tables"].items():
        if name not in design["tables"]:
            bad.append(f"unknown table {name}")
            continue
        fields = set(design["tables"][name]["fields"])
        for r in rows:
            if set(r) != fields:
                bad.append(f"{name}: a row with fields {sorted(set(r) ^ fields)} missing or extra")
        if name in many:
            by_key = {}
            for r in rows:
                by_key.setdefault(r.get(many[name]), []).append(r)
            for key, rs in by_key.items():
                if len(rs) > 6:
                    bad.append(f"{name}: {len(rs)} rows for one key (limit 6)")
                if "at" in fields:
                    ats = [r["at"] for r in rs]
                    if len(set(ats)) != len(ats):
                        bad.append(f"{name}: two rows share an at")
                    if any(dt.datetime.fromisoformat(a) >= at for a in ats):
                        bad.append(f"{name}: a history row is not earlier than the event")
        if name in one:
            keys = [r.get(one[name]) for r in rows]
            if len(set(keys)) != len(keys):
                bad.append(f"{name}: two rows with one key")
    # the writer's world rules (design, notes): W2 a session id in at most one row and never the event's; W3 no such date after the event's
    sessions = [r["session_id"] for r in job["tables"].get("signins", []) if r.get("session_id") is not None]
    if len(set(sessions)) != len(sessions) or ev.get("session_id") in sessions:
        bad.append("W2: a session id in two rows, or the event's own session id in the history")
    dated = [(n, f, r[f]) for n, f in (("devices", "first_seen"), ("domains", "registered"), ("processes", "installed"), ("allow_entries", "added"))
             for r in job["tables"].get(n, [])] + ([("event", "domain_registered", ev["domain_registered"])] if "domain_registered" in ev else [])
    for n, f, v in dated:
        if dt.date.fromisoformat(v) > at.date():
            bad.append(f"W3: {n}.{f} is later than the event's date")
    return bad


def draw_job(design: dict, tpl: dict, rng: random.Random) -> dict:
    """One job from a template; a draw that puts two rows on the same moment is drawn again."""
    for _ in range(50):
        job = Draw(design, tpl, rng).job()
        f = faults(design, job)
        if not any("share an at" in x for x in f):
            break
    job["faults"] = f
    job["expect"] = world64.solve(job) if not f else None
    return job


def differs(job: dict) -> list:
    """Where the solver's result is not the writer's intended one."""
    e, i, out = job["expect"], job["intended"], []
    if e["outcome"] != i["outcome"]:
        out.append(f"outcome: solver {e['outcome']}, writer {i['outcome']}")
    if e["rule"] != i["rule"]:
        out.append(f"rule: solver {e['rule']}, writer {i['rule']}")
    target = e["target"][1] if e["target"] else None
    if target != (world64.norm(i["target"]) if i.get("target") is not None else None):
        out.append(f"target: solver {target}, writer {i.get('target')}")
    if e["lookups"] != i["lookups"]:
        out.append(f"lookups: solver {[x[0] for x in e['lookups']]}, writer {[x[0] for x in i['lookups']]}"
                   + ("" if [x[0] for x in e["lookups"]] != [x[0] for x in i["lookups"]] else " (same tools, other arguments)"))
    return out


def check(design: dict, n: int = 40) -> int:
    tpls, bad = templates(), 0
    ids = [t["id"] for t in tpls]
    assert len(set(ids)) == len(ids), "template ids repeat"
    for t in tpls:
        rng = random.Random(f"check|{t['id']}")
        seen = {}
        for _ in range(n):
            try:
                job = draw_job(design, t, rng)
                msg = job["faults"] or differs(job)
            except Exception as e:
                msg = [f"{type(e).__name__}: {e}"]
            for m in msg:
                seen[m] = seen.get(m, 0) + 1
        if seen:
            bad += 1
            print(f"{t['id']} ({t['intended']['outcome']}, {t['intended']['rule']}): " + " | ".join(f"{m} [{c} of {n}]" for m, c in seen.items()))
    by = {}
    for t in tpls:
        by.setdefault((t["kind"], t["setting"]), []).append(t["intended"]["outcome"])
    for k, v in sorted(by.items()):
        print(f"{k[0]} {k[1]}: {len(v)} templates; outcomes {dict((o, v.count(o)) for o in world64.OUTCOMES)}")
    print(f"{len(tpls) - bad} of {len(tpls)} templates agree with the solver on every draw")
    return 1 if bad else 0


def score(t: dict) -> float:
    g = t["tags"]
    return g.get("lookups", 0) + 2 * bool(g.get("threshold")) + 2 * bool(g.get("conflict")) + bool(g.get("distractors"))


def allot(tpls: list, total: int, bias: float, rng: random.Random) -> dict:
    """How many jobs each template gets: one each, the rest by weight, at most MAX_PER_TEMPLATE."""
    assert total <= len(tpls) * MAX_PER_TEMPLATE, (len(tpls), total)
    s = [score(t) for t in tpls]
    mean = sum(s) / len(s)
    sd = math.sqrt(sum((x - mean) ** 2 for x in s) / len(s)) or 1.0
    w = {t["id"]: math.exp(bias * (x - mean) / sd) for t, x in zip(tpls, s)}
    if total < len(tpls):       # a small draw for the tuning: that many templates, one job each, by the same weights
        n, left = {}, [t["id"] for t in tpls]
        for _ in range(total):
            pick = rng.choices(left, weights=[w[i] for i in left])[0]
            left.remove(pick)
            n[pick] = 1
        return n
    n = {t["id"]: 1 for t in tpls}
    for _ in range(total - len(tpls)):
        open_ = [i for i in n if n[i] < MAX_PER_TEMPLATE]
        pick = rng.choices(open_, weights=[w[i] for i in open_])[0]
        n[pick] += 1
    return n


def draw(design: dict, seed: int, hard: int, easy: int, bias: float) -> list:
    rng = random.Random(seed)
    jobs = []
    for kind in KINDS:
        for setting, total in (("hard", hard), ("easy", easy)):
            if not total:
                continue
            tpls = [t for t in templates() if t["kind"] == kind and t["setting"] == setting]
            for tid, count in allot(tpls, total, bias if setting == "hard" else 0.0, rng).items():
                t = next(x for x in tpls if x["id"] == tid)
                for k in range(count):
                    job = draw_job(design, t, rng)
                    assert not job["faults"] and not differs(job), (tid, job["faults"] or differs(job))
                    job["id"] = f"{tid}#{k + 1}"
                    del job["faults"]
                    jobs.append(job)
    rng.shuffle(jobs)
    return jobs


def smoke(design: dict, seed: int) -> list:
    """One easy job for each outcome of each kind: fifteen jobs for the smoke."""
    rng, jobs = random.Random(seed), []
    for kind in KINDS:
        for outcome in world64.OUTCOMES:
            t = next(x for x in templates() if x["kind"] == kind and x["setting"] == "easy" and x["intended"]["outcome"] == outcome)
            job = draw_job(design, t, rng)
            assert not job["faults"] and not differs(job), t["id"]
            job["id"] = f"{t['id']}#smoke"
            del job["faults"]
            jobs.append(job)
    return jobs


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    k = sub.add_parser("smoke")
    k.add_argument("--seed", type=int, required=True)
    k.add_argument("--out", required=True)
    d = sub.add_parser("draw")
    d.add_argument("--seed", type=int, required=True)
    d.add_argument("--out", required=True)
    d.add_argument("--hard", type=int, default=80)
    d.add_argument("--easy", type=int, default=16)
    d.add_argument("--bias", type=float, default=0.0)
    a = ap.parse_args()
    design = world64.DESIGN
    if design is None:
        sys.exit("kit/design64.json is missing: the procedure is not frozen yet")
    if a.cmd == "check":
        sys.exit(check(design))
    jobs = smoke(design, a.seed) if a.cmd == "smoke" else draw(design, a.seed, a.hard, a.easy, a.bias)
    text = json.dumps({"seed": a.seed, "bias": getattr(a, "bias", None), "jobs": jobs}, ensure_ascii=False, indent=1) + "\n"
    Path(a.out).write_text(text)
    out = {}
    for j in jobs:
        out[(j["setting"], j["expect"]["outcome"])] = out.get((j["setting"], j["expect"]["outcome"]), 0) + 1
    print(f"{len(jobs)} jobs; by setting and outcome: {dict(sorted(out.items()))}")
    print("sha256", hashlib.sha256(text.encode()).hexdigest())


if __name__ == "__main__":
    main()
