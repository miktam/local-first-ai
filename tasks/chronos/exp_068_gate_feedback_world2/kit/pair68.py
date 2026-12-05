#!/usr/bin/env python3.14
"""exp_068: which transcript belongs to which packet, read from the transcripts and not from anybody's notes.

  pair68.py <transcripts dir> <packets dir>

For every packet <packets dir>/<name>.md it finds the transcripts whose prompt (the first message a session was
given) names that packet's absolute path, and prints one line per packet:

  <name> <state> <transcript path>[ <transcript path> ...]

state: "one" (exactly one session was given this packet), "none" (no session yet), "many" (more than one: a
replaced session; the lines list them oldest first and a person decides which is taken, by the registered rule).
A session counts as finished when it handed back; an unfinished one is marked with a trailing "*".
Added 2026-12-05, while the revisers ran and before any revision was taken. Run with python3.14 -I.
"""
import json
import pathlib
import sys


def first_prompt_and_done(path):
    prompt, done, first_time = None, False, ""
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if not first_time and row.get("timestamp"):
                first_time = row["timestamp"]
            content = (row.get("message") or {}).get("content")
            if prompt is None and row.get("type") == "user":
                if isinstance(content, str):
                    prompt = content
                elif isinstance(content, list):
                    prompt = "".join(b.get("text", "") for b in content if isinstance(b, dict))
            if isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "SubagentHandback":
                        done = True
    return prompt or "", done, first_time


def main() -> int:
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    tdir, pdir = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]).resolve()
    sessions = [(p,) + first_prompt_and_done(p) for p in sorted(tdir.glob("agent-*.jsonl"))]
    for packet in sorted(pdir.glob("*.md")):
        mine = sorted((s for s in sessions if str(packet) in s[1]), key=lambda s: s[3])
        state = "none" if not mine else "one" if len(mine) == 1 else "many"
        print(packet.stem, state, " ".join(str(s[0]) + ("" if s[2] else "*") for s in mine))
    return 0


if __name__ == "__main__":
    sys.exit(main())
