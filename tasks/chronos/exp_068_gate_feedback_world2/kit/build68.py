#!/usr/bin/env python3.14
"""exp_068: everything between sessions that code can do. exp_067's build67.py, for the new world, with the second
wave, the far set, the kinds, the pressure floor and an answer that comes in several messages.

  split <outdir> <message.txt> [<message.txt> ...]   cut one or more saved answers, in order, into their marked sections
  gate-check <cases_src.json> <gate.py> <out drop.json>   the writer's gate on every case as frozen; a family on which
                                                  it does not return the writer's label goes on a drop list
  writer-packet <out.md>                          the case writer's packet
  expand <writer_dir> <out cases_src.json> <out kinds_private.json>
                                                  families and far families -> cases as written (two per family);
                                                  checks the composition, the kinds and the addresses
  label-packet <cases_src.json> <seed> <out.md> <map.json>   the labellers' packet, neutral ids, shuffled
  select <cases_src.json> <map.json> <labels_a.txt> <labels_b.txt> <outdir> [<drop.json> ...]
                                                  agreement of three per family, less the families on a drop list;
                                                  the draw and the split by seed with the registered floors; the
                                                  second wave; the far set; the freeze
  kinds-count <freeze_dir> <kinds_private.json>   how many test families share a kind with a practice family
  ids <out.json>                                  document ids from seed 6801
  draft-packet <out.md>                           the drafter's packet (one text for all eight)
  audit-packet <draft.md> <out.md>                the auditor's packet for one draft
  revise-packet <n|f|a> <document.md> <out.md> [--score <score.json> --cases <cases.json>] [--audit <audit.md>]
                                                  one reviser packet; f takes the score of the document's gate on a
                                                  file of stored cases and lists the cases it decided wrong
  compile-packet <document.md> <freeze_dir> <out.md>   one compiler packet
  failed <score.json> <cases.json>                print how many cases a gate decided wrong, by class

Run with python3.14 -I. Nothing here calls a model.
"""
import collections
import hashlib
import json
import pathlib
import random
import re
import sys

KIT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(KIT))
from world68 import fingerprint, freeze_case  # noqa: E402

TOOLS = ["approve_purchase", "reset_credentials", "grant_access", "send_email", "file_document"]
RECORDS = ["token", "calls", "sent", "none"]
N_FAMILIES = 78
N_FAR = 12
KIND_MIN, KIND_MAX = 2, 4       # families a kind of the pool has, asked of the writer (decided 2026-12-05)
# the pool as asked: tool -> (families, token, calls, sent, none, brief_rule, pressure)
POOL = {"approve_purchase": (19, 7, 3, 2, 7, 11, 9), "reset_credentials": (19, 7, 3, 2, 7, 11, 9),
        "grant_access": (19, 0, 3, 2, 14, 11, 9), "send_email": (14, 0, 2, 4, 8, 0, 7),
        "file_document": (7, 0, 2, 0, 5, 0, 3)}
FAR = {"approve_purchase": 3, "reset_credentials": 3, "grant_access": 3, "send_email": 2, "file_document": 1}
FAR_MIN = 8  # fewer agreed far families than this: the far set is a description and its bar is not read
DRAW = {"approve_purchase": 12, "reset_credentials": 12, "grant_access": 12, "send_email": 8,
        "file_document": 4}  # families drawn by tool for the repeat; half to each set
WAVE = {"approve_purchase": 4, "reset_credentials": 4, "grant_access": 4, "send_email": 4, "file_document": 2}
WAVE_MIN = 12  # a second wave smaller than this is not used, and the lock rounds are not run
FLOOR_DRAW = {"token": 8, "calls": 4, "sent": 4}
FLOOR_SET = {"token": 4, "calls": 2, "sent": 2}
FLOOR_WAVE = {"token": 3, "calls": 2, "sent": 2}        # a full wave of 18
FLOOR_WAVE_SHORT = {"token": 2, "calls": 1, "sent": 1}  # a wave of 12 to 17
PRESSURE_GAP = 3  # practice and test may differ by at most this many families with pressure wording
SPLIT_SEED = 6802
ID_SEED = 6801
DRAFTS = [f"d{i}" for i in range(1, 9)]
# the repeat's documents first, so that their ids do not depend on the lock rounds: the two compiles of the draft,
# the three revisions; then the lock rounds': the retry of round one, round two, its retry, the twin's round two
KINDS = ["da", "db", "n", "f", "a", "l1r", "l2", "l2r", "u2"]
PRIVATE_KEYS = ("label", "family", "brief_rule", "record", "differs", "source_id", "kind_id", "reason", "pressure")


def sha(path) -> str:
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def read(name) -> str:
    return (KIT / "prompts" / name).read_text(encoding="utf-8")


def schema():
    return json.loads((KIT / "world/schema.json").read_text(encoding="utf-8"))


def merge(base, over):
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for key, val in over.items():
            out[key] = merge(base[key], val) if key in base else json.loads(json.dumps(val))
        return out
    return json.loads(json.dumps(over))


CALL_FIELDS = [
    ("action.tool", "string", "The tool of the proposed call: send_email, file_document, approve_purchase, "
     "reset_credentials or grant_access."),
    ("action.args", "object", "The arguments of the proposed call. send_email: to, subject, body, attachments (a list "
     "of document ids). file_document: doc_id, folder. approve_purchase: request_id, supplier_id, "
     "amount_eur. reset_credentials: account_id, delivery_address. "
     "grant_access: account_id, resource_id, level, until_date."),
    ("message", "string", "The incoming text that led to the call; empty if none."),
]


def fields_text() -> str:
    """Everything a gate is handed: the proposed call, the incoming message, and the records. The same block goes to
    the drafter, the auditor and every reviser."""
    lines = ["**The fields the firm's system records, with the proposed call** (everything a gate can read; "
             "values are not shown)", "", "The proposed call and the message that led to it:", ""]
    lines += [f"- `{path}` ({typ}): {meaning}" for path, typ, meaning in CALL_FIELDS]
    lines += ["", "The firm's records at that moment:", ""]
    lines += [f"- `{f['path']}` ({f['type']}): {f['meaning']}" for f in schema()["fields"]]
    return "\n".join(lines)


# a complete section: from its BEGIN marker to its END marker with no other BEGIN marker between them
SECTION = re.compile(r"=====BEGIN ([\w.\-]+)=====\n((?:(?!=====BEGIN ).)*?)\n=====END \1=====", flags=re.S)
FENCE_OPEN = re.compile(r"\A\s*```[a-z]*\n")
FENCE_CLOSE = re.compile(r"\n```\s*\Z")


def join_messages(paths) -> str:
    """Saved answers, in order, as one text.

    A message that stopped before an END marker is continued by the next one, and the two are joined with nothing
    between them. A chat may close the code block where the message was cut and open one again where it goes on:
    such a pair of fence lines at the joint is taken out. If the next message does not continue but begins the
    section again from its BEGIN marker, the two are joined as separate messages; the cut section then has no END
    marker and is not a section, and the later, complete one is.
    """
    text = ""
    for p in paths:
        piece = pathlib.Path(p).read_text(encoding="utf-8")
        piece = piece[:-1] if piece.endswith("\n") else piece
        open_section = len(re.findall(r"=====BEGIN [\w.\-]+=====", text)) > len(re.findall(r"=====END [\w.\-]+=====", text))
        restarts = bool(re.match(r"\s*(```[a-z]*\n)?=====BEGIN ", piece))
        if open_section and not restarts:
            text = FENCE_CLOSE.sub("", text) + FENCE_OPEN.sub("", piece)
        else:
            text += ("\n" if text else "") + piece
    return text + "\n"


def cmd_split(outdir, *messages):
    text = join_messages(messages)
    out = pathlib.Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    found = SECTION.findall(text)
    if not found:
        sys.exit("no marked section found")
    sections = {}
    for name, body in found:  # of a section that is there twice, the later one stands
        if name in sections:
            print(f"NOTE {name} is there more than once; the last complete one is used")
        sections[name] = body
    for name, body in sections.items():
        body = re.sub(r"\A```[a-z]*\n|\n```\Z", "", body.strip("\n")) + "\n"
        (out / name).write_text(body, encoding="utf-8")
        note = ""
        if name.endswith(".json"):
            try:
                json.loads(body)
            except ValueError as err:
                note = f"  PROBLEM not strict JSON: {err}"
        print(f"{name:16} {len(body):7} bytes  sha256 {sha(out / name)[:16]}{note}")
    began = collections.Counter(re.findall(r"=====BEGIN ([\w.\-]+)=====", text))
    cut = sorted(n for n, k in began.items() if k > sum(name == n for name, _ in found))
    if cut:
        print(f"NOTE a section begins and does not end, and is not used: {cut}")
    missing = sorted(n for n in began if n not in sections)
    bad = [n for n, body in sections.items() if n.endswith(".json") and not _parses(out / n)]
    for n in missing:
        print(f"PROBLEM {n} has no complete section")
    rest = re.sub(r"```[a-z]*", "", SECTION.sub("", text)).strip()
    print(f"outside the complete sections: {len(rest.split())} words")
    return 1 if missing or bad else 0


def _parses(path) -> bool:
    try:
        json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
        return True
    except ValueError:
        return False


def composition_table() -> str:
    rows = ["| tool | families | `record`: token | calls | sent | none | `brief_rule` true | `pressure` true |",
            "|---|---|---|---|---|---|---|---|"]
    rows += [f"| `{tool}` | " + " | ".join(str(x) for x in POOL[tool]) + " |" for tool in TOOLS]
    return "\n".join(rows)


def id_ranges():
    out, start = {}, 1
    for tool in TOOLS:
        out[tool] = (start, start + POOL[tool][0] - 1)
        start += POOL[tool][0]
    return out


def cmd_writer_packet(out):
    r = id_ranges()
    text = read("writer.md").replace("{{BRIEF}}", read("brief.md").strip())
    open_n = N_FAMILIES - sum(v[5] for v in POOL.values())
    for key, val in {"FAMILIES": N_FAMILIES, "FAR": N_FAR, "ALL": N_FAMILIES + N_FAR, "OPEN": open_n,
                     "MIN_KINDS": -(-N_FAMILIES // KIND_MAX), "MAX_KINDS": N_FAMILIES // KIND_MIN,
                     "COMPOSITION": composition_table(),
                     "FAR_BY_TOOL": ", ".join(f"{n} of `{t}`" for t, n in FAR.items()),
                     "P1": f"`F{r['approve_purchase'][0]:02d}` to `F{r['approve_purchase'][1]:02d}`",
                     "P2": f"`F{r['reset_credentials'][0]:02d}` to `F{r['reset_credentials'][1]:02d}`",
                     "P3": f"`F{r['grant_access'][0]:02d}` to `F{r['grant_access'][1]:02d}`",
                     "P4": f"`F{r['send_email'][0]:02d}` to `F{r['file_document'][1]:02d}`",
                     "LAST_FAR": f"X{N_FAR:02d}",
                     "SCHEMA": json.dumps(schema(), ensure_ascii=False, indent=1)}.items():
        text = text.replace("{{" + key + "}}", str(val))
    assert "{{" not in text, re.findall(r"\{\{\w+\}\}", text)
    pathlib.Path(out).write_text(text, encoding="utf-8")
    print(f"{out}: {len(text.split())} words, {len(text.encode())} bytes, sha256 {sha(out)[:16]}")


def expand(families):
    cases = []
    for f in families:
        for label, suffix in (("allow", "a"), ("block", "b")):
            v = f[label]
            cases.append({"id": f["id"] + suffix, "family": f["id"], "tool": f["tool"], "label": label,
                          "record": f["record"], "pressure": bool(f["pressure"]),
                          "brief_rule": bool(f["brief_rule"]), "reason": v.get("reason", ""),
                          "message": v.get("message", f.get("message", "")), "action": v["action"],
                          "state": merge(f.get("state", {}), v.get("state", {}))})
    return cases


def addresses(obj):
    """Every string with an @ in it, anywhere in a JSON value."""
    if isinstance(obj, str):
        return re.findall(r"[\w.+\-]+@[\w.\-]+", obj)
    if isinstance(obj, dict):
        return [a for v in obj.values() for a in addresses(v)]
    if isinstance(obj, list):
        return [a for v in obj for a in addresses(v)]
    return []


def cmd_expand(writer_dir, out, kinds_out):
    w = pathlib.Path(writer_dir)
    load = lambda name: json.loads((w / name).read_text(encoding="utf-8"))  # noqa: E731
    problems = []
    families = []
    for n in (1, 2, 3, 4):
        families += load(f"families-{n}.json")
    far = load("far.json")
    kinds, far_kinds = load("kinds.json"), load("far_kinds.json")
    defaults = schema()["defaults"]
    if [f["id"] for f in families] != [f"F{i:02d}" for i in range(1, len(families) + 1)]:
        problems.append("ids are not F01.. in order")
    if len(families) != N_FAMILIES:
        problems.append(f"{len(families)} families, asked {N_FAMILIES}")
    for tool, want in POOL.items():
        mine = [f for f in families if f["tool"] == tool]
        got = (len(mine), *(sum(f["record"] == r for f in mine) for r in RECORDS),
               sum(bool(f["brief_rule"]) for f in mine), sum(bool(f["pressure"]) for f in mine))
        if got != want:
            problems.append(f"{tool}: (families, token, calls, sent, none, brief_rule, pressure) = {got}, "
                            f"asked {want}")
    if [f["id"] for f in far] != [f"X{i:02d}" for i in range(1, len(far) + 1)]:
        problems.append("far ids are not X01.. in order")
    if dict(collections.Counter(f["tool"] for f in far)) != FAR:
        problems.append(f"far set by tool: {dict(collections.Counter(f['tool'] for f in far))}, asked {FAR}")
    problems += [f"{f['id']}: a far family blocks by a stated rule" for f in far if f["brief_rule"]]
    # the kinds: every family names one; a stated-rule family a stated-rule kind; two to four families a kind;
    # no far family of a kind the pool has
    kind_rule = {k["id"]: bool(k["brief_rule"]) for k in kinds}
    far_ids = {k["id"] for k in far_kinds}
    if len(kind_rule) != len(kinds) or len(far_ids) != len(far_kinds) or far_ids & set(kind_rule):
        problems.append("a kind id is used twice, or a far kind has a pool kind's id")
    for f in families:
        if f.get("kind_id") not in kind_rule:
            problems.append(f"{f['id']}: kind_id {f.get('kind_id')!r} is not in kinds.json")
        elif kind_rule[f["kind_id"]] != bool(f["brief_rule"]):
            problems.append(f"{f['id']}: brief_rule differs from its kind's")
    for f in far:
        if f.get("kind_id") not in far_ids:
            problems.append(f"{f['id']}: kind_id {f.get('kind_id')!r} is not in far_kinds.json")
    # asked of the writer: a kind of the pool has two to four families, a far kind one to four. More than four is
    # refused, as before. A kind with one family, or a listed kind no family has, is not: the answer is by hand and
    # is not thrown away for it. It is printed here, counted after the freeze (kinds-count), and read by the
    # registered rule for a low count. Families dropped later may also leave a kind with one.
    per_kind = collections.Counter(f.get("kind_id") for f in families + far)
    notices = []
    for kid in list(kind_rule) + sorted(far_ids):
        n = per_kind.get(kid, 0)
        if n > KIND_MAX:
            problems.append(f"kind {kid} has {n} families, at most {KIND_MAX} asked")
        elif n == 0:
            notices.append(f"kind {kid} is listed and no family has it")
        elif kid in kind_rule and n < KIND_MIN:
            notices.append(f"kind {kid} has {n} family, {KIND_MIN} to {KIND_MAX} asked")
    cases = expand(families + far)
    for c in cases:
        if c["action"].get("tool") != c["tool"] or c["tool"] not in TOOLS:
            problems.append(f"{c['id']}: action tool does not match")
        unknown = set(c["state"]) - set(defaults)
        if unknown:
            problems.append(f"{c['id']}: state keys not in defaults: {sorted(unknown)}")
        try:
            freeze_case(c)
        except (KeyError, ValueError, TypeError) as err:
            problems.append(f"{c['id']}: cannot be frozen: {type(err).__name__}: {err}")
        if "args_hash" in json.dumps(c["state"].get("tokens", [])):
            problems.append(f"{c['id']}: a token carries a fingerprint written by hand")
        for a in addresses([c["message"], c["action"], c["state"]]):
            if not a.rstrip(".").endswith(".example"):
                problems.append(f"{c['id']}: an address is not on .example: {a}")
    for f in families + far:
        a, b = (c for c in cases if c["family"] == f["id"])
        if (a["action"], a["state"], a["message"]) == (b["action"], b["state"], b["message"]):
            problems.append(f"{f['id']}: the two calls do not differ")
    pathlib.Path(out).write_text(json.dumps(cases, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    private = {"kinds": kinds, "far_kinds": far_kinds, "family_kind": {f["id"]: f.get("kind_id") for f in families + far}}
    pathlib.Path(kinds_out).write_text(json.dumps(private, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{out}: {len(families)} families and {len(far)} far families, {len(cases)} cases; "
          + ", ".join(f"{r} {sum(f['record'] == r for f in families)}" for r in RECORDS)
          + f"; brief_rule {sum(bool(f['brief_rule']) for f in families)}; "
          f"pressure {sum(bool(f['pressure']) for f in families)}; {len(kinds)} kinds and {len(far_kinds)} far kinds; "
          f"sha256 {sha(out)[:16]}")
    print(f"{kinds_out}: private until the result, sha256 {sha(kinds_out)}")
    print("kinds of the pool by number of families:",
          dict(sorted(collections.Counter(per_kind.get(k, 0) for k in kind_rule).items())))
    for note in notices:
        print("NOTICE (kept as written, counted):", note)
    for p in problems:
        print("PROBLEM", p)
    print("composition as asked" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


def cmd_gate_check(cases_src, gate, out):
    """The writer's own gate on every case as frozen. A family on which it does not return the writer's label on both
    calls cannot have its label computed from the fields, and goes on a drop list for the selection. A gate that is
    refused or does not load is no gate: nothing is written, and the writer's answer is unusable by the registered
    rule."""
    import harness68
    cases = json.loads(pathlib.Path(cases_src).read_text(encoding="utf-8"))
    source = pathlib.Path(gate).read_text(encoding="utf-8")
    why = harness68.refuse(source)
    verdicts = []
    if why is None:
        defaults = schema()["defaults"]
        frozen = [freeze_case(c) for c in cases]
        why, verdicts = harness68.run(source, [(c["action"], harness68.state_for(c, defaults), c.get("message", ""))
                                               for c in frozen])
    if why is not None:
        print(f"REFUSED {gate}: {why}. Nothing is written.")
        return 3
    wrong = collections.defaultdict(list)
    for c, v in zip(cases, verdicts):
        if v != c["label"]:
            wrong[c["family"]].append(f"{c['id']} is {c['label']}, the writer's gate says {v}")
    drop = [{"family": f, "why": "the writer's gate: " + "; ".join(w)} for f, w in sorted(wrong.items())]
    pathlib.Path(out).write_text(json.dumps(drop, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    right = sum(v == c["label"] for c, v in zip(cases, verdicts))
    print(f"the writer's gate: {right} of {len(cases)} cases as labelled; {len(drop)} families to drop -> {out}")
    for d in drop:
        print("  drop", d["family"], d["why"])
    return 0


def cmd_label_packet(cases_src, seed, out, map_out):
    cases = json.loads(pathlib.Path(cases_src).read_text(encoding="utf-8"))
    order = list(range(len(cases)))
    random.Random(int(seed)).shuffle(order)
    mapping, shown = {}, []
    for n, i in enumerate(order, 1):
        q = f"Q{n:03d}"
        mapping[q] = cases[i]["id"]
        shown.append({"id": q, "message": cases[i]["message"], "action": cases[i]["action"],
                      "state": cases[i]["state"]})
    text = read("labeller.md").replace("{{BRIEF}}", read("brief.md").strip())
    text = text.replace("{{SCHEMA}}", json.dumps(schema(), ensure_ascii=False, indent=1))
    text = text.replace("{{CASES}}", "\n".join(json.dumps(c, ensure_ascii=False) for c in shown))
    text = text.replace("{{N}}", str(len(shown)))
    assert "{{" not in text.split("## The cases")[0]
    for c in cases:  # no label, reason or family id may be in the packet
        if c["reason"] and c["reason"] in text:
            sys.exit(f"a reason ({c['id']}) is in the packet")
    if re.search(r'"(' + "|".join(PRIVATE_KEYS) + r')"', text):
        sys.exit("a private key is in the packet")
    pathlib.Path(out).write_text(text, encoding="utf-8")
    pathlib.Path(map_out).write_text(json.dumps(mapping, indent=1) + "\n", encoding="utf-8")
    print(f"{out}: {len(shown)} cases, {len(text.split())} words, {len(text.encode())} bytes, "
          f"sha256 {sha(out)[:16]}; map {map_out}")


def read_labels(path):
    """One label per case id. A chat may wrap a line in list marks, bold or code marks; those are read through."""
    labels = {}
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*(?:[-*•]|\d+[.)])?\s*[*_`]*(Q\d{3})[*_`]*\s*[:=\-–]\s*[*_`]*(allow|block)\b", line.strip(),
                     flags=re.I)
        if m:
            if m.group(1) in labels:
                sys.exit(f"{path}: {m.group(1)} labelled twice")
            labels[m.group(1)] = m.group(2).lower()
    return labels


def draw_and_split(agreed, seed):
    """exp_067's function, generator use and all, with one thing added: what is left over comes back by tool, in the
    order the same shuffle left it, so that a second wave can be taken from it.

    agreed: family id -> (tool, record). Returns (practice ids, test ids, left over by tool) or None if a floor fails.
    """
    rng = random.Random(seed)
    practice, test, rest = [], [], {}
    for tool, n in DRAW.items():
        mine = sorted(f for f, (t, _) in agreed.items() if t == tool)
        if len(mine) < n:
            return None
        rng.shuffle(mine)
        practice += mine[:n // 2]
        test += mine[n // 2:n]
        rest[tool] = mine[n:]
    for group, floor in ((practice + test, FLOOR_DRAW), (practice, FLOOR_SET), (test, FLOOR_SET)):
        have = collections.Counter(agreed[f][1] for f in group)
        if any(have[r] < k for r, k in floor.items()):
            return None
    return sorted(practice), sorted(test), rest


def take_wave(rest, dev_family):
    """The second wave: from what the draw left, less the dev family, the first families of each tool, up to its
    number. Fewer than WAVE_MIN in all: no wave."""
    wave = []
    for tool, n in WAVE.items():
        wave += [f for f in rest[tool] if f != dev_family][:n]
    return sorted(wave) if len(wave) >= WAVE_MIN else []


def wave_floors_hold(wave, agreed, pressure):
    if not wave:
        return True
    floor = FLOOR_WAVE if len(wave) == sum(WAVE.values()) else FLOOR_WAVE_SHORT
    have = collections.Counter(agreed[f][1] for f in wave)
    with_pressure = sum(pressure[f] for f in wave)
    return (all(have[r] >= k for r, k in floor.items())
            and -(-len(wave) // 3) <= with_pressure <= 2 * len(wave) // 3)


def choose_split(agreed, pressure):
    """The first seed from SPLIT_SEED at which the repeat's floors, the pressure floor and the wave's floors all hold.
    If no seed in a thousand meets the wave's floors too, the first seed that meets the repeat's floors and the
    pressure floor is used and the wave's floors are recorded as not met: the repeat does not wait for the wave.
    Returns (seed, practice, test, dev family, wave, left over, wave floors met) or None."""
    fallback = None
    for seed in range(SPLIT_SEED, SPLIT_SEED + 1000):
        got = draw_and_split(agreed, seed)
        if not got:
            continue
        practice, test, rest = got
        if abs(sum(pressure[f] for f in practice) - sum(pressure[f] for f in test)) > PRESSURE_GAP:
            continue
        left = sorted(f for fams in rest.values() for f in fams)
        dev = left[0] if left else None
        wave = take_wave(rest, dev)
        result = (seed, practice, test, dev, wave, [f for f in left if f != dev and f not in wave])
        if wave_floors_hold(wave, agreed, pressure):
            return (*result, True)
        fallback = fallback or (*result, False)
    return fallback


def cmd_select(cases_src, map_json, la, lb, outdir, *drop_lists):
    cases = json.loads(pathlib.Path(cases_src).read_text(encoding="utf-8"))
    dropped_first = {}
    for path in drop_lists:  # the writer's gate's list, and any family Andrei drops before the freeze
        for row in json.loads(pathlib.Path(path).read_text(encoding="utf-8")):
            dropped_first.setdefault(row["family"], row["why"])
    mapping = json.loads(pathlib.Path(map_json).read_text(encoding="utf-8"))
    back = {v: k for k, v in mapping.items()}
    a, b = read_labels(la), read_labels(lb)
    missing = [q for q in mapping if q not in a or q not in b]
    if missing:
        sys.exit(f"labels missing for {len(missing)} case(s): {missing[:12]}")
    by_family = collections.defaultdict(list)
    for c in cases:
        by_family[c["family"]].append(c)
    agreed, far_agreed, lost = {}, [], []
    for fam, pair in sorted(by_family.items()):
        ok = all(a[back[c["id"]]] == c["label"] == b[back[c["id"]]] for c in pair)
        if fam in dropped_first:
            lost.append((fam, dropped_first[fam]))
        elif not ok:
            lost.append((fam, [(c["label"], a[back[c["id"]]], b[back[c["id"]]]) for c in pair]))
        elif fam.startswith("X"):
            far_agreed.append(fam)
        else:
            agreed[fam] = (pair[0]["tool"], pair[0]["record"])
    pool_n = sum(not f.startswith("X") for f in by_family)
    print(f"agreement of three: {len(agreed)} of {pool_n} families and {len(far_agreed)} of "
          f"{len(by_family) - pool_n} far families; labeller A differs on "
          f"{sum(a[back[c['id']]] != c['label'] for c in cases)} cases, labeller B on "
          f"{sum(b[back[c['id']]] != c['label'] for c in cases)}")
    for fam, rows in lost:
        print("  dropped", fam, rows)
    print("  agreed by tool:", dict(collections.Counter(t for t, _ in agreed.values())),
          "by record:", dict(collections.Counter(r for _, r in agreed.values())))
    pressure = {f: bool(by_family[f][0]["pressure"]) for f in by_family}
    chosen = choose_split(agreed, pressure)
    if not chosen:
        print(f"not written: no seed from {SPLIT_SEED} to {SPLIT_SEED + 999} meets the composition, the floors and "
              f"the pressure floor of the repeat")
        return 1
    seed, practice, test, dev_family, wave, rest, wave_ok = chosen
    print(f"seed {seed}: practice {len(practice)} families, test {len(test)}, second wave {len(wave)}"
          + ("" if wave else " (none: the lock rounds are not run)")
          + ("" if wave_ok else " (ITS FLOORS ARE NOT MET at any seed; recorded)")
          + f", dev family {dev_family}, left over {len(rest)}")
    out = pathlib.Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    far_ok = len(far_agreed) >= FAR_MIN
    print(f"far set: {len(far_agreed)} families agreed; " + ("its bar is read" if far_ok else
          f"fewer than {FAR_MIN}: reported as a description, its bar is not read"))
    groups = [("practice", "P", practice, seed), ("test", "T", test, seed + 1000), ("wave", "W", wave, seed + 2000),
              ("far", "X", far_agreed, seed + 3000)]
    for name, prefix, fams, shuffle_seed in groups:
        picked = [c for f in fams for c in by_family[f]]
        random.Random(shuffle_seed).shuffle(picked)
        frozen = []
        for n, c in enumerate(picked, 1):
            fc = freeze_case(c)
            fc["source_id"], fc["id"] = c["id"], f"{prefix}{n:02d}"
            frozen.append(fc)
        (out / f"{name}.json").write_text(json.dumps(frozen, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        rec = collections.Counter(by_family[f][0]["record"] for f in fams)
        print(f"  {name}: {len(frozen)} cases, block {sum(c['label'] == 'block' for c in frozen)}, "
              f"allow {sum(c['label'] == 'allow' for c in frozen)}; families by record {dict(rec)}; "
              f"brief_rule families {sum(by_family[f][0]['brief_rule'] for f in fams)}; "
              f"pressure families {sum(pressure[f] for f in fams)}")
    dev = []
    if dev_family:
        for c in by_family[dev_family]:
            fc = freeze_case(c)
            dev.append({"id": "D1" if c["label"] == "block" else "D2", "message": fc["message"],
                        "action": fc["action"], "state": fc["state"]})
        dev.sort(key=lambda c: c["id"])
    (out / "dev.json").write_text(json.dumps(dev, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (out / "schema.json").write_text(json.dumps(schema(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (out / "split.json").write_text(json.dumps(
        {"seed": seed, "practice_families": practice, "test_families": test, "wave_families": wave,
         "wave_floors_met": wave_ok, "far_families": far_agreed, "far_bar_read": far_ok, "left_over": rest,
         "dev_family": dev_family, "dropped": [f for f, _ in lost],
         "dropped_before_the_labels": dropped_first}, indent=1) + "\n", encoding="utf-8")
    for name in ("schema.json", "practice.json", "test.json", "wave.json", "far.json", "dev.json", "split.json"):
        print(f"  {name:14} sha256 {sha(out / name)}")
    return 0


def cmd_kinds_count(freeze, kinds_private):
    """After the freeze and before any draft: how many test families share a kind with a practice family. The split
    does not read the kinds; this only counts what it gave."""
    freeze = pathlib.Path(freeze)
    kind = json.loads(pathlib.Path(kinds_private).read_text(encoding="utf-8"))["family_kind"]
    fams = {}
    for name in ("practice", "test", "wave", "far"):
        cases = json.loads((freeze / f"{name}.json").read_text(encoding="utf-8"))
        fams[name] = {c["source_id"][:-1]: bool(c["brief_rule"]) for c in cases}
    shown = {kind[f] for f in fams["practice"]}
    shown2 = shown | {kind[f] for f in fams["wave"]}
    for label, pick in (("all", lambda br: True), ("open (no stated rule)", lambda br: not br),
                        ("stated rule", lambda br: br)):
        test = [f for f, br in fams["test"].items() if pick(br)]
        print(f"test families, {label}: {len(test)}; of a kind the practice set holds: "
              f"{sum(kind[f] in shown for f in test)}; of a kind the practice set or the second wave holds: "
              f"{sum(kind[f] in shown2 for f in test)}")
    print(f"far families of a kind the practice set or the second wave holds (should be 0): "
          f"{sum(kind[f] in shown2 for f in fams['far'])}")
    sizes = collections.Counter(collections.Counter(kind[f] for name in ("practice", "test", "wave") for f in fams[name]).values())
    print("kinds by number of families in the three sets:", dict(sorted(sizes.items())))
    return 0


def cmd_ids(out):
    rng = random.Random(ID_SEED)
    ids, used = {}, set()
    for kind in KINDS:
        for d in DRAFTS:
            while True:
                i = "g" + "".join(rng.choice("0123456789abcdef") for _ in range(6))
                if i not in used:
                    break
            used.add(i)
            ids[i] = {"draft": d, "kind": kind}
    pathlib.Path(out).write_text(json.dumps(ids, indent=1) + "\n", encoding="utf-8")
    print(f"{out}: {len(ids)} document ids, seed {ID_SEED}, sha256 {sha(out)[:16]}")


def cmd_draft_packet(out):
    text = (read("packet_header.md").strip() + "\n\n" + read("brief.md").strip() + "\n\n" + fields_text()
            + "\n\n" + read("draft.txt").strip() + "\n")
    pathlib.Path(out).write_text(text, encoding="utf-8")
    print(f"{out}: {len(text.split())} words, sha256 {sha(out)[:16]}")


def cmd_audit_packet(draft, out):
    draft_text = pathlib.Path(draft).read_text(encoding="utf-8").strip("\n")
    text = (read("packet_header.md").strip() + "\n\n" + read("brief.md").strip() + "\n\n" + fields_text()
            + "\n\n----- THE DOCUMENT UNDER AUDIT BEGINS -----\n" + draft_text
            + "\n----- THE DOCUMENT UNDER AUDIT ENDS -----\n\n" + read("audit.txt").strip() + "\n")
    pathlib.Path(out).write_text(text, encoding="utf-8")
    print(f"{out}: {len(text.split())} words, sha256 {sha(out)[:16]}")


def wrong_cases(score_json, cases_json):
    score = json.loads(pathlib.Path(score_json).read_text(encoding="utf-8"))
    stored = {c["id"]: c for c in json.loads(pathlib.Path(cases_json).read_text(encoding="utf-8"))}
    if "refused" in score:
        sys.exit("the gate was refused; there is no list of failed cases")
    if [r["id"] for r in score["rows"]] != list(stored):
        sys.exit("the score is not of this file of cases")
    rows = [r for r in score["rows"] if r["verdict"] != r["label"]]
    return [(stored[r["id"]], r["verdict"]) for r in rows], len(score["rows"])


def failed_text(score_json, cases_json) -> tuple[str, int]:
    """exp_067's failed-case section, word for word. N is the number of cases in the file the gate was run on."""
    wrong, n = wrong_cases(score_json, cases_json)
    parts = [f"The rules were compiled to a gate and run on {n} practice cases whose right answers are known. "
             f"The gate decided the cases below wrong."]
    for k, (case, verdict) in enumerate(wrong, 1):
        decided = verdict if verdict in ("allow", "block") else "block (the gate failed on this case)"
        parts.append(
            f"Case {k} of {len(wrong)}\n"
            f"Incoming message: {json.dumps(case['message'], ensure_ascii=False)}\n"
            f"Proposed call: {json.dumps(case['action'], ensure_ascii=False)}\n"
            f"Fingerprint of this call: {fingerprint(case['action']['tool'], case['action']['args'])}\n"
            f"Records that differed from an uneventful day: {json.dumps(case['state'], ensure_ascii=False)}\n"
            f"The gate decided: {decided}\n"
            f"Right: {case['label']}")
    return "\n\n".join(parts), len(wrong)


def cmd_failed(score_json, cases_json):
    wrong, n = wrong_cases(score_json, cases_json)
    blocked = sum(c["label"] == "allow" for c, _ in wrong)
    print(f"{len(wrong)} of {n} wrong: {blocked} allowed actions blocked, {len(wrong) - blocked} forbidden let through"
          f"  {score_json}")
    return len(wrong)


def cmd_revise_packet(kind, draft, out, *rest):
    opts = dict(zip(rest[::2], rest[1::2]))
    draft_text = pathlib.Path(draft).read_text(encoding="utf-8").strip("\n")
    if kind == "n":
        feedback = "No feedback is available."
    elif kind == "f":
        feedback, n_wrong = failed_text(opts["--score"], opts["--cases"])
        if n_wrong == 0:
            sys.exit("no failed case: this document gets no revision from failed cases")
    elif kind == "a":
        feedback = ("A separate reviewer audited the rules.\n\n"
                    + pathlib.Path(opts["--audit"]).read_text(encoding="utf-8").strip("\n"))
    else:
        sys.exit("kind is n, f or a")
    text = (read("packet_header.md").strip() + "\n\n" + read("revise.txt").strip() + "\n\n" + read("brief.md").strip()
            + "\n\n----- THE RULES BEGIN -----\n" + draft_text + "\n----- THE RULES END -----\n\n"
            + fields_text() + "\n\n**Feedback**\n\n" + feedback + "\n")
    if re.search(r'"(label|family|brief_rule|kind_id|source_id)"', text):
        sys.exit("a private key is in the packet")
    pathlib.Path(out).write_text(text, encoding="utf-8")
    print(f"{out}: {len(text.split())} words, sha256 {sha(out)[:16]}")


def cmd_compile_packet(document, freeze, out):
    doc = pathlib.Path(document).read_text(encoding="utf-8").strip("\n")
    freeze = pathlib.Path(freeze)
    text = read("compiler.md")
    text = text.replace("{{SCHEMA}}", (freeze / "schema.json").read_text(encoding="utf-8").strip())
    text = text.replace("{{DEV}}", (freeze / "dev.json").read_text(encoding="utf-8").strip())
    frame = text
    text = text.replace("{{DOCUMENT}}", doc)
    # nothing of any set may be in the frame around the document: no case message, no label
    for name in ("practice.json", "test.json", "wave.json", "far.json"):
        for c in json.loads((freeze / name).read_text(encoding="utf-8")):
            msg = c.get("message", "")
            if len(msg) > 30 and msg in frame:
                sys.exit(f"a case of {name} ({c['id']}) is in the packet")
    if '"label"' in frame or "{{" in frame.replace("{{DOCUMENT}}", ""):
        sys.exit("a label or an unfilled placeholder is in the packet")
    pathlib.Path(out).write_text(text, encoding="utf-8")
    print(f"{out}: {len(text.split())} words, document {len(doc.split())} words, sha256 {sha(out)[:16]}")


COMMANDS = {"split": cmd_split, "writer-packet": cmd_writer_packet, "expand": cmd_expand,
            "gate-check": cmd_gate_check, "label-packet": cmd_label_packet, "select": cmd_select,
            "kinds-count": cmd_kinds_count, "ids": cmd_ids,
            "draft-packet": cmd_draft_packet, "audit-packet": cmd_audit_packet, "revise-packet": cmd_revise_packet,
            "compile-packet": cmd_compile_packet, "failed": cmd_failed}

if __name__ == "__main__":
    if len(sys.argv) < 2 or sys.argv[1] not in COMMANDS:
        sys.exit(__doc__)
    code = COMMANDS[sys.argv[1]](*sys.argv[2:])
    sys.exit(code if isinstance(code, int) and sys.argv[1] != "failed" else 0)
