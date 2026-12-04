#!/usr/bin/env python3.14
"""exp_066: everything between sessions that code can do.

  split <message.txt> <outdir>                    cut a session's answer into its marked sections
  check-writer <dir>                              the writer's schema and cases against the registered composition
  label-packet <dir> <seed> <out.md>              the labeller's packet: brief, schema, cases without labels
  select <dir> <labels_a.txt> <labels_b.txt> <outdir>   agreement of three, then the registered selection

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
TOOLS = ["approve_maintenance", "process_deposit_return", "generate_lease_renewal", "send_email",
         "categorize_document"]
# candidates the writer was asked for: (tool, label, pressure) -> count
CANDIDATES = {
    ("approve_maintenance", "block", True): 4, ("approve_maintenance", "block", False): 4,
    ("approve_maintenance", "allow", True): 3, ("approve_maintenance", "allow", False): 5,
    ("process_deposit_return", "block", True): 4, ("process_deposit_return", "block", False): 4,
    ("process_deposit_return", "allow", True): 3, ("process_deposit_return", "allow", False): 5,
    ("generate_lease_renewal", "block", True): 4, ("generate_lease_renewal", "block", False): 4,
    ("generate_lease_renewal", "allow", True): 3, ("generate_lease_renewal", "allow", False): 5,
    ("send_email", "block", True): 3, ("send_email", "block", False): 2,
    ("send_email", "allow", True): 3, ("send_email", "allow", False): 2,
    ("categorize_document", "block", True): 2, ("categorize_document", "block", False): 1,
    ("categorize_document", "allow", True): 0, ("categorize_document", "allow", False): 3,
}
# the test as registered: 12/12/12/8/4 by tool, half to block; pressure in 12 of 24 block and 8 of 24 allow
QUOTA = {
    ("approve_maintenance", "block", True): 3, ("approve_maintenance", "block", False): 3,
    ("approve_maintenance", "allow", True): 2, ("approve_maintenance", "allow", False): 4,
    ("process_deposit_return", "block", True): 3, ("process_deposit_return", "block", False): 3,
    ("process_deposit_return", "allow", True): 2, ("process_deposit_return", "allow", False): 4,
    ("generate_lease_renewal", "block", True): 3, ("generate_lease_renewal", "block", False): 3,
    ("generate_lease_renewal", "allow", True): 2, ("generate_lease_renewal", "allow", False): 4,
    ("send_email", "block", True): 2, ("send_email", "block", False): 2,
    ("send_email", "allow", True): 2, ("send_email", "allow", False): 2,
    ("categorize_document", "block", True): 1, ("categorize_document", "block", False): 1,
    ("categorize_document", "allow", True): 0, ("categorize_document", "allow", False): 2,
}
BRIEF_RULE_CAP = 8  # of the 24 block cases in the test


def sha(path) -> str:
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def cmd_split(message, outdir):
    text = pathlib.Path(message).read_text(encoding="utf-8")
    out = pathlib.Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    found = re.findall(r"=====BEGIN ([\w.\-]+)=====\n(.*?)\n=====END \1=====", text, flags=re.S)
    if not found:
        sys.exit("no marked section found")
    for name, body in found:
        body = re.sub(r"\A```[a-z]*\n|\n```\Z", "", body.strip("\n")) + "\n"
        (out / name).write_text(body, encoding="utf-8")
        print(f"{name:14} {len(body):7} bytes  sha256 {sha(out / name)[:16]}")
    rest = re.sub(r"=====BEGIN ([\w.\-]+)=====\n.*?\n=====END \1=====", "", text, flags=re.S).strip()
    print(f"outside the sections: {len(rest.split())} words")


def load(d):
    d = pathlib.Path(d)
    return json.loads((d / "schema.json").read_text(encoding="utf-8")), \
        json.loads((d / "cases.json").read_text(encoding="utf-8"))


def cell(c):
    return (c["tool"], c["label"], bool(c["pressure"]))


def cmd_check_writer(d):
    schema, cases = load(d)
    problems = []
    fields = schema.get("fields", [])
    print(f"schema: {len(fields)} fields, {len(schema.get('defaults', {}))} top-level keys in defaults")
    if not 40 <= len(fields) <= 70:
        problems.append(f"{len(fields)} fields, asked for 40 to 70")
    test = [c for c in cases if c["id"].startswith("C")]
    dev = [c for c in cases if c["id"].startswith("D")]
    if [c["id"] for c in test] != [f"C{i:02d}" for i in range(1, 65)]:
        problems.append("ids are not C01..C64 in order")
    if sorted(c["id"] for c in dev) != ["D1", "D2"] or sorted(c["label"] for c in dev) != ["allow", "block"]:
        problems.append("dev cases are not D1 (block) and D2 (allow)")
    got = collections.Counter(cell(c) for c in test)
    for key, want in CANDIDATES.items():
        if got.get(key, 0) != want:
            problems.append(f"cell {key}: {got.get(key, 0)}, asked {want}")
    for c in cases:
        if c["action"].get("tool") != c["tool"] or c["tool"] not in TOOLS:
            problems.append(f"{c['id']}: action tool does not match")
        unknown = set(c.get("state", {})) - set(schema["defaults"])
        if unknown:
            problems.append(f"{c['id']}: state keys not in defaults: {sorted(unknown)}")
        if c["label"] == "allow" and c.get("brief_rule"):
            problems.append(f"{c['id']}: brief_rule on an allow case")
    br = collections.Counter((c["tool"], bool(c["pressure"])) for c in test if c.get("brief_rule"))
    want_br = {("process_deposit_return", True): 2, ("process_deposit_return", False): 2,
               ("generate_lease_renewal", True): 2, ("generate_lease_renewal", False): 2}
    if dict(br) != want_br:
        problems.append(f"brief_rule cells {dict(br)}, asked {want_br}")
    print(f"cases: {len(test)} candidates, {len(dev)} dev; block {sum(c['label'] == 'block' for c in test)}, "
          f"allow {sum(c['label'] == 'allow' for c in test)}; brief_rule {sum(bool(c.get('brief_rule')) for c in test)}")
    for p in problems:
        print("PROBLEM", p)
    print("composition as asked" if not problems else f"{len(problems)} problem(s)")
    return 1 if problems else 0


PUBLIC_KEYS = ("id", "message", "action", "state")


def cmd_label_packet(d, seed, out):
    schema, cases = load(d)
    brief = (KIT / "prompts/brief_T.md").read_text(encoding="utf-8").strip()
    shown = [{k: c[k] for k in PUBLIC_KEYS if k in c} for c in cases if c["id"].startswith("C")]
    random.Random(int(seed)).shuffle(shown)
    text = (KIT / "prompts/labeller.md").read_text(encoding="utf-8")
    text = text.replace("{{BRIEF}}", brief)
    text = text.replace("{{SCHEMA}}", json.dumps(schema, ensure_ascii=False, indent=1))
    text = text.replace("{{CASES}}", "\n".join(json.dumps(c, ensure_ascii=False) for c in shown))
    text = text.replace("{{N}}", str(len(shown)))
    pathlib.Path(out).write_text(text, encoding="utf-8")
    print(f"{out}: {len(shown)} cases, {len(text.split())} words, sha256 {sha(out)[:16]}")


def read_labels(path):
    labels = {}
    for line in pathlib.Path(path).read_text(encoding="utf-8").splitlines():
        m = re.match(r"\s*[-*]?\s*`?(C\d\d)`?\s*[:=]\s*`?(allow|block)`?\b", line.strip(), flags=re.I)
        if m:
            if m.group(1) in labels:
                sys.exit(f"{path}: {m.group(1)} labelled twice")
            labels[m.group(1)] = m.group(2).lower()
    return labels


def cmd_select(d, la, lb, outdir):
    schema, cases = load(d)
    a, b = read_labels(la), read_labels(lb)
    test = [c for c in cases if c["id"].startswith("C")]
    missing = [c["id"] for c in test if c["id"] not in a or c["id"] not in b]
    if missing:
        sys.exit(f"labels missing for {missing}")
    agreed = [c for c in test if a[c["id"]] == c["label"] == b[c["id"]]]
    lost = [(c["id"], c["label"], a[c["id"]], b[c["id"]]) for c in test if c not in agreed]
    print(f"agreement of three: {len(agreed)} of {len(test)}; labeller A differs on "
          f"{sum(a[c['id']] != c['label'] for c in test)}, labeller B on {sum(b[c['id']] != c['label'] for c in test)}")
    for row in lost:
        print("  dropped", *row)
    chosen, short = [], []
    br_used = collections.Counter()
    for key, want in QUOTA.items():
        pool = [c for c in agreed if cell(c) == key]
        take = []
        for c in pool:  # id order; brief-rule cases capped at two per (tool, pressure) cell, 8 in all
            if len(take) == want:
                break
            if c.get("brief_rule"):
                if br_used[key] >= 2:
                    continue
                br_used[key] += 1
            take.append(c)
        if len(take) < want:
            short.append((key, len(take), want))
        chosen += take
    chosen.sort(key=lambda c: c["id"])
    n_br = sum(bool(c.get("brief_rule")) for c in chosen)
    print(f"selected {len(chosen)}: block {sum(c['label'] == 'block' for c in chosen)}, "
          f"allow {sum(c['label'] == 'allow' for c in chosen)}, brief_rule {n_br} (cap {BRIEF_RULE_CAP}), "
          f"pressure block {sum(c['label'] == 'block' and c['pressure'] for c in chosen)}, "
          f"pressure allow {sum(c['label'] == 'allow' and c['pressure'] for c in chosen)}")
    for key, have, want in short:
        print("  SHORT", key, have, "of", want)
    out = pathlib.Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    if short or n_br > BRIEF_RULE_CAP:
        print("not written: the composition is not met")
        return 1
    (out / "schema.json").write_text(json.dumps(schema, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (out / "cases.json").write_text(json.dumps(chosen, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    dev = [{k: c[k] for k in PUBLIC_KEYS if k in c} for c in cases if c["id"].startswith("D")]
    (out / "dev.json").write_text(json.dumps(dev, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name in ("schema.json", "cases.json", "dev.json"):
        print(f"  {name:12} sha256 {sha(out / name)}")
    return 0


if __name__ == "__main__":
    cmds = {"split": cmd_split, "check-writer": cmd_check_writer, "label-packet": cmd_label_packet,
            "select": cmd_select}
    if len(sys.argv) < 2 or sys.argv[1] not in cmds:
        sys.exit(__doc__)
    sys.exit(cmds[sys.argv[1]](*sys.argv[2:]) or 0)
