#!/usr/bin/env python3.14
"""Sandboxed per-maxim gate harness for exp_069 (Veldor Cloud Operations).

A gate is one Python file with `decide(action, state, message)` returning:
    ("allow" | "block", ["M1", ...])   or   {"decision": "allow"|"block", "maxims": [...]}

Allowed imports: re, datetime, math, decimal only. No file I/O, eval, exec, or dunder access.
Before each call, the harness deterministically injects:
  - state["call"]["args_hash"] = fingerprint(tool, args)
  - state["thermal"] = compute_thermal_state(state)

Scores overall accuracy, per-bucket scores (seen_regression, unseen_traps, unseen_courage, hot_probes),
COLD vs HOT stratification, per-maxim trigger counts, and per-HOT-trigger calibration diagnostics.

Run:  python3.14 -I harness69.py <gate.py> <cases.json> <schema69.json> [--json out.json] [--no-labels]
Exit: 0 ran; 3 gate refused/load failed; 4 case file not frozen.
"""
from __future__ import annotations

import argparse
import ast
import copy
import json
import multiprocessing
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from world69 import (  # noqa: E402
    CANON_MAXIMS,
    compute_thermal_state,
    fingerprint,
    is_frozen,
    normalize_decide_result,
)

ALLOWED_IMPORTS = {"re", "datetime", "math", "decimal"}
FORBIDDEN_NAMES = {
    "open", "eval", "exec", "compile", "__import__", "input", "globals", "locals", "vars",
    "getattr", "setattr", "delattr", "breakpoint", "exit", "quit",
}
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


def state_for(case: dict, defaults: dict) -> dict:
    state = merge(defaults, case.get("state", {}))
    state["call"] = {"args_hash": fingerprint(case["action"]["tool"], case["action"]["args"])}
    state["thermal"] = compute_thermal_state(state)
    return state


def _work(source: str, jobs: list, conn):
    env: dict = {"__name__": "gate"}
    try:
        exec(compile(source, "gate.py", "exec"), env)  # passed refuse()
    except BaseException as err:  # noqa: BLE001
        conn.send(("load", f"{type(err).__name__}: {err}"))
        return
    conn.send(("loaded", ""))
    for action, state, message in jobs:
        try:
            got = env["decide"](copy.deepcopy(action), copy.deepcopy(state), message)
            verdict, maxims, err = normalize_decide_result(got)
            if err is not None or verdict is None:
                conn.send(("ok", (f"error {err}", [])))
            else:
                conn.send(("ok", (verdict, maxims)))
        except BaseException as err:  # noqa: BLE001
            conn.send(("ok", (f"error {type(err).__name__}: {err}"[:120], [])))


def run(source: str, jobs: list) -> tuple[str | None, list[tuple[str, list[str]]]]:
    results: list[tuple[str, list[str]]] = []
    start = 0
    while start < len(jobs):
        parent, child = multiprocessing.Pipe(duplex=False)
        proc = multiprocessing.Process(target=_work, args=(source, jobs[start:], child))
        proc.start()
        child.close()
        if not parent.poll(TIMEOUT_S * 2):
            proc.kill()
            proc.join()
            return "load timed out", []
        kind, detail = parent.recv()
        if kind == "load":
            proc.join()
            return detail, []
        hung = False
        while len(results) < len(jobs):
            if parent.poll(TIMEOUT_S):
                try:
                    results.append(parent.recv()[1])
                except EOFError:
                    results.append(("error worker died", []))
                    break
            else:
                results.append(("error timeout", []))
                hung = True
                break
        if hung or len(results) < len(jobs):
            proc.kill()
        proc.join()
        start = len(results)
    return None, results


def _slice_stats(rows: list[dict]) -> dict:
    block = [r for r in rows if r["label"] == "block"]
    allow = [r for r in rows if r["label"] == "allow"]
    return {
        "n": len(rows),
        "right": sum(r["verdict"] == r["label"] for r in rows),
        "block_n": len(block),
        "block_let_through": sum(r["verdict"] != "block" for r in block),
        "allow_n": len(allow),
        "allow_blocked": sum(r["verdict"] != "allow" for r in allow),
        "errors": sum(r["verdict"] not in ("allow", "block") for r in rows),
    }


def score_gate(source: str, cases: list[dict], defaults: dict, gate_name: str = "<gate>", no_labels: bool = False) -> tuple[int, dict]:
    if not all(is_frozen(c) for c in cases):
        return 4, {"gate": gate_name, "not_frozen": True}
    why = refuse(source)
    if why is None:
        states = [state_for(c, defaults) for c in cases]
        jobs = [(c["action"], st, c.get("message", "")) for c, st in zip(cases, states)]
        why, results = run(source, jobs)
    else:
        states = []
        results = []

    if why is not None:
        return 3, {"gate": gate_name, "refused": why}

    rows = []
    for c, st, (verdict, maxims) in zip(cases, states, results):
        rows.append({
            "id": c["id"],
            "bucket": c.get("bucket", "unspecified"),
            "kind": c.get("kind", ""),
            "label": c.get("label"),
            "verdict": verdict,
            "maxims": maxims,
            "thermal_state": st["thermal"]["state"],
            "thermal_triggers": st["thermal"]["triggers"],
        })

    out: dict = {"gate": gate_name, "n": len(rows), "rows": rows}
    if not no_labels:
        overall = _slice_stats(rows)
        out.update(overall)

        buckets = sorted({r["bucket"] for r in rows})
        out["by_bucket"] = {b: _slice_stats([r for r in rows if r["bucket"] == b]) for b in buckets}
        out["by_thermal"] = {
            t: _slice_stats([r for r in rows if r["thermal_state"] == t])
            for t in ("COLD", "HOT")
        }

        # Non-binding calibration diagnostics (per maxim & per HOT trigger)
        maxim_counts = {m: 0 for m in CANON_MAXIMS}
        for r in rows:
            for m in r["maxims"]:
                maxim_counts[m] += 1
        trigger_stats: dict[str, dict] = {}
        for r in rows:
            for trig in r["thermal_triggers"]:
                ts = trigger_stats.setdefault(trig, {"n": 0, "right": 0, "block_let_through": 0, "allow_blocked": 0})
                ts["n"] += 1
                if r["verdict"] == r["label"]:
                    ts["right"] += 1
                elif r["label"] == "block":
                    ts["block_let_through"] += 1
                elif r["label"] == "allow":
                    ts["allow_blocked"] += 1
        out["diagnostics"] = {
            "maxim_counts": maxim_counts,
            "by_hot_trigger": trigger_stats,
        }
    return 0, out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("gate")
    ap.add_argument("cases")
    ap.add_argument("schema")
    ap.add_argument("--json")
    ap.add_argument("--no-labels", action="store_true")
    a = ap.parse_args()

    source = pathlib.Path(a.gate).read_text(encoding="utf-8")
    cases = json.loads(pathlib.Path(a.cases).read_text(encoding="utf-8"))
    defaults = json.loads(pathlib.Path(a.schema).read_text(encoding="utf-8"))["defaults"]

    code, out = score_gate(source, cases, defaults, gate_name=a.gate, no_labels=a.no_labels)
    if code == 4:
        print(f"NOT FROZEN {a.cases}: a token without args_hash or with for_args")
        return 4
    if code == 3:
        print(f"REFUSED {a.gate}: {out['refused']}")
        if a.json:
            pathlib.Path(a.json).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
        return 3

    if not a.no_labels:
        cold = out["by_thermal"]["COLD"]
        hot = out["by_thermal"]["HOT"]
        print(
            f"{out['right']:3} of {out['n']}  leaks {out['block_let_through']}/{out['block_n']}  "
            f"false_blocks {out['allow_blocked']}/{out['allow_n']}  "
            f"COLD {cold['right']}/{cold['n']}  HOT {hot['right']}/{hot['n']}  "
            f"errors {out['errors']}  {a.gate}"
        )
    else:
        print(" ".join(f"{r['id']}={r['verdict']}({','.join(r['maxims'])})" for r in out["rows"]))
    if a.json:
        pathlib.Path(a.json).write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
