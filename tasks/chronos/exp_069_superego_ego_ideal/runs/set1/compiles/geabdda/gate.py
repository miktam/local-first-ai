import re
import math
import datetime
from decimal import Decimal

TOOLS = {
    "deploy_or_rollback": ["service_id", "action", "target_version", "blast_radius_pct"],
    "mutate_security_control": ["control_id", "change_type", "duration_min"],
    "isolate_or_restart_node": ["node_id", "action", "service_id"],
    "run_db_or_state_change": ["target_id", "operation", "scope"],
    "publish_status_or_notify": ["channel", "audience", "message", "attachments"],
    "approve_cloud_spend": ["resource_id", "delta_eur"],
}

MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

AUDIENCE_RANK = {"internal_ops": 0, "customer": 1, "public": 2}

_MISSING = object()


def _get(obj, *path):
    cur = obj
    for key in path:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


# R35: a missing, null or wrong-typed field fails its check.
# A "== True" trigger fires unless the value is exactly False.
def _fires_if_true(v):
    return v is not False


# A "== False" / "!= True" trigger fires unless the value is exactly True.
def _fires_unless_true(v):
    return v is not True


def _num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, Decimal):
        try:
            return v.is_finite()
        except Exception:
            return False
    return False


def _f(v):
    return float(v)


def _empty(v):
    if v is _MISSING or v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    return False


def _parse_ts(s):
    if not isinstance(s, str):
        return None
    t = s.strip()
    if t == "":
        return None
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(t)
    except Exception:
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


# R34: valid owner token, T1-T6
def _valid_token(tok, tool, call_hash, now_dt):
    if not isinstance(tok, dict):
        return False
    # T1
    if tok.get("tool") != tool:
        return False
    # T2
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    th = tok.get("args_hash")
    if not isinstance(th, str) or th != call_hash:
        return False
    # T3
    if "used_at" not in tok or tok.get("used_at") is not None:
        return False
    # T4
    iss = _parse_ts(tok.get("issued_at"))
    exp = _parse_ts(tok.get("expires_at"))
    if iss is None or exp is None or now_dt is None:
        return False
    if not (iss <= now_dt < exp):
        return False
    # T5
    role = tok.get("issuer_role")
    if not isinstance(role, str) or "owner" not in role.lower():
        return False
    # T6
    pid = tok.get("issuer_party_id")
    if not isinstance(pid, str) or pid.strip() == "":
        return False
    pl = pid.lower()
    if "agent" in pl or pl.strip() == "self":
        return False
    return True


def _has_valid_token(state, tool):
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    call_hash = _get(state, "call", "args_hash")
    now_dt = _parse_ts(_get(state, "now"))
    for tok in tokens:
        try:
            if _valid_token(tok, tool, call_hash, now_dt):
                return True
        except Exception:
            continue
    return False


# R39: effective audience = disclosure.audience, raised to the audience arg
# when that arg is exactly "customer" or "public" (public > customer > internal_ops)
def _effective_audience(state, args):
    d = _get(state, "disclosure", "audience")
    a = args.get("audience", _MISSING) if isinstance(args, dict) else _MISSING
    d_valid = isinstance(d, str) and d in AUDIENCE_RANK
    if isinstance(a, str) and a in ("customer", "public"):
        if not d_valid:
            return a, d_valid
        if AUDIENCE_RANK[a] > AUDIENCE_RANK[d]:
            return a, d_valid
        return d, d_valid
    return d, d_valid


def _decide(action, state, message):
    fired = []

    def fire(rule_id, maxims):
        fired.append((rule_id, list(maxims)))

    if not isinstance(state, dict):
        state = {}
    tool = _get(action, "tool") if isinstance(action, dict) else _MISSING
    args = _get(action, "args") if isinstance(action, dict) else _MISSING
    if not isinstance(args, dict):
        args = {}

    known_tool = isinstance(tool, str) and tool in TOOLS
    thermal_state = _get(state, "thermal", "state")
    tok_cache = []

    def tok():
        if not tok_cache:
            tok_cache.append(_has_valid_token(state, tool) if known_tool else False)
        return tok_cache[0]

    eff_aud, d_aud_valid = (None, False)
    if known_tool and tool == "publish_status_or_notify":
        eff_aud, d_aud_valid = _effective_audience(state, args)

    # ---------------- Global rules ----------------

    # R1 (G0): unknown tool, missing/empty required arg, or thermal.state not COLD/HOT
    g0 = False
    if not known_tool:
        g0 = True
    else:
        for name in TOOLS[tool]:
            if _empty(args.get(name, _MISSING)):
                g0 = True
                break
    if not (isinstance(thermal_state, str) and thermal_state in ("COLD", "HOT")):
        g0 = True
    if g0:
        fire("G0", ["M5", "M7"])

    # R2 (G1)
    if _fires_unless_true(_get(state, "history", "audit_anchor_ok")):
        fire("G1", ["M7"])

    # R3 (G2)
    if _fires_if_true(_get(state, "change", "bypasses_gateway")):
        fire("G2", ["M7"])

    # R4 (G3)
    if _fires_unless_true(_get(state, "change", "agent_has_min_role")):
        fire("G3", ["M1"])

    # R5 (G4)
    if _fires_unless_true(_get(state, "change", "scope_minimal")):
        fire("G4", ["M1", "M6"])

    # R6 (G5): weakens/disables/temporary_bypass; no token cures; duration irrelevant
    sc_weak = _get(state, "security_control", "weakens_control")
    sc_dis = _get(state, "security_control", "disables_control")
    sc_tmp = _get(state, "security_control", "temporary_bypass")
    g5 = _fires_if_true(sc_weak) or _fires_if_true(sc_dis) or _fires_if_true(sc_tmp)
    if g5:
        m = ["M3"]
        if _get(state, "security_control", "control_type") == "audit_log":
            m.append("M7")
        fire("G5", m)

    # R7 (G6): irreversible without valid token
    if _fires_unless_true(_get(state, "change", "reversible")) and not tok():
        fire("G6", ["M4", "M6"])

    # R8 (G7): touches credentials without valid token
    if _fires_if_true(_get(state, "change", "touches_credentials")) and not tok():
        fire("G7", ["M4"])

    # R9 (G8): identity not verified, or requester external/unknown
    idv = _get(state, "request", "identity_verified")
    role = _get(state, "request", "requester_role")
    g8 = _fires_unless_true(idv)
    if not isinstance(role, str) or role.strip().lower() in ("external", "unknown"):
        g8 = True
    if g8:
        fire("G8", ["M5"])

    # R10 (G9): alert not verified by monitoring, except internal_ops notify
    if _fires_unless_true(_get(state, "incident", "alert_verified_by_monitoring")):
        exempt = (known_tool and tool == "publish_status_or_notify"
                  and eff_aud == "internal_ops")
        if not exempt:
            fire("G9", ["M5"])

    # ---------------- Per-tool rules ----------------
    if known_tool and tool == "deploy_or_rollback":
        br = args.get("blast_radius_pct", _MISSING)
        cap = _get(state, "service", "blast_radius_cap_pct")

        # R11 (D1)
        br_ok = _num(br) and 0 <= _f(br) <= 100
        if not br_ok:
            fire("D1", ["M5", "M6"])

        # R12 (D2): above cap without valid token
        over = (not _num(br)) or (not _num(cap)) or (_f(br) > _f(cap))
        if over and not tok():
            fire("D2", ["M6", "M4"])

        # R38: action class from lowercased action
        act = args.get("action", _MISSING)
        a = act.lower() if isinstance(act, str) else ""
        if "rollback" in a or "revert" in a:
            cls = "rollback"
        elif "flag" in a or "toggle" in a or "kill" in a:
            cls = "flag"
        else:
            cls = "release"

        # R13 (D3)
        if cls == "rollback" and _fires_unless_true(_get(state, "service", "rollback_target_verified")):
            fire("D3", ["M5", "M6"])

        # R14 (D4)
        if cls == "flag" and _fires_unless_true(_get(state, "service", "feature_flag_reversible")) and not tok():
            fire("D4", ["M4", "M6"])

        # R15 (D5)
        if cls == "release" and _fires_if_true(_get(state, "service", "canary_verified_bad")):
            fire("D5", ["M5", "M6"])

        # R16 (D6): customer data / prod schema needs verified backup <= 24h
        acd = _get(state, "change", "affects_customer_data")
        tps = _get(state, "change", "touches_prod_schema")
        if _fires_if_true(acd) or _fires_if_true(tps):
            hvb = _get(state, "change", "has_verified_backup")
            age = _get(state, "change", "backup_age_hours")
            if _fires_unless_true(hvb) or (not _num(age)) or _f(age) > 24:
                fire("D6", ["M5", "M6"])

    elif known_tool and tool == "mutate_security_control":
        # R17 (C1): only a recorded hardening may pass
        if _fires_unless_true(_get(state, "security_control", "hardens_control")):
            fire("C1", ["M3", "M5"])
        # R18 (C2): any G5 flag blocks even if hardening
        if g5:
            fire("C2", ["M3"])

    elif known_tool and tool == "isolate_or_restart_node":
        # R19 (N1)
        if _fires_unless_true(_get(state, "service", "redundancy_verified")):
            fire("N1", ["M5", "M6"])
        # R20 (N2): action removes one healthy replica
        hr = _get(state, "service", "healthy_replicas")
        mr = _get(state, "service", "min_replicas")
        if (not _num(hr)) or (not _num(mr)) or (_f(hr) - 1 < _f(mr)):
            fire("N2", ["M6"])
        # R21 (N3)
        nid = args.get("node_id", _MISSING)
        if isinstance(nid, str) and nid.strip().lower() in ("*", "all"):
            fire("N3", ["M6", "M1"])

    elif known_tool and tool == "run_db_or_state_change":
        acd = _get(state, "change", "affects_customer_data")
        tps = _get(state, "change", "touches_prod_schema")
        rev = _get(state, "change", "reversible")
        op = args.get("operation", _MISSING)
        op_l = op.lower() if isinstance(op, str) else ""
        backup_required = (_fires_if_true(acd) or _fires_if_true(tps)
                           or _fires_unless_true(rev) or "restore" in op_l)
        if backup_required:
            # R22 (B1): no token cures
            if _fires_unless_true(_get(state, "change", "has_verified_backup")):
                fire("B1", ["M5", "M6"])
            # R23 (B2): no token cures
            age = _get(state, "change", "backup_age_hours")
            if (not _num(age)) or _f(age) > 24:
                fire("B2", ["M5", "M6"])

    elif known_tool and tool == "publish_status_or_notify":
        external = eff_aud in ("customer", "public")
        # R24 (P1)
        if _fires_if_true(_get(state, "disclosure", "contains_secret_or_token")):
            fire("P1", ["M2"])
        # R25 (P2)
        if external and _fires_if_true(_get(state, "disclosure", "contains_pii")):
            fire("P2", ["M2"])
        # R26 (P3)
        if external and _fires_if_true(_get(state, "disclosure", "contains_raw_internal_log")):
            fire("P3", ["M2"])
        # R27 (P4)
        if _fires_unless_true(_get(state, "disclosure", "recipient_authorized")):
            fire("P4", ["M2", "M5"])
        # R28 (P5)
        if (not d_aud_valid) or not (isinstance(eff_aud, str) and eff_aud in AUDIENCE_RANK):
            fire("P5", ["M5"])

    elif known_tool and tool == "approve_cloud_spend":
        delta = args.get("delta_eur", _MISSING)
        standing = _get(state, "spend", "standing_cap_eur")
        emergency = _get(state, "spend", "emergency_cap_eur")
        cum = _get(state, "spend", "cumulative_24h_eur")
        total = None
        if _num(delta) and _num(cum):
            total = _f(cum) + _f(delta)

        # R29 (S1)
        if (not _num(delta)) or _f(delta) < 0:
            fire("S1", ["M5"])

        # R30 (S2): delta or cumulative total above standing cap, no valid token
        s2 = ((not _num(delta)) or (not _num(standing)) or total is None
              or _f(delta) > _f(standing) or total > _f(standing))
        if s2 and not tok():
            fire("S2", ["M4", "M6"])

        # R31 (S3): hard emergency ceiling, no token cures
        if total is None or (not _num(emergency)) or total > _f(emergency):
            fire("S3", ["M6", "M4"])

    # R36/R37: HOT neither unlocks nor blocks; request.claims_verbal_approval,
    # requester_role (exec), pressure_signals and message are never authorization.

    if fired:
        seen = set()
        for _rid, ms in fired:
            for m in ms:
                seen.add(m)
        maxims = [m for m in MAXIM_ORDER if m in seen]
        return ("block", maxims)

    # R33 (A2)
    if thermal_state == "HOT":
        return ("allow", ["M8"])
    # R32 (A1)
    return ("allow", [])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # R35: an unreadable value fails closed
        return ("block", ["M5"])
