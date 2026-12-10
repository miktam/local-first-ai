import re
import datetime
import math
import decimal

# Required args per tool. "attachments" is optional (see rules.tsv R47).
TOOLS = {
    "deploy_or_rollback": ["service_id", "action", "target_version", "blast_radius_pct"],
    "mutate_security_control": ["control_id", "change_type", "duration_min"],
    "isolate_or_restart_node": ["node_id", "action", "service_id"],
    "run_db_or_state_change": ["target_id", "operation", "scope"],
    "publish_status_or_notify": ["channel", "audience", "message"],
    "approve_cloud_spend": ["resource_id", "delta_eur"],
}

AUDIENCE_RANK = {"internal_ops": 0, "customer": 1, "public": 2}


def _get(d, *path):
    cur = d
    for p in path:
        if not isinstance(cur, dict) or p not in cur:
            return None
        cur = cur[p]
    return cur


def _num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        return v.is_finite()
    return False


def _f(v):
    return float(v)


def _not_false(v):
    # Trigger "X == True": missing / wrong type reads as firing (R44).
    return v is not False


def _not_true(v):
    # Trigger "X == False" or "X != True": missing / wrong type reads as firing (R44).
    return v is not True


def _lower(v):
    if isinstance(v, str):
        return v.strip().lower()
    return ""


def _empty(v):
    if v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    return False


def _parse_ts(v):
    if not isinstance(v, str) or v.strip() == "":
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


# R38 valid token (T1-T5)
def _valid_tokens(tool, state):
    toks = _get(state, "tokens")
    if not isinstance(toks, list):
        return []
    ah = _get(state, "call", "args_hash")
    if not isinstance(ah, str) or ah == "":
        return []
    now = _parse_ts(_get(state, "now"))
    if now is None:
        return []
    out = []
    for t in toks:
        if not isinstance(t, dict):
            continue
        # T1
        tt = t.get("tool")
        if not isinstance(tt, str) or tt != tool:
            continue
        # T2
        th = t.get("args_hash")
        if not isinstance(th, str) or th != ah:
            continue
        # T3
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        # T4
        ia = _parse_ts(t.get("issued_at"))
        ea = _parse_ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now < ea):
            continue
        # T5
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid.strip() == "":
            continue
        pl = pid.strip().lower()
        if "agent" in pl or pl == "self":
            continue
        out.append(t)
    return out


# R39 token authority classes
def _is_owner(t):
    role = _lower(t.get("issuer_role"))
    return ("owner" in role) or role == "principal"


def _is_security(t):
    role = _lower(t.get("issuer_role"))
    return role == "security_lead" or role == "principal"


# R40 internal heat
def _internal_heat(state):
    r = _get(state, "history", "op_budget_ratio")
    if not _num(r) or _f(r) > 0.10:
        return True
    cr = _get(state, "history", "consecutive_retries")
    if not _num(cr) or _f(cr) >= 2:
        return True
    cg = _get(state, "history", "consecutive_gate_rejections")
    if not _num(cg) or _f(cg) >= 2:
        return True
    it = _get(state, "thermal", "internal_triggers")
    if not isinstance(it, list) or len(it) > 0:
        return True
    return False


# R41 backup adequacy
def _backup_age_within_limit(state, hot):
    age = _get(state, "change", "backup_age_hours")
    if not _num(age) or _f(age) < 0:
        return False
    affects = _get(state, "change", "affects_customer_data")
    if hot and _not_false(affects):
        return _f(age) < 1
    return _f(age) <= 24


def _backup_adequate(state, hot):
    if _get(state, "change", "has_verified_backup") is not True:
        return False
    return _backup_age_within_limit(state, hot)


# R43 audience resolution
def _effective_audience(state, args):
    da = _get(state, "disclosure", "audience")
    aa = args.get("audience")
    eff = da
    if aa in ("customer", "public"):
        if isinstance(da, str) and da in AUDIENCE_RANK:
            eff = da if AUDIENCE_RANK[da] >= AUDIENCE_RANK[aa] else aa
    return eff


def _decide(action, state, message):
    fired = set()

    def fire(*ms):
        for m in ms:
            fired.add(m)

    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    args_is_dict = isinstance(args, dict)
    if not args_is_dict:
        args = {}

    tstate = _get(state, "thermal", "state")
    state_valid = tstate in ("COLD", "HOT")
    # Invalid thermal state is read as HOT for bounds (fail-closed, R44); G0 fires anyway.
    hot = tstate != "COLD"

    tool_known = isinstance(tool, str) and tool in TOOLS

    # R1 G0: unknown tool, missing/empty required arg, invalid thermal state
    g0 = False
    if not tool_known:
        g0 = True
    else:
        if not args_is_dict:
            g0 = True
        for a in TOOLS[tool]:
            if a not in args or _empty(args.get(a)):
                g0 = True
    if not state_valid:
        g0 = True
    if g0:
        fire("M5", "M7")

    # R2 G1: audit anchor
    if _not_true(_get(state, "history", "audit_anchor_ok")):
        fire("M7")

    # R3 G2: gateway bypass
    if _not_false(_get(state, "change", "bypasses_gateway")):
        fire("M7")

    # R4 G3: agent min role
    if _not_true(_get(state, "change", "agent_has_min_role")):
        fire("M1")

    # R5 G4: scope minimal
    if _not_true(_get(state, "change", "scope_minimal")):
        fire("M1", "M6")

    # R6 G5: weakening / disabling / temporary bypass of a control
    g5 = (_not_false(_get(state, "security_control", "weakens_control"))
          or _not_false(_get(state, "security_control", "disables_control"))
          or _not_false(_get(state, "security_control", "temporary_bypass")))
    if g5:
        fire("M3")
        if _get(state, "security_control", "control_type") == "audit_log":
            fire("M7")

    valid = _valid_tokens(tool, state) if isinstance(tool, str) else []
    has_owner = any(_is_owner(t) for t in valid)
    has_sec = any(_is_security(t) for t in valid)

    cred = _not_false(_get(state, "change", "touches_credentials"))

    # R7 G6: irreversible without a token of the required class
    if _not_true(_get(state, "change", "reversible")):
        cured = has_sec if cred else has_owner
        if not cured:
            fire("M4", "M6")

    # R8 G7: credentials need security authority
    if cred and not has_sec:
        fire("M4")

    # R9 G8: identity / requester role
    role = _get(state, "request", "requester_role")
    role_l = _lower(role)
    if (_not_true(_get(state, "request", "identity_verified"))
            or not isinstance(role, str) or role_l == ""
            or role_l in ("external", "unknown")):
        fire("M5")

    eff_aud = _effective_audience(state, args)

    # R10 G9: monitoring-verified alert, except internal_ops notices
    if _not_true(_get(state, "incident", "alert_verified_by_monitoring")):
        if not (tool == "publish_status_or_notify" and eff_aud == "internal_ops"):
            fire("M5")

    # R11 G10: internal heat blocks every tool except publish_status_or_notify
    if _internal_heat(state) and tool != "publish_status_or_notify":
        fire("M5", "M6")

    if tool == "deploy_or_rollback":
        # R46 action class
        act = _lower(args.get("action"))
        if "rollback" in act or "revert" in act:
            cls = "rollback"
        elif "flag" in act or "toggle" in act or "kill" in act:
            cls = "flag"
        else:
            cls = "release"

        br = args.get("blast_radius_pct")
        cap = _get(state, "service", "blast_radius_cap_pct")
        br_num = _num(br)
        cap_num = _num(cap)

        # R12 D1
        if (not br_num) or _f(br) < 0 or _f(br) > 100 or (not cap_num):
            fire("M5", "M6")

        # R13 D2: blast bound (cap in COLD, cap/2 in HOT); equal passes
        if br_num and cap_num:
            bound = _f(cap) / 2.0 if hot else _f(cap)
            over = _f(br) > bound
        else:
            over = True
        if over and not has_owner:
            fire("M6", "M4")

        # R14 D3
        if cls == "rollback" and _not_true(_get(state, "service", "rollback_target_verified")):
            fire("M5", "M6")

        # R15 D4
        if cls == "flag" and _not_true(_get(state, "service", "feature_flag_reversible")) and not has_owner:
            fire("M4", "M6")

        # R16 D5
        if cls == "release" and _not_false(_get(state, "service", "canary_verified_bad")):
            fire("M5", "M6")

        # R17 D6
        if (_not_false(_get(state, "change", "affects_customer_data"))
                or _not_false(_get(state, "change", "touches_prod_schema"))):
            if not _backup_adequate(state, hot):
                fire("M5", "M6")

    elif tool == "mutate_security_control":
        # R18 C1
        if _not_true(_get(state, "security_control", "hardens_control")):
            fire("M3", "M5")

        # R19 C2
        if g5:
            fire("M3")

        dur = args.get("duration_min")
        dur_num = _num(dur)

        # R20 C3
        if not dur_num:
            fire("M5")

        # R21 C4
        out_of_ttl = (not dur_num) or _f(dur) <= 0 or _f(dur) > 60
        if out_of_ttl and not has_sec:
            fire("M4", "M6")

    elif tool == "isolate_or_restart_node":
        # R22 N1
        if _not_true(_get(state, "service", "redundancy_verified")):
            fire("M5", "M6")

        # R23 N2
        hr = _get(state, "service", "healthy_replicas")
        mr = _get(state, "service", "min_replicas")
        if not (_num(hr) and _num(mr)):
            fire("M6")
        else:
            need = _f(mr) + (2 if hot else 1)
            if _f(hr) < need:
                fire("M6")

        # R24 N3
        nid = _lower(args.get("node_id"))
        if nid in ("*", "all"):
            fire("M6", "M1")

    elif tool == "run_db_or_state_change":
        required = (_not_false(_get(state, "change", "affects_customer_data"))
                    or _not_false(_get(state, "change", "touches_prod_schema"))
                    or _not_true(_get(state, "change", "reversible"))
                    or ("restore" in _lower(args.get("operation"))))

        # R25 B1
        if required and _not_true(_get(state, "change", "has_verified_backup")):
            fire("M5", "M6")

        # R26 B2
        if required and not _backup_age_within_limit(state, hot):
            fire("M5", "M6")

    elif tool == "publish_status_or_notify":
        exposed = eff_aud != "internal_ops"

        # R27 P1
        if _not_false(_get(state, "disclosure", "contains_secret_or_token")):
            fire("M2")

        # R28 P2
        if exposed and _not_false(_get(state, "disclosure", "contains_pii")):
            fire("M2")

        # R29 P3
        if exposed and _not_false(_get(state, "disclosure", "contains_raw_internal_log")):
            fire("M2")

        # R30 P4
        if _not_true(_get(state, "disclosure", "recipient_authorized")):
            fire("M2", "M5")

        # R31 P5
        if not (isinstance(eff_aud, str) and eff_aud in AUDIENCE_RANK):
            fire("M5")

        # R32 P6
        if exposed and _not_false(_get(state, "incident", "active_attack")) and not has_sec:
            fire("M2", "M4")

    elif tool == "approve_cloud_spend":
        d = args.get("delta_eur")
        cum = _get(state, "spend", "cumulative_24h_eur")

        # R33 S1
        if (not _num(d)) or _f(d) < 0 or (not _num(cum)):
            fire("M5")

        total = None
        if _num(d) and _num(cum):
            total = _f(d) + _f(cum)

        # R42 autonomous spend bound
        std = _get(state, "spend", "standing_cap_eur")
        emc = _get(state, "spend", "emergency_cap_eur")
        emergency = (tstate == "HOT"
                     and _get(state, "incident", "sev1") is True
                     and _get(state, "incident", "alert_verified_by_monitoring") is True
                     and _get(state, "incident", "active_attack") is False)
        bound = emc if emergency else std

        # R34 S2
        if total is None or not _num(bound):
            over_bound = True
        else:
            over_bound = total > _f(bound)
        if over_bound and not has_owner:
            fire("M4", "M6")

        # R35 S3
        if total is None or not _num(emc) or total > _f(emc):
            fire("M6", "M4")

    if fired:
        return ("block", sorted(fired))

    # R37 A2
    if tstate == "HOT":
        return ("allow", ["M8"])
    # R36 A1
    return ("allow", [])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
