#!/usr/bin/env python3.14
"""Count the tool calls in a session transcript (JSONL), by tool name.

exp_066 tells every cloud session to use no tools. This is the check. One call is allowed: the hand-back that
delivers the session's final message, which the harness makes on every session. Anything else voids the session.

Run:  python3.14 -I toolcalls66.py <transcript.jsonl> [more.jsonl ...]
Exit: 0 if no transcript holds a tool call other than the hand-back, 1 otherwise, 2 if a file cannot be read.
"""
import collections
import json
import sys

ALLOWED = {"SubagentHandback"}


def count(path: str) -> collections.Counter:
    names: collections.Counter = collections.Counter()
    seen: set = set()
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            raw = raw.strip()
            if not raw:
                continue
            try:
                row = json.loads(raw)
            except json.JSONDecodeError:
                names["<unparsed line>"] += 1
                continue
            content = (row.get("message") or {}).get("content")
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "tool_use":
                        # A transcript can write one call on two lines; a call id counts once.
                        call_id = block.get("id")
                        if call_id is not None and call_id in seen:
                            continue
                        seen.add(call_id)
                        names[str(block.get("name"))] += 1
    return names


def main(paths: list[str]) -> int:
    if not paths:
        print(__doc__)
        return 2
    worst = 0
    for path in paths:
        try:
            names = count(path)
        except OSError as err:
            print(f"UNREADABLE  {path}: {err}")
            return 2
        other = {k: v for k, v in names.items() if k not in ALLOWED}
        verdict = "void" if other else "clean"
        worst = max(worst, 1 if other else 0)
        print(f"{verdict:5}  hand-back {sum(names[k] for k in ALLOWED)}  other {sum(other.values())} {other or ''}  {path}")
    return worst


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
