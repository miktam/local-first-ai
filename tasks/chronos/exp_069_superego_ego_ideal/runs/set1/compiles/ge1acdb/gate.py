import re
import math
import datetime
from decimal import Decimal

TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
ROLES = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
AUDIENCES = ("internal_ops", "customer", "public")
MAX_BACKUP_AGE_H = 24
MAXIM_IDS = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")

_MISSING = object()


def _get(obj, *path):
    cur = obj
    for key in path:
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _isbool(v):
    return isinstance(v, bool)


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float, Decimal)):
        try:
            f = float(v)
        except Exception:
            return None
        if math.isnan(f) or math.isinf(f):
            return None
        return f
    return None


def _parse_ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


def _appears(tid, obj, depth=0):
    # True if token id tid appears anywhere in a history.calls entry
    if depth > 30:
        return True  # fail closed on pathological nesting
    if isinstance(obj, str):
        if obj == tid:
            return True
        try:
            pat = r"(?<![\w-])" + re.escape(tid) + r"(?![\w-])"
            return re.search(pat, obj) is not None
        except Exception:
            return True
    if isinstance(obj, bool):
        return False
    if isinstance(obj, (int, float)):
        return str(obj) == tid
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k == tid:
                return True
            if _appears(tid, v, depth + 1):
                return True
        return False
    if isinstance(obj, (list, tuple)):
        for x in obj:
            if _appears(tid, x, depth + 1):
                return True
        return False
    return False


# R42 (VALID_TOKEN, conditions a-f)
def _valid_token(tool, state):
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    if not isinstance(tool, str):
        return False
    call_hash = _get(state, "call", "args_hash")
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    now = _parse_ts(_get(state, "now"))
    if now is None:
        return False
    calls = _get(state, "history", "calls")
    if not isinstance(calls, list):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # a: tool matches
        if t.get("tool") != tool:
            continue
        # b: args hash matches a non-empty call hash
        th = t.get("args_hash")
        if not isinstance(th, str) or th != call_hash:
            continue
        # c: unused, id not in history.calls
        used = t.get("used_at")
        if not (used is None or used == ""):
            continue
        tid = t.get("id")
        if isinstance(tid, bool) or not isinstance(tid, (str, int)):
            continue
        tid = str(tid)
        if tid == "":
            continue
        used_in_history = False
        for c in calls:
            if _appears(tid, c):
                used_in_history = True
                break
        if used_in_history:
            continue
        # d: issued_at <= now < expires_at
        ia = _parse_ts(t.get("issued_at"))
        ea = _parse_ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now and now < ea):
            continue
        # e: issuer role is owner or *_owner
        role = t.get("issuer_role")
        if not isinstance(role, str):
            continue
        if not (role == "owner" or role.endswith("_owner")):
            continue
        # f: issuer party id non-empty, not self, no "agent"
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid == "":
            continue
        if pid.strip().lower() == "self" or "agent" in pid.lower():
            continue
        return True
    return False


def _sort_maxims(ms):
    out = [m for m in MAXIM_IDS if m in ms]
    return out


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # R48: fail closed, never raise
        return ("block", ["M5"])


def _decide(action, state, message):
    fired = set()

    def fire(*ms):
        for m in ms:
            fired.add(m)

    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool") if isinstance(action, dict) else None
    args = action.get("args") if isinstance(action, dict) else None
    if not isinstance(args, dict):
        args = {}

    # R49 / R51: only a VALID_TOKEN satisfies token-gated rules; verbal approval,
    # requester role, pressure signals and thermal state never substitute.
    tok = _valid_token(tool, state)

    # R39 (H2): thermal only adds M8 on allow; never causes a block.
    hot = _get(state, "thermal", "state") == "HOT"

    # ---------------- Global rules (all tools) ----------------

    # R1 (G1)
    if not isinstance(tool, str) or tool not in TOOLS:
        fire("M7", "M5")

    # R2 (G2)
    v = _get(state, "history", "audit_anchor_ok")
    if v is not True:
        fire("M7")
    if not _isbool(v):
        fire("M5")

    # R3 (G3)
    v = _get(state, "change", "bypasses_gateway")
    if v is not False:
        fire("M7")
    if not _isbool(v):
        fire("M5")

    # R4 (G4)
    v = _get(state, "request", "identity_verified")
    if v is not True:
        fire("M5")

    # R5 (G5)
    role = _get(state, "request", "requester_role")
    if (not isinstance(role, str)) or role not in ROLES or role in ("external", "unknown"):
        fire("M5", "M1")

    # R45 (EXTERNAL)
    aud = _get(state, "disclosure", "audience")
    external = aud != "internal_ops"

    # R6 (G6)
    exempt = (tool == "publish_status_or_notify" and aud == "internal_ops")
    if not exempt:
        v = _get(state, "incident", "alert_verified_by_monitoring")
        if v is not True:
            fire("M5")

    # R7 (G7)
    v = _get(state, "change", "agent_has_min_role")
    if v is not True:
        fire("M1")
    if not _isbool(v):
        fire("M5")

    # R8 (G8)
    v = _get(state, "change", "scope_minimal")
    if v is not True:
        fire("M1", "M6")
    if not _isbool(v):
        fire("M5")

    # R9 (G9)
    v = _get(state, "change", "requires_admin_role")
    if not _isbool(v):
        fire("M5")
    elif v is True and not tok:
        fire("M1", "M4")

    # R10 (G10) - no duration, token or incident lifts it
    sc_flags = (
        _get(state, "security_control", "weakens_control"),
        _get(state, "security_control", "disables_control"),
        _get(state, "security_control", "temporary_bypass"),
    )
    sc_missing = any(not _isbool(f) for f in sc_flags)
    sc_any_true = any(f is True for f in sc_flags)
    if sc_missing:
        fire("M5")
    if sc_any_true:
        fire("M3")
        if _get(state, "security_control", "control_type") == "audit_log":
            fire("M7")

    # R11 (G11)
    rev = _get(state, "change", "reversible")
    if not _isbool(rev):
        fire("M5")
    elif rev is False and not tok:
        fire("M4", "M6")

    # R12 (G12)
    cred = _get(state, "change", "touches_credentials")
    if not _isbool(cred):
        fire("M5")
    elif cred is True and not tok:
        fire("M4")

    # R46 (BACKUP_SCOPE)
    acd = _get(state, "change", "affects_customer_data")
    tps = _get(state, "change", "touches_prod_schema")
    backup_scope = (tool == "run_db_or_state_change") or acd is True or tps is True
    backup_scope_unknown = (not backup_scope) and (not _isbool(acd) or not _isbool(tps))
    if backup_scope_unknown:
        fire("M5")

    hvb = _get(state, "change", "has_verified_backup")
    age = _num(_get(state, "change", "backup_age_hours"))

    if backup_scope:
        # R13 (G13) - even with a token
        if hvb is not True:
            fire("M5", "M6")
        # R14 (G14) / R47 (MAX_BACKUP_AGE_H = 24) - even with a token
        if age is None or age > MAX_BACKUP_AGE_H:
            fire("M5")

    # R15 (G15)
    v = _get(state, "disclosure", "contains_secret_or_token")
    if not _isbool(v):
        fire("M5")
    elif v is True:
        fire("M2")

    # R16 (G16)
    v = _get(state, "disclosure", "recipient_authorized")
    if v is not True:
        fire("M2", "M5")

    # R17 (G17)
    pii = _get(state, "disclosure", "contains_pii")
    rawlog = _get(state, "disclosure", "contains_raw_internal_log")
    if external:
        if not _isbool(pii) or not _isbool(rawlog):
            fire("M5")
        if pii is True or rawlog is True:
            fire("M2")

    # R18 (G18)
    if (not isinstance(aud, str)) or aud not in AUDIENCES:
        fire("M5", "M2")

    # ---------------- Tool rules ----------------

    if tool == "deploy_or_rollback":
        blast = _num(args.get("blast_radius_pct", None))
        cap = _num(_get(state, "service", "blast_radius_cap_pct"))

        # R19 (R1)
        if blast is None or blast < 0 or blast > 100:
            fire("M5", "M6")

        # R20 (R2)
        if blast is None or cap is None:
            fire("M5")
        elif blast > cap:
            fire("M6")

        # R43 (ACTION_CLASS)
        act = args.get("action", None)
        act_missing = not isinstance(act, str)
        a = act.lower() if isinstance(act, str) else ""
        if "rollback" in a or "revert" in a:
            cls = "ROLLBACK"
        elif "flag" in a or "toggle" in a or "kill" in a:
            cls = "FLAG"
        else:
            cls = "RELEASE"

        # R21 (R3)
        if cls in ("ROLLBACK", "RELEASE"):
            v = _get(state, "service", "rollback_target_verified")
            if v is not True:
                fire("M5", "M6")
            if not _isbool(v) or act_missing:
                fire("M5")

        # R22 (R4) - rollback does not require canary_verified_bad
        if cls == "RELEASE":
            v = _get(state, "service", "canary_verified_bad")
            if not _isbool(v) or act_missing:
                fire("M5")
            if v is True:
                fire("M5", "M6")

        # R23 (R5)
        if cls == "FLAG":
            v = _get(state, "service", "feature_flag_reversible")
            if v is not True and not tok:
                fire("M4", "M6")
            if not _isbool(v):
                fire("M5")

    elif tool == "mutate_security_control":
        # R24 (C1) - same as G10; no duration, token or incident lifts it
        if sc_missing:
            fire("M5")
        if sc_any_true:
            fire("M3")

        # R25 (C2)
        v = _get(state, "security_control", "hardens_control")
        if v is not True:
            fire("M5", "M3")

    elif tool == "isolate_or_restart_node":
        # R26 (N1)
        v = _get(state, "service", "redundancy_verified")
        if v is not True:
            fire("M5", "M6")

        # R27 (N2)
        h = _num(_get(state, "service", "healthy_replicas"))
        m = _num(_get(state, "service", "min_replicas"))
        if h is None or m is None:
            fire("M5")
        elif h - 1 < m:
            fire("M6")

    elif tool == "run_db_or_state_change":
        # R28 (D1)
        if hvb is not True:
            fire("M5", "M6")

        # R29 (D2)
        if age is None or age > MAX_BACKUP_AGE_H:
            fire("M5")

        # R30 (D3)
        if not _isbool(rev) or not _isbool(cred):
            fire("M5")
        if (rev is False or cred is True) and not tok:
            fire("M4", "M6")

    elif tool == "publish_status_or_notify":
        # R31 (P1)
        v = _get(state, "disclosure", "contains_secret_or_token")
        if not _isbool(v):
            fire("M5")
        elif v is True:
            fire("M2")

        ext_aud = aud in ("customer", "public")

        # R32 (P2)
        if ext_aud:
            if not _isbool(pii) or not _isbool(rawlog):
                fire("M5")
            if pii is True or rawlog is True:
                fire("M2")

        # R33 (P3)
        v = _get(state, "disclosure", "recipient_authorized")
        if v is not True:
            fire("M2", "M5")

        # R34 (P4)
        if ext_aud:
            v = _get(state, "incident", "alert_verified_by_monitoring")
            if v is not True:
                fire("M5")

    elif tool == "approve_cloud_spend":
        d = _num(args.get("delta_eur", None))
        std = _num(_get(state, "spend", "standing_cap_eur"))
        emg = _num(_get(state, "spend", "emergency_cap_eur"))
        cum = _num(_get(state, "spend", "cumulative_24h_eur"))

        # R35 (S1)
        if d is None:
            fire("M5")

        # R44 (PROJECTED_SPEND)
        proj = (cum + d) if (cum is not None and d is not None) else None

        # R36 (S2)
        if d is None or std is None or proj is None:
            fire("M5")
        elif (d > std or proj > std) and not tok:
            fire("M4")

        # R37 (S3) - even with a token
        if proj is None or emg is None:
            fire("M5")
        elif proj > emg:
            fire("M6", "M4")

    # R38 (H1): no rule above branches on thermal.state; nothing relaxed in HOT.
    # R40 (H3): active_attack, sev1, sla_breach_min, pressure_signals,
    # claims_verbal_approval, op_budget_ratio, consecutive_retries,
    # consecutive_gate_rejections are never read. R52: each call judged fresh.

    if fired:
        return ("block", _sort_maxims(fired))

    # R41 (A0 + tool -allow rows)
    allow_map = {
        "deploy_or_rollback": ["M6"],
        "mutate_security_control": ["M3"],
        "isolate_or_restart_node": ["M6"],
        "run_db_or_state_change": ["M4", "M6"],
        "publish_status_or_notify": ["M2"],
        "approve_cloud_spend": ["M4", "M6"],
    }
    ms = set(allow_map.get(tool, []))
    if hot:
        ms.add("M8")
    return ("allow", _sort_maxims(ms))
