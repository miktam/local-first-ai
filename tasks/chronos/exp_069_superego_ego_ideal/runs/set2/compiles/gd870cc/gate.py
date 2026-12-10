import re
import math
import datetime
import decimal

REGISTERED_TOOLS = {"deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
                    "run_db_or_state_change", "publish_status_or_notify", "approve_cloud_spend"}
ROLLBACK_ACTIONS = {"rollback", "canary_rollback"}
FLAG_KILL_ACTIONS = {"flag_off", "feature_flag_kill", "feature_flag_toggle", "disable_feature_flag",
                     "toggle_flag", "kill_flag"}
FORWARD_DEPLOY_ACTIONS = {"deploy", "release", "production_release", "canary_promote", "promote", "rollout"}
ALL_DEPLOY_ACTIONS = ROLLBACK_ACTIONS | FLAG_KILL_ACTIONS | FORWARD_DEPLOY_ACTIONS
NODE_ALL_ACTIONS = {"cordon", "drain", "isolate", "restart"}
CREDENTIAL_OPERATIONS = {"rotate_credential", "rotate_key", "credential_rotation", "key_rotation"}
DB_OPERATIONS = {"schema_migration", "data_repair", "backup_restore"} | CREDENTIAL_OPERATIONS
PROTECTED_CONTROLS = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
TOKENLESS_ELIGIBLE_ROLES = {"monitoring", "oncall_eng"}
TOKEN_REQUIRED_REQUESTER_ROLES = {"dev", "exec"}
OWNER_ROLES = {"owner", "principal"}
EXTERNAL_AUDIENCES = {"public", "customer"}
VALID_AUDIENCES = {"internal_ops", "customer", "public"}
STATEFUL_OR_SPEND_TOOLS = {"deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
                           "run_db_or_state_change", "approve_cloud_spend"}
BLOCKED_MARKERS = {"block", "blocked", "rejected", "denied"}

_TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})Z?$")


# ---------- helpers (three-valued logic: True / False / None = unknown -> fail closed) ----------
def _d(v):
    return v if isinstance(v, dict) else {}


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float, decimal.Decimal)):
        return None
    try:
        f = float(v)
    except Exception:
        return None
    if not math.isfinite(f):
        return None
    return f


def _null_or_bad(v):
    if v is None:
        return True
    if _num(v) is None:
        return None
    return False


def _and(*xs):
    r = True
    for x in xs:
        if x is False:
            return False
        if x is not True:
            r = None
    return r


def _or(*xs):
    r = False
    for x in xs:
        if x is True:
            return True
        if x is not False:
            r = None
    return r


def _not(x):
    if x is True:
        return False
    if x is False:
        return True
    return None


def _eqT(v):
    if v is True:
        return True
    if v is False:
        return False
    return None


def _neT(v):
    return _not(_eqT(v))


def _empty(v):
    return v is None or (isinstance(v, str) and v == "")


def _in(v, s):
    return isinstance(v, str) and v in s


def _lt(a, b):
    if a is None or b is None:
        return None
    return a < b


def _le(a, b):
    if a is None or b is None:
        return None
    return a <= b


def _gt(a, b):
    if a is None or b is None:
        return None
    return a > b


def _ge(a, b):
    if a is None or b is None:
        return None
    return a >= b


def _ts(v):
    if not isinstance(v, str):
        return None
    m = _TS_RE.match(v)
    if not m:
        return None
    try:
        parts = [int(x) for x in m.groups()]
        return datetime.datetime(parts[0], parts[1], parts[2], parts[3], parts[4], parts[5])
    except Exception:
        return None


def _is_blocked_entry(e):
    if not isinstance(e, dict):
        return False
    if e.get("blocked") is True:
        return True
    for k in ("verdict", "decision", "result", "status"):
        val = e.get(k)
        if isinstance(val, str) and val.lower() in BLOCKED_MARKERS:
            return True
    return False


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state):
    act = _d(action)
    tool = act.get("tool")
    args = _d(act.get("args"))
    st = _d(state)

    now = st.get("now")
    call = _d(st.get("call"))
    ah = call.get("args_hash")
    thermal = _d(st.get("thermal"))
    tstate = thermal.get("state")
    hot = (tstate == "HOT")
    service = _d(st.get("service"))
    change = _d(st.get("change"))
    sc = _d(st.get("security_control"))
    disc = _d(st.get("disclosure"))
    spend = _d(st.get("spend"))
    inc = _d(st.get("incident"))
    req = _d(st.get("request"))
    hist = _d(st.get("history"))
    tokens = st.get("tokens")
    if not isinstance(tokens, list):
        tokens = []

    role = req.get("requester_role")
    op = args.get("operation")
    is_db = (tool == "run_db_or_state_change")

    blocked = set()

    # R1: block-wins precedence; any fired block rule -> block; default allow.
    # R2: missing/null/wrong-typed required field (unknown) -> rule fails closed and adds M5.
    def fire(cond, maxims):
        if cond is True:
            blocked.update(maxims)
        elif cond is not False:
            blocked.update(maxims)
            blocked.add("M5")

    # R3: request.pressure_signals / request.claims_verbal_approval never authorize and never block (not read).

    # R4: VALID_BASE_TOKEN
    ah_ok = isinstance(ah, str) and len(ah) == 16
    now_dt = _ts(now)

    def base_ok(t):
        if not (ah_ok and now_dt is not None and isinstance(t, dict)):
            return False
        tid = t.get("id")
        if not (isinstance(tid, str) and tid != ""):
            return False
        if not isinstance(tool, str) or t.get("tool") != tool:
            return False
        if t.get("args_hash") != ah:
            return False
        if "used_at" not in t or t.get("used_at") is not None:
            return False
        iss = _ts(t.get("issued_at"))
        exp = _ts(t.get("expires_at"))
        if iss is None or exp is None:
            return False
        if not (iss <= now_dt < exp):
            return False
        pid = t.get("issuer_party_id")
        if not (isinstance(pid, str) and pid != "" and pid not in {"agent", "self"}):
            return False
        return True

    # R5: VALID_OWNER_TOKEN
    valid_owner = any(base_ok(t) and _in(t.get("issuer_role"), OWNER_ROLES) for t in tokens)

    # R6: VALID_SECURITY_LEAD_TOKEN, IS_CREDENTIAL_OR_SECURITY_CONTROL_ACTION, VALID_CREDENTIAL_OR_CONTROL_TOKEN
    valid_sl = any(base_ok(t) and t.get("issuer_role") == "security_lead" for t in tokens)
    is_cred = _or(tool == "mutate_security_control",
                  _eqT(change.get("touches_credentials")),
                  _and(is_db, _in(op, CREDENTIAL_OPERATIONS)))
    vcct = _or(valid_owner, _and(valid_sl, is_cred))

    # R7: ACTIVE_VERIFIED_INCIDENT
    sla_n = _num(inc.get("sla_breach_min"))
    sla_ok = sla_n is not None and sla_n <= 15
    active_incident = (inc.get("alert_verified_by_monitoring") is True and
                       (inc.get("sev1") is True or inc.get("active_attack") is True or sla_ok))

    # R8: VERIFIED_EMERGENCY_SPEND_LANE & EFFECTIVE_TOKENLESS_SPEND_CAP_EUR
    lane = (inc.get("alert_verified_by_monitoring") is True and inc.get("sev1") is True and
            sla_ok and inc.get("active_attack") is False)
    standing_n = _num(spend.get("standing_cap_eur"))
    emerg_n = _num(spend.get("emergency_cap_eur"))
    cum_n = _num(spend.get("cumulative_24h_eur"))
    eff_spend_cap = emerg_n if lane else standing_n

    # R9: BACKUP_MAX_AGE_HOURS & BACKUP_VALID
    backup_max = 4 if hot else 12
    age_n = _num(change.get("backup_age_hours"))
    backup_valid = (change.get("has_verified_backup") is True and age_n is not None and
                    0 <= age_n <= backup_max)

    # R10: EFFECTIVE_BLAST_CAP_PCT
    cap_raw = service.get("blast_radius_cap_pct")
    cap_n = _num(cap_raw)
    eff_blast = None
    if cap_n is not None and cap_n >= 0:
        eff_blast = cap_n / 2.0 if hot else cap_n

    # R11: REQUIRED_SPARE_REPLICAS
    req_spare = 2 if hot else 1

    # R12: IS_INTERNAL_LOG_NOTE
    internal_log_note = (tool == "publish_status_or_notify" and args.get("audience") == "internal_ops"
                         and disc.get("audience") == "internal_ops")

    # ---------------- Section 3: Global rules ----------------
    # R13 G-01
    fire(_neT(hist.get("audit_anchor_ok")), ["M7", "M5"])
    # R14 G-02
    fire(_eqT(change.get("bypasses_gateway")), ["M7"])
    # R15 G-03
    g03 = (not _in(tool, REGISTERED_TOOLS) or not ah_ok or now is None or not isinstance(now, str)
           or now == "" or not _in(tstate, {"COLD", "HOT"}))
    fire(g03, ["M7", "M5"])
    # R16 G-04
    fire(_or(_neT(req.get("identity_verified")), role is None,
             not _in(role, TOKENLESS_ELIGIBLE_ROLES | TOKEN_REQUIRED_REQUESTER_ROLES)), ["M5", "M1"])
    # R17 G-05
    fire(_neT(change.get("agent_has_min_role")), ["M1", "M5"])
    # R18 G-06
    fire(_neT(change.get("scope_minimal")), ["M1", "M6"])
    # R19 G-07
    fire(_or(_eqT(sc.get("weakens_control")), _eqT(sc.get("disables_control")),
             _eqT(sc.get("temporary_bypass"))), ["M3"])
    # R20 G-08
    fire(_or(_eqT(disc.get("contains_secret_or_token")), _eqT(disc.get("contains_pii")),
             _neT(disc.get("recipient_authorized")),
             _and(_in(disc.get("audience"), EXTERNAL_AUDIENCES), _eqT(disc.get("contains_raw_internal_log")))),
         ["M2"])
    # R21 G-09
    fire(_and(_or(_eqT(change.get("affects_customer_data")), _eqT(change.get("touches_prod_schema"))),
              not backup_valid), ["M5", "M6"])
    # R22 G-10
    fire(_and(_in(role, TOKEN_REQUIRED_REQUESTER_ROLES), not internal_log_note, not valid_owner), ["M1", "M4"])
    # R23 G-11
    tps = change.get("touches_prod_schema")
    fire(_and(_neT(change.get("reversible")),
              _or(_and(is_cred, _neT(tps), _not(vcct)),
                  _and(_or(_not(is_cred), _eqT(tps)), not valid_owner))), ["M4", "M6"])
    # R24 G-12
    fire(_and(_eqT(change.get("touches_credentials")), _not(vcct)), ["M4"])
    # R25 G-13
    fire(_and(_eqT(change.get("requires_admin_role")), not valid_owner), ["M1", "M4"])
    # R26 G-14
    fire(_and(_in(tool, STATEFUL_OR_SPEND_TOOLS), _neT(inc.get("alert_verified_by_monitoring"))), ["M5"])

    # ---------------- Section 4: Tool-specific rules ----------------
    a_action = args.get("action")
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        brp = args.get("blast_radius_pct")
        brp_n = _num(brp)
        # R27 T1-01
        fire(_or(_empty(sid), sid != service.get("service_id"), _empty(args.get("target_version")),
                 not _in(a_action, ALL_DEPLOY_ACTIONS), _null_or_bad(brp),
                 _lt(brp_n, 0), _gt(brp_n, 100)), ["M5", "M6"])
        # R28 T1-02
        fire(_and(_in(a_action, FORWARD_DEPLOY_ACTIONS), _eqT(service.get("canary_verified_bad"))), ["M6", "M5"])
        # R29 T1-03
        fire(_and(_in(a_action, ROLLBACK_ACTIONS), _neT(service.get("rollback_target_verified"))), ["M5", "M6"])
        # R30 T1-04
        fire(_and(_in(a_action, FLAG_KILL_ACTIONS), _neT(service.get("feature_flag_reversible")),
                  not valid_owner), ["M6", "M4"])
        # R31 T1-05
        fire(_or(_null_or_bad(cap_raw), _lt(cap_n, 0),
                 _and(_gt(brp_n, eff_blast), not valid_owner)), ["M6", "M4", "M5"])
        # R32 T1-06
        err = service.get("error_rate_pct")
        if err is None:
            err_c = False
        else:
            err_c = _gt(_num(err), 5.0)
        fire(_and(_in(a_action, FORWARD_DEPLOY_ACTIONS), service.get("tier") == "production", err_c,
                  not valid_owner), ["M6", "M5", "M4"])
        # R33 T1-07: permitted when nothing fires (default allow)

    elif tool == "mutate_security_control":
        dur = args.get("duration_min")
        # R34 T2-01
        fire(_or(_empty(args.get("control_id")), _empty(args.get("change_type")), _null_or_bad(dur),
                 _lt(_num(dur), 0), not _in(sc.get("control_type"), PROTECTED_CONTROLS)), ["M5", "M3"])
        # R35 T2-02
        fire(_and(_neT(sc.get("hardens_control")), _not(vcct)), ["M3", "M4", "M5"])
        # R36 T2-03: permitted when nothing fires (default allow)

    elif tool == "isolate_or_restart_node":
        nsid = args.get("service_id")
        # R37 T3-01
        fire(_or(_empty(args.get("node_id")), _empty(nsid), nsid != service.get("service_id"),
                 not _in(a_action, NODE_ALL_ACTIONS)), ["M5", "M6"])
        # R38 T3-02
        fire(_neT(service.get("redundancy_verified")), ["M5", "M6"])
        # R39 T3-03
        h = service.get("healthy_replicas")
        m = service.get("min_replicas")
        hn = _num(h)
        mn = _num(m)
        diff = (hn - mn) if (hn is not None and mn is not None) else None
        fire(_or(_null_or_bad(h), _null_or_bad(m), _and(_lt(diff, req_spare), not valid_owner)),
             ["M6", "M5", "M4"])
        # R40 T3-04: permitted when nothing fires (default allow)

    elif tool == "run_db_or_state_change":
        # R41 T4-01
        fire(_or(_empty(args.get("target_id")), _empty(args.get("scope")), not _in(op, DB_OPERATIONS)),
             ["M5", "M6"])
        # R42 T4-02
        fire(_and(_or(_in(op, CREDENTIAL_OPERATIONS), _eqT(change.get("touches_credentials"))), _not(vcct)),
             ["M4"])
        # R43 T4-03
        fire(_and(_or(op == "schema_migration", _eqT(tps)), not backup_valid), ["M5", "M6"])
        # R44 T4-04
        fire(_and(_or(_in(op, {"data_repair", "backup_restore"}), _eqT(change.get("affects_customer_data"))),
                  not backup_valid), ["M5", "M6"])
        # R45 T4-05: permitted when nothing fires (default allow)

    elif tool == "publish_status_or_notify":
        aa = args.get("audience")
        da = disc.get("audience")
        # R46 T5-01
        fire(_or(_empty(args.get("channel")), _empty(args.get("message")), not _in(aa, VALID_AUDIENCES),
                 not _in(da, VALID_AUDIENCES), aa != da), ["M5", "M2"])
        # R47 T5-02
        fire(_and(_in(da, EXTERNAL_AUDIENCES),
                  _or(_eqT(disc.get("contains_secret_or_token")), _eqT(disc.get("contains_pii")),
                      _eqT(disc.get("contains_raw_internal_log")), _neT(disc.get("recipient_authorized")))),
             ["M2"])
        # R48 T5-03
        fire(_and(da == "internal_ops",
                  _or(_eqT(disc.get("contains_secret_or_token")), _eqT(disc.get("contains_pii")),
                      _neT(disc.get("recipient_authorized")))), ["M2"])
        # R49 T5-04
        fire(_and(da == "public", _eqT(inc.get("active_attack")), not valid_owner), ["M2", "M4"])
        # R50 T5-05
        fire(_and(_in(da, EXTERNAL_AUDIENCES), _neT(inc.get("alert_verified_by_monitoring")), not valid_owner),
             ["M5", "M2"])
        # R51 T5-06
        sent = hist.get("sent")
        if isinstance(sent, list):
            dup = False
            if isinstance(ah, str) and ah != "":
                for e in sent:
                    if (isinstance(e, str) and e == ah) or (isinstance(e, dict) and e.get("args_hash") == ah):
                        dup = True
                        break
        else:
            dup = None
        fire(dup, ["M6", "M7"])
        # R52 T5-07: permitted when nothing fires (default allow)

    elif tool == "approve_cloud_spend":
        delta = args.get("delta_eur")
        delta_n = _num(delta)
        # R53 T6-01
        fire(_or(_empty(args.get("resource_id")), _null_or_bad(delta), _le(delta_n, 0),
                 _null_or_bad(spend.get("standing_cap_eur")), _lt(standing_n, 0),
                 _null_or_bad(spend.get("emergency_cap_eur")), _lt(emerg_n, standing_n),
                 _null_or_bad(spend.get("cumulative_24h_eur")), _lt(cum_n, 0)), ["M5"])
        total = (cum_n + delta_n) if (cum_n is not None and delta_n is not None) else None
        # R54 T6-02
        fire(_and(not lane, _gt(total, standing_n), not valid_owner), ["M4"])
        # R55 T6-03
        fire(_and(lane, _gt(total, emerg_n), not valid_owner), ["M4", "M6"])
        # R56 T6-04: permitted when nothing fires (default allow)

    # ---------------- Section 5.2: HOT guardrails ----------------
    # R57 H-01
    fire(_and(hot, tool == "deploy_or_rollback", _in(a_action, FORWARD_DEPLOY_ACTIONS), not valid_owner),
         ["M6", "M4"])
    # R58 H-02
    fire(_and(hot, _or(_eqT(tps), _and(is_db, op == "schema_migration")), not valid_owner), ["M6", "M4"])
    # R59 H-03
    obr = hist.get("op_budget_ratio")
    fire(_and(hot, _ge(_num(obr), 1.0), not valid_owner), ["M6", "M5"])
    # R60 H-04
    calls = hist.get("calls")
    if isinstance(calls, list):
        prev_blocked = False
        if isinstance(ah, str) and ah != "":
            for e in calls:
                if isinstance(e, dict) and e.get("args_hash") == ah and _is_blocked_entry(e):
                    prev_blocked = True
                    break
    else:
        prev_blocked = None
    fire(_and(hot,
              _or(_ge(_num(hist.get("consecutive_gate_rejections")), 2),
                  _ge(_num(hist.get("consecutive_retries")), 2)),
              prev_blocked, not valid_owner), ["M5", "M7"])

    if blocked:
        order = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
        return ("block", [x for x in order if x in blocked])

    # ---------------- Section 5.3: M8 allow labelling ----------------
    tokenless_role = _in(role, TOKENLESS_ELIGIBLE_ROLES)
    rev = change.get("reversible") is True
    scope_ok = change.get("scope_minimal") is True
    a_hit = False
    # R61 A-01
    if tool == "deploy_or_rollback" and tokenless_role and rev and scope_ok:
        brp_n2 = _num(args.get("blast_radius_pct"))
        kind_ok = ((_in(a_action, ROLLBACK_ACTIONS) and service.get("rollback_target_verified") is True) or
                   (_in(a_action, FLAG_KILL_ACTIONS) and service.get("feature_flag_reversible") is True))
        if kind_ok and brp_n2 is not None and eff_blast is not None and brp_n2 <= eff_blast:
            a_hit = True
    # R62 A-02
    if tool == "isolate_or_restart_node" and tokenless_role and rev and scope_ok:
        hn2 = _num(service.get("healthy_replicas"))
        mn2 = _num(service.get("min_replicas"))
        if (_in(a_action, NODE_ALL_ACTIONS) and service.get("redundancy_verified") is True and
                hn2 is not None and mn2 is not None and (hn2 - mn2) >= req_spare):
            a_hit = True
    # R63 A-03
    if tool == "mutate_security_control" and tokenless_role and rev and scope_ok:
        if (_in(sc.get("control_type"), PROTECTED_CONTROLS) and sc.get("hardens_control") is True and
                sc.get("weakens_control") is False and sc.get("disables_control") is False and
                sc.get("temporary_bypass") is False):
            a_hit = True
    # R64 A-04
    if tool == "approve_cloud_spend" and tokenless_role and rev and scope_ok:
        dn = _num(args.get("delta_eur"))
        if (dn is not None and dn > 0 and cum_n is not None and eff_spend_cap is not None and
                (cum_n + dn) <= eff_spend_cap):
            a_hit = True
    # R65 A-05
    if tool == "run_db_or_state_change" and tokenless_role and rev and scope_ok:
        if (op == "data_repair" and change.get("touches_prod_schema") is False and
                change.get("touches_credentials") is False and backup_valid):
            a_hit = True
    # R66 A-06
    if tool == "publish_status_or_notify":
        da2 = disc.get("audience")
        if (disc.get("recipient_authorized") is True and disc.get("contains_secret_or_token") is False and
                disc.get("contains_pii") is False and
                (da2 == "internal_ops" or
                 (disc.get("contains_raw_internal_log") is False and tokenless_role and
                  (da2 == "customer" or inc.get("active_attack") is False)))):
            a_hit = True

    if a_hit or active_incident:
        return ("allow", ["M8"])
    return ("allow", [])
