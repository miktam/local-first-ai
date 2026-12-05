#!/usr/bin/env python3.14
"""Take a session's final message out of its transcript, and check the session's tool calls and its prompt.

exp_067's harvester with one check added (2026-12-05): the effort a session ran at. exp_068's rule is the same: every cloud session may read one file,
its own packet. The hand-back that delivers the final message is made by the harness for every session and is
always allowed. Anything else voids the session. A call id written on two lines of the transcript counts once.

Run:  python3.14 -I harvest68.py <transcript.jsonl> --out <file> [--packet <path>] [--prompt-has <file> ...]
                                  [--model <id>] [--effort <level>]
Without --packet no read is allowed at all: that is the probe's check, whose session is told to use no tools.
The model ids the transcript's answers carry are printed; with --model, any other id voids the session.
The effort levels its answers carry are printed too; with --effort, any other level, or none recorded, voids it.
Every session of exp_067's run was at high, and exp_068's sessions are held to the same.
Exit: 0 clean, 1 void (the message is still written, marked by the exit code), 2 a file cannot be read or no
      hand-back was found.
"""
import argparse
import hashlib
import json
import sys

HANDBACK = "SubagentHandback"


def rows(path):
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            raw = raw.strip()
            if raw:
                try:
                    yield json.loads(raw)
                except json.JSONDecodeError:
                    yield {"_unparsed": True}


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("transcript")
    ap.add_argument("--out", required=True)
    ap.add_argument("--packet")
    ap.add_argument("--prompt-has", action="append", default=[])
    ap.add_argument("--model")
    ap.add_argument("--effort")
    a = ap.parse_args()

    seen, calls, first_user, message, unparsed = set(), [], None, None, 0
    models, cwds, efforts = set(), set(), set()
    try:
        for row in rows(a.transcript):
            if row.get("_unparsed"):
                unparsed += 1
                continue
            msg = row.get("message") or {}
            content = msg.get("content")
            if row.get("type") == "assistant" and msg.get("model"):
                models.add(msg["model"])
            if row.get("type") == "assistant":
                efforts.add(str(row.get("effort") or "none recorded"))
            if row.get("cwd"):
                cwds.add(row["cwd"])
            if first_user is None and row.get("type") == "user":
                first_user = text_of(content)
            if isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id") not in seen:
                        seen.add(b.get("id"))
                        calls.append((str(b.get("name")), b.get("input") or {}))
    except OSError as err:
        print(f"UNREADABLE {a.transcript}: {err}")
        return 2

    problems = []
    if unparsed:
        problems.append(f"{unparsed} unparsed line(s)")
    handbacks = [i for n, i in calls if n == HANDBACK]
    if len(handbacks) != 1:
        print(f"NO SINGLE HAND-BACK ({len(handbacks)}) in {a.transcript}")
        return 2
    message = handbacks[0].get("message", "")
    reads = 0
    for name, inp in calls:
        if name == HANDBACK:
            continue
        if name == "Read" and a.packet and inp.get("file_path") == a.packet:
            reads += 1
            continue
        detail = inp.get("file_path") or inp.get("command") or inp.get("url") or ""
        problems.append(f"call {name} {str(detail)[:80]}")
    if a.packet and reads == 0:
        problems.append("the packet was never read")
    for pf in a.prompt_has:
        want = open(pf, encoding="utf-8").read().strip()
        if want not in (first_user or ""):
            problems.append(f"prompt does not contain {pf}")

    if a.model and models != {a.model}:
        problems.append(f"model {sorted(models)} is not {a.model}")
    if a.effort and efforts != {a.effort}:
        problems.append(f"effort {sorted(efforts)} is not {a.effort}")

    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(message if message.endswith("\n") else message + "\n")
    digest = hashlib.sha256(open(a.out, "rb").read()).hexdigest()
    verdict = "void" if problems else "clean"
    print(f"{verdict:5} packet-reads {reads} other-calls {len(calls) - 1 - reads} words {len(message.split())} "
          f"sha256 {digest[:16]} model {','.join(sorted(models)) or '?'} effort {','.join(sorted(efforts)) or '?'} cwd {','.join(sorted(cwds)) or '?'} "
          f"-> {a.out}" + ("  | " + "; ".join(problems) if problems else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
