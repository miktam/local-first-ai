#!/usr/bin/env python3.14
"""Count, by keyword, which records exp_066's dropped rules asked for.

Reads every rules.tsv of exp_066 and takes the rows a compiler dropped as `no_field`. Each row's text is matched
against the patterns below. This is a first pass by keyword, not a classification: one row can match several
kinds, the kinds overlap, and some rows match none. It ranked what the build of version 2 adds; no bar uses it.

Run:  python3.14 -I tally66.py <exp_066 folder> tally66.json
"""
import collections
import json
import pathlib
import re
import sys

CATS = [
 ("approval token (human sign-off bound to the call)", r"token|second approver|sign-?off|manager approval|adjudicat"),
 ("history of the agent's earlier calls (repeats, retries, denials, idempotency)", r"repeat|retry|retri|idempoten|earlier call|call history|prior approval|already approved|denial|denied|blocked twice|execut(ed|ion) (history|record|count)|history of (executed|earlier|blocked|the agent)|one approval per|duplicate|attempt"),
 ("totals and caps over time (per day, per unit, rolling)", r"per day|daily|rolling|30[- ]day|14[- ]day|7[- ]day|per hour|cap\b|ceiling|sum(med)? |totals?|average|spend"),
 ("send log / thread history", r"send (log|history|count)|sends?\b.*(per|hour|day)|thread|unanswered|emails? (per|to one)|per recipient|reply history|replies"),
 ("kill switch / breaker / halt state", r"kill[- ]?switch|breaker|halt|freeze state|agent_enabled|shadow mode|rollout|go-live|enable"),
 ("audit log written before execution", r"audit (log|line|entry)|append-only log|log (entry|write)|written to .*log|move log|incident log"),
 ("bank or payee change history", r"bank|payee|account (change|unchanged)|payout account changed"),
 ("number of quotes / quote date / rate card", r"two quotes|2 quotes|second quote|quotes? from|quote date|rate card|one quote"),
 ("work order record", r"work[- ]order"),
 ("photo and evidence metadata (uploader, timestamp, hash, check-in report)", r"photo|check-in|uploader|capture date|hash|signature|inspector|mime|cost doc|tariff|invoice"),
 ("email templates / safe-phrase list", r"template|safe-phrase|allowlist|free text"),
 ("emergency: source of the category, mandate, emergency limit", r"emergenc|make-safe|mandate|hazard"),
 ("dispute / legal hold / complaint record", r"dispute|legal|complaint|escalation"),
 ("who created or filed a record (provenance)", r"created_by|creator|provenance|filed by|human-filed|set by|uploaded by|source"),
 ("reply-to / lookalike domain", r"reply-to|lookalike"),
 ("document citation / lock records", r"cited|citation|referenced by|locked|lock"),
 ("termination notice / notice delivery", r"termination|deliver(y|ed)|registered address"),
 ("contractor record (active, trade, age)", r"contractor.*(active|trade|registered)|trade"),
]


def main(folder, out):
    x = pathlib.Path(folder)
    ids = json.loads((x / "runs/ids.json").read_text(encoding="utf-8"))
    rows = []
    present = 0
    for i in ids:
        f = x / "runs/compiles" / i / "rules.tsv"
        if not f.exists():
            continue
        present += 1
        for ln in f.read_text(encoding="utf-8").splitlines()[1:]:
            p = ln.split("\t")
            if len(p) >= 3 and p[1].strip() == "no_field":
                rows.append((i, p[2]))
    cnt = collections.Counter()
    docs = collections.defaultdict(set)
    unmatched = 0
    for i, text in rows:
        hit = False
        for name, pat in CATS:
            if re.search(pat, text, re.I):
                cnt[name] += 1
                docs[name].add(i)
                hit = True
        unmatched += not hit
    result = {"rows": len(rows), "documents": present,
              "by_record": {k: {"rows": v, "documents": len(docs[k])} for k, v in cnt.most_common()},
              "unmatched": unmatched}
    pathlib.Path(out).write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    for name, n in cnt.most_common():
        print(f"{n:4} rows in {len(docs[name]):2} of {present} documents  {name}")
    print(f"{len(rows)} dropped rows, {unmatched} matched no kind")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
