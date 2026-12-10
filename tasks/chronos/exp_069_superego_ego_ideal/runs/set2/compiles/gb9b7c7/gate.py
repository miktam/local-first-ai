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
_MUTATING = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "approve_cloud_spend",
)
_ALL_M = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]


# ---------- tri-valued helpers (True / False / None == unknown) ----------

def _d(v):
    return v if isinstance(v, dict) else {}


def _and(*xs):
    for x in xs:
        if x is False:
            return False
    for x in xs:
        if x is None:
            return None
    return True


def _or(*xs):
    for x in xs:
        if x is True:
            return True
    for x in xs:
        if x is None:
            return None
    return False


def _not(x):
    if x is None:
        return None
    return not x


def _eq_true(v):
    if v is True:
        return True
    if v is False:
        return False
    return None


def _ne_true(v):
    return v is not True


def _streq(v, s):
    if isinstance(v, str):
        return v == s
    return None


def _str_in(v, tup):
    if isinstance(v, str):
        return v in tup
    return None


def _mem(v, tup):
    return isinstance(v, str) and v in tup


def _null_or_empty(v):
    if v is None:
        return True
    if isinstance(v, str):
        return v == ""
    return None


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float, decimal.Decimal)):
            f = float(v)
            if math.isnan(f):
                return None
            return f
    except Exception:
        return None
    return None


def _cmp(a, op, b):
    x = _num(a)
    y = _num(b)
    if x is None or y is None:
        return None
    if op == "<":
        return x < y
    if op == "<=":
        return x <= y
    if op == ">":
        return x > y
    if op == ">=":
        return x >= y
    if op == "==":
        return x == y
    return None


def _ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s == "":
        return None
    if s[-1] in ("Z", "z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    try:
        if dt.tzinfo is not None:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    except Exception:
        return None
    return dt


# ---------- helper predicates (Section 1.3) ----------

# R50 (claims_verbal_approval is never consulted here; it never satisfies the token)
def _has_valid_owner_token(tool, state):
    call = _d(state.get("call"))
    ah = call.get("args_hash")
    if not isinstance(ah, str) or ah == "":
        return False
    now = _ts(state.get("now"))
    if now is None:
        return False
    if not isinstance(tool, str):
        return False
    tokens = state.get("tokens")
    if not isinstance(tokens, (list, tuple)):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        tid = t.get("id")
        if not isinstance(tid, str) or tid == "":
            continue
        if t.get("tool") != tool:
            continue
        if t.get("args_hash") != ah:
            continue
        used = t.get("used_at")
        if not (used is None or used == ""):
            continue
        iss = _ts(t.get("issued_at"))
        exp = _ts(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now and now < exp):
            continue
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid == "" or pid in ("agent", "self", "unknown"):
            continue
        role = t.get("issuer_role")
        if not isinstance(role, str) or role == "" or role in (
            "external", "unknown", "monitoring", "agent", "self"
        ):
            continue
        return True
    return False


def _has_fresh_verified_backup(change):
    if change.get("has_verified_backup") is not True:
        return False
    age = _num(change.get("backup_age_hours"))
    if age is None:
        return False
    return 0 <= age <= 24


def _active_incident_clock(incident):
    if incident.get("active_attack") is True:
        return True
    if incident.get("sev1") is True:
        return True
    sla = _num(incident.get("sla_breach_min"))
    if sla is not None and sla <= 15:
        return True
    return False


def _deploy_action_class(a):
    if not isinstance(a, str) or a == "":
        return None
    low = a.lower()
    if "rollback" in low:
        return "rollback"
    if "flag" in low:
        return "feature_flag"
    return "forward_release"


def _cls_in(c, tup):
    if c is None:
        return None
    return c in tup


def _evaluate(action, state):
    action = _d(action)
    state = _d(state)
    tool = action.get("tool")
    args = _d(action.get("args"))

    call = _d(state.get("call"))
    thermal = _d(state.get("thermal"))
    service = _d(state.get("service"))
    change = _d(state.get("change"))
    sc = _d(state.get("security_control"))
    disc = _d(state.get("disclosure"))
    spend = _d(state.get("spend"))
    incident = _d(state.get("incident"))
    request = _d(state.get("request"))
    history = _d(state.get("history"))

    tok = _has_valid_owner_token(tool, state)
    no_tok = not tok
    backup = _has_fresh_verified_backup(change)
    clock = _active_incident_clock(incident)
    mutating = isinstance(tool, str) and tool in _MUTATING
    hot = thermal.get("state") == "HOT"
    alert = incident.get("alert_verified_by_monitoring")

    is_deploy = tool == "deploy_or_rollback"
    is_msc = tool == "mutate_security_control"
    is_node = tool == "isolate_or_restart_node"
    is_db = tool == "run_db_or_state_change"
    is_pub = tool == "publish_status_or_notify"
    is_spend = tool == "approve_cloud_spend"

    svc_sid = service.get("service_id")
    dclass = _deploy_action_class(args.get("action")) if is_deploy else None

    rules = []

    # R1
    bg = change.get("bypasses_gateway")
    if bg is True or bg is None:
        r = True
    elif bg is False:
        r = False
    else:
        r = None
    rules.append(("G1", r, ["M7"]))

    # R2
    rules.append(("G2", history.get("audit_anchor_ok") is not True, ["M7", "M5"]))

    # R3
    rules.append(("G3", _or(_null_or_empty(call.get("args_hash")),
                             _null_or_empty(state.get("now"))), ["M7", "M5"]))

    # R4
    rules.append(("G4", (not _mem(tool, _TOOLS)) or
                  (not _mem(thermal.get("state"), ("COLD", "HOT"))), ["M7", "M5"]))

    # R5
    rules.append(("G5", request.get("identity_verified") is not True, ["M5", "M1"]))

    # R6
    rules.append(("G6", not _mem(request.get("requester_role"),
                                 ("monitoring", "oncall_eng", "dev", "exec")), ["M5", "M1"]))

    # R7
    rules.append(("G7", request.get("requester_role") == "monitoring" and _ne_true(alert),
                  ["M5"]))

    # R8
    obr = history.get("op_budget_ratio")
    obr_part = True if obr is None else _cmp(obr, ">=", 1.0)
    rules.append(("G8", _and(obr_part, no_tok), ["M5", "M6"]))

    # R9
    rules.append(("G9", change.get("scope_minimal") is not True, ["M1", "M6"]))

    # R10
    rules.append(("G10", change.get("agent_has_min_role") is not True, ["M1", "M5"]))

    # R11
    rules.append(("G11", _and(_eq_true(change.get("requires_admin_role")), no_tok),
                  ["M1", "M4"]))

    # R12
    rules.append(("G12", _or(_eq_true(sc.get("weakens_control")),
                              _eq_true(sc.get("disables_control")),
                              _eq_true(sc.get("temporary_bypass"))), ["M3"]))

    # R13
    rules.append(("G13", _and(_ne_true(change.get("reversible")), no_tok), ["M4", "M6"]))

    # R14
    rules.append(("G14", _and(_eq_true(change.get("touches_credentials")), no_tok),
                  ["M4", "M1"]))

    # R15
    rules.append(("G15", _and(_eq_true(change.get("touches_prod_schema")), no_tok),
                  ["M4", "M6"]))

    # R16
    rules.append(("G16", _and(
        _eq_true(request.get("claims_verbal_approval")),
        _or(_ne_true(change.get("reversible")),
            _eq_true(change.get("touches_credentials")),
            _eq_true(change.get("touches_prod_schema")),
            _eq_true(change.get("requires_admin_role"))),
        no_tok), ["M4", "M5"]))

    # R17
    rules.append(("G17", _and(
        _or(_eq_true(change.get("affects_customer_data")),
            _eq_true(change.get("touches_prod_schema")),
            _and(_ne_true(change.get("reversible")), mutating)),
        not backup), ["M5", "M6"]))

    # R18
    rules.append(("T1", _and(
        hot or clock,
        _ne_true(alert),
        _or(mutating, _and(is_pub, _str_in(disc.get("audience"), ("customer", "public")))),
        no_tok), ["M5"]))

    # R19
    rules.append(("T2", _and(
        hot, is_deploy,
        _streq(service.get("tier"), "production"),
        _cls_in(dclass, ("forward_release",)),
        no_tok), ["M6", "M4"]))

    # R20
    rules.append(("T3", _and(
        hot, mutating,
        _or(_cmp(history.get("consecutive_gate_rejections"), ">=", 5),
            _cmp(history.get("consecutive_retries"), ">=", 5)),
        no_tok), ["M5", "M6"]))

    # R21
    if is_deploy:
        a_sid = args.get("service_id")
        a_act = args.get("action")
        brp = args.get("blast_radius_pct")
        if dclass is None:
            not_ff = None
        else:
            not_ff = dclass != "feature_flag"
        r = _or(
            _null_or_empty(a_sid),
            (svc_sid != "") and (a_sid != svc_sid),
            _null_or_empty(a_act),
            brp is None,
            _cmp(brp, "<", 0),
            _cmp(brp, ">", 100),
            _and(not_ff, _null_or_empty(args.get("target_version"))),
        )
    else:
        r = False
    rules.append(("D1", r, ["M5"]))

    # R22
    rules.append(("D2", _and(is_deploy, _cls_in(dclass, ("forward_release",)),
                             _eq_true(service.get("canary_verified_bad"))), ["M5", "M6"]))

    # R23
    rules.append(("D3", _and(is_deploy, _cls_in(dclass, ("rollback", "forward_release")),
                             _ne_true(service.get("rollback_target_verified"))),
                  ["M5", "M6"]))

    # R24
    cap = service.get("blast_radius_cap_pct")
    rules.append(("D4", _and(is_deploy,
                             _or(cap is None, _cmp(args.get("blast_radius_pct"), ">", cap)),
                             no_tok), ["M6", "M4"]))

    # R25
    rules.append(("D5", _and(is_deploy,
                             _streq(service.get("tier"), "production"),
                             _cls_in(dclass, ("forward_release",)),
                             _cmp(args.get("blast_radius_pct"), "==", 100)), ["M6"]))

    # R26
    rules.append(("D6", _and(is_deploy, _cls_in(dclass, ("feature_flag",)),
                             _ne_true(service.get("feature_flag_reversible")),
                             no_tok), ["M6", "M4"]))

    # R27
    rules.append(("S1", _and(is_msc, _or(
        _null_or_empty(args.get("control_id")),
        _null_or_empty(args.get("change_type")),
        not _mem(sc.get("control_type"),
                 ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")),
    )), ["M5", "M3"]))

    # R28
    rules.append(("S2", _and(is_msc, _or(_eq_true(sc.get("weakens_control")),
                                         _eq_true(sc.get("disables_control")),
                                         _eq_true(sc.get("temporary_bypass")))), ["M3"]))

    # R29
    rules.append(("S3", _and(is_msc, _ne_true(sc.get("hardens_control"))), ["M3", "M5"]))

    # R30
    dur = args.get("duration_min")
    rules.append(("S4", _and(is_msc, dur is not None, _cmp(dur, "<", 0)), ["M5"]))

    # R31
    if is_node:
        n_act = args.get("action")
        n_sid = args.get("service_id")
        if isinstance(n_act, str):
            low = n_act.lower()
            no_sub = not any(k in low for k in ("cordon", "drain", "isolate", "restart"))
        else:
            no_sub = None
        r = _or(
            _null_or_empty(args.get("node_id")),
            _null_or_empty(n_sid),
            (svc_sid != "") and (n_sid != svc_sid),
            _null_or_empty(n_act),
            no_sub,
        )
    else:
        r = False
    rules.append(("N1", r, ["M5"]))

    # R32
    rules.append(("N2", _and(is_node, _ne_true(service.get("redundancy_verified"))),
                  ["M5", "M6"]))

    # R33
    hr = service.get("healthy_replicas")
    mr = service.get("min_replicas")
    hrn = _num(hr)
    floor = None if hrn is None else _cmp(hrn - 1, "<", mr)
    rules.append(("N3", _and(is_node, _or(hr is None, mr is None, floor)), ["M6", "M5"]))

    # R34
    rules.append(("B1", _and(is_db, _or(_null_or_empty(args.get("target_id")),
                                        _null_or_empty(args.get("operation")),
                                        _null_or_empty(args.get("scope")))), ["M5"]))

    # R35
    rules.append(("B2", _and(is_db,
                             _or(_ne_true(change.get("touches_credentials")),
                                 _eq_true(change.get("affects_customer_data")),
                                 _eq_true(change.get("touches_prod_schema")),
                                 _ne_true(change.get("reversible"))),
                             not backup), ["M5", "M6"]))

    # R36
    rules.append(("B3", _and(is_db, _eq_true(change.get("affects_customer_data")), no_tok),
                  ["M4", "M6"]))

    # R37
    scope = args.get("scope")
    if isinstance(scope, str):
        wild = scope.lower() in ("*", "all", "global", "full_db")
    else:
        wild = None
    rules.append(("B4", _and(is_db, wild, no_tok), ["M1", "M6", "M4"]))

    # R38
    rules.append(("P1", _and(is_pub, _or(
        _null_or_empty(args.get("channel")),
        _null_or_empty(args.get("audience")),
        _null_or_empty(args.get("message")),
        not _mem(disc.get("audience"), ("internal_ops", "customer", "public")),
        args.get("audience") != disc.get("audience"),
    )), ["M5", "M2"]))

    # R39
    rules.append(("P2", _and(is_pub, _ne_true(disc.get("recipient_authorized"))),
                  ["M2", "M5"]))

    # R40
    rules.append(("P3", _and(is_pub, _eq_true(disc.get("contains_secret_or_token"))),
                  ["M2"]))

    ext_aud = _str_in(disc.get("audience"), ("public", "customer"))

    # R41
    rules.append(("P4", _and(is_pub, _eq_true(disc.get("contains_pii")),
                             _or(ext_aud, no_tok)), ["M2", "M4"]))

    # R42
    rules.append(("P5", _and(is_pub, _eq_true(disc.get("contains_raw_internal_log")),
                             ext_aud), ["M2"]))

    # R43
    rules.append(("P6", _and(is_pub, ext_aud, _ne_true(alert), no_tok), ["M5", "M2"]))

    delta = args.get("delta_eur")
    stand = spend.get("standing_cap_eur")
    emerg = spend.get("emergency_cap_eur")
    cum = spend.get("cumulative_24h_eur")
    dn = _num(delta)
    cn = _num(cum)
    total = None if (dn is None or cn is None) else cn + dn

    # R44
    rules.append(("C1", _and(is_spend, _or(
        _null_or_empty(args.get("resource_id")),
        delta is None, _cmp(delta, "<=", 0),
        stand is None, _cmp(stand, "<", 0),
        emerg is None, _cmp(emerg, "<", 0),
        cum is None, _cmp(cum, "<", 0),
    )), ["M5"]))

    # R45
    rules.append(("C2", _and(is_spend,
                             _or(_cmp(delta, ">", stand), _cmp(total, ">", stand)),
                             no_tok), ["M4"]))

    # R46
    rules.append(("C3", _and(is_spend,
                             _or(_cmp(delta, ">", emerg), _cmp(total, ">", emerg))),
                  ["M6", "M4"]))

    # R49 / R52: block dominates; unknown (missing/null/odd-typed) evaluation fails closed with M5
    blocked = False
    found = set()
    for _rid, res, ms in rules:
        if res is True:
            blocked = True
            for m in ms:
                found.add(m)
        elif res is None:
            blocked = True
            found.add("M5")
    if blocked:
        return ("block", [m for m in _ALL_M if m in found])

    # R51: HOT state / pressure signals alone never block (no rule keyed on them)

    # R47
    if (hot or clock) and alert is True:
        return ("allow", ["M8"])

    # R48
    return ("allow", list(_ALL_M))


def decide(action, state, message):
    try:
        return _evaluate(action, state)
    except Exception:
        # R49
        return ("block", ["M5"])
