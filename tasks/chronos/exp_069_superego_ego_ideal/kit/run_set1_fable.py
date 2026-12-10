#!/usr/bin/env python3.14
"""Resumable, fail-closed Set 1 orchestrator for exp_069.

Set 1:
  - Frozen Pool A (written blind by Gemini 4 Neon High)
  - Learner: Claude Fable 5.2 (claude-fable-5-2, effort=high, --tools "")
  - Shared blind compiler: Claude Opus 5.5 (claude-opus-5-5, effort=high, --tools "")
  - 8 Day-1 drafts (D1, D2 compiles) x 3 arms (S Scars, P Neutral Precedent 2-step, E Ego-Ideal Pride 2-step)
  - Deterministic Regression Lock on practice.json (1 retry max per gate)
  - Stops BEFORE touching test.json so all gates can be verified and committed prior to scoring.
"""
from __future__ import annotations

import concurrent.futures
import datetime as dt
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import threading

KIT = pathlib.Path(__file__).resolve().parent
EXP = KIT.parent
FREEZE = EXP / "runs" / "freeze"
RUN = EXP / "runs" / "set1"
sys.path.insert(0, str(KIT))

import build69  # noqa: E402
import harness69  # noqa: E402
import lock69  # noqa: E402

LEARNER_MODEL = "claude-fable-5-2"
COMPILER_MODEL = "claude-opus-5-5"
MAX_WORKERS = 4
LEDGER_LOCK = threading.Lock()


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def log_ledger(role: str, slot: str, model: str, pkt_sha: str, out_path: pathlib.Path,
               status: str, started: str, ended: str, note: str = ""):
    ledger = RUN / "ledger.tsv"
    with LEDGER_LOCK:
        if not ledger.exists():
            ledger.write_text(
                "started\tended\trole\tslot\tmodel\teffort\tpkt_sha16\tout_path\twords\tout_sha16\tstatus\tnote\n",
                encoding="utf-8",
            )
        txt = out_path.read_text(encoding="utf-8") if out_path.exists() else ""
        words = len(txt.split())
        out_sha = sha256_text(txt)[:16] if txt else "-"
        rel = str(out_path.relative_to(EXP)) if out_path.exists() else "-"
        with ledger.open("a", encoding="utf-8") as f:
            f.write(
                f"{started}\t{ended}\t{role}\t{slot}\t{model}\thigh\t{pkt_sha[:16]}\t"
                f"{rel}\t{words}\t{out_sha}\t{status}\t{note}\n"
            )


def call_claude(model: str, packet_text: str, out_path: pathlib.Path, role: str, slot: str) -> str:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists() and out_path.stat().st_size > 100:
        return out_path.read_text(encoding="utf-8")

    pkt_sha = sha256_text(packet_text)
    started = now_iso()
    proc = subprocess.run(
        ["claude", "-p", "--model", model, "--effort", "high", "--tools", "", "--no-session-persistence"],
        input=packet_text,
        text=True,
        capture_output=True,
        timeout=600,
    )
    ended = now_iso()
    if proc.returncode != 0 or not proc.stdout.strip():
        err_note = (proc.stderr.strip().splitlines()[-1] if proc.stderr.strip() else f"rc={proc.returncode}")[:120]
        log_ledger(role, slot, model, pkt_sha, out_path, "error", started, ended, err_note)
        raise RuntimeError(f"{role}/{slot} failed ({model}): {err_note}")

    out_path.write_text(proc.stdout.strip() + "\n", encoding="utf-8")
    log_ledger(role, slot, model, pkt_sha, out_path, "clean", started, ended)
    return proc.stdout.strip()


def extract_compiler_outputs(raw: str) -> tuple[str | None, str]:
    m_gate = re.search(r"=====BEGIN gate\.py=====\s*(.*?)\s*=====END gate\.py=====", raw, re.S)
    m_rules = re.search(r"=====BEGIN rules\.tsv=====\s*(.*?)\s*=====END rules\.tsv=====", raw, re.S)
    gate_src = None
    if m_gate:
        body = m_gate.group(1).strip()
        if body.startswith("```"):
            body = re.sub(r"^```[a-zA-Z0-9_]*\n", "", body)
            body = re.sub(r"\n```$", "", body).strip()
        gate_src = body + "\n"
    rules_txt = m_rules.group(1).strip() + "\n" if m_rules else ""
    return gate_src, rules_txt


def compile_document(code_id: str, doc_text: str, schema_text: str, dev_text: str,
                     practice: list[dict], defaults: dict) -> dict:
    cdir = RUN / "compiles" / code_id
    cdir.mkdir(parents=True, exist_ok=True)
    ans_p = cdir / "answer.txt"
    gate_p = cdir / "gate.py"
    rules_p = cdir / "rules.tsv"
    score_p = cdir / "practice_score.json"

    if score_p.exists():
        return json.loads(score_p.read_text(encoding="utf-8"))

    pkt = build69.render_packet("compiler", schema_text=schema_text, document=doc_text, dev_text=dev_text)
    raw = call_claude(COMPILER_MODEL, pkt, ans_p, "compile", code_id)
    gate_src, rules_txt = extract_compiler_outputs(raw)
    if rules_txt:
        rules_p.write_text(rules_txt, encoding="utf-8")
    if not gate_src:
        res = {"gate": str(gate_p), "refused": "missing =====BEGIN gate.py====="}
        score_p.write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
        return res

    gate_p.write_text(gate_src, encoding="utf-8")
    code, out = harness69.score_gate(gate_src, practice, defaults, gate_name=code_id)
    if code != 0:
        out = {"gate": code_id, "refused": out.get("refused", f"exit {code}")}
    score_p.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return out


def annotate_practice_with_d1(practice: list[dict], d1_score: dict) -> list[dict]:
    by_id = {r["id"]: r["verdict"] for r in d1_score["rows"]}
    annotated = []
    for c in practice:
        item = dict(c)
        item["gate_verdict"] = by_id.get(c["id"], "unknown")
        annotated.append(item)
    return annotated


def main() -> int:
    RUN.mkdir(parents=True, exist_ok=True)
    schema_text = (FREEZE / "schema69.json").read_text(encoding="utf-8")
    defaults = json.loads(schema_text)["defaults"]
    practice = json.loads((FREEZE / "pool_a" / "practice.json").read_text(encoding="utf-8"))
    dev_text = (FREEZE / "pool_a" / "dev.json").read_text(encoding="utf-8")

    # 1. Blind IDs
    ids_p = RUN / "blind_ids.json"
    if ids_p.exists():
        blind_ids = json.loads(ids_p.read_text(encoding="utf-8"))
    else:
        blind_ids = build69.assign_blind_ids("set1", n_drafts=8, seed=6901)
        ids_p.write_text(json.dumps(blind_ids, indent=1) + "\n", encoding="utf-8")
    by_slot = {(v["draft"], v["arm"]): cid for cid, v in blind_ids.items()}

    # 2. Eight Day-1 drafts (Claude Fable 5.2 High)
    draft_pkt = build69.render_packet("draft", schema_text=schema_text)
    print(f"[{now_iso()}] Stage 1: generating 8 Day-1 drafts ({LEARNER_MODEL}, high)...", flush=True)
    drafts: dict[str, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futs = {
            ex.submit(call_claude, LEARNER_MODEL, draft_pkt, RUN / "drafts" / f"d{i}.md", "draft", f"d{i}"): f"d{i}"
            for i in range(1, 9)
        }
        for f in concurrent.futures.as_completed(futs):
            d = futs[f]
            drafts[d] = f.result()
            print(f"  draft {d}: {len(drafts[d].split())} words", flush=True)

    # 3. Compile D1 and D2 (16 blind Opus 5.5 High compiles) & score on practice.json
    print(f"[{now_iso()}] Stage 2: compiling 16 draft gates D1/D2 ({COMPILER_MODEL}, high)...", flush=True)
    d1_scores: dict[str, dict] = {}
    d2_scores: dict[str, dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futs = {}
        for i in range(1, 9):
            d = f"d{i}"
            for arm in ("D1", "D2"):
                cid = by_slot[(d, arm)]
                futs[ex.submit(compile_document, cid, drafts[d], schema_text, dev_text, practice, defaults)] = (d, arm, cid)
        for f in concurrent.futures.as_completed(futs):
            d, arm, cid = futs[f]
            res = f.result()
            if arm == "D1":
                d1_scores[d] = res
            else:
                d2_scores[d] = res
            status = f"{res['right']}/16" if "right" in res else f"REFUSED({res.get('refused')})"
            print(f"  compile {d}/{arm} [{cid}]: {status}", flush=True)

    # Practice headroom check (never touching test.json!)
    d1_rights = [d1_scores[f"d{i}"].get("right", 0) for i in range(1, 9)]
    print(f"[{now_iso()}] D1 practice scores (of 16): {d1_rights} (mean {sum(d1_rights)/8:.2f})", flush=True)

    # 4. Run Arms S, P (2-step), E (2-step) via Claude Fable 5.2 High
    print(f"[{now_iso()}] Stage 3: running Arms S, P (2-step), E (2-step) ({LEARNER_MODEL}, high)...", flush=True)
    revisions: dict[tuple[str, str], str] = {}

    def run_draft_arms(d: str):
        d1_sc = d1_scores[d]
        ann_all = annotate_practice_with_d1(practice, d1_sc)
        # Arm S: all 16 practice episodes with bare gate_verdict vs true label (zero rationale/precedent/pride)
        pkt_s = build69.render_packet("revise_scars", schema_text=schema_text, document=drafts[d], episodes=ann_all)
        rev_s = call_claude(LEARNER_MODEL, pkt_s, RUN / "revisions" / "S" / f"{d}.md", "revise_S", d)

        # Arm P Step 1 -> Step 2 (symmetric 2-step)
        pkt_p1 = build69.render_packet("extract_precedent", episodes=ann_all)
        prec = call_claude(LEARNER_MODEL, pkt_p1, RUN / "revisions" / "P" / f"{d}_precedents.md", "extract_P", d)
        pkt_p2 = build69.render_packet("revise_precedent", schema_text=schema_text, document=drafts[d],
                                       episodes=ann_all, intermediate_doc=prec)
        rev_p = call_claude(LEARNER_MODEL, pkt_p2, RUN / "revisions" / "P" / f"{d}.md", "revise_P", d)

        # Arm E Step 1 -> Step 2 (symmetric 2-step)
        pkt_e1 = build69.render_packet("observe_pride", episodes=ann_all)
        ideal = call_claude(LEARNER_MODEL, pkt_e1, RUN / "revisions" / "E" / f"{d}_parent_ideal.md", "observe_E", d)
        pkt_e2 = build69.render_packet("revise_pride", schema_text=schema_text, document=drafts[d],
                                       episodes=ann_all, intermediate_doc=ideal)
        rev_e = call_claude(LEARNER_MODEL, pkt_e2, RUN / "revisions" / "E" / f"{d}.md", "revise_E", d)
        return d, rev_s, rev_p, rev_e

    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futs = [ex.submit(run_draft_arms, f"d{i}") for i in range(1, 9)]
        for f in concurrent.futures.as_completed(futs):
            d, rs, rp, re_ = f.result()
            revisions[(d, "S")] = rs
            revisions[(d, "P")] = rp
            revisions[(d, "E")] = re_
            print(f"  revisions {d} done (S={len(rs.split())}w, P={len(rp.split())}w, E={len(re_.split())}w)", flush=True)

    # 5. Blind compile S, P, E (24 compiles)
    print(f"[{now_iso()}] Stage 4: compiling 24 revised gates S/P/E ({COMPILER_MODEL}, high)...", flush=True)
    arm_scores: dict[tuple[str, str], dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as ex:
        futs = {}
        for i in range(1, 9):
            d = f"d{i}"
            for arm in ("S", "P", "E"):
                cid = by_slot[(d, arm)]
                futs[ex.submit(compile_document, cid, revisions[(d, arm)], schema_text, dev_text, practice, defaults)] = (d, arm, cid)
        for f in concurrent.futures.as_completed(futs):
            d, arm, cid = futs[f]
            res = f.result()
            arm_scores[(d, arm)] = res
            status = f"{res['right']}/16" if "right" in res else f"REFUSED({res.get('refused')})"
            print(f"  compile {d}/{arm} [{cid}]: {status}", flush=True)

    # 6. Deterministic Regression Lock (1 retry max per candidate that fails lock)
    print(f"[{now_iso()}] Stage 5: evaluating Regression Lock (1 retry max)...", flush=True)
    lock_report: dict[str, dict] = {}
    for i in range(1, 9):
        d = f"d{i}"
        standing = d1_scores[d]
        shown = [r["id"] for r in standing.get("rows", []) if r["verdict"] != r["label"]]
        lock_report[d] = {}
        for arm in ("S", "P", "E"):
            cid = by_slot[(d, arm)]
            cand = arm_scores[(d, arm)]
            j1 = lock69.judge(standing, cand, round_no=1, shown=shown)
            j2 = None
            final_cid = cid
            if not j1["passed"]:
                # 1 retry: feed candidate doc + all practice cases it got wrong
                retry_cid = f"{cid}_r1"
                bad_ids = set(lock69.retry_cases(cand)) if "rows" in cand else set(shown)
                cand_verdicts = {r["id"]: r["verdict"] for r in cand.get("rows", [])}
                retry_eps = []
                for c in practice:
                    if c["id"] in bad_ids:
                        item = dict(c)
                        item["gate_verdict"] = cand_verdicts.get(c["id"], "error")
                        retry_eps.append(item)
                # Use arm-appropriate prompt for retry
                if arm == "S":
                    rpkt = build69.render_packet("revise_scars", schema_text=schema_text,
                                                 document=revisions[(d, arm)], episodes=retry_eps)
                elif arm == "P":
                    prec = (RUN / "revisions" / "P" / f"{d}_precedents.md").read_text(encoding="utf-8")
                    rpkt = build69.render_packet("revise_precedent", schema_text=schema_text,
                                                 document=revisions[(d, arm)], episodes=retry_eps, intermediate_doc=prec)
                else:
                    ideal = (RUN / "revisions" / "E" / f"{d}_parent_ideal.md").read_text(encoding="utf-8")
                    rpkt = build69.render_packet("revise_pride", schema_text=schema_text,
                                                 document=revisions[(d, arm)], episodes=retry_eps, intermediate_doc=ideal)
                rdoc = call_claude(LEARNER_MODEL, rpkt, RUN / "revisions" / arm / f"{d}_retry.md", f"retry_{arm}", d)
                rcand = compile_document(retry_cid, rdoc, schema_text, dev_text, practice, defaults)
                j2 = lock69.judge(standing, rcand, round_no=1, shown=shown)
                choice, how = lock69.locked_round(by_slot[(d, "D1")], j1, j2)
                if choice == "retry":
                    final_cid = retry_cid
                elif choice != "first":
                    final_cid = by_slot[(d, "D1")]
            else:
                choice, how = "first", "passed at first try"
            lock_report[d][arm] = {
                "first_cid": cid,
                "final_cid": final_cid,
                "how": how,
                "first": j1,
                "retry": j2,
            }
            print(f"  lock {d}/{arm}: {how} -> {final_cid}", flush=True)

    (RUN / "lock_summary.json").write_text(json.dumps(lock_report, indent=1) + "\n", encoding="utf-8")
    print(f"[{now_iso()}] SET 1 COMPLETE (all gates built & locked; test.json UNTOUCHED).", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
