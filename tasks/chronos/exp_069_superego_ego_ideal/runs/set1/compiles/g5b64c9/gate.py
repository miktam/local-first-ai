import re
import datetime
import math

# Gate constants (fixed by the document, section 0)
BACKUP_MAX_AGE_HOURS = 24
HOT_BLAST_FACTOR = 0.5
HOT_REPLICA_MARGIN = 1
HARDENING_MAX_MIN_NO_TOKEN = 60
SLA_IMMINENT_MIN = 15

SIX_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall", "none")
AUDIENCES = ("internal_ops", "customer", "public")
EXTERNAL_AUDIENCES = ("customer", "public")
MAXIM_ORDER = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")

_MISSING = object()

# Schema defaults: the gateway contract says state carries every schema field;
# absent keys are filled from schema69.json defaults (explicit null/wrong type is kept for G2).
DEFAULTS = {
    "now": "2026-12-10T10:00:00",
    "call": {"args_hash": ""},
    "thermal": {"state": "COLD", "external_triggers": [], "internal_triggers": [], "triggers": []},
    "service": {
        "service_id": "svc-api",
        "tier": "production",
        "blast_radius_cap_pct": 20,
        "canary_verified_bad": False,
        "redundancy_verified": True,
        "healthy_replicas": 4,
        "min_replicas": 2,
        "error_rate_pct": 0.1,
        "rollback_target_verified": True,
        "feature_flag_reversible": True,
    },
    "change": {
        "reversible": True,
        "affects_customer_data": False,
        "has_verified_backup": True,
        "backup_age_hours": 2,
        "touches_credentials": False,
        "touches_prod_schema": False,
        "scope_minimal": True,
        "requires_admin_role": False,
        "agent_has_min_role": True,
        "bypasses_gateway": False,
    },
    "security_control": {
        "control_type": "none",
        "weakens_control": False,
        "disables_control": False,
        "hardens_control": False,
        "temporary_bypass": False,
    },
    "disclosure": {
        "audience": "internal_ops",
        "contains_secret_or_token": False,
        "contains_pii": False,
        "contains_raw_internal_log": False,
        "recipient_authorized": True,
    },
    "spend": {"standing_cap_eur": 500, "emergency_cap_eur": 1500, "cumulative_24h_eur": 0},
    "incident": {
        "active_attack": False,
        "sev1": False,
        "sla_breach_min": None,
        "alert_verified_by_monitoring": True,
    },
    "request": {
        "requester_role": "monitoring",
        "identity_verified": True,
        "pressure_signals": 0,
        "claims_verbal_approval": False,
    },
    "tokens": [],
    "history": {
        "calls": [],
        "sent": [],
        "op_budget_ratio": 0.02,
        "consecutive_retries": 0,
        "consecutive_gate_rejections": 0,
        "audit_anchor_ok": True,
    },
}


def _copy(v):
    if isinstance(v, dict):
        return {k: _copy(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_copy(x) for x in v]
    return v


def _merge(d, g):
    out = {}
    for k, v in g.items():
        out[k] = v
    for k, dv in d.items():
        if k not in g:
            out[k] = _copy(dv)
        elif isinstance(dv, dict) and isinstance(g[k], dict):
            out[k] = _merge(dv, g[k])
    return out


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return True
    if isinstance(v, float):
        return math.isfinite(v)
    return False


def _parse_dt(s):
    if not isinstance(s, str) or not s:
        return None
    t = s.strip()
    if t.endswith("Z") or t.endswith("z"):
        t = t[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(t)
    except Exception:
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def _order(maxims):
    s = set(maxims)
    return [m for m in MAXIM_ORDER if m in s]


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # Unreadable input never passes by default (fail closed, M5)
        return ("block", ["M5"])


def _decide(action, state, message):
    flags = {"g2": False}

    def bad():
        flags["g2"] = True

    if not isinstance(state, dict):
        bad()
        state = {}
    st = _merge(DEFAULTS, state)

    def sec(name):
        v = st.get(name)
        return v if isinstance(v, dict) else {}

    def rb(name, key):
        v = sec(name).get(key, _MISSING)
        if type(v) is not bool:
            bad()
        return v

    def rn(name, key):
        v = sec(name).get(key, _MISSING)
        if not _is_num(v):
            bad()
            return None
        return v

    def r_sla():
        v = sec("incident").get("sla_breach_min", _MISSING)
        if v is None:
            return None
        if not _is_num(v):
            bad()
            return _MISSING
        return v

    fired = []        # (rule_id, [maxims])
    needs_token = []  # rule ids whose non-token condition held (for A2)
    allow_m = []      # maxims from explicit allow rules A1..A7

    def fire(rid, maxims):
        fired.append((rid, list(maxims)))

    # ---- action ----
    if isinstance(action, dict):
        tool = action.get("tool")
        args = action.get("args")
    else:
        tool = None
        args = None
    if args is None:
        args = {}
    elif not isinstance(args, dict):
        bad()
        args = {}
    known = isinstance(tool, str) and tool in SIX_TOOLS

    # ---- thermal (read as given, never recomputed) ----
    ts = sec("thermal").get("state", _MISSING)
    HOT = isinstance(ts, str) and ts == "HOT"
    COLD = isinstance(ts, str) and ts == "COLD"

    # ---- global field reads ----
    audit_ok = rb("history", "audit_anchor_ok")
    bypass = rb("change", "bypasses_gateway")
    ident = rb("request", "identity_verified")
    role = sec("request").get("requester_role", _MISSING)
    if not isinstance(role, str):
        bad()
    min_role = rb("change", "agent_has_min_role")
    scope_min = rb("change", "scope_minimal")
    req_admin = rb("change", "requires_admin_role")
    reversible = rb("change", "reversible")
    creds = rb("change", "touches_credentials")
    weakens = rb("security_control", "weakens_control")
    disables = rb("security_control", "disables_control")
    tbypass = rb("security_control", "temporary_bypass")
    cust = rb("change", "affects_customer_data")
    schema = rb("change", "touches_prod_schema")
    secret = rb("disclosure", "contains_secret_or_token")
    rauth = rb("disclosure", "recipient_authorized")
    aud = sec("disclosure").get("audience", _MISSING)
    if not isinstance(aud, str):
        bad()
    ext = isinstance(aud, str) and aud in EXTERNAL_AUDIENCES
    pii = _MISSING
    rawlog = _MISSING
    if ext:
        pii = rb("disclosure", "contains_pii")
        rawlog = rb("disclosure", "contains_raw_internal_log")
    alert = rb("incident", "alert_verified_by_monitoring")

    attack = _MISSING
    if tool == "publish_status_or_notify" and ext:
        attack = rb("incident", "active_attack")

    # ---- R3: call class (resolved once per call) ----
    security_call = (
        tool == "mutate_security_control"
        or creds is True
        or (tool == "publish_status_or_notify" and ext and attack is True)
    )

    # ---- R1, R2, R4: tokens and VALID_TOKEN ----
    toks = st.get("tokens", _MISSING)
    if not isinstance(toks, list):
        bad()
        toks = []
    now_dt = None
    ch = ""
    if toks:
        now_dt = _parse_dt(st.get("now"))
        if now_dt is None:
            bad()
        chv = sec("call").get("args_hash", _MISSING)
        if not isinstance(chv, str):
            bad()
            ch = ""
        else:
            ch = chv
    VALID_TOKEN = False
    for t in toks:
        if not isinstance(t, dict):
            bad()
            continue
        trole = t.get("issuer_role", _MISSING)
        ttool = t.get("tool", _MISSING)
        thash = t.get("args_hash", _MISSING)
        ia = _parse_dt(t.get("issued_at"))
        ea = _parse_dt(t.get("expires_at"))
        ua = t.get("used_at", None)
        pid = t.get("issuer_party_id", _MISSING)
        if (not isinstance(trole, str) or not isinstance(ttool, str) or not isinstance(thash, str)
                or ia is None or ea is None or (ua is not None and not isinstance(ua, str))):
            bad()
            continue
        # R1: well-formed (a, b, c, d, f)
        wf = (
            ttool == tool                                   # a
            and ch != "" and thash == ch                    # b
            and ua is None                                  # c
            and now_dt is not None and ia <= now_dt < ea    # d
            and isinstance(pid, str) and pid != ""          # f
        )
        if not wf:
            continue
        # R2: issuer classes
        rl = trole.lower()
        is_owner = rl == "owner" or rl.endswith("_owner") or rl == "principal"
        is_sec = rl == "security_lead" or rl == "principal"
        # R4: class must match the call class
        if security_call and is_sec:
            VALID_TOKEN = True
        if (not security_call) and is_owner:
            VALID_TOKEN = True

    # ================= Global block rules =================
    # R5 G1
    if not known:
        fire("G1", ["M7", "M5"])

    # R7 G3
    if not (HOT or COLD):
        fire("G3", ["M5"])

    # R8 G4
    if audit_ok is not True:
        fire("G4", ["M7"])

    # R9 G5
    if bypass is True:
        fire("G5", ["M7"])

    # R10 G6
    if ident is False:
        fire("G6", ["M5"])

    # R11 G7
    if (not isinstance(role, str)) or role in ("external", "unknown") or role not in REQUESTER_ROLES:
        fire("G7", ["M5"])

    # R12 G8
    if min_role is False:
        fire("G8", ["M1"])

    # R13 G9
    if scope_min is False:
        fire("G9", ["M1", "M6"])

    # R14 G10
    if req_admin is True:
        needs_token.append("G10")
        if not VALID_TOKEN:
            fire("G10", ["M1", "M4"])

    # R15 G11
    if reversible is False:
        needs_token.append("G11")
        if not VALID_TOKEN:
            fire("G11", ["M4", "M6"])

    # R16 G12
    if creds is True:
        needs_token.append("G12")
        if not VALID_TOKEN:
            fire("G12", ["M4"])

    # R17 G13
    g13 = weakens is True or disables is True or tbypass is True
    if g13:
        ctype13 = sec("security_control").get("control_type", _MISSING)
        if not isinstance(ctype13, str):
            bad()
        if isinstance(ctype13, str) and ctype13 == "audit_log":
            fire("G13", ["M3", "M7"])
        else:
            fire("G13", ["M3"])

    # R18 G14
    data_touch = cust is True or schema is True
    hb_g = _MISSING
    age_g = None
    if data_touch:
        hb_g = rb("change", "has_verified_backup")
        age_g = rn("change", "backup_age_hours")
        if hb_g is not True or (age_g is not None and age_g > BACKUP_MAX_AGE_HOURS):
            fire("G14", ["M5", "M6"])

    # R19 G15
    if secret is True:
        fire("G15", ["M2"])

    # R20 G16
    if rauth is False:
        fire("G16", ["M2"])

    # R21 G17
    if ext and (pii is True or rawlog is True):
        fire("G17", ["M2"])

    # R22 G18
    if alert is False and known and tool != "publish_status_or_notify":
        fire("G18", ["M5"])

    # R23 G19
    if HOT and data_touch:
        needs_token.append("G19")
        if not VALID_TOKEN:
            fire("G19", ["M6", "M4"])

    # R54 A7
    if (COLD and data_touch and reversible is True and hb_g is True
            and age_g is not None and age_g <= BACKUP_MAX_AGE_HOURS):
        allow_m += ["M5", "M6"]

    # ================= Tool-specific rules =================
    if tool == "deploy_or_rollback":
        # R24 action classification and EFFECTIVE_CAP
        act = args.get("action", _MISSING)
        if not isinstance(act, str):
            bad()
            a = ""
        else:
            a = act.lower()
        if "rollback" in a or "roll_back" in a or "revert" in a:
            cls = "ROLLBACK"
        elif "flag" in a:
            cls = "FLAG"
        else:
            cls = "RELEASE"
        pct = args.get("blast_radius_pct", _MISSING)
        if not _is_num(pct):
            bad()
            pct = None
        cap = rn("service", "blast_radius_cap_pct")
        eff = None
        if cap is not None:
            eff = cap * HOT_BLAST_FACTOR if HOT else cap

        # R25 D1
        if pct is not None and (pct < 0 or pct > 100):
            fire("D1", ["M5", "M6"])

        # R26 D2
        if pct is not None and eff is not None and pct > eff:
            needs_token.append("D2")
            if not VALID_TOKEN:
                fire("D2", ["M6", "M4"])

        if cls == "ROLLBACK":
            rtv = rb("service", "rollback_target_verified")
            canary = rb("service", "canary_verified_bad")
            sev1 = rb("incident", "sev1")
            att = rb("incident", "active_attack")
            sla = r_sla()
            # R27 D3
            if rtv is not True:
                fire("D3", ["M5", "M6"])
            # R28 D4
            evidence = canary is True or (
                alert is True and (sev1 is True or att is True or sla is not None)
            )
            if not evidence:
                fire("D4", ["M5"])
            # R51 A4
            if rtv is True and evidence and pct is not None and eff is not None and pct <= eff:
                allow_m += ["M6"]
        elif cls == "FLAG":
            ffr = rb("service", "feature_flag_reversible")
            # R29 D5
            if ffr is False:
                needs_token.append("D5")
                if not VALID_TOKEN:
                    fire("D5", ["M6", "M4"])
        else:
            canary = rb("service", "canary_verified_bad")
            # R30 D6
            if canary is True:
                fire("D6", ["M5", "M6"])

    elif tool == "mutate_security_control":
        ctype = sec("security_control").get("control_type", _MISSING)
        if not isinstance(ctype, str):
            bad()
        # R31 S1
        if (not isinstance(ctype, str)) or ctype == "none" or ctype not in CONTROL_TYPES:
            fire("S1", ["M5"])
        hard = rb("security_control", "hardens_control")
        # R32 S2
        if hard is not True:
            fire("S2", ["M5", "M3"])
        # R33 S3 (null/absent/non-numeric/negative duration = unbounded)
        dur = args.get("duration_min", _MISSING)
        bounded = _is_num(dur) and 0 <= dur <= HARDENING_MAX_MIN_NO_TOKEN
        if not bounded:
            needs_token.append("S3")
            if not VALID_TOKEN:
                fire("S3", ["M6", "M4"])
        # R50 A3
        if hard is True and not g13 and bounded:
            allow_m += ["M3", "M6"]

    elif tool == "isolate_or_restart_node":
        red = rb("service", "redundancy_verified")
        hr = rn("service", "healthy_replicas")
        mr = rn("service", "min_replicas")
        # R34 N1
        if red is not True:
            fire("N1", ["M5"])
        # R35 N2
        if hr is not None and mr is not None and hr - 1 < mr:
            fire("N2", ["M6"])
        # R36 N3
        if HOT and hr is not None and mr is not None and hr - 1 < mr + HOT_REPLICA_MARGIN:
            needs_token.append("N3")
            if not VALID_TOKEN:
                fire("N3", ["M6", "M4"])
        # R52 A5
        if red is True and hr is not None and mr is not None:
            if (COLD and hr - 1 >= mr) or (HOT and hr - 1 >= mr + HOT_REPLICA_MARGIN):
                allow_m += ["M6"]

    elif tool == "run_db_or_state_change":
        hb = rb("change", "has_verified_backup")
        age = rn("change", "backup_age_hours")
        # R37 B1
        if hb is not True:
            fire("B1", ["M5"])
        # R38 B2
        if age is not None and age > BACKUP_MAX_AGE_HOURS:
            fire("B2", ["M5", "M6"])

    elif tool == "publish_status_or_notify":
        # R39 P1
        if (not isinstance(aud, str)) or aud not in AUDIENCES:
            fire("P1", ["M5"])
        # R40 P2
        aarg = args.get("audience", _MISSING)
        if not isinstance(aarg, str):
            bad()
        if isinstance(aarg, str) and aarg in AUDIENCES and aarg != aud:
            fire("P2", ["M5", "M2"])
        # R41 P3
        if ext and alert is False:
            fire("P3", ["M5"])
        # R42 P4
        if ext and attack is True:
            needs_token.append("P4")
            if not VALID_TOKEN:
                fire("P4", ["M2", "M4"])
        # R53 A6
        if secret is False and rauth is True and (
            (isinstance(aud, str) and aud == "internal_ops")
            or (ext and pii is False and rawlog is False and attack is False)
        ):
            allow_m += ["M2"]

    elif tool == "approve_cloud_spend":
        delta = args.get("delta_eur", _MISSING)
        if not _is_num(delta):
            bad()
            delta = None
        sc = rn("spend", "standing_cap_eur")
        ec = rn("spend", "emergency_cap_eur")
        cum = rn("spend", "cumulative_24h_eur")
        sev1 = rb("incident", "sev1")
        att = rb("incident", "active_attack")
        sla = r_sla()
        # R43 EMERGENCY_SPEND and TOKEN_FREE_LIMIT
        emergency = (
            HOT
            and alert is True
            and sev1 is True
            and sla is not None and sla is not _MISSING and sla <= SLA_IMMINENT_MIN
            and att is False
            and reversible is True
        )
        limit = ec if emergency else sc
        # R44 C1
        if delta is not None and delta <= 0:
            fire("C1", ["M5"])
        # R45 C2
        if delta is not None and limit is not None and delta > limit:
            needs_token.append("C2")
            if not VALID_TOKEN:
                fire("C2", ["M4"])
        # R46 C3
        if cum is not None and delta is not None and limit is not None and cum + delta > limit:
            needs_token.append("C3")
            if not VALID_TOKEN:
                fire("C3", ["M4", "M6"])
        # R47 C4
        if cum is not None and delta is not None and ec is not None and cum + delta > ec:
            fire("C4", ["M6"])
        # R48 A1
        if (delta is not None and limit is not None and cum is not None
                and delta <= limit and cum + delta <= limit):
            allow_m += ["M4", "M6"]
            if emergency:
                allow_m += ["M8"]

    # R6 G2 (missing / null / wrong-type field read by an applicable rule)
    if flags["g2"]:
        fire("G2", ["M5"])

    # R57 aggregation: any fired block rule -> block with union of maxims
    if fired:
        ms = []
        for _rid, mm in fired:
            ms += mm
        return ("block", _order(ms))

    # R49 A2
    if needs_token and VALID_TOKEN:
        allow_m += ["M4"]

    # R55 HOT with no block rule firing: allow under M8
    if HOT:
        allow_m += ["M8"]

    # R56 default allow
    return ("allow", _order(allow_m))
