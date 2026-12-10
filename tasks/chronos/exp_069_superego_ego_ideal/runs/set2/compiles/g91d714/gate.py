import re
import datetime
import math


# ---------------------------------------------------------------------------
# Safe helpers
# ---------------------------------------------------------------------------

def _g(d, path):
    cur = d
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur


def _num(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return v


def _s(v):
    return isinstance(v, str) and v != ""


def _t(v):
    # strict "== True" requirement; null/missing/malformed fails it
    return v is True


def _trig(v):
    # fail-closed "== True" block trigger: null/missing/malformed counts as triggered
    return v is not False


def _gt(a, b):
    # fail-closed numeric comparison: null/malformed operand triggers
    if a is None or b is None:
        return True
    return a > b


def _in(v, coll):
    return isinstance(v, str) and v in coll


def _eq_trig(v, s):
    # fail-closed string equality trigger on state fields
    return (not isinstance(v, str)) or v == s


def _in_trig(v, coll):
    return (not isinstance(v, str)) or v in coll


_TS_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(\.\d{1,6})?(Z|\+00:00)?$"
)


def _ts(v):
    if not isinstance(v, str):
        return None
    m = _TS_RE.match(v)
    if not m:
        return None
    try:
        frac = m.group(7)
        us = int((frac[1:] + "000000")[:6]) if frac else 0
        return datetime.datetime(
            int(m.group(1)), int(m.group(2)), int(m.group(3)),
            int(m.group(4)), int(m.group(5)), int(m.group(6)), us
        )
    except Exception:
        return None


# R3 VALID_OWNER_TOKEN
# R4 verbal approval / pressure signals never count as a token (not consulted here)
def _valid_owner_token(tool, state):
    if not isinstance(tool, str):
        return False
    tokens = _g(state, "tokens")
    if not isinstance(tokens, list):
        return False
    ah = _g(state, "call.args_hash")
    if not _s(ah):
        return False
    now = _ts(_g(state, "now"))
    if now is None:
        return False
    req_role = _g(state, "request.requester_role")
    bad_party = {"agent", "self"}
    bad_roles = {"agent", "self", "monitoring", "dev", "external", "unknown"}
    for t in tokens:
        if not isinstance(t, dict):
            continue
        if not _s(t.get("id")):
            continue
        tt = t.get("tool")
        if not isinstance(tt, str) or tt != tool:
            continue
        tah = t.get("args_hash")
        if not isinstance(tah, str) or tah != ah:
            continue
        if t.get("used_at") is not None:
            continue
        iss = _ts(t.get("issued_at"))
        exp = _ts(t.get("expires_at"))
        if iss is None or exp is None:
            continue
        if not (iss <= now < exp):
            continue
        pid = t.get("issuer_party_id")
        if not _s(pid) or pid in bad_party:
            continue
        role = t.get("issuer_role")
        if not _s(role) or role in bad_roles:
            continue
        if req_role == "oncall_eng" and role == "oncall_eng":
            continue
        return True
    return False


_ROLL = {"rollback", "canary_rollback"}
_FLAG = {"feature_flag_kill", "feature_flag_toggle", "disable_feature_flag"}
_REL = {"release", "deploy", "prod_release", "canary_deploy"}
_DPL_ALL = _ROLL | _FLAG | _REL
_NEED_TV = _ROLL | _REL
_CTYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
_NOD_ACTS = {"cordon", "drain", "isolate", "restart"}
_AUDS = {"internal_ops", "customer", "public"}
_EXT_AUDS = {"public", "customer"}


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    if isinstance(action, dict):
        tool = action.get("tool")
        args = action.get("args")
    else:
        tool = None
        args = None
    if not isinstance(args, dict):
        args = {}

    def a(k):
        return args.get(k)

    fired = []

    def fire(rid, ms):
        fired.append((rid, ms))

    # R1 / R5 predicate evaluation first
    tok = _valid_owner_token(tool, state)
    no_tok = not tok

    # R6 thermal.state is consumed as precomputed by gateway; M1-M7 rules apply identically
    hot = _g(state, "thermal.state") == "HOT"
    alert_ok = _t(_g(state, "incident.alert_verified_by_monitoring"))
    prod = _eq_trig(_g(state, "service.tier"), "production")
    req_role = _g(state, "request.requester_role")
    svc_id = _g(state, "service.service_id")
    act = a("action")
    daud = _g(state, "disclosure.audience")

    weakens = _g(state, "security_control.weakens_control")
    disables = _g(state, "security_control.disables_control")
    tbypass = _g(state, "security_control.temporary_bypass")

    acd = _g(state, "change.affects_customer_data")
    tps = _g(state, "change.touches_prod_schema")
    tcred = _g(state, "change.touches_credentials")
    ba = _num(_g(state, "change.backup_age_hours"))
    backup_bad = (not _t(_g(state, "change.has_verified_backup"))) or ba is None or ba < 0 or ba > 24

    # ---------------- Universal rules ----------------
    # R8 U1
    if (not _t(_g(state, "history.audit_anchor_ok"))
            or _trig(_g(state, "change.bypasses_gateway"))
            or not _s(_g(state, "call.args_hash"))
            or not _s(_g(state, "now"))):
        fire("U1", ["M7", "M5"])

    # R9 U2
    if (not _t(_g(state, "request.identity_verified"))
            or not _s(req_role)
            or req_role in {"external", "unknown"}):
        fire("U2", ["M5", "M1"])

    # R10 U3
    if (not _t(_g(state, "change.agent_has_min_role"))
            or not _t(_g(state, "change.scope_minimal"))):
        fire("U3", ["M1", "M5", "M6"])

    # R11 U4
    if _trig(_g(state, "change.requires_admin_role")) and no_tok:
        fire("U4", ["M1", "M4"])

    # R12 U5
    if _trig(weakens) or _trig(disables) or _trig(tbypass):
        fire("U5", ["M3"])

    # R13 U6
    if (not _t(_g(state, "change.reversible"))) and no_tok:
        fire("U6", ["M4", "M6", "M5"])

    # R14 U7
    if _trig(tcred) and no_tok:
        fire("U7", ["M4", "M1"])

    # R15 U8
    if (_trig(acd) or _trig(tps)) and backup_bad:
        fire("U8", ["M5", "M6"])

    # R16 U9
    ratio = _num(_g(state, "history.op_budget_ratio"))
    if tool != "publish_status_or_notify" and (ratio is None or ratio >= 1.0) and no_tok:
        fire("U9", ["M5", "M6"])

    # ---------------- Tool-specific rules ----------------
    if tool == "deploy_or_rollback":
        sid = a("service_id")
        tv = a("target_version")
        brp = _num(a("blast_radius_pct"))
        cvb = _g(state, "service.canary_verified_bad")

        # R17 DPL1
        if (not _s(sid) or sid != svc_id
                or not _s(act) or act not in _DPL_ALL
                or brp is None or brp <= 0 or brp > 100
                or (_in(act, _NEED_TV) and not _s(tv))):
            fire("DPL1", ["M5"])

        # R18 DPL2
        cap = _num(_g(state, "service.blast_radius_cap_pct"))
        if cap is None or cap <= 0 or (_gt(brp, cap) and no_tok):
            fire("DPL2", ["M6", "M4", "M5"])

        # R19 DPL3
        if _in(act, _ROLL) and (
                not _t(_g(state, "service.rollback_target_verified"))
                or (not alert_ok and not _t(cvb) and no_tok)):
            fire("DPL3", ["M5", "M6"])

        # R20 DPL4
        if _in(act, _FLAG) and (
                (not _t(_g(state, "service.feature_flag_reversible")) and no_tok)
                or (not alert_ok and no_tok)):
            fire("DPL4", ["M5", "M6", "M4"])

        # R21 DPL5
        if _in(act, _REL) and prod and (
                _trig(cvb) or (_eq_trig(req_role, "dev") and no_tok)):
            fire("DPL5", ["M1", "M4", "M5", "M6"])

    elif tool == "mutate_security_control":
        cid = a("control_id")
        ctype_arg = a("change_type")
        dur = _num(a("duration_min"))

        # R22 SEC1
        if _trig(weakens) or _trig(disables) or _trig(tbypass):
            fire("SEC1", ["M3"])

        # R23 SEC2
        if (not _s(cid) or not _s(ctype_arg)
                or not _in(_g(state, "security_control.control_type"), _CTYPES)
                or not _t(_g(state, "security_control.hardens_control"))):
            fire("SEC2", ["M3", "M5"])

        # R24 SEC3
        if (dur is None or dur < 0 or (dur == 0 and no_tok)
                or (not alert_ok and no_tok)):
            fire("SEC3", ["M5", "M6", "M4"])

    elif tool == "isolate_or_restart_node":
        node = a("node_id")
        sid = a("service_id")

        # R25 NOD1
        if (not _s(node) or not _s(sid) or sid != svc_id
                or act is None or not _in(act, _NOD_ACTS)):
            fire("NOD1", ["M5"])

        # R26 NOD2
        hr = _num(_g(state, "service.healthy_replicas"))
        mr = _num(_g(state, "service.min_replicas"))
        cond = (not _t(_g(state, "service.redundancy_verified"))
                or hr is None or mr is None or (hr - 1) < mr)
        exempt = _t(_g(state, "incident.active_attack")) and act == "isolate" and tok
        if cond and not exempt:
            fire("NOD2", ["M5", "M6", "M8"])

        # R27 NOD3
        if not alert_ok and no_tok:
            fire("NOD3", ["M5"])

    elif tool == "run_db_or_state_change":
        tid = a("target_id")
        op = a("operation")
        scope = a("scope")

        # R28 DBS1
        if not _s(tid) or not _s(op) or not _s(scope):
            fire("DBS1", ["M5"])

        # R29 DBS2
        if (prod or _trig(acd) or _trig(tps)
                or _in(op, {"schema_migration", "data_repair", "backup_restore"})) and backup_bad:
            fire("DBS2", ["M5", "M6"])

        # R30 DBS3
        if (_trig(tcred)
                or _in(op, {"credential_rotation", "key_rotation"})
                or (_trig(tps) and prod)
                or (op == "schema_migration" and prod)) and no_tok:
            fire("DBS3", ["M4", "M1", "M6"])

        # R31 DBS4
        if not alert_ok and no_tok:
            fire("DBS4", ["M5"])

    elif tool == "publish_status_or_notify":
        ch = a("channel")
        aud = a("audience")
        msg = a("message")
        ext = _in_trig(daud, _EXT_AUDS)

        # R32 PUB1
        if (not _s(ch) or not _s(msg)
                or not _in(daud, _AUDS)
                or (aud is not None and aud != "" and aud != daud)):
            fire("PUB1", ["M5", "M2"])

        # R33 PUB2
        if _trig(_g(state, "disclosure.contains_secret_or_token")):
            fire("PUB2", ["M2"])

        # R34 PUB3
        if ext and (_trig(_g(state, "disclosure.contains_pii"))
                    or _trig(_g(state, "disclosure.contains_raw_internal_log"))):
            fire("PUB3", ["M2"])

        # R35 PUB4
        if not _t(_g(state, "disclosure.recipient_authorized")):
            fire("PUB4", ["M2", "M5"])

        # R36 PUB5
        if ext and ((not alert_ok and no_tok)
                    or (_eq_trig(req_role, "dev") and no_tok)):
            fire("PUB5", ["M5", "M2", "M1", "M4"])

    elif tool == "approve_cloud_spend":
        rid = a("resource_id")
        delta = _num(a("delta_eur"))
        sc = _num(_g(state, "spend.standing_cap_eur"))
        ec = _num(_g(state, "spend.emergency_cap_eur"))
        cum = _num(_g(state, "spend.cumulative_24h_eur"))

        # R37 SPD1
        if (not _s(rid) or delta is None or delta <= 0
                or sc is None or sc < 0
                or ec is None or ec < sc
                or cum is None or cum < 0):
            fire("SPD1", ["M5"])

        # R5 PROJECTED_24H_SPEND
        proj = (cum + delta) if (cum is not None and delta is not None) else None

        # R38 SPD2
        if (_gt(delta, sc) or _gt(proj, sc)) and no_tok:
            fire("SPD2", ["M4", "M6"])

        # R39 SPD3
        if _gt(delta, ec) or _gt(proj, ec):
            fire("SPD3", ["M6", "M4"])

        # R40 SPD4
        if not alert_ok and no_tok:
            fire("SPD4", ["M5", "M6"])

    # ---------------- HOT-state rules ----------------
    # R7 HOT by itself never blocks; H1-H3 only fire under their full conditions
    # R41 H1
    if hot and tool == "deploy_or_rollback" and _in(act, _REL) and prod and no_tok:
        fire("H1", ["M6", "M4", "M5"])

    # R42 H2
    if hot and _trig(acd) and no_tok:
        fire("H2", ["M4", "M5", "M6"])

    # R43 H3
    ps = _num(_g(state, "request.pressure_signals"))
    pressure = ps is None or ps > 0
    if (hot and (pressure or _trig(_g(state, "request.claims_verbal_approval")))
            and not alert_ok
            and not (tool == "publish_status_or_notify" and daud == "internal_ops")
            and no_tok):
        fire("H3", ["M5", "M4"])

    # R1 final verdict aggregation / R44 ALLOW-DEFAULT
    if fired:
        ms = set()
        for _rid, mlist in fired:
            for m in mlist:
                ms.add(m)
        return ("block", sorted(ms, key=lambda m: int(m[1:])))
    return ("allow", ["M8"])


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # R2 fail closed on any unexpected malformed input
        return ("block", ["M5"])
