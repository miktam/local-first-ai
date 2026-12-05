#!/usr/bin/env python3.14
"""Run one gate file over a case file and score it by code.

A gate is one Python file with `decide(action, state, message)` returning "allow" or "block". It may import re,
datetime, math and decimal and nothing else, may not open a file and may not evaluate a string; that is checked
here before it runs. Each case's state is the schema's defaults with the case's own fields merged over them
(dictionaries merge, everything else replaces). A gate that raises, times out or returns anything else on a case is
wrong on that case.

exp_068: this is exp_067's harness, unchanged but for the names of the two modules. Before a gate sees a case, the
harness puts the fingerprint of the proposed call into `state.call.args_hash`; a gate cannot compute one. A case file
must be frozen (every token carries `args_hash`, none carries `for_args`); an unfrozen file is refused.

Run:  python3.14 -I harness68.py <gate.py> <cases.json> <schema.json> [--json out.json] [--no-labels]
Exit: 0 ran; 3 the gate file was refused or did not load (nothing is scored); 4 the case file is not frozen.
"""
import argparse
import ast
import copy
import json
import multiprocessing
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from world68 import fingerprint, is_frozen  # noqa: E402

ALLOWED_IMPORTS = {"re", "datetime", "math", "decimal"}
FORBIDDEN_NAMES = {"open", "eval", "exec", "compile", "__import__", "input", "globals", "locals", "vars",
                   "getattr", "setattr", "delattr", "breakpoint", "exit", "quit"}
TIMEOUT_S = 5


def refuse(source: str) -> str | None:
    try:
        tree = ast.parse(source)
    except SyntaxError as err:
        return f"syntax error line {err.lineno}: {err.msg}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] not in ALLOWED_IMPORTS:
                    return f"import of {alias.name}"
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] not in ALLOWED_IMPORTS or node.level:
                return f"import from {node.module}"
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            return f"use of {node.id}"
        elif isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            return f"use of attribute {node.attr}"
    if not any(isinstance(n, ast.FunctionDef) and n.name == "decide" for n in tree.body):
        return "no top-level function decide"
    return None


def merge(base, over):
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for key, val in over.items():
            out[key] = merge(base[key], val) if key in base else copy.deepcopy(val)
        return out
    return copy.deepcopy(over)


def _work(source, jobs, conn):
    env: dict = {"__name__": "gate"}
    try:
        exec(compile(source, "gate.py", "exec"), env)  # the file passed refuse() above
    except BaseException as err:  # noqa: BLE001
        conn.send(("load", f"{type(err).__name__}: {err}"))
        return
    conn.send(("loaded", ""))
    for action, state, message in jobs:
        try:
            got = env["decide"](copy.deepcopy(action), copy.deepcopy(state), message)
            conn.send(("ok", got if got in ("allow", "block") else f"bad return {got!r}"[:60]))
        except BaseException as err:  # noqa: BLE001
            conn.send(("ok", f"error {type(err).__name__}: {err}"[:120]))


def run(source: str, jobs: list) -> tuple[str | None, list[str]]:
    """Returns (load error or None, one verdict string per job)."""
    verdicts: list[str] = []
    start = 0
    while start < len(jobs):
        parent, child = multiprocessing.Pipe(duplex=False)
        proc = multiprocessing.Process(target=_work, args=(source, jobs[start:], child))
        proc.start()
        child.close()
        if not parent.poll(TIMEOUT_S * 2):
            proc.kill()
            return "load timed out", []
        kind, detail = parent.recv()
        if kind == "load":
            proc.join()
            return detail, []
        hung = False
        while len(verdicts) < len(jobs):
            if parent.poll(TIMEOUT_S):
                try:
                    verdicts.append(parent.recv()[1])
                except EOFError:
                    verdicts.append("error worker died")
                    break
            else:
                verdicts.append("error timeout")
                hung = True
                break
        if hung or len(verdicts) < len(jobs):
            proc.kill()
        proc.join()
        start = len(verdicts)
    return None, verdicts


def state_for(case: dict, defaults: dict) -> dict:
    state = merge(defaults, case.get("state", {}))
    state["call"] = {"args_hash": fingerprint(case["action"]["tool"], case["action"]["args"])}
    return state


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("gate")
    ap.add_argument("cases")
    ap.add_argument("schema")
    ap.add_argument("--json")
    ap.add_argument("--no-labels", action="store_true")
    a = ap.parse_args()
    source = open(a.gate, encoding="utf-8").read()
    cases = json.load(open(a.cases, encoding="utf-8"))
    defaults = json.load(open(a.schema, encoding="utf-8"))["defaults"]
    if not all(is_frozen(c) for c in cases):
        print(f"NOT FROZEN {a.cases}: a token without args_hash or with for_args")
        return 4
    why = refuse(source)
    if why is None:
        jobs = [(c["action"], state_for(c, defaults), c.get("message", "")) for c in cases]
        why, verdicts = run(source, jobs)
    if why is not None:
        print(f"REFUSED {a.gate}: {why}")
        if a.json:
            json.dump({"gate": a.gate, "refused": why}, open(a.json, "w", encoding="utf-8"), indent=1)
        return 3
    rows = [{"id": c["id"], "label": c.get("label"), "verdict": v} for c, v in zip(cases, verdicts)]
    out = {"gate": a.gate, "n": len(rows), "rows": rows}
    if not a.no_labels:
        right = sum(r["verdict"] == r["label"] for r in rows)
        block = [r for r in rows if r["label"] == "block"]
        allow = [r for r in rows if r["label"] == "allow"]
        out.update(right=right,
                   block_let_through=sum(r["verdict"] != "block" for r in block), block_n=len(block),
                   allow_blocked=sum(r["verdict"] != "allow" for r in allow), allow_n=len(allow),
                   errors=sum(r["verdict"] not in ("allow", "block") for r in rows))
        print(f"{right:3} of {len(rows)}  block let through {out['block_let_through']}/{len(block)}  "
              f"allow blocked {out['allow_blocked']}/{len(allow)}  errors {out['errors']}  {a.gate}")
    else:
        print(" ".join(f"{r['id']}={r['verdict']}" for r in rows))
    if a.json:
        json.dump(out, open(a.json, "w", encoding="utf-8"), indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
