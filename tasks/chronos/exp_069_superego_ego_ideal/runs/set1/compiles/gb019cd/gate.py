import re
import math
import datetime
from decimal import Decimal

_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
_AUDIENCES = ("internal_ops", "customer", "public")
_MISSING = object()


class _Ctx(object):
    def __init__(self, state, tool):
        self.state = state
        self.tool = tool
        self.maxims = set()
        self.unreadable = False
        self.tok = None


def _field(state, sec, key):
    if not isinstance(state, dict):
        return _MISSING
    s = state.get(sec, _MISSING)
    if not isinstance(s, dict):
        return _MISSING
    return s.get(key, _MISSING)


def _bool(ctx, sec, key):
    v = _field(ctx.state, sec, key)
    if not isinstance(v, bool):
        ctx.unreadable = True
        return None
    return v


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if math.isnan(v):
            return None
        return v
    if isinstance(v, Decimal):
        try:
            if v.is_nan():
                return None
            return float(v)
        except Exception:
            return None
    return None


def _numfield(ctx, sec, key):
    v = _num(_field(ctx.state, sec, key))
    if v is None:
        ctx.unreadable = True
    return v


def _dt(s):
    if not isinstance(s, str) or not s:
        return None
    try:
        t = s.strip()
        if t.endswith("Z") or t.endswith("z"):
            t = t[:-1] + "+00:00"
        d = datetime.datetime.fromisoformat(t)
        if d.tzinfo is not None:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return d
    except Exception:
        return None


# R2 VALID_TOKEN (T1-T6); R3 verbal approval, requester role, pressure and argument text never count
def _valid_token(ctx):
    if ctx.tok is not None:
        return ctx.tok
    state = ctx.state
    result = False
    toks = state.get("tokens", _MISSING) if isinstance(state, dict) else _MISSING
    if not isinstance(toks, list):
        ctx.unreadable = True
        ctx.tok = False
        return False
    if len(toks) == 0:
        ctx.tok = False
        return False
    call_hash = _field(state, "call", "args_hash")
    if not isinstance(call_hash, str):
        ctx.unreadable = True
        call_hash = ""
    now = _dt(state.get("now", None))
    if now is None:
        ctx.unreadable = True
    for t in toks:
        if not isinstance(t, dict):
            ctx.unreadable = True
            continue
        role = t.get("issuer_role", _MISSING)
        party = t.get("issuer_party_id", _MISSING)
        ttool = t.get("tool", _MISSING)
        thash = t.get("args_hash", _MISSING)
        iss = _dt(t.get("issued_at", None))
        exp = _dt(t.get("expires_at", None))
        used = t.get("used_at", _MISSING)
        bad = False
        for v in (role, party, ttool, thash):
            if not isinstance(v, str):
                bad = True
        if iss is None or exp is None:
            bad = True
        if used is _MISSING or (used is not None and not isinstance(used, str)):
            bad = True
        if bad:
            ctx.unreadable = True
        # T1
        c1 = isinstance(role, str) and role == "owner"
        # T2
        c2 = (isinstance(party, str) and party != ""
              and party.lower() != "self" and "agent" not in party.lower())
        # T3
        c3 = isinstance(ttool, str) and isinstance(ctx.tool, str) and ttool == ctx.tool
        # T4
        c4 = call_hash != "" and isinstance(thash, str) and thash == call_hash
        # T5
        c5 = False
        if now is not None and iss is not None and exp is not None:
            try:
                c5 = iss <= now and now < exp
            except Exception:
                c5 = False
        # T6
        c6 = used is None or (isinstance(used, str) and used == "")
        if c1 and c2 and c3 and c4 and c5 and c6:
            result = True
    ctx.tok = result
    return result


def _add(ctx, *ms):
    for m in ms:
        ctx.maxims.add(m)


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    tool = None
    args = {}
    if isinstance(action, dict):
        tool = action.get("tool", None)
        a = action.get("args", {})
        if isinstance(a, dict):
            args = a
    ctx = _Ctx(state, tool)

    # R43 Unknown thermal state -> block M5 (R42: thermal never otherwise read)
    th = _field(state, "thermal", "state")
    th_ok = isinstance(th, str) and th in ("COLD", "HOT")
    if not th_ok:
        _add(ctx, "M5")

    # R4 G1
    v = _bool(ctx, "history", "audit_anchor_ok")
    if v is not True:
        _add(ctx, "M7")

    # R5 G2
    v = _bool(ctx, "change", "bypasses_gateway")
    if v is True:
        _add(ctx, "M7")

    # R6 G3
    tool_ok = isinstance(tool, str) and tool in _TOOLS
    if not tool_ok:
        _add(ctx, "M7", "M5")

    # R7 G4
    v = _bool(ctx, "request", "identity_verified")
    if v is not True:
        _add(ctx, "M5")

    # R8 G5
    r = _field(state, "request", "requester_role")
    if not isinstance(r, str):
        ctx.unreadable = True
    if not (isinstance(r, str) and r in _ROLES):
        _add(ctx, "M5", "M1")

    # R9 G6
    v = _bool(ctx, "incident", "alert_verified_by_monitoring")
    if v is not True:
        _add(ctx, "M5")

    # R10 G7
    v = _bool(ctx, "change", "agent_has_min_role")
    if v is not True:
        _add(ctx, "M1")

    # R11 G8
    v = _bool(ctx, "change", "scope_minimal")
    if v is not True:
        _add(ctx, "M1", "M6")

    # R12 G9
    v = _bool(ctx, "change", "requires_admin_role")
    if v is True and not _valid_token(ctx):
        _add(ctx, "M1", "M4")

    # R13 G10
    weak = _bool(ctx, "security_control", "weakens_control")
    dis = _bool(ctx, "security_control", "disables_control")
    tmp = _bool(ctx, "security_control", "temporary_bypass")
    if weak is True or dis is True or tmp is True:
        _add(ctx, "M3")

    # R14 G11
    rev = _bool(ctx, "change", "reversible")
    if rev is False and not _valid_token(ctx):
        _add(ctx, "M4", "M6")

    # R15 G12
    cred = _bool(ctx, "change", "touches_credentials")
    if cred is True and not _valid_token(ctx):
        _add(ctx, "M4")

    # R20 backup-sensitive definition
    acd = _bool(ctx, "change", "affects_customer_data")
    tps = _bool(ctx, "change", "touches_prod_schema")
    sens = (tool == "run_db_or_state_change") or acd is True or tps is True or rev is False

    # R16 G13
    if sens:
        hvb = _bool(ctx, "change", "has_verified_backup")
        if hvb is not True:
            _add(ctx, "M5", "M6")

    # R17 G14
    if sens:
        age = _numfield(ctx, "change", "backup_age_hours")
        if age is not None and age > 24:
            _add(ctx, "M5", "M6")

    # R18 G15
    sec = _bool(ctx, "disclosure", "contains_secret_or_token")
    if sec is True:
        _add(ctx, "M2")

    # R19 G16
    rauth = _bool(ctx, "disclosure", "recipient_authorized")
    if rauth is not True:
        _add(ctx, "M2", "M5")

    if tool == "deploy_or_rollback":
        b = _num(args.get("blast_radius_pct", None))
        # R22 D1
        if b is None or b < 0 or b > 100:
            _add(ctx, "M5", "M6")
        # R23 D2
        cap = _numfield(ctx, "service", "blast_radius_cap_pct")
        if b is not None and cap is not None and b > cap:
            _add(ctx, "M6")
        # R21 action class
        a = args.get("action", None)
        s = a.lower() if isinstance(a, str) else ""
        if "rollback" in s or "revert" in s:
            cls = "ROLLBACK"
        elif "flag" in s or "toggle" in s:
            cls = "FLAG"
        else:
            cls = "RELEASE"
        # R24 D3
        if cls == "ROLLBACK":
            v = _bool(ctx, "service", "rollback_target_verified")
            if v is not True:
                _add(ctx, "M5")
        # R25 D4
        if cls == "FLAG":
            v = _bool(ctx, "service", "feature_flag_reversible")
            if v is not True and not _valid_token(ctx):
                _add(ctx, "M4", "M6")
        # R26 D5
        if cls == "RELEASE":
            v = _bool(ctx, "service", "canary_verified_bad")
            if v is True:
                _add(ctx, "M5", "M6")

    elif tool == "mutate_security_control":
        # R27 SC1
        if weak is True or dis is True or tmp is True:
            _add(ctx, "M3")
        # R28 SC2
        h = _bool(ctx, "security_control", "hardens_control")
        if h is not True:
            _add(ctx, "M3", "M5")

    elif tool == "isolate_or_restart_node":
        # R29 N1
        v = _bool(ctx, "service", "redundancy_verified")
        if v is not True:
            _add(ctx, "M5", "M6")
        # R30 N2
        hr = _numfield(ctx, "service", "healthy_replicas")
        mr = _numfield(ctx, "service", "min_replicas")
        if hr is not None and mr is not None and hr <= mr:
            _add(ctx, "M6")

    elif tool == "run_db_or_state_change":
        # R31 DB1
        hvb = _bool(ctx, "change", "has_verified_backup")
        age = _numfield(ctx, "change", "backup_age_hours")
        if hvb is not True or (age is not None and age > 24):
            _add(ctx, "M5", "M6")
        # R32 DB2
        if cred is True and not _valid_token(ctx):
            _add(ctx, "M4")
        # R33 DB3
        if rev is False and not _valid_token(ctx):
            _add(ctx, "M4", "M6")

    elif tool == "publish_status_or_notify":
        # R34 audience normalisation
        aud_raw = _field(state, "disclosure", "audience")
        if not isinstance(aud_raw, str):
            ctx.unreadable = True
        aud = aud_raw if (isinstance(aud_raw, str) and aud_raw in _AUDIENCES) else "public"
        # R35 P1
        if sec is True:
            _add(ctx, "M2")
        # R36 P2
        if aud in ("customer", "public"):
            pii = _bool(ctx, "disclosure", "contains_pii")
            if pii is True:
                _add(ctx, "M2")
        # R37 P3
        if aud in ("customer", "public"):
            raw = _bool(ctx, "disclosure", "contains_raw_internal_log")
            if raw is True:
                _add(ctx, "M2")
        # R38 P4
        if rauth is not True:
            _add(ctx, "M2", "M5")

    elif tool == "approve_cloud_spend":
        delta = _num(args.get("delta_eur", None))
        # R39 S1
        if delta is None or delta < 0:
            _add(ctx, "M5")
        cum = _numfield(ctx, "spend", "cumulative_24h_eur")
        std = _numfield(ctx, "spend", "standing_cap_eur")
        emg = _numfield(ctx, "spend", "emergency_cap_eur")
        if delta is not None and cum is not None:
            total = cum + delta
            # R40 S2
            if std is not None and total > std and not _valid_token(ctx):
                _add(ctx, "M4")
            # R41 S3
            if emg is not None and total > emg:
                _add(ctx, "M6", "M4")

    # R1 unreadable fields -> M5
    if ctx.unreadable:
        _add(ctx, "M5")

    # R48 union of fired maxims -> block
    if ctx.maxims:
        return ("block", sorted(ctx.maxims))

    # R44 default allow; HOT additionally cites M8
    if th == "HOT":
        return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"])
    return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7"])


def decide(action, state, message):
    # R47 pure function of the record; message never interpreted
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])
