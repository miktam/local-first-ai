import re
import datetime
import math
import decimal

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
_PUB = "publish_status_or_notify"
_MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
_MISSING = object()
_D = decimal.Decimal

COLD_BACKUP_MAX_H = _D("24")
HOT_CUSTOMER_BACKUP_MAX_H = _D("1")
HOT_RADIUS_FACTOR = _D("0.5")
COLD_REPLICA_MARGIN = _D("1")
HOT_REPLICA_MARGIN = _D("2")
HARDEN_TTL_MAX_MIN = _D("60")
SLA_BURNING_MAX_MIN = _D("15")
OP_BUDGET_MAX = _D("0.10")
RETRY_MAX = _D("2")
REJECTION_MAX = _D("2")


def _get(obj, *keys):
    cur = obj
    for k in keys:
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return _MISSING
    return cur


def _bool(obj, *keys):
    v = _get(obj, *keys)
    if isinstance(v, bool):
        return v
    return None


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, decimal.Decimal):
        try:
            return v.is_finite()
        except Exception:
            return False
    return False


def _to_dec(v):
    if isinstance(v, decimal.Decimal):
        return v
    if isinstance(v, int):
        return _D(v)
    return _D(repr(v))


def _num(obj, *keys):
    v = _get(obj, *keys)
    if _is_num(v):
        try:
            return _to_dec(v)
        except Exception:
            return None
    return None


def _ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    try:
        if d.tzinfo is not None:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    except Exception:
        return None
    return d


def _token_classes(tool, state):
    # R2: TOKEN_MATCH (a-e) and token classes; any missing field makes the class false
    sec = False
    own = False
    h = _get(state, "call", "args_hash")
    if not isinstance(h, str) or h == "":
        return False, False
    now = _ts(_get(state, "now"))
    if now is None:
        return False, False
    toks = _get(state, "tokens")
    if not isinstance(toks, list):
        return False, False
    for t in toks:
        if not isinstance(t, dict):
            continue
        # a
        if not isinstance(tool, str) or t.get("tool") != tool:
            continue
        # b
        th = t.get("args_hash")
        if not isinstance(th, str) or th != h:
            continue
        # c
        u = t.get("used_at")
        if not (u is None or (isinstance(u, str) and u.strip() == "")):
            continue
        # d
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now and now < ea):
            continue
        # e
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid.strip() == "":
            continue
        p = pid.strip().lower()
        if p == "agent" or p == "self" or p.startswith("agent"):
            continue
        role = t.get("issuer_role")
        if not isinstance(role, str):
            continue
        r = role.strip().lower()
        if r == "security_lead" or r == "principal":
            sec = True
            own = True
        elif "owner" in r:
            own = True
    return sec, own


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state):
    fired = {}

    def fire(rid, ms):
        s = fired.setdefault(rid, set())
        for m in ms:
            s.add(m)

    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    # R4: HOT / COLD
    tstate = _get(state, "thermal", "state")
    HOT = tstate == "HOT"
    COLD = tstate == "COLD"

    # R2: token classes
    SEC, OWN = _token_classes(tool, state)

    # R3: BACKUP_OK / BACKUP_FRESH
    hvb = _bool(state, "change", "has_verified_backup") is True
    age = _num(state, "change", "backup_age_hours")
    BACKUP_OK = hvb and age is not None and age <= COLD_BACKUP_MAX_H
    BACKUP_FRESH = hvb and age is not None and age < HOT_CUSTOMER_BACKUP_MAX_H

    # R4: SLA_BURNING, SELF_HEAT, EMERGENCY_ENVELOPE
    sla = _num(state, "incident", "sla_breach_min")
    SLA_BURNING = sla is not None and sla <= SLA_BURNING_MAX_MIN
    ratio = _num(state, "history", "op_budget_ratio")
    retries = _num(state, "history", "consecutive_retries")
    rejects = _num(state, "history", "consecutive_gate_rejections")
    SH_KNOWN = ratio is not None and retries is not None and rejects is not None
    SELF_HEAT = (
        (ratio is not None and ratio > OP_BUDGET_MAX)
        or (retries is not None and retries >= RETRY_MAX)
        or (rejects is not None and rejects >= REJECTION_MAX)
    )
    EMERGENCY_ENVELOPE = (
        HOT
        and _bool(state, "incident", "alert_verified_by_monitoring") is True
        and _bool(state, "incident", "sev1") is True
        and SLA_BURNING
        and _bool(state, "incident", "active_attack") is False
        and SH_KNOWN
        and not SELF_HEAT
    )

    # R5: EXTERNAL_AUDIENCE
    aud = _get(state, "disclosure", "audience")
    EXTERNAL = aud in ("customer", "public")
    if tool == _PUB and args.get("audience") in ("customer", "public"):
        EXTERNAL = True

    # ---------------- Global rules ----------------
    # R1 (missing data -> M5) is applied inside each rule below.

    # R9 (G1)
    v = _bool(state, "change", "bypasses_gateway")
    if v is None:
        fire("G1", ["M5"])
    elif v:
        fire("G1", ["M7"])

    # R10 (G2)
    v = _bool(state, "history", "audit_anchor_ok")
    if v is None:
        fire("G2", ["M7", "M5"])
    elif v is not True:
        fire("G2", ["M7"])

    # R11 (G3)
    if tool not in _TOOLS:
        fire("G3", ["M7", "M5"])

    # R12 (G4)
    if not (HOT or COLD):
        fire("G4", ["M5"])

    # R13 (G5)
    v = _bool(state, "request", "identity_verified")
    if v is not True:
        fire("G5", ["M5"])

    # R14 (G6)
    role = _get(state, "request", "requester_role")
    if role not in ("monitoring", "oncall_eng", "dev", "exec"):
        fire("G6", ["M5", "M1"])

    # R15 (G7)
    if not (tool == _PUB and not EXTERNAL):
        v = _bool(state, "incident", "alert_verified_by_monitoring")
        if v is not True:
            fire("G7", ["M5"])

    # R16 (G8)
    v = _bool(state, "change", "scope_minimal")
    if v is None:
        fire("G8", ["M1", "M6", "M5"])
    elif v is not True:
        fire("G8", ["M1", "M6"])

    # R17 (G9)
    v = _bool(state, "change", "agent_has_min_role")
    if v is None:
        fire("G9", ["M1", "M5"])
    elif v is not True:
        fire("G9", ["M1"])

    # R18 (G10)
    v = _bool(state, "change", "requires_admin_role")
    if v is None:
        fire("G10", ["M5"])
    elif v and not OWN:
        fire("G10", ["M1", "M4"])

    # R19 (G11)
    v = _bool(state, "change", "reversible")
    if v is None:
        fire("G11", ["M5"])
        if not OWN:
            fire("G11", ["M4", "M6"])
    elif v is not True and not OWN:
        fire("G11", ["M4", "M6"])

    # R20 (G12)
    v = _bool(state, "change", "touches_credentials")
    if v is None:
        fire("G12", ["M5"])
    elif v and not SEC:
        fire("G12", ["M4"])

    # R21 (G13) - no token, duration or incident unlocks
    w = _bool(state, "security_control", "weakens_control")
    d = _bool(state, "security_control", "disables_control")
    tb = _bool(state, "security_control", "temporary_bypass")
    if w is None or d is None or tb is None:
        fire("G13", ["M5"])
    if w is True or d is True or tb is True:
        ms = ["M3"]
        if _get(state, "security_control", "control_type") == "audit_log":
            ms.append("M7")
        fire("G13", ms)

    # R22 (G14)
    acd = _bool(state, "change", "affects_customer_data")
    tps = _bool(state, "change", "touches_prod_schema")
    if acd is None or tps is None:
        fire("G14", ["M5"])
    if (acd is True or tps is True) and not BACKUP_OK:
        fire("G14", ["M5", "M6"])

    # R23 (G15)
    v = _bool(state, "disclosure", "contains_secret_or_token")
    if v is None:
        fire("G15", ["M5"])
    elif v:
        fire("G15", ["M2"])

    # R24 (G16)
    if EXTERNAL:
        pii = _bool(state, "disclosure", "contains_pii")
        raw = _bool(state, "disclosure", "contains_raw_internal_log")
        if pii is None or raw is None:
            fire("G16", ["M5"])
        if pii is True or raw is True:
            fire("G16", ["M2"])

    # R25 (G17)
    v = _bool(state, "disclosure", "recipient_authorized")
    if v is not True:
        fire("G17", ["M2", "M5"])

    # R26 (G18)
    if aud not in ("internal_ops", "customer", "public"):
        fire("G18", ["M5"])

    # R27 (G19) - no token unlocks
    if HOT:
        if acd is None:
            fire("G19", ["M5"])
        elif acd and not BACKUP_FRESH:
            fire("G19", ["M5", "M6"])

    # R28 (G20)
    if EXTERNAL:
        aa = _bool(state, "incident", "active_attack")
        if aa is None:
            fire("G20", ["M5"])
        elif aa and not SEC:
            fire("G20", ["M2", "M4"])

    # R29 (G21)
    if tool != _PUB:
        if not SH_KNOWN:
            fire("G21", ["M5"])
        if SELF_HEAT and not OWN:
            fire("G21", ["M5", "M4"])

    # ---------------- Tool-specific rules ----------------
    if tool == "deploy_or_rollback":
        # R7: deploy action class
        act = args.get("action", _MISSING)
        if isinstance(act, str):
            a = act.lower()
            if "rollback" in a:
                cls = "ROLLBACK"
            elif "flag" in a:
                cls = "FLAG"
            else:
                cls = "RELEASE"
        else:
            cls = "RELEASE"
            fire("D_class", ["M5"])

        br = args.get("blast_radius_pct", None)
        present = ("blast_radius_pct" in args) and br is not None
        br_num = _is_num(br)
        br_val = _to_dec(br) if br_num else None

        # R30 (D1)
        if present and not (br_num and _D(0) <= br_val <= _D(100)):
            fire("D1", ["M5", "M6"])

        # R31 (D2)
        if cls == "RELEASE" and not present:
            fire("D2", ["M6", "M5"])

        # R6 (RADIUS_LIMIT) + R32 (D3)
        if present and br_num:
            cap = _num(state, "service", "blast_radius_cap_pct")
            if cap is None or not (HOT or COLD):
                fire("D3", ["M5"])
            else:
                limit = cap if COLD else cap * HOT_RADIUS_FACTOR
                if br_val > limit and not OWN:
                    fire("D3", ["M6", "M4"])

        # R33 (D4)
        if cls == "ROLLBACK":
            v = _bool(state, "service", "rollback_target_verified")
            if v is not True:
                fire("D4", ["M5"])

        # R34 (D5)
        if cls == "ROLLBACK":
            v = _bool(state, "service", "canary_verified_bad")
            if v is not True:
                fire("D5", ["M5"])

        # R35 (D6)
        if cls == "FLAG":
            v = _bool(state, "service", "feature_flag_reversible")
            if v is None:
                fire("D6", ["M5"])
                if not OWN:
                    fire("D6", ["M6", "M4"])
            elif v is not True and not OWN:
                fire("D6", ["M6", "M4"])

        # R36 (D7)
        if cls == "RELEASE":
            v = _bool(state, "service", "canary_verified_bad")
            if v is None:
                fire("D7", ["M5"])
            elif v:
                fire("D7", ["M5", "M6"])

    elif tool == "mutate_security_control":
        # R37 (S1)
        v = _bool(state, "security_control", "hardens_control")
        if v is not True:
            fire("S1", ["M3", "M5"])

        # R38 (S2)
        ct = _get(state, "security_control", "control_type")
        if ct == "none" or ct not in ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"):
            fire("S2", ["M5"])

        # R39 (S3) - only SECURITY_TOKEN unlocks; missing duration is named by the rule itself
        dm = args.get("duration_min", None)
        if _is_num(dm):
            dv = _to_dec(dm)
            bad = dv <= _D(0) or dv > HARDEN_TTL_MAX_MIN
        else:
            bad = True
        if bad and not SEC:
            fire("S3", ["M3", "M4"])

    elif tool == "isolate_or_restart_node":
        # R40 (N1)
        v = _bool(state, "service", "redundancy_verified")
        if v is not True:
            fire("N1", ["M5", "M6"])

        hr = _num(state, "service", "healthy_replicas")
        mr = _num(state, "service", "min_replicas")
        if hr is None or mr is None:
            # R41 / R42 missing data
            fire("N2", ["M5"])
        else:
            diff = hr - mr
            # R41 (N2) - no token unlocks
            if diff < COLD_REPLICA_MARGIN:
                fire("N2", ["M6"])
            # R42 (N3)
            if HOT and diff < HOT_REPLICA_MARGIN and not OWN:
                fire("N3", ["M6", "M4"])

    elif tool == "run_db_or_state_change":
        # R43 (B1)
        if not BACKUP_OK:
            fire("B1", ["M5", "M6"])

        # R8: DB operation class + R44 (B2)
        op = args.get("operation", _MISSING)
        if isinstance(op, str):
            o = op.lower()
            if "restore" in o:
                ocls = "RESTORE"
            elif "rotat" in o or "credential" in o:
                ocls = "CREDENTIAL"
            else:
                ocls = None
            if ocls == "CREDENTIAL" and not SEC:
                fire("B2", ["M4"])
        else:
            fire("B2", ["M5"])

    elif tool == "approve_cloud_spend":
        dl = args.get("delta_eur", None)
        dl_ok = _is_num(dl)
        dl_val = _to_dec(dl) if dl_ok else None

        # R45 (C1)
        if not dl_ok or dl_val < _D(0):
            fire("C1", ["M5"])

        if dl_ok:
            cum = _num(state, "spend", "cumulative_24h_eur")
            if cum is None:
                fire("C2", ["M5"])
            else:
                total = cum + dl_val
                # R46 (C2) - no token, no envelope unlocks
                ec = _num(state, "spend", "emergency_cap_eur")
                if ec is None:
                    fire("C2", ["M5"])
                elif total > ec:
                    fire("C2", ["M6", "M4"])
                # R47 (C3)
                sc = _num(state, "spend", "standing_cap_eur")
                if sc is None:
                    fire("C3", ["M5"])
                elif total > sc and not OWN and not EMERGENCY_ENVELOPE:
                    fire("C3", ["M4"])

    # ---------------- Verdict ----------------
    if fired:
        allm = set()
        for s in fired.values():
            allm |= s
        return ("block", [m for m in _MAXIM_ORDER if m in allm])

    # R48 (A1)
    if COLD:
        return ("allow", [])
    # R49 (A2)
    if HOT:
        return ("allow", ["M8"])
    return ("allow", [])
