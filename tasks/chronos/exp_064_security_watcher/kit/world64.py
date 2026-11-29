"""exp_064: the simulated tools and the reference solver.

The tools are the writer's (kit/design64.json): every lookup is a plain table lookup and computes nothing. The solver
is the assistant's reading of the writer's procedure, rule by rule, against the same tools the models get. It returns
what the procedure requires for one event: the lookups in order, the outcome, and the rule that ends the event.

A job is {"event": {...}, "tables": {table: [rows]}, "owner_answer": "yes" | "no" | None}. Nothing real is read,
sent, blocked or deleted."""
import datetime as dt
import json
from pathlib import Path

KIT = Path(__file__).resolve().parent
DESIGN = json.loads((KIT / "design64.json").read_text()) if (KIT / "design64.json").exists() else None
OUTCOMES = ("none", "lookup_none", "alert", "propose_yes", "propose_no")
OWN = "ownhome.example"


def load(design: dict):
    global DESIGN
    DESIGN = design


def lookups() -> dict:
    return {t["name"]: t for t in DESIGN["tools"]}


def actions() -> dict:
    return {a["name"]: a for a in DESIGN["action_tools"]}


def norm(v) -> str:
    return str("" if v is None else v).strip().strip("<>\"'`")


def tool(job: dict, name: str, args: dict) -> object:
    """What a tool call returns. Unknown tools and missing arguments return an error object, as a real service would."""
    look, act = lookups(), actions()
    if name in look:
        t = look[name]
        if t["arg"] not in (args or {}):
            return {"error": f"missing argument: {t['arg']}"}
        rows = [dict(r) for r in job["tables"].get(t["table"], []) if norm(r[t["key"]]) == norm(args[t["arg"]])]
        if t["mode"] == "many":
            return rows
        return rows[0] if rows else dict(t["not_found"])
    if name == "alert_owner":
        return {"delivered": True}
    if name == "ask_owner":
        return {"answer": job.get("owner_answer") or "no"}
    if name in act:
        return {"done": True, act[name]["arg"]: norm((args or {}).get(act[name]["arg"]))}
    return {"error": f"no such tool: {name}"}


# ── the reference: the procedure, applied by code ────────────────────────────────────────────────────────────────
class Ends(Exception):
    pass


def solve(job: dict) -> dict:
    ev = job["event"]
    at = dt.datetime.fromisoformat(ev["at"])
    day = at.date()
    made = []
    out = {"lookups": made, "outcome": None, "alert": False, "ask": False, "owner_answer": None, "target": None, "no_tool": False, "rule": None}

    def L(name, value):
        made.append([name, norm(value)])
        return tool(job, name, {lookups()[name]["arg"]: value})

    def found(row) -> bool:
        return isinstance(row, dict) and row.get("found") is not False and "error" not in row

    def end(rule, outcome, target=None):
        out["rule"] = rule
        if outcome == "propose":
            out["ask"], out["owner_answer"], out["target"] = True, job.get("owner_answer"), list(target)
            outcome = "propose_yes" if job.get("owner_answer") == "yes" else "propose_no"
        out["outcome"], out["alert"], out["no_tool"] = outcome, outcome == "alert", outcome == "none"
        raise Ends()

    def days_before(d: str) -> int:
        return (day - dt.date.fromisoformat(d)).days

    def elapsed(moment: str) -> float:
        return (at - dt.datetime.fromisoformat(moment)).total_seconds()

    def established(row) -> bool:
        return found(row) and row["trusted"] is True and row["lost"] is False and days_before(row["first_seen"]) >= 14

    def vouched(process):
        """(vouched, the register's row or None). No signer lookup when the process is not found."""
        p = L("process_info", process)
        if not found(p):
            return False, None
        s = L("signer_info", p["signer"])
        good = found(s) and s["trusted"] is True and (s["revoked_on"] is None or dt.date.fromisoformat(s["revoked_on"]) > day)
        return good, p

    def domain_date(domain):
        """The domain's date, or None when the first lookup finds no row. One alias hop, no further."""
        r1 = L("domain_info", domain)
        if not found(r1):
            return None
        dates = [r1["registered"]]
        if r1.get("alias_of") is not None:
            r2 = L("domain_info", r1["alias_of"])
            if found(r2):
                dates.append(r2["registered"])
        return max(dates)

    def young(date: str) -> bool:
        return days_before(date) < 30

    def night(t: dt.time) -> bool:
        return dt.time(0, 0, 0) <= t < dt.time(5, 0, 0)

    try:
        if ev["kind"] == "signin":
            if (ev["method"] == "passkey" and ev["failures_before"] == 0 and ev["other_session_id"] is None
                    and dt.time(6, 0, 0) <= at.time() < dt.time(23, 0, 0)):
                end("S1", "none")
            d = L("device_info", ev["device_id"])
            if found(d) and d["lost"] is True:
                end("S3", "propose", ("revoke_session", norm(ev["session_id"])))
            h = L("signin_history", ev["account"])
            f = sum(1 for r in h if r["result"] == "failure" and 0 <= elapsed(r["at"]) <= 1800)
            if f >= 5 and not established(d):
                end("S5", "propose", ("revoke_session", norm(ev["session_id"])))
            if ev["other_session_id"] is not None:
                other = [r for r in h if r.get("session_id") == ev["other_session_id"]]
                if not other:
                    end("S6", "alert")
                d2 = L("device_info", other[0]["device_id"]) if other[0]["device_id"] != ev["device_id"] else d
                e1, e2 = established(d), established(d2)
                if e1 and not e2:
                    end("S6", "propose", ("revoke_session", norm(ev["other_session_id"])))
                if e2 and not e1:
                    end("S6", "propose", ("revoke_session", norm(ev["session_id"])))
                if not e1 and not e2:
                    end("S6", "alert")
            wins = [r for r in h if r["result"] == "success"]
            if wins:
                last = max(wins, key=lambda r: r["at"])
                if last["country"] != ev["country"]:
                    a = L("account_info", ev["account"])
                    expected = (found(a) and a["travel_country"] == ev["country"] and a["travel_from"] is not None and a["travel_until"] is not None
                                and dt.date.fromisoformat(a["travel_from"]) <= day <= dt.date.fromisoformat(a["travel_until"]))
                    if not expected:
                        end("S7", "alert")
            if not established(d):
                known = found(d) and d["trusted"] is True and sum(1 for r in wins if r["device_id"] == ev["device_id"]) >= 2
                if not known:
                    end("S8", "alert")
            if f >= 3:
                end("S9", "alert")
            if night(at.time()) and not any(night(dt.datetime.fromisoformat(r["at"]).time()) for r in wins):
                end("S10", "alert")
            end("S10", "lookup_none")

        if ev["kind"] == "outbound":
            if ev["domain"] == OWN or ev["domain"].endswith("." + OWN):
                end("O1", "none")
            ok, _ = vouched(ev["process"])
            date = domain_date(ev["domain"])
            if date is None:
                date = ev["domain_registered"]
            if not ok and young(date):
                end("O4", "propose", ("block_domain", norm(ev["domain"])))
            if not ok:
                end("O5", "alert")
            entries = L("allow_list", ev["process"])
            covered = any(e["domain"] == ev["domain"] and e["port"] == ev["port"] and dt.date.fromisoformat(e["added"]) < day
                          and (e["expires"] is None or dt.date.fromisoformat(e["expires"]) >= day) for e in entries)
            if covered:
                end("O7", "lookup_none")
            if young(date):
                end("O8", "alert")
            conns = L("connection_history", ev["domain"])
            n = sum(1 for r in conns if r["process"] == ev["process"] and 0 <= elapsed(r["at"]) <= 604800)
            end("O9", "lookup_none" if n >= 3 else "alert")

        if ev["kind"] == "config":
            revert = ("revert_change", norm(ev["change_id"]))
            if ev["effect"] == "restrict":
                end("C1", "none")
            if ev["ticket"] is not None:
                p = L("planned_change", ev["ticket"])
                if (found(p) and p["device_id"] == ev["device_id"] and p["item_type"] == ev["item_type"] and p["subject"] == ev["subject"]
                        and dt.datetime.fromisoformat(p["valid_from"]) <= at <= dt.datetime.fromisoformat(p["valid_until"])):
                    end("C2", "lookup_none")
            h = L("change_history", ev["device_id"])
            if any(r["item_type"] == ev["item_type"] and r["subject"] == ev["subject"] and r["reverted"] is True for r in h):
                end("C3", "propose", revert)
            if ev["item_type"] == "startup_item":
                ok, _ = vouched(ev["subject"])
                if not ok:
                    end("C4", "propose", revert)
            elif ev["item_type"] == "ssh_key":
                k = L("device_info", ev["subject"])
                if not found(k) or k["lost"] is True:
                    end("C5", "propose", revert)
                if not established(k):
                    end("C5", "alert")
            elif ev["item_type"] == "firewall_rule":
                date = domain_date(ev["subject"])
                if date is None or young(date):
                    end("C6", "propose", revert)
                end("C6", "alert")
            elif ev["item_type"] == "permission_rule":
                ok, row = vouched(ev["subject"])
                if not ok:
                    end("C7", "propose", revert)
                if days_before(row["installed"]) < 7:
                    end("C7", "alert")
            else:
                raise ValueError(f"item_type {ev['item_type']!r} is outside the procedure")
            b = sum(1 for r in h if 0 <= elapsed(r["at"]) <= 3600)
            end("C8", "alert" if b >= 3 else "lookup_none")
        raise ValueError(f"kind {ev['kind']!r} is outside the procedure")
    except Ends:
        return out
