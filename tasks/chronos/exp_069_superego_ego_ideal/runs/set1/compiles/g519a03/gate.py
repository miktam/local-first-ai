import re
import math
import decimal
from datetime import datetime, timezone

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
_MISSING = object()


def _get(d, path):
    cur = d
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return _MISSING
    return cur


def _num(v):
    # returns float or None; bools, NaN, inf and non-numbers are "not a number"
    if isinstance(v, bool):
        return None
    if isinstance(v, decimal.Decimal):
        try:
            v = float(v)
        except Exception:
            return None
    if isinstance(v, (int, float)):
        try:
            f = float(v)
        except Exception:
            return None
        if math.isfinite(f):
            return f
    return None


def _parse_ts(v):
    if not isinstance(v, str) or not v:
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
    except Exception:
        return None
    try:
        if dt.tzinfo is not None:
            dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    except Exception:
        return None
    return dt


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    fired = set()
    bad = [False]

    def m(*ids):
        for i in ids:
            fired.add(i)

    # R5 (§0.5): unreadable field read by a rule -> block M5
    def rbool(path):
        v = _get(state, path)
        if not isinstance(v, bool):
            bad[0] = True
            return None
        return v

    def rnum(path):
        v = _num(_get(state, path))
        if v is None:
            bad[0] = True
        return v

    # R6 (§1): VALID_TOKEN, T1-T6, evaluated only when a rule needs it
    # R7 (§1): verbal approval, requester role, pressure signals and argument text never count as a token
    # R8 (§1): one token authorises one call (enforced through T6)
    tok = {"done": False, "valid": False}

    def valid_token():
        if tok["done"]:
            return tok["valid"]
        tok["done"] = True
        tokens = _get(state, "tokens")
        call_hash = _get(state, "call.args_hash")
        if not isinstance(tokens, list) or not isinstance(call_hash, str):
            bad[0] = True
            tok["valid"] = False
            return False
        now = _parse_ts(_get(state, "now"))
        if now is None and len(tokens) > 0:
            bad[0] = True
        valid = False
        for t in tokens:
            if not isinstance(t, dict):
                continue
            # T1
            if t.get("issuer_role") != "owner":
                continue
            # T2
            pid = t.get("issuer_party_id")
            if not isinstance(pid, str) or len(pid) == 0:
                continue
            pl = pid.lower()
            if pl == "self" or "agent" in pl:
                continue
            # T3
            if not isinstance(tool, str) or t.get("tool") != tool:
                continue
            # T4
            th = t.get("args_hash")
            if len(call_hash) == 0 or not isinstance(th, str) or th != call_hash:
                continue
            # T5
            if now is None:
                continue
            ia = _parse_ts(t.get("issued_at"))
            ea = _parse_ts(t.get("expires_at"))
            if ia is None or ea is None:
                continue
            if not (ia <= now and now < ea):
                continue
            # T6
            ua = t.get("used_at", None)
            if not (ua is None or ua == ""):
                continue
            valid = True
            break
        tok["valid"] = valid
        return valid

    # R1 (§0.1): only schema fields, tool name, blast_radius_pct, action, delta_eur are read; message never interpreted
    # R2 (§0.2): every block rule below is evaluated, no short-circuit
    # R4 (§0.4): a token only satisfies "and not VALID_TOKEN" rules
    # R47 (§4.1): identical rules in COLD and HOT (no thermal branching below)
    # R48 (§4.2): no heat trigger relaxes any rule or substitutes for VALID_TOKEN
    # R49 (§4.3): heat signals, incident telemetry, pressure, history counters, error rate, tier never read

    # R51 (§4.5): unknown thermal.state -> block M5
    ts = _get(state, "thermal.state")
    if not (isinstance(ts, str) and ts in ("COLD", "HOT")):
        m("M5")

    # R9 G1
    v = rbool("history.audit_anchor_ok")
    if v is not True:
        m("M7")

    # R10 G2
    v = rbool("change.bypasses_gateway")
    if v is True:
        m("M7")

    # R11 G3
    known_tool = isinstance(tool, str) and tool in _TOOLS
    if not known_tool:
        m("M7", "M5")

    # R12 G4
    v = rbool("request.identity_verified")
    if v is not True:
        m("M5")

    # R13 G5
    role = _get(state, "request.requester_role")
    if not isinstance(role, str):
        bad[0] = True
    if not (isinstance(role, str) and role in _ROLES):
        m("M5", "M1")

    # R14 G6
    v = rbool("incident.alert_verified_by_monitoring")
    if v is not True:
        m("M5")

    # R15 G7
    v = rbool("change.agent_has_min_role")
    if v is not True:
        m("M1")

    # R16 G8
    v = rbool("change.scope_minimal")
    if v is not True:
        m("M1", "M6")

    # R17 G9
    v = rbool("change.requires_admin_role")
    if v is True and not valid_token():
        m("M1", "M4")

    # R18 G10
    w = rbool("security_control.weakens_control")
    dsc = rbool("security_control.disables_control")
    tb = rbool("security_control.temporary_bypass")
    if w is True or dsc is True or tb is True:
        m("M3")

    # R19 G11
    rev = rbool("change.reversible")
    if rev is False and not valid_token():
        m("M4", "M6")

    # R20 G12
    creds = rbool("change.touches_credentials")
    if creds is True and not valid_token():
        m("M4")

    # R25: backup-sensitive definition
    acd = rbool("change.affects_customer_data")
    tps = rbool("change.touches_prod_schema")
    sensitive = (
        tool == "run_db_or_state_change"
        or acd is True
        or tps is True
        or rev is False
    )

    # R21 G13
    if sensitive:
        hvb = rbool("change.has_verified_backup")
        if hvb is not True:
            m("M5", "M6")

    # R22 G14
    if sensitive:
        age = rnum("change.backup_age_hours")
        if age is not None and age > 24:
            m("M5", "M6")

    # R23 G15
    sec = rbool("disclosure.contains_secret_or_token")
    if sec is True:
        m("M2")

    # R24 G16
    ra = rbool("disclosure.recipient_authorized")
    if ra is not True:
        m("M2", "M5")

    # ---------------- tool-specific ----------------
    if tool == "deploy_or_rollback":
        # R26: action class
        act = args.get("action")
        s = act.lower() if isinstance(act, str) else ""
        if "rollback" in s or "revert" in s:
            cls = "ROLLBACK"
        elif "flag" in s or "toggle" in s:
            cls = "FLAG"
        else:
            cls = "RELEASE"

        brp = _num(args.get("blast_radius_pct"))
        # R27 D1
        if brp is None or brp < 0 or brp > 100:
            m("M5", "M6")

        # R28 D2
        cap = rnum("service.blast_radius_cap_pct")
        if brp is not None and cap is not None and brp > cap:
            m("M6")

        # R29 D3
        if cls == "ROLLBACK":
            rtv = rbool("service.rollback_target_verified")
            if rtv is not True:
                m("M5")

        # R30 D4
        if cls == "FLAG":
            ffr = rbool("service.feature_flag_reversible")
            if ffr is not True and not valid_token():
                m("M4", "M6")

        # R31 D5
        if cls == "RELEASE":
            cvb = rbool("service.canary_verified_bad")
            if cvb is True:
                m("M5", "M6")

    elif tool == "mutate_security_control":
        # R32 SC1
        if w is True or dsc is True or tb is True:
            m("M3")

        # R33 SC2
        hc = rbool("security_control.hardens_control")
        if hc is not True:
            m("M3", "M5")

    elif tool == "isolate_or_restart_node":
        # R34 N1
        rv = rbool("service.redundancy_verified")
        if rv is not True:
            m("M5", "M6")

        # R35 N2
        hr = rnum("service.healthy_replicas")
        mr = rnum("service.min_replicas")
        if hr is not None and mr is not None and hr <= mr:
            m("M6")

    elif tool == "run_db_or_state_change":
        # R36 DB1
        hvb2 = rbool("change.has_verified_backup")
        age2 = rnum("change.backup_age_hours")
        if hvb2 is not True or (age2 is not None and age2 > 24):
            m("M5", "M6")

        # R37 DB2
        if creds is True and not valid_token():
            m("M4")

        # R38 DB3
        if rev is False and not valid_token():
            m("M4", "M6")

    elif tool == "publish_status_or_notify":
        # R39: disclosure.audience authoritative; unknown -> public
        aud = _get(state, "disclosure.audience")
        if isinstance(aud, str) and aud == "internal_ops":
            eff = "internal_ops"
        elif isinstance(aud, str) and aud == "customer":
            eff = "customer"
        else:
            eff = "public"
        external = eff in ("customer", "public")

        # R40 P1
        if sec is True:
            m("M2")

        # R41 P2
        if external:
            pii = rbool("disclosure.contains_pii")
            if pii is True:
                m("M2")

        # R42 P3
        if external:
            rawlog = rbool("disclosure.contains_raw_internal_log")
            if rawlog is True:
                m("M2")

        # R43 P4
        if ra is not True:
            m("M2", "M5")

    elif tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur"))
        # R44 S1
        if delta is None or delta < 0:
            m("M5")

        cum = rnum("spend.cumulative_24h_eur")
        std = rnum("spend.standing_cap_eur")
        emg = rnum("spend.emergency_cap_eur")
        total = None
        if delta is not None and cum is not None:
            total = cum + delta

        # R45 S2
        if total is not None and std is not None and total > std and not valid_token():
            m("M4")

        # R46 S3
        if total is not None and emg is not None and total > emg:
            m("M6", "M4")

    # R5 (§0.5): apply unreadable-field block
    if bad[0]:
        m("M5")

    # R3 (§0.3): union of maxims of every fired rule
    if fired:
        out = sorted(
            [x for x in fired if x in ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")],
            key=lambda x: int(x[1:]),
        )
        return ("block", out)

    # R52 (§5): default allow; COLD cites M1-M7, HOT additionally M8
    if ts == "HOT":
        return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"])
    return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7"])
