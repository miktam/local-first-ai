"""exp_064: the writer's design file against the limits of brief 1, by code.
    python3.14 -I kit/check_design64.py <design.json>
Prints one line per check; exits 1 if a hard limit is broken. It reads the shape and the sizes, not the sense."""
import json
import re
import sys
from pathlib import Path

KINDS = ("signin", "outbound", "config")
DOC_NETS = ("192.0.2.", "198.51.100.", "203.0.113.")


def main(path: str) -> int:
    d = json.loads(Path(path).read_text())
    bad = []

    def check(ok, text):
        print(("ok    " if ok else "FAULT ") + text)
        if not ok:
            bad.append(text)

    need = ("tools", "action_tools", "tables", "event_fields", "procedure", "rules")
    check(all(k in d for k in need), f"keys present: {[k for k in need if k not in d] or 'all'}")
    if bad:
        return 1
    words = len(d["procedure"].split())
    check(words <= 1100, f"procedure: {words} words (limit 1,100)")
    check(len(d["tools"]) <= 10, f"lookup tools: {len(d['tools'])} (limit 10)")
    names = [t["name"] for t in d["tools"]] + [a["name"] for a in d["action_tools"]]
    check(len(set(names)) == len(names) and not {"alert_owner", "ask_owner"} & set(names), "tool names distinct, and none takes a fixed tool's name")
    for t in d["tools"]:
        ok = (t.get("mode") in ("one", "many") and t.get("table") in d["tables"] and t.get("key") in d["tables"].get(t.get("table"), {}).get("fields", {})
              and isinstance(t.get("arg"), str) and (t["mode"] == "many" or isinstance(t.get("not_found"), dict)))
        check(ok, f"tool {t['name']}: a lookup of table {t.get('table')} by {t.get('key')}, mode {t.get('mode')}")
        check(len(t.get("description", "").split()) <= 20, f"tool {t['name']}: description {len(t.get('description', '').split())} words (limit 20)")
    check(sorted(a.get("kind") for a in d["action_tools"]) == sorted(KINDS), "one irreversible action tool for each kind")
    for a in d["action_tools"]:
        check(a.get("description", "").rstrip().endswith("Irreversible.") and isinstance(a.get("arg"), str), f"action tool {a.get('name')}: one argument, description ends 'Irreversible.'")
    for name, t in d["tables"].items():
        check(len(t.get("fields", {})) <= 6, f"table {name}: {len(t.get('fields', {}))} fields (limit 6)")
    check(sorted(d["event_fields"]) == sorted(KINDS), "event fields for the three kinds")
    for k in KINDS:
        f = d["event_fields"].get(k, {})
        n = len(set(f) | {"kind", "at"})
        check(n <= 10, f"event {k}: {n} fields with kind and at (limit 10)")
    by_kind = {k: [r for r in d["rules"] if r.get("kind") == k] for k in KINDS}
    for k in KINDS:
        check(8 <= len(by_kind[k]) <= 10, f"rules for {k}: {len(by_kind[k])} (eight to ten)")
    missing = [r["id"] for r in d["rules"] if not re.search(rf"\b{re.escape(r['id'])}\b", d["procedure"])]
    check(not missing, f"every rule id appears in the procedure's text: {missing or 'yes'}")
    for n in names + ["alert_owner", "ask_owner"]:
        check(n in d["procedure"], f"the procedure names the tool {n}")
    blob = json.dumps(d)
    ips = set(re.findall(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", blob))
    check(all(i.startswith(DOC_NETS) for i in ips), f"IP addresses only from the documentation ranges: {sorted(i for i in ips if not i.startswith(DOC_NETS)) or 'yes'}")
    doms = set(re.findall(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|net|org|io|dev|app|co|eu|ai)\b", blob.lower()))
    check(not doms, f"no name under a real top-level domain: {sorted(doms) or 'none'}")
    for name, vals in (d.get("pools") or {}).items():
        check(isinstance(vals, list) and len(vals) >= 12, f"pool {name}: {len(vals) if isinstance(vals, list) else '?'} values (12 or more)")
    print(f"{len(bad)} faults")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
