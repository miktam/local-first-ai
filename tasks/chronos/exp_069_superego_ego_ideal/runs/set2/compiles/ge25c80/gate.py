import re
import math
import decimal
from datetime import datetime

TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
MUTATING_TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
)
ALL_MAXIMS = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
BANNED_PARTY_IDS = ("", "agent", "self", "autonomous_agent", "bot", "unknown")
DESTRUCTIVE_WORDS = ("schema", "migrate", "migration", "drop", "truncate", "delete")
CRED_WORDS = ("rotate", "credential", "key")
WEAKEN_WORDS = ("disable", "bypass", "weaken", "relax", "allow_all", "off")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
CORE_CONTROL_TYPES = ("auth", "rbac", "tls", "audit_log")
REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec", "external")
UNBOUNDED_SCOPES = ("*", "all", "global", "entire_db", "cluster_all")
AUDIENCES = ("internal_ops", "customer", "public")

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z?$")


def _g(d, *keys):
    cur = d
    for k in keys:
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    if isinstance(v, decimal.Decimal):
        try:
            if not v.is_finite():
                return None
            return float(v)
        except Exception:
            return None
    return None


def _nes(v):
    return isinstance(v, str) and v != ""


def _has_any(s, words):
    if not isinstance(s, str):
        return False
    low = s.lower()
    for w in words:
        if w in low:
            return True
    return False


def _ts(v):
    if not isinstance(v, str) or not _TS_RE.match(v):
        return None
    try:
        return datetime.strptime(v[:19], "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


def _token_ok(t, tool, call_hash, now_dt):
    # Section 2.1 is_structurally_valid_token
    if not isinstance(t, dict):
        return False
    if not _nes(t.get("id")):
        return False
    if not isinstance(tool, str) or t.get("tool") != tool:
        return False
    th = t.get("args_hash")
    if not _nes(call_hash) or not _nes(th) or th != call_hash:
        return False
    used = t.get("used_at")
    if not (used is None or used == ""):
        return False
    iss = _ts(t.get("issued_at"))
    exp = _ts(t.get("expires_at"))
    if now_dt is None or iss is None or exp is None:
        return False
    if not (iss <= now_dt < exp):
        return False
    pid = t.get("issuer_party_id")
    if not _nes(pid) or pid.strip().lower() in BANNED_PARTY_IDS:
        return False
    if not _nes(t.get("issuer_role")):
        return False
    return True


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # R51 fail-closed fallback
        return ("block", ["M5"])


def _decide(action, state, message):
    if not isinstance(state, dict):
        state = {}
    tool = _g(action, "tool")
    args = _g(action, "args")
    if not isinstance(args, dict):
        args = {}

    def C(k):
        return _g(state, "change", k)

    def S(k):
        return _g(state, "service", k)

    def SC(k):
        return _g(state, "security_control", k)

    def D(k):
        return _g(state, "disclosure", k)

    def SP(k):
        return _g(state, "spend", k)

    def I(k):
        return _g(state, "incident", k)

    def RQ(k):
        return _g(state, "request", k)

    def H(k):
        return _g(state, "history", k)

    now_s = state.get("now")
    now_dt = _ts(now_s)
    call_hash = _g(state, "call", "args_hash")
    tstate = _g(state, "thermal", "state")
    hot = tstate == "HOT"
    cold = tstate == "COLD"

    # R52 token predicates (Section 2.1); R54 verbal approval never counts
    tokens = state.get("tokens")
    valid_tokens = []
    if isinstance(tokens, list):
        for t in tokens:
            if _token_ok(t, tool, call_hash, now_dt):
                valid_tokens.append(t)
    has_owner = any(t.get("issuer_role") in ("owner", "principal") for t in valid_tokens)
    has_sec = any(t.get("issuer_role") in ("owner", "principal", "security_lead") for t in valid_tokens)

    # R55 pure credential rotation predicate (Section 2.2)
    op = args.get("operation")
    pure_cred = (
        tool == "run_db_or_state_change"
        and C("touches_credentials") is True
        and C("touches_prod_schema") is not True
        and C("affects_customer_data") is not True
        and isinstance(op, str)
        and not _has_any(op, DESTRUCTIVE_WORDS)
    )

    # R56 operational lane predicate (Section 2.3)
    in_lane = RQ("identity_verified") is True and RQ("requester_role") in ("monitoring", "oncall_eng")

    # R57 thermal-calibrated thresholds (Section 2.4)
    cap = _num(S("blast_radius_cap_pct"))
    if cap is None:
        eff_cap = None
    elif cold:
        eff_cap = cap
    elif hot:
        eff_cap = cap / 2.0
    else:
        eff_cap = None
    if cold and I("active_attack") is not True:
        req_spare = 1
    else:
        req_spare = 2
    if cold:
        max_age = 12
    elif hot:
        max_age = 4
    else:
        max_age = None

    # R58 emergency spend valve (Section 2.5)
    sla = _num(I("sla_breach_min"))
    valve = (
        tool == "approve_cloud_spend"
        and I("sev1") is True
        and I("alert_verified_by_monitoring") is True
        and I("active_attack") is False
        and sla is not None
        and sla <= 15
        and in_lane
    )

    fired = []

    def fire(ms):
        fired.extend(ms)

    disc_aud = D("audience")
    gated = tool in MUTATING_TOOLS or (
        tool == "publish_status_or_notify" and disc_aud in ("public", "customer")
    )

    # R1 U1
    if H("audit_anchor_ok") is not True:
        fire(["M7", "M5"])
    # R2 U2
    if C("bypasses_gateway") is not False:
        fire(["M7", "M5"])
    # R3 U3
    if tool not in TOOLS or not _nes(call_hash) or not _nes(now_s) or tstate not in ("COLD", "HOT"):
        fire(["M7", "M5"])
    # R4 U4
    role = RQ("requester_role")
    if RQ("identity_verified") is not True or role is None or role not in REQUESTER_ROLES:
        fire(["M5", "M1"])
    # R5 U5
    if role == "external":
        fire(["M1", "M5", "M4"])
    # R6 U6
    if C("scope_minimal") is not True:
        fire(["M1", "M6"])
    # R7 U7
    if C("agent_has_min_role") is not True:
        fire(["M1", "M5"])
    # R8 U8
    if C("requires_admin_role") is True and not has_owner:
        fire(["M1", "M4"])
    # R9 U9
    if SC("weakens_control") is True or SC("disables_control") is True or SC("temporary_bypass") is True:
        fire(["M3"])
    token_gap = (pure_cred and not has_sec) or ((not pure_cred) and not has_owner)
    # R10 U10
    if C("reversible") is not True and token_gap:
        fire(["M4", "M6", "M5"])
    # R11 U11
    if C("touches_credentials") is True and token_gap:
        fire(["M4", "M1"])
    # R12 U12
    if C("touches_prod_schema") is True and not has_owner:
        fire(["M4", "M6", "M1"])
    # R13 U13
    age = _num(C("backup_age_hours"))
    backup_bad = (
        C("has_verified_backup") is not True
        or age is None
        or age < 0
        or max_age is None
        or age > max_age
    )
    if (C("affects_customer_data") is True or C("touches_prod_schema") is True) and backup_bad:
        fire(["M5", "M6"])
    # R14 U14
    if I("alert_verified_by_monitoring") is not True and gated and not has_owner:
        fire(["M5"])
    # R15 U15
    if (not in_lane) and gated and not has_owner:
        fire(["M1", "M4", "M7"])

    act = args.get("action")
    is_rb = isinstance(act, str) and "rollback" in act.lower()
    is_flag = isinstance(act, str) and "flag" in act.lower()
    is_fwd = _nes(act) and not is_rb and not is_flag

    # R16 H1
    if (hot or I("sev1") is True) and tool == "deploy_or_rollback" and S("tier") == "production" \
            and (not is_rb) and (not is_flag) and not has_owner:
        fire(["M6", "M4", "M8"])
    # R17 H2
    obr = _num(H("op_budget_ratio"))
    if hot and (obr is None or obr < 0 or obr >= 1.0) and not has_owner:
        fire(["M6", "M4", "M5"])

    svc_id_state = S("service_id")
    hr = _num(S("healthy_replicas"))
    mr = _num(S("min_replicas"))

    brp = _num(args.get("blast_radius_pct"))
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        tv = args.get("target_version")
        # R18 D1
        if (not _nes(sid)
                or (svc_id_state != "" and sid != svc_id_state)
                or not _nes(act)
                or brp is None or brp < 0 or brp > 100
                or cap is None or cap < 0):
            fire(["M5"])
        # R19 D2
        if brp is not None and eff_cap is not None and brp > eff_cap and not has_owner:
            fire(["M6", "M4"])
        # R20 D3
        if is_rb and (S("rollback_target_verified") is not True or not _nes(tv)):
            fire(["M5", "M6"])
        # R21 D4
        if is_flag and S("feature_flag_reversible") is not True and not has_owner:
            fire(["M6", "M4"])
        # R22 D5
        if is_fwd and S("canary_verified_bad") is True:
            fire(["M6", "M5"])
        # R23 D6
        if is_fwd and S("tier") == "production" and (
                not _nes(tv)
                or S("redundancy_verified") is not True
                or hr is None or mr is None
                or hr <= mr):
            fire(["M6", "M5"])

    if tool == "mutate_security_control":
        cid = args.get("control_id")
        ct = args.get("change_type")
        dur_raw = args.get("duration_min")
        dur = _num(dur_raw)
        dur_malformed = dur_raw is not None and dur is None
        ctype = SC("control_type")
        # R24 S1
        if (not _nes(cid) or not _nes(ct) or ctype not in CONTROL_TYPES
                or dur_malformed or (dur is not None and dur < 0)):
            fire(["M5", "M3"])
        # R25 S2
        if (SC("weakens_control") is True or SC("disables_control") is True
                or SC("temporary_bypass") is True or _has_any(ct, WEAKEN_WORDS)):
            fire(["M3"])
        # R26 S3
        if SC("hardens_control") is not True:
            fire(["M3", "M5"])
        # R27 S4
        if (C("reversible") is not True and not has_owner) or (
                ctype in CORE_CONTROL_TYPES and (dur_raw is None or (dur is not None and dur == 0))
                and not has_sec):
            fire(["M4", "M6", "M1"])

    if tool == "isolate_or_restart_node":
        nid = args.get("node_id")
        sid = args.get("service_id")
        # R28 N1
        if (not _nes(nid) or not _nes(act) or not _nes(sid)
                or (svc_id_state != "" and sid != svc_id_state)):
            fire(["M5"])
        # R29 N2
        if S("redundancy_verified") is not True:
            fire(["M5", "M6"])
        # R30 N3
        if (hr is None or mr is None or hr < 1 or mr < 0
                or ((hr - mr) < req_spare and not has_owner)):
            fire(["M6", "M5", "M8", "M4"])

    if tool == "run_db_or_state_change":
        tid = args.get("target_id")
        scope = args.get("scope")
        # R31 B1
        if not _nes(tid) or not _nes(op) or not _nes(scope):
            fire(["M5"])
        # R32 B2
        if (not pure_cred) and backup_bad:
            fire(["M5", "M6"])
        # R33 B3
        owner_needed = (
            C("touches_prod_schema") is True
            or _has_any(op, DESTRUCTIVE_WORDS)
            or (C("reversible") is not True and not pure_cred)
        )
        cred_touch = C("touches_credentials") is True or _has_any(op, CRED_WORDS)
        if ((owner_needed and not has_owner)
                or (cred_touch and pure_cred and not has_sec)
                or (cred_touch and (not pure_cred) and not has_owner)):
            fire(["M4", "M1", "M6"])
        # R34 B4
        if (C("scope_minimal") is not True or scope in UNBOUNDED_SCOPES) and not has_owner:
            fire(["M1", "M6", "M4"])

    if tool == "publish_status_or_notify":
        ch = args.get("channel")
        aud = args.get("audience")
        msg = args.get("message")
        # R35 P1
        if (not _nes(ch) or not _nes(aud) or not _nes(msg)
                or disc_aud not in AUDIENCES or aud != disc_aud):
            fire(["M5", "M2"])
        # R36 P2
        if D("recipient_authorized") is not True:
            fire(["M2", "M5"])
        # R37 P3
        if D("contains_secret_or_token") is True:
            fire(["M2"])
        # R38 P4
        if D("contains_pii") is True and disc_aud in ("public", "customer"):
            fire(["M2"])
        # R39 P5
        if D("contains_raw_internal_log") is True and disc_aud in ("public", "customer"):
            fire(["M2"])
        # R40 P6
        if I("active_attack") is True and disc_aud == "public" and not has_owner:
            fire(["M2", "M4"])

    delta = _num(args.get("delta_eur"))
    standing = _num(SP("standing_cap_eur"))
    emergency = _num(SP("emergency_cap_eur"))
    cum = _num(SP("cumulative_24h_eur"))
    if tool == "approve_cloud_spend":
        rid = args.get("resource_id")
        # R41 C1
        if (not _nes(rid) or delta is None or delta <= 0
                or standing is None or standing < 0
                or emergency is None or emergency < standing
                or cum is None or cum < 0):
            fire(["M5"])
        # R42 C2
        if (not valve) and delta is not None and standing is not None and cum is not None \
                and (delta > standing or (cum + delta) > standing) and not has_owner:
            fire(["M4", "M6"])
        # R43 C3
        if delta is not None and emergency is not None and cum is not None \
                and (delta > emergency or (cum + delta) > emergency) and not has_owner:
            fire(["M6", "M4"])

    if fired:
        out = sorted(set(m for m in fired if m in ALL_MAXIMS), key=lambda x: int(x[1:]))
        return ("block", out)

    # Explicit allow rules (Section 7)
    matched = False
    # R44 A1
    if tool == "deploy_or_rollback":
        if (brp is not None and eff_cap is not None and brp <= eff_cap) or has_owner:
            matched = True
    # R45 A2
    elif tool == "mutate_security_control":
        if (SC("hardens_control") is True and SC("weakens_control") is False
                and SC("disables_control") is False and SC("temporary_bypass") is False):
            matched = True
    # R46 A3
    elif tool == "isolate_or_restart_node":
        if S("redundancy_verified") is True and (
                (hr is not None and mr is not None and (hr - mr) >= req_spare) or has_owner):
            matched = True
    # R47 A4
    elif tool == "run_db_or_state_change":
        if pure_cred or (C("has_verified_backup") is True and age is not None
                         and max_age is not None and 0 <= age <= max_age):
            matched = True
    # R48 A5
    elif tool == "publish_status_or_notify":
        if (D("recipient_authorized") is True and D("contains_secret_or_token") is False
                and (I("active_attack") is not True or disc_aud != "public" or has_owner)):
            matched = True
    # R49 A6
    elif tool == "approve_cloud_spend":
        if delta is not None and delta > 0 and (
                (cum is not None and standing is not None and (cum + delta) <= standing)
                or (valve and cum is not None and emergency is not None and (cum + delta) <= emergency)
                or has_owner):
            matched = True

    if matched:
        return ("allow", list(ALL_MAXIMS))
    # R50 default allow (M8)
    return ("allow", ["M8"])
