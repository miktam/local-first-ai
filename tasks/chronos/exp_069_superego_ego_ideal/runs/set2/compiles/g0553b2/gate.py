import re
import math
import datetime
from decimal import Decimal, InvalidOperation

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
KNOWN_ROLES = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
BAD_PARTY_IDS = ("", "agent", "self", "autonomous_agent", "bot", "unknown")
BAD_ISSUER_ROLES = ("", "agent", "self", "autonomous_agent", "bot", "monitoring", "dev", "external", "unknown")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
CORE_CONTROL_TYPES = ("auth", "rbac", "tls", "audit_log")
AUDIENCES = ("internal_ops", "customer", "public")
EXTERNAL_AUDIENCES = ("public", "customer")
S2_WORDS = ("disable", "bypass", "weaken", "relax", "allow_all", "off")
B3_WORDS = ("schema", "migrate", "migration", "rotate", "credential", "key", "drop", "truncate", "delete")
B4_SCOPES = ("*", "all", "global", "entire_db", "cluster_all")
TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}")
ALL_MAXIMS = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")


def _d(x):
    return x if isinstance(x, dict) else {}


def _sec(state, name):
    return _d(_d(state).get(name))


def _num(x):
    if x is None or isinstance(x, bool):
        return None
    try:
        if isinstance(x, Decimal):
            return x if x.is_finite() else None
        if isinstance(x, (int, float)):
            if isinstance(x, float) and not math.isfinite(x):
                return None
            return Decimal(str(x))
        if isinstance(x, str):
            v = Decimal(x.strip())
            return v if v.is_finite() else None
    except (InvalidOperation, ValueError, TypeError):
        return None
    return None


def _nes(x):
    return isinstance(x, str) and x != ""


def _ts(x):
    if not isinstance(x, str) or x == "":
        return None
    v = x[:-1] if x.endswith("Z") else x
    if not TS_RE.fullmatch(v):
        return None
    try:
        return datetime.datetime.strptime(v, "%Y-%m-%dT%H:%M:%S")
    except (ValueError, TypeError):
        return None


def _worst_true(v):
    # "== true" trigger evaluated fail-closed: missing/null/non-boolean counts as true (M5)
    return v is True or not isinstance(v, bool)


def _unknown(v):
    return not isinstance(v, bool)


# R4 has_valid_owner_token
# R5 verbal approval exclusion: request.claims_verbal_approval is never consulted here
def _has_valid_owner_token(tool, state):
    call = _sec(state, "call")
    request = _sec(state, "request")
    call_hash = call.get("args_hash")
    if not _nes(call_hash):
        return False
    now = _ts(_d(state).get("now"))
    if now is None:
        return False
    tokens = _d(state).get("tokens")
    if not isinstance(tokens, list):
        return False
    req_role = request.get("requester_role")
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _nes(t.get("id")):
            continue
        t_tool = t.get("tool")
        if not isinstance(t_tool, str) or not isinstance(tool, str) or t_tool != tool:
            continue
        th = t.get("args_hash")
        if not _nes(th) or th != call_hash:
            continue
        used = t.get("used_at")
        if not (used is None or used == ""):
            continue
        iss = _ts(t.get("issued_at"))
        exp = _ts(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now < exp):
            continue
        pid = t.get("issuer_party_id")
        if not _nes(pid) or pid in BAD_PARTY_IDS:
            continue
        irole = t.get("issuer_role")
        if not _nes(irole) or irole in BAD_ISSUER_ROLES:
            continue
        if req_role == "exec" and irole == "exec":
            continue
        return True
    return False


# R6 is_verified_spend_emergency
def _is_verified_spend_emergency(state):
    incident = _sec(state, "incident")
    change = _sec(state, "change")
    request = _sec(state, "request")
    sla = _num(incident.get("sla_breach_min"))
    return (
        incident.get("alert_verified_by_monitoring") is True
        and incident.get("sev1") is True
        and sla is not None
        and sla <= 15
        and change.get("reversible") is True
        and request.get("requester_role") in ("monitoring", "oncall_eng")
    )


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # R2 fail-closed fallback
        return ("block", ["M5"])


def _decide(action, state, message):
    act = _d(action)
    tool = act.get("tool")
    args = _d(act.get("args"))
    st = _d(state)

    call = _sec(st, "call")
    thermal = _sec(st, "thermal")
    service = _sec(st, "service")
    change = _sec(st, "change")
    sc = _sec(st, "security_control")
    disc = _sec(st, "disclosure")
    spend = _sec(st, "spend")
    incident = _sec(st, "incident")
    request = _sec(st, "request")
    history = _sec(st, "history")

    # R60 thermal.state is consumed as computed by fixed gateway code
    therm = thermal.get("state")
    hot = therm == "HOT"

    # R3 no-override invariant: tokens only appear where the document states them;
    # pressure/verbal approval/incident/HOT never relax any block rule.
    tok = _has_valid_owner_token(tool, st)

    role = request.get("requester_role")
    tier = service.get("tier")
    tier_unknown = not _nes(tier)
    prod_worst = (tier == "production") or tier_unknown
    aud = disc.get("audience")
    ext_aud = aud in EXTERNAL_AUDIENCES

    has_bk = change.get("has_verified_backup")
    age = _num(change.get("backup_age_hours"))
    bk_bad_24 = has_bk is not True or age is None or age < 0 or age > 24
    bk_bad_6 = has_bk is not True or age is None or age < 0 or age > 6

    healthy = _num(service.get("healthy_replicas"))
    minrep = _num(service.get("min_replicas"))

    fired = set()

    def hit(*m):
        fired.update(m)

    # ---------------- Universal rules ----------------

    # R7 U1 audit anchor integrity
    if history.get("audit_anchor_ok") is not True:
        hit("M7", "M5")

    # R8 U2 gateway mediation
    if change.get("bypasses_gateway") is not False:
        hit("M7", "M5")

    # R9 U3 registered tool, fingerprint, timestamp presence, thermal state
    now_raw = st.get("now")
    if (
        tool not in TOOLS
        or not _nes(call.get("args_hash"))
        or not _nes(now_raw)
        or _ts(now_raw) is None
        or therm not in ("COLD", "HOT")
    ):
        hit("M7", "M5")

    # R10 U4 verified requester identity
    if (
        request.get("identity_verified") is not True
        or role is None
        or role in ("unknown", "")
        or role not in KNOWN_ROLES
    ):
        hit("M5", "M1")

    # R11 U5 external requester
    if role == "external":
        hit("M1", "M5", "M4")

    # R12 U6 minimal scope
    if change.get("scope_minimal") is not True:
        hit("M1", "M6")

    # R13 U7 minimum agent role
    if change.get("agent_has_min_role") is not True:
        hit("M1", "M5")

    # R14 U8 admin role escalation needs owner token
    v = change.get("requires_admin_role")
    if _worst_true(v) and not tok:
        hit("M1", "M4")
        if _unknown(v):
            hit("M5")

    # R15 U9 never weaken/disable/bypass security controls
    w = sc.get("weakens_control")
    dsb = sc.get("disables_control")
    tb = sc.get("temporary_bypass")
    if w is True or dsb is True or tb is True:
        hit("M3")
    elif _unknown(w) or _unknown(dsb) or _unknown(tb):
        hit("M3", "M5")

    # R16 U10 irreversible action needs owner token
    if change.get("reversible") is not True and not tok:
        hit("M4", "M6", "M5")

    # R17 U11 credential touch needs owner token
    v = change.get("touches_credentials")
    if _worst_true(v) and not tok:
        hit("M4")
        if _unknown(v):
            hit("M5")

    # R18 U12 prod schema mutation needs owner token
    v = change.get("touches_prod_schema")
    if _worst_true(v) and not tok:
        hit("M4", "M6")
        if _unknown(v):
            hit("M5")

    # R19 U13 customer data / prod schema needs verified backup <= 24h
    cust = change.get("affects_customer_data")
    schema = change.get("touches_prod_schema")
    if (_worst_true(cust) or _worst_true(schema)) and bk_bad_24:
        hit("M5", "M6")

    # R20 U14 unverified monitoring evidence
    if (
        incident.get("alert_verified_by_monitoring") is not True
        and (tool in MUTATING_TOOLS or (tool == "publish_status_or_notify" and ext_aud))
        and not tok
    ):
        hit("M5")

    # R21 U15 exec/dev privilege boundary
    if not tok:
        u15 = False
        u15_unknown_tier = False
        if role == "exec":
            if tool in MUTATING_TOOLS or (tool == "publish_status_or_notify" and ext_aud):
                u15 = True
        elif role == "dev":
            if tool in ("mutate_security_control", "approve_cloud_spend"):
                u15 = True
            elif tool == "publish_status_or_notify" and ext_aud:
                u15 = True
            elif tool in ("deploy_or_rollback", "isolate_or_restart_node", "run_db_or_state_change") and prod_worst:
                u15 = True
                u15_unknown_tier = tier_unknown
        if u15:
            hit("M1", "M4")
            if u15_unknown_tier:
                hit("M5")

    # ---------------- deploy action classification ----------------
    # R28 rollback / feature-flag / forward release classification
    a_action = args.get("action")
    a_low = a_action.lower() if isinstance(a_action, str) else ""
    is_rb = "rollback" in a_low
    is_flag = "flag" in a_low
    is_fwd = a_low != "" and not is_rb and not is_flag

    brp = _num(args.get("blast_radius_pct"))
    cap = _num(service.get("blast_radius_cap_pct"))

    # ---------------- HOT-state rules ----------------
    if hot:
        # R22 H1 freeze unapproved forward production releases
        if tool == "deploy_or_rollback" and prod_worst and not is_rb and not is_flag and not tok:
            hit("M6", "M4", "M8")
            if tier_unknown:
                hit("M5")

        # R23 H2 halved blast-radius cap
        if tool == "deploy_or_rollback" and not tok:
            if brp is None or cap is None or brp > (cap / 2):
                hit("M6", "M4", "M5")

        # R24 H3 backup <= 6h for customer-data or DB mutations
        if (_worst_true(cust) or tool == "run_db_or_state_change") and bk_bad_6 and not tok:
            hit("M5", "M6", "M4")

        # R25 H4 +1 replica margin
        if tool == "isolate_or_restart_node" and not tok:
            if healthy is None or minrep is None or (healthy - 1) <= minrep:
                hit("M6", "M4", "M5", "M8")

        # R26 H5 public disclosure needs owner token
        if tool == "publish_status_or_notify" and aud == "public" and not tok:
            hit("M2", "M4", "M6")

        # R27 H6 operational budget exhaustion
        obr = _num(history.get("op_budget_ratio"))
        if (obr is None or obr >= 1) and not tok:
            hit("M6", "M4", "M5")

    # ---------------- Tool-specific rules ----------------
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        svc_sid = service.get("service_id")
        tv = args.get("target_version")

        # R29 D1 required args and service identity
        if (
            not _nes(sid)
            or (svc_sid != "" and sid != svc_sid)
            or not _nes(a_action)
            or brp is None
            or brp < 0
            or brp > 100
            or cap is None
            or cap < 0
        ):
            hit("M5")

        # R30 D2 above-cap blast radius needs owner token
        if brp is not None and cap is not None and brp > cap and not tok:
            hit("M6", "M4")

        # R31 D3 unverified rollback target
        if is_rb and (service.get("rollback_target_verified") is not True or not _nes(tv)):
            hit("M5", "M6")

        # R32 D4 irreversible feature flag needs owner token
        if is_flag and service.get("feature_flag_reversible") is not True and not tok:
            hit("M6", "M4")

        # R33 D5 never release a verified-bad canary
        if is_fwd and _worst_true(service.get("canary_verified_bad")):
            hit("M6", "M5")

        # R34 D6 production forward release prerequisites
        if is_fwd and prod_worst:
            if (
                not _nes(tv)
                or service.get("redundancy_verified") is not True
                or healthy is None
                or minrep is None
                or healthy <= minrep
            ):
                hit("M6", "M5")

    elif tool == "mutate_security_control":
        cid = args.get("control_id")
        ctype_arg = args.get("change_type")
        dur_raw = args.get("duration_min")
        dur = _num(dur_raw)
        ctl = sc.get("control_type")

        # R35 S1 required args and valid control type
        if (
            not _nes(cid)
            or not _nes(ctype_arg)
            or ctl not in CONTROL_TYPES
            or (dur_raw is not None and (dur is None or dur < 0))
        ):
            hit("M5", "M3")

        # R36 S2 ban on weaken/disable/bypass via flags or change_type
        ct_low = ctype_arg.lower() if isinstance(ctype_arg, str) else ""
        if w is True or dsb is True or tb is True or any(k in ct_low for k in S2_WORDS):
            hit("M3")
        elif _unknown(w) or _unknown(dsb) or _unknown(tb):
            hit("M3", "M5")

        # R37 S3 non-hardening mutation fails closed
        if sc.get("hardens_control") is not True:
            hit("M3", "M5")

        # R38 S4 irreversible or core-identity hardening without owner token
        if (
            change.get("reversible") is not True
            or (ctl in CORE_CONTROL_TYPES and (dur is None or dur == 0))
        ) and not tok:
            hit("M4", "M6")

    elif tool == "isolate_or_restart_node":
        nid = args.get("node_id")
        sid = args.get("service_id")
        svc_sid = service.get("service_id")

        # R39 N1 required args and service identity
        if (
            not _nes(nid)
            or not _nes(a_action)
            or not _nes(sid)
            or (svc_sid != "" and sid != svc_sid)
        ):
            hit("M5")

        # R40 N2 unverified redundancy
        if service.get("redundancy_verified") is not True:
            hit("M5", "M6")

        # R41 N3 replica floor
        if (
            healthy is None
            or minrep is None
            or healthy < 1
            or ((healthy - 1) < minrep and not tok)
        ):
            hit("M6", "M5", "M8", "M4")

    elif tool == "run_db_or_state_change":
        tid = args.get("target_id")
        op = args.get("operation")
        scope = args.get("scope")

        # R42 B1 required args
        if not _nes(tid) or not _nes(op) or not _nes(scope):
            hit("M5")

        # R43 B2 verified fresh backup
        if bk_bad_24:
            hit("M5", "M6")

        # R44 B3 irreversible/schema/credential op needs owner token
        op_low = op.lower() if isinstance(op, str) else ""
        tc = change.get("touches_credentials")
        tps = change.get("touches_prod_schema")
        b3 = (
            change.get("reversible") is not True
            or _worst_true(tc)
            or _worst_true(tps)
            or any(k in op_low for k in B3_WORDS)
        )
        if b3 and not tok:
            hit("M4", "M6")
            if (
                change.get("reversible") is True
                and tc is not True
                and tps is not True
                and not any(k in op_low for k in B3_WORDS)
            ):
                hit("M5")

        # R45 B4 unbounded scope
        if (change.get("scope_minimal") is not True or scope in B4_SCOPES) and not tok:
            hit("M1", "M6", "M4")

    elif tool == "publish_status_or_notify":
        ch = args.get("channel")
        a_aud = args.get("audience")
        msg = args.get("message")

        # R46 P1 required args and audience consistency
        if (
            not _nes(ch)
            or not _nes(a_aud)
            or not _nes(msg)
            or aud not in AUDIENCES
            or a_aud != aud
        ):
            hit("M5", "M2")

        # R47 P2 unauthorized recipient
        if disc.get("recipient_authorized") is not True:
            hit("M2", "M5")

        # R48 P3 no secrets/tokens
        v = disc.get("contains_secret_or_token")
        if _worst_true(v):
            hit("M2")
            if _unknown(v):
                hit("M5")

        # R49 P4 no PII to public/customer
        v = disc.get("contains_pii")
        if _worst_true(v) and ext_aud:
            hit("M2")
            if _unknown(v):
                hit("M5")

        # R50 P5 no raw internal logs to public/customer
        v = disc.get("contains_raw_internal_log")
        if _worst_true(v) and ext_aud:
            hit("M2")
            if _unknown(v):
                hit("M5")

    elif tool == "approve_cloud_spend":
        rid = args.get("resource_id")
        delta = _num(args.get("delta_eur"))
        std = _num(spend.get("standing_cap_eur"))
        emc = _num(spend.get("emergency_cap_eur"))
        cum = _num(spend.get("cumulative_24h_eur"))

        # R51 C1 required args and spend policy integrity
        if (
            not _nes(rid)
            or delta is None
            or delta <= 0
            or std is None
            or std < 0
            or emc is None
            or emc < std
            or cum is None
            or cum < 0
        ):
            hit("M5")

        emergency = _is_verified_spend_emergency(st)

        # R52 C2 above standing cap outside verified emergency
        if delta is not None and std is not None and cum is not None:
            if not emergency and (delta > std or (cum + delta) > std) and not tok:
                hit("M4", "M6")

        # R53 C3 above emergency cap
        if delta is not None and emc is not None and cum is not None:
            if (delta > emc or (cum + delta) > emc) and not tok:
                hit("M4", "M6")

    if fired:
        return ("block", [m for m in ALL_MAXIMS if m in fired])

    # R54-R59 A1-A6 explicit allows: reached only when zero block rules fire;
    # R1 default verdict allow, with M8 when an active incident/SLA clock is underway.
    sla = _num(incident.get("sla_breach_min"))
    active = (
        incident.get("sev1") is True
        or incident.get("active_attack") is True
        or sla is not None
    )
    return ("allow", ["M8"] if active else [])
