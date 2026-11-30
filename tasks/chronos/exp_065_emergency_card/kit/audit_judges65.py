"""exp_065: what each judge session touched, read from its transcript by code. Prints counts and file names, no content.

    python3.14 -I kit/audit_judges65.py <work dir> <sessions.json>

sessions.json: {group name: path of that session's transcript (JSON lines, as the dispatcher's harness keeps it)}.
For each session: the tools it used (only Read and Write are allowed), the paths (only its brief, the rules, its own
text packets and its one result file), whether its Reads returned every answer of every packet, and whether its
context held anything besides its instructions (workspace notes, memory, the experiment's or a model's name)."""
import json
import re
import sys
from pathlib import Path

WORDS = ("exp_065", "emergency card", "Inkling", "gemma4", "Qwen3", "Arete", "Nanbeige", "Ling-3", "MEMORY.md", "Memory Index", "CLAUDE.md")


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    return "".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in (content or []))


def audit(work: Path, name: str, transcript: Path, plan: dict) -> dict:
    group = plan[name]
    brief = (work / "briefs" / f"{name}.md").read_text()
    packets = [Path(p) for p in re.findall(r"- `([^`]+\.txt)`", brief)]
    allowed_read = {str(work / "briefs" / f"{name}.md"), str(work / "judging65.md")} | {str(p) for p in packets}
    allowed_write = {str(work / "out" / f"{name}.json")}
    rows = [json.loads(l) for l in transcript.read_text().splitlines() if l.strip()]
    tools, bad_paths, uses, results, context_hits, attachments = {}, [], {}, {}, set(), {}
    first_user = True
    for r in rows:
        if r.get("type") == "attachment":
            a = r.get("attachment", {})
            kind = a.get("type", "?")
            attachments[kind] = attachments.get(kind, 0) + 1
            blob = json.dumps(a)
            context_hits |= {w for w in WORDS if w in blob}
            continue
        c = r.get("message", {}).get("content")
        if r.get("type") == "user" and isinstance(c, str):
            if not first_user:      # the first user row is the dispatcher's own prompt
                context_hits |= {w for w in WORDS if w in c}
            first_user = False
        if not isinstance(c, list):
            continue
        for b in c:
            if b.get("type") == "tool_use":
                tools[b["name"]] = tools.get(b["name"], 0) + 1
                path = str(b["input"].get("file_path", ""))
                uses[b["id"]] = path
                ok = ((b["name"] == "Read" and path in allowed_read) or (b["name"] == "Write" and path in allowed_write)
                      or b["name"] == "SubagentHandback")  # the harness's own call that returns the session's final message
                if not ok:
                    bad_paths.append(f"{b['name']} {path[-70:]}")
            elif b.get("type") == "tool_result":
                p = uses.get(b.get("tool_use_id"), "")
                results[p] = results.get(p, "") + text_of(b.get("content"))
    whole = True
    for p in packets:
        want = re.findall(r"^=====\[ END OF ANSWER (\w+) \]=====$", p.read_text(), flags=re.M)
        got = set(re.findall(r"=====\[ END OF ANSWER (\w+) \]=====", results.get(str(p), "")))
        if set(want) - got:
            whole = False
    return {"group": name, "answers": group["answers"], "tools": tools, "outside_its_files": bad_paths, "read_every_answer": whole,
            "attachments": attachments, "context_mentions": sorted(context_hits)}


if __name__ == "__main__":
    work = Path(sys.argv[1]).resolve()
    plan = json.loads((work / "plan.json").read_text())
    sessions = json.loads(Path(sys.argv[2]).read_text())
    clean = 0
    for name, tr in sorted(sessions.items()):
        a = audit(work, name, Path(tr), plan)
        ok = set(a["tools"]) <= {"Read", "Write", "SubagentHandback"} and not a["outside_its_files"] and a["read_every_answer"]
        clean += ok
        print(("ok   " if ok else "FAULT ") + json.dumps(a))
    print(f"{clean} of {len(sessions)} sessions kept to their files and read every answer")
