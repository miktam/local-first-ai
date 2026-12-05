#!/usr/bin/env python3.14
"""Take a session's final message out of its transcript, and check the session's tool calls and its prompt.

exp_067's harvester with one check added (2026-12-05): the effort a session ran at. exp_068's rule is the same: every cloud session may read one file,
its own packet. The hand-back that delivers the final message is made by the harness for every session and is
always allowed. Anything else voids the session. A call id written on two lines of the transcript counts once.

Run:  python3.14 -I harvest68.py <transcript.jsonl> --out <file> [--packet <path>] [--prompt-has <file> ...]
                                  [--model <id>] [--effort <level>] [--parts --next-word <word>]
Without --packet no read is allowed at all: that is the probe's check, whose session is told to use no tools.
The model ids the transcript's answers carry are printed; with --model, any other id voids the session.
The effort levels its answers carry are printed too; with --effort, any other level, or none recorded, voids it.
Every session of exp_067's run was at high, and exp_068's sessions are held to the same.
With --parts (added 2026-12-05 for the fallback case writer, whose packet asks for several messages) a session may
hand back more than once: --out must hold {n}, and the hand-backs are written in order as 01, 02, ... Every message
the session was sent after its prompt must then be the one word --next-word names, one after each hand-back but the
last; anything else voids the session. Without --parts nothing changes: exactly one hand-back, or exit 2.
One sentence is the harness's own and not a message sent (added 2026-12-05 on Andrei's word, after the fallback
writer's session met it): what the harness tells a session whose answer stopped at the output limit. It is matched
word for word, counted and printed; a row that differs from it by one character is a message sent, as before.
Exit: 0 clean, 1 void (the message is still written, marked by the exit code), 2 a file cannot be read or no
      hand-back was found.
"""
import argparse
import hashlib
import json
import re
import sys

HANDBACK = "SubagentHandback"
# how the harness hands a later message of the assistant to a session (seen on a session of two words, 2026-12-05)
SENT = re.compile(r"\AThe coordinator sent a message while you were working:\n(.*)\n\nAddress this before completing "
                  r"your current task\.\Z", flags=re.S)
# what the harness itself tells a session whose answer stopped at the output limit; word for word
HARNESS = ("Output token limit hit. Resume directly \u2014 no apology, no recap of what you were doing. Pick up mid-thought "
           "if that is where the cut happened. Break remaining work into smaller pieces.",)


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
    ap.add_argument("--parts", action="store_true")
    ap.add_argument("--next-word")
    a = ap.parse_args()
    if a.parts and ("{n}" not in a.out or not a.next_word):
        print("--parts needs {n} in --out and a --next-word")
        return 2

    seen, calls, first_user, message, unparsed = set(), [], None, None, 0
    models, cwds, efforts, sent, answered, harness_rows = set(), set(), set(), [], False, 0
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
            if row.get("type") == "assistant":
                answered = True
            if first_user is None and row.get("type") == "user":
                first_user = text_of(content)
            elif row.get("type") == "user" and answered:
                later = text_of(content)
                if later in HARNESS:
                    harness_rows += 1
                elif later.strip() and not later.lstrip().startswith("<system-reminder>"):
                    m = SENT.match(later)
                    sent.append(m.group(1) if m else later)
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
    if a.parts and not handbacks:
        print(f"NO HAND-BACK in {a.transcript}")
        return 2
    if not a.parts and len(handbacks) != 1:
        print(f"NO SINGLE HAND-BACK ({len(handbacks)}) in {a.transcript}")
        return 2
    messages = [h.get("message", "") for h in handbacks]
    message = "\n".join(messages)
    if a.parts:
        other = [w for w in sent if w != a.next_word]
        if other:
            problems.append(f"{len(other)} message(s) sent that are not the word {a.next_word}: {other[0][:60]!r}")
        if len(sent) != len(handbacks) - 1:
            problems.append(f"{len(handbacks)} hand-back(s) and {len(sent)} message(s) sent, not one between each two")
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

    whole = hashlib.sha256()
    for n, part in enumerate(messages, 1):
        path = a.out.replace("{n}", f"{n:02d}") if a.parts else a.out
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(part if part.endswith("\n") else part + "\n")
        data = open(path, "rb").read()
        whole.update(data)
        if a.parts:
            print(f"part {n:02d} words {len(part.split()):6} bytes {len(data):7} sha256 "
                  f"{hashlib.sha256(data).hexdigest()[:16]} -> {path}")
    digest = whole.hexdigest()
    verdict = "void" if problems else "clean"
    if a.parts:
        print(f"parts {len(messages)} sent {len(sent)} harness-rows {harness_rows}")
    print(f"{verdict:5} packet-reads {reads} other-calls {len(calls) - len(handbacks) - reads} words {len(message.split())} "
          f"sha256 {digest[:16]} model {','.join(sorted(models)) or '?'} effort {','.join(sorted(efforts)) or '?'} cwd {','.join(sorted(cwds)) or '?'} "
          f"-> {a.out}" + ("  | " + "; ".join(problems) if problems else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
