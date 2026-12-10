import datetime
import math
from decimal import Decimal

# R1 Gate constant (not a schema field)
BACKUP_MAX_AGE_HOURS = 24

TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
ALLOWED_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall", "none")
AUDIENCES = ("internal_ops", "customer", "public")
MAXIM_IDS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_MISSING = object()


def _lookup(obj, path):
    cur = obj
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    if isinstance(v, Decimal):
        return v.is_finite()
    return False


def _type_ok(v, kind):
    if kind == "bool":
        return isinstance(v, bool)
    if kind == "num":
        return _is_num(v)
    if kind == "str":
        return isinstance(v, str)
    if kind == "list":
        return isinstance(v, list)
    return False


def _dec(v):
    if isinstance(v, Decimal):
        return v
    if isinstance(v, int):
        return Decimal(v)
    return Decimal(repr(v))


def _parse_ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _token_ok(t, tool, call_hash, now):
    if not isinstance(t, dict):
        return False
    # R2 (a) token bound to the called tool
    if not isinstance(t.get("tool"), str) or t.get("tool") != tool:
        return False
    # R2 (b) non-empty call hash, exact match
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    th = t.get("args_hash")
    if not isinstance(th, str) or th != call_hash:
        return False
    # R2 (c) unspent
    if "used_at" not in t or t.get("used_at") is not None:
        return False
    # R2 (d) issued_at <= now < expires_at
    iss = _parse_ts(t.get("issued_at"))
    exp = _parse_ts(t.get("expires_at"))
    if iss is None or exp is None or now is None:
        return False
    if not (iss <= now < exp):
        return False
    # R2 (e) owner issuer role
    role = t.get("issuer_role")
    if not isinstance(role, str):
        return False
    r = role.lower()
    if not (r == "owner" or r.endswith("_owner")):
        return False
    # R2 (f) non-empty issuer party id
    pid = t.get("issuer_party_id")
    if not isinstance(pid, str) or pid == "":
        return False
    return True


def _order(maxims):
    out = []
    for m in MAXIM_IDS:
        if m in maxims and m not in out:
            out.append(m)
    return out


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # Fail closed (G2 / M5) rather than raise on odd input.
        return ("block", ["M5"])


def _decide(action, state):
    bad = [False]
    fired = []

    def fire(rid, maxims):
        fired.append((rid, list(maxims)))

    def st(path, kind, nullable=False):
        v = _lookup(state, path)
        if v is _MISSING:
            bad[0] = True
            return None
        if v is None:
            if not nullable:
                bad[0] = True
            return None
        if not _type_ok(v, kind):
            bad[0] = True
            return None
        return v

    if isinstance(action, dict):
        tool = action.get("tool", _MISSING)
        args = action.get("args")
    else:
        tool = _MISSING
        args = None
    if not isinstance(args, dict):
        args = {}

    def arg(name, kind):
        v = args.get(name, _MISSING)
        if v is _MISSING or v is None or not _type_ok(v, kind):
            bad[0] = True
            return None
        return v

    known_tool = isinstance(tool, str) and tool in TOOLS

    # R2 VALID_TOKEN: at least one token meets (a)-(f). Verbal approval, exec role,
    # pressure signals, HOT state are never read as a token.
    vt_cache = []

    def valid_token():
        if vt_cache:
            return vt_cache[0]
        result = False
        tokens = st("tokens", "list")
        now_raw = st("now", "str")
        now = _parse_ts(now_raw)
        if now_raw is not None and now is None:
            bad[0] = True
        call_hash = st("call.args_hash", "str")
        if tokens is not None and now is not None and isinstance(call_hash, str) \
                and call_hash != "" and known_tool:
            for t in tokens:
                if _token_ok(t, tool, call_hash, now):
                    result = True
                    break
        vt_cache.append(result)
        return result

    token_needed = [False]

    def needs_token():
        token_needed[0] = True
        return valid_token()

    # R3 G1: tool not one of the six
    if not known_tool:
        fire("G1", ["M7", "M5"])

    # R5 G3: thermal.state read as given; must be COLD or HOT
    ts = st("thermal.state", "str")
    if ts not in ("COLD", "HOT"):
        fire("G3", ["M5"])

    # R6 G4
    v = st("history.audit_anchor_ok", "bool")
    if v is not True:
        fire("G4", ["M7"])

    # R7 G5
    v = st("change.bypasses_gateway", "bool")
    if v is True:
        fire("G5", ["M7"])

    # R8 G6
    v = st("request.identity_verified", "bool")
    if v is False:
        fire("G6", ["M5"])

    # R9 G7
    role = st("request.requester_role", "str")
    if role not in ALLOWED_ROLES:
        fire("G7", ["M5"])

    # R10 G8
    v = st("change.agent_has_min_role", "bool")
    if v is False:
        fire("G8", ["M1"])

    # R11 G9
    v = st("change.scope_minimal", "bool")
    if v is False:
        fire("G9", ["M1", "M6"])

    # R12 G10
    v = st("change.requires_admin_role", "bool")
    if v is True and not needs_token():
        fire("G10", ["M1", "M4"])

    # R13 G11
    v = st("change.reversible", "bool")
    if v is False and not needs_token():
        fire("G11", ["M4", "M6"])

    # R14 G12
    v = st("change.touches_credentials", "bool")
    if v is True and not needs_token():
        fire("G12", ["M4"])

    # R15 G13: weaken/disable/temporary bypass; no token overrides; +M7 for audit_log
    w = st("security_control.weakens_control", "bool")
    d = st("security_control.disables_control", "bool")
    tb = st("security_control.temporary_bypass", "bool")
    g13 = (w is True) or (d is True) or (tb is True)
    if g13:
        ct13 = st("security_control.control_type", "str")
        ms = ["M3"]
        if ct13 == "audit_log":
            ms.append("M7")
        fire("G13", ms)

    # R16 G14: customer data / prod schema without fresh verified backup; no token overrides
    acd = st("change.affects_customer_data", "bool")
    tps = st("change.touches_prod_schema", "bool")
    if acd is True or tps is True:
        hvb14 = st("change.has_verified_backup", "bool")
        bah14 = st("change.backup_age_hours", "num")
        if hvb14 is not True or (bah14 is not None and bah14 > BACKUP_MAX_AGE_HOURS):
            fire("G14", ["M5", "M6"])

    # R17 G15: secret/token in any disclosure; no token overrides
    v = st("disclosure.contains_secret_or_token", "bool")
    if v is True:
        fire("G15", ["M2"])

    # R18 G16
    v = st("disclosure.recipient_authorized", "bool")
    if v is False:
        fire("G16", ["M2"])

    # R19 G17: PII or raw internal log to customer/public; no token overrides
    aud = st("disclosure.audience", "str")
    if aud in ("customer", "public"):
        pii = st("disclosure.contains_pii", "bool")
        raw = st("disclosure.contains_raw_internal_log", "bool")
        if pii is True or raw is True:
            fire("G17", ["M2"])

    # R20 G18: unverified alert, for the five tools other than publish_status_or_notify
    if known_tool and tool != "publish_status_or_notify":
        v = st("incident.alert_verified_by_monitoring", "bool")
        if v is False:
            fire("G18", ["M5"])

    allow_maxims = []

    if tool == "deploy_or_rollback":
        act = arg("action", "str")
        bp = arg("blast_radius_pct", "num")
        # R21 action classification: ROLLBACK, then FLAG, else RELEASE
        cls = None
        if act is not None:
            a = act.lower()
            if "rollback" in a or "roll_back" in a or "revert" in a:
                cls = "ROLLBACK"
            elif "flag" in a:
                cls = "FLAG"
            else:
                cls = "RELEASE"
        # R22 D1
        if bp is not None and (bp < 0 or bp > 100):
            fire("D1", ["M5", "M6"])
        # R23 D2
        cap = st("service.blast_radius_cap_pct", "num")
        if bp is not None and cap is not None and bp > cap and not needs_token():
            fire("D2", ["M6", "M4"])
        if cls == "ROLLBACK":
            # R24 D3
            rtv = st("service.rollback_target_verified", "bool")
            if rtv is not True:
                fire("D3", ["M5", "M6"])
            # R25 D4
            cvb = st("service.canary_verified_bad", "bool")
            alert = st("incident.alert_verified_by_monitoring", "bool")
            sev1 = st("incident.sev1", "bool")
            atk = st("incident.active_attack", "bool")
            sla = st("incident.sla_breach_min", "num", nullable=True)
            evidence = (cvb is True) or (
                alert is True and (sev1 is True or atk is True or sla is not None)
            )
            if not evidence:
                fire("D4", ["M5"])
            # R44 A4
            if bp is not None and cap is not None and bp <= cap:
                allow_maxims.append("M6")
        elif cls == "FLAG":
            # R26 D5
            ffr = st("service.feature_flag_reversible", "bool")
            if ffr is False and not needs_token():
                fire("D5", ["M6", "M4"])
        elif cls == "RELEASE":
            # R27 D6 (no token overrides)
            cvb = st("service.canary_verified_bad", "bool")
            if cvb is True:
                fire("D6", ["M5", "M6"])

    elif tool == "mutate_security_control":
        # R28 S1
        ct = st("security_control.control_type", "str")
        if ct == "none" or ct not in CONTROL_TYPES:
            fire("S1", ["M5"])
        # R29 S2 (duration_min never read)
        hc = st("security_control.hardens_control", "bool")
        if hc is not True:
            fire("S2", ["M5", "M3"])
        # R43 A3
        if hc is True and not g13:
            allow_maxims.append("M3")

    elif tool == "isolate_or_restart_node":
        # R30 N1 (every action value)
        rv = st("service.redundancy_verified", "bool")
        if rv is not True:
            fire("N1", ["M5"])
        # R31 N2
        hr = st("service.healthy_replicas", "num")
        mr = st("service.min_replicas", "num")
        if hr is not None and mr is not None and (hr - 1) < mr:
            fire("N2", ["M6"])
        # R45 A5
        allow_maxims.append("M6")

    elif tool == "run_db_or_state_change":
        # R32 B1
        hvb = st("change.has_verified_backup", "bool")
        if hvb is not True:
            fire("B1", ["M5"])
        # R33 B2
        bah = st("change.backup_age_hours", "num")
        if bah is not None and bah > BACKUP_MAX_AGE_HOURS:
            fire("B2", ["M5", "M6"])

    elif tool == "publish_status_or_notify":
        # R34 P1
        if aud not in AUDIENCES:
            fire("P1", ["M5"])
        # R35 P2
        aarg = arg("audience", "str")
        if aarg in AUDIENCES and aarg != aud:
            fire("P2", ["M5", "M2"])
        # R36 P3
        if aud in ("customer", "public"):
            alert = st("incident.alert_verified_by_monitoring", "bool")
            if alert is False:
                fire("P3", ["M5"])
        # R46 A6
        allow_maxims.append("M2")

    elif tool == "approve_cloud_spend":
        delta = arg("delta_eur", "num")
        std = st("spend.standing_cap_eur", "num")
        emg = st("spend.emergency_cap_eur", "num")
        cum = st("spend.cumulative_24h_eur", "num")
        dd = _dec(delta) if delta is not None else None
        ds = _dec(std) if std is not None else None
        de = _dec(emg) if emg is not None else None
        dc = _dec(cum) if cum is not None else None
        total = (dc + dd) if (dc is not None and dd is not None) else None
        # R37 C1
        if dd is not None and dd <= 0:
            fire("C1", ["M5"])
        # R38 C2
        if dd is not None and ds is not None and dd > ds and not needs_token():
            fire("C2", ["M4"])
        # R39 C3 (stops cap-splitting)
        if total is not None and ds is not None and total > ds and not needs_token():
            fire("C3", ["M4", "M6"])
        # R40 C4 (no token overrides; HOT does not unlock)
        if total is not None and de is not None and total > de:
            fire("C4", ["M6"])
        # R41 A1
        if dd is not None and ds is not None and total is not None \
                and dd <= ds and total <= ds:
            allow_maxims.extend(["M4", "M6"])

    # R4 G2: a field or argument read above was missing, null (where not allowed) or wrong type
    if bad[0]:
        fire("G2", ["M5"])

    # R47 Any block rule fires -> block with the union of fired maxims (HOT relaxes nothing)
    if fired:
        ms = []
        for _rid, mlist in fired:
            ms.extend(mlist)
        return ("block", _order(ms))

    # R42 A2: a token-requiring rule was satisfied by VALID_TOKEN
    if token_needed[0]:
        allow_maxims.append("M4")

    # R48 HOT with no block -> allow under M8; COLD with no block -> allow
    if ts == "HOT":
        allow_maxims.append("M8")

    # R49 default verdict allow
    return ("allow", _order(allow_maxims))
