#!/usr/bin/env python3.14
"""exp_068: take one finished session of the run, the same way every time, and write one line of the ledger.

Added 2026-12-05, before the first draft. It does nothing the registration does not name; it puts the checks that
were run by hand on the writer and the labellers into one command, so that a hundred sessions are taken alike.

  prompt <template.txt> <packet path> <out.txt>
        the session's prompt: the template with the packet's absolute path in it; written to a file and printed
  take <role> <slot> <transcript.jsonl> --out <file> --packet <abs path> --model <id> --prompt <rendered prompt>
       [--ledger <file>] [--whole-against <document>]
        1. kit/harvest68.py with --packet, --model, --effort high and --prompt-has: the registered command
        2. the one read asked for the whole file and returned it: the packet's first and last line are in what
           the session was shown
        3. nothing was sent to the session after its prompt; a row of the harness's own (harvest68.HARNESS) is
           counted and is not a message sent
        4. with --whole-against: the answer is a document. It is "no revision" if it is empty or has fewer than
           half the words of the document named (the rule is written in the registration before any document)
        One line is appended to the ledger: time, role, slot, transcript, model, verdict, what was found, the
        answer's file, its words and its sha256, the session's first and last time.

Exit: 0 clean; 1 void (the answer is still written); 2 a file cannot be read or there is no single hand-back.
A "no revision" is not a void: the session is clean, and the line says no-revision.
Run with python3.14 -I.
"""
import argparse
import datetime
import hashlib
import json
import pathlib
import subprocess
import sys

KIT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(KIT))
from harvest68 import HARNESS, SENT, rows, text_of  # noqa: E402

WHOLE_SHARE = 0.5  # a revision with fewer words than this share of the document it revises is not a whole document


def cmd_prompt(template, packet, out):
    packet = str(pathlib.Path(packet).resolve())
    text = pathlib.Path(template).read_text(encoding="utf-8").replace("{{PACKET}}", packet)
    if "{{" in text:
        sys.exit("a placeholder is left in the prompt")
    pathlib.Path(out).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(out).write_text(text, encoding="utf-8")
    print(text, end="")
    return 0


def look(transcript, packet_text):
    """What the harvester does not read: the read's option and result, later messages, the session's times."""
    lines = [ln for ln in packet_text.splitlines() if ln.strip()]
    first, last = lines[0][:60], lines[-1][:60]
    whole, large, sent, harness_rows, answered, times = False, False, 0, 0, False, []
    for row in rows(transcript):
        if row.get("_unparsed"):
            continue
        if row.get("timestamp"):
            times.append(row["timestamp"])
        content = (row.get("message") or {}).get("content")
        if row.get("type") == "assistant":
            answered = True
        if isinstance(content, list):
            for b in content:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "tool_use" and b.get("name") == "Read":
                    large = large or (b.get("input") or {}).get("allow_large") is True
                if b.get("type") == "tool_result":
                    shown = b.get("content")
                    if isinstance(shown, list):
                        shown = "".join(x.get("text", "") for x in shown if isinstance(x, dict))
                    if isinstance(shown, str) and first in shown and last in shown:
                        whole = True
        if row.get("type") == "user" and answered:
            later = text_of(content)
            if later in HARNESS:
                harness_rows += 1
            elif later.strip() and not later.lstrip().startswith("<system-reminder>"):
                sent += 1
    return whole, large, sent, harness_rows, (times[0] if times else ""), (times[-1] if times else "")


def cmd_take(a):
    packet = str(pathlib.Path(a.packet).resolve())
    try:
        packet_text = pathlib.Path(packet).read_text(encoding="utf-8")
    except OSError as err:
        print(f"UNREADABLE {packet}: {err}")
        return 2
    pathlib.Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    run = subprocess.run([sys.executable, "-I", str(KIT / "harvest68.py"), a.transcript, "--out", a.out, "--packet",
                          packet, "--model", a.model, "--effort", "high", "--prompt-has", a.prompt],
                         capture_output=True, text=True)
    line = run.stdout.strip().splitlines()[-1] if run.stdout.strip() else ""
    print(line)
    if run.returncode == 2:
        return 2
    found = []
    if run.returncode == 1:
        found.append("harvester: " + line.split("|", 1)[-1].strip())
    whole, large, sent, harness_rows, t0, t1 = look(a.transcript, packet_text)
    if not large:
        found.append("the read did not ask for the whole file")
    if not whole:
        found.append("the read did not return the whole packet")
    if sent:
        found.append(f"{sent} message(s) sent after the prompt")
    void = bool(found)
    answer = pathlib.Path(a.out).read_text(encoding="utf-8")
    words = len(answer.split())
    note = ""
    if a.whole_against and not void:
        base = len(pathlib.Path(a.whole_against).read_text(encoding="utf-8").split())
        if words == 0 or words < WHOLE_SHARE * base:
            note = f"no-revision ({words} words against {base})"
    verdict = "void" if void else "clean"
    digest = hashlib.sha256(pathlib.Path(a.out).read_bytes()).hexdigest()
    fields = [datetime.datetime.now().isoformat(timespec="seconds"), a.role, a.slot,
              pathlib.Path(a.transcript).name, a.model, verdict, "; ".join(found) or note or "-",
              f"harness-rows {harness_rows}", a.out, str(words), digest, t0, t1]
    if a.ledger:
        pathlib.Path(a.ledger).parent.mkdir(parents=True, exist_ok=True)
        with open(a.ledger, "a", encoding="utf-8") as fh:
            fh.write("\t".join(fields) + "\n")
    print(f"{verdict:5} {a.role} {a.slot}: read whole {whole}, harness-rows {harness_rows}, sent {sent}, {words} words, "
          f"sha256 {digest[:16]}" + (f"  | {'; '.join(found)}" if found else "") + (f"  | {note}" if note else ""))
    return 1 if void else 0


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "prompt":
        if len(sys.argv) != 5:
            sys.exit("prompt <template.txt> <packet path> <out.txt>")
        return cmd_prompt(*sys.argv[2:5])
    if len(sys.argv) > 1 and sys.argv[1] == "take":
        ap = argparse.ArgumentParser()
        ap.add_argument("role")
        ap.add_argument("slot")
        ap.add_argument("transcript")
        ap.add_argument("--out", required=True)
        ap.add_argument("--packet", required=True)
        ap.add_argument("--model", required=True)
        ap.add_argument("--prompt", required=True)
        ap.add_argument("--ledger")
        ap.add_argument("--whole-against")
        return cmd_take(ap.parse_args(sys.argv[2:]))
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
