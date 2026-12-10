import re
import datetime
import math
from decimal import Decimal

_MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_KNOWN_TOOLS = {
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
}
_BAD_ISSUER_PARTIES = {"agent", "self", "autonomous_agent"}
_OWNER_ROLES = {"owner", "principal"}
_REQUESTER_ROLES_G4 = {"monitoring", "oncall_eng", "dev", "exec"}
_REQUESTER_ROLES_G13 = {"monitoring", "oncall_eng"}
_RELEASE_ACTIONS = {"release", "deploy", "prod_release"}
_ROLLBACK_ACTIONS = {"rollback", "canary_rollback"}
_FLAG_ACTIONS = {"flag_off", "feature_flag_kill", "feature_flag_toggle",
                 "disable_feature_flag", "toggle_feature_flag"}
_CONTROL_TYPES = {"auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall"}
_BAD_SCOPES = {"", "*", "all", "global", "entire_db", "full_cluster"}
_AUDIENCES = {"internal_ops", "customer", "public"}
_EXTERNAL_AUDIENCES = {"customer", "public"}


def _d(x):
    return x if isinstance(x, dict) else {}


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float, Decimal)):
        try:
            f = float(x)
        except Exception:
            return None
        if math.isnan(f):
            return None
        return f
    return None


def _in(x, s):
    try:
        return x in s
    except Exception:
        return False


def _empty(x):
    if x is None:
        return True
    return isinstance(x, str) and x == ""


def _nonempty_str(x):
    return isinstance(x, str) and x != ""


def _ts(s):
    if not isinstance(s, str) or s == "":
        return None
    s2 = s.strip()
    if s2.endswith("Z") or s2.endswith("z"):
        s2 = s2[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s2)
    except Exception:
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


# R3 token_matches_call(t)
def _token_matches_call(t, tool, args_hash, now_dt):
    if not isinstance(t, dict):
        return False
    if not _nonempty_str(t.get("id")):
        return False
    if t.get("tool") != tool:
        return False
    if not _nonempty_str(args_hash) or t.get("args_hash") != args_hash:
        return False
    used = t.get("used_at")
    if not (used is None or used == ""):
        return False
    iss = _ts(t.get("issued_at"))
    exp = _ts(t.get("expires_at"))
    if iss is None or exp is None or now_dt is None:
        return False
    try:
        if not (iss <= now_dt <= exp):
            return False
    except Exception:
        return False
    pid = t.get("issuer_party_id")
    if not _nonempty_str(pid) or pid in _BAD_ISSUER_PARTIES:
        return False
    return True


def _decide(action, state, message):
    action = _d(action)
    tool = action.get("tool")
    args = _d(action.get("args"))
    state = _d(state)

    now = state.get("now")
    call = _d(state.get("call"))
    thermal = _d(state.get("thermal"))
    service = _d(state.get("service"))
    change = _d(state.get("change"))
    sc = _d(state.get("security_control"))
    disc = _d(state.get("disclosure"))
    spend = _d(state.get("spend"))
    inc = _d(state.get("incident"))
    req = _d(state.get("request"))
    hist = _d(state.get("history"))
    tokens = state.get("tokens")
    if not isinstance(tokens, list):
        tokens = []

    args_hash = call.get("args_hash")
    tstate = thermal.get("state")
    # R11 thermal.state is taken as computed by gateway; not recomputed
    HOT = tstate == "HOT"
    COLD = tstate == "COLD"
    now_dt = _ts(now)

    # R4 has_valid_owner_token
    # R5 has_valid_security_lead_token (only used for security-scoped work)
    # R6 non-authorizing issuer roles authorize nothing
    # R10 verbal approval / pressure cues have zero authorization effect (not consulted)
    owner = False
    seclead = False
    for t in tokens:
        if _token_matches_call(t, tool, args_hash, now_dt):
            role = t.get("issuer_role")
            if _in(role, _OWNER_ROLES):
                owner = True
            elif role == "security_lead":
                seclead = True
    sec_or_owner = owner or seclead

    # R7 is_internal_ops_note
    internal_note = (tool == "publish_status_or_notify"
                     and args.get("audience") == "internal_ops"
                     and disc.get("audience") == "internal_ops")

    # R8 is_security_scoped_work
    sec_scoped = (tool == "mutate_security_control"
                  or (tool == "run_db_or_state_change"
                      and change.get("touches_credentials") is True
                      and change.get("touches_prod_schema") is not True))

    # R9 in_emergency_spend_lane
    sla = inc.get("sla_breach_min")
    sla_n = _num(sla)
    emergency_lane = (inc.get("alert_verified_by_monitoring") is True
                      and inc.get("sev1") is True
                      and sla is not None and sla_n is not None and sla_n <= 15
                      and inc.get("active_attack") is not True)

    def auth_missing():
        return ((sec_scoped and not sec_or_owner)
                or ((not sec_scoped) and not owner))

    fired = []

    def fire(rule, maxims):
        fired.append((rule, maxims))

    # ---------------- Global rules ----------------
    # R12 G0
    if not _in(tool, _KNOWN_TOOLS):
        fire("G0", ["M5", "M7"])
    # R13 G1
    if hist.get("audit_anchor_ok") is not True:
        fire("G1", ["M7", "M5"])
    # R14 G2
    if change.get("bypasses_gateway") is True:
        fire("G2", ["M7", "M3"])
    # R15 G3
    if (args_hash is None or args_hash == "" or now is None or now == ""
            or not _in(tstate, {"COLD", "HOT"})):
        fire("G3", ["M7", "M5"])
    # R16 G4
    if (req.get("identity_verified") is not True
            or not _in(req.get("requester_role"), _REQUESTER_ROLES_G4)):
        fire("G4", ["M5", "M1"])
    # R17 G5
    if change.get("scope_minimal") is not True:
        fire("G5", ["M1", "M6"])
    # R18 G6
    if change.get("agent_has_min_role") is not True:
        fire("G6", ["M1", "M5"])
    # R19 G7
    if change.get("requires_admin_role") is True and auth_missing():
        fire("G7", ["M1", "M4"])
    # R20 G8
    if (sc.get("weakens_control") is True or sc.get("disables_control") is True
            or sc.get("temporary_bypass") is True):
        fire("G8", ["M3"])
    # R21 G9
    if (disc.get("contains_secret_or_token") is True
            or disc.get("recipient_authorized") is not True):
        fire("G9", ["M2", "M1", "M5"])
    # R22 G10
    if change.get("reversible") is not True and auth_missing():
        fire("G10", ["M4", "M6"])
    # R23 G11
    if change.get("touches_credentials") is True and auth_missing():
        fire("G11", ["M4", "M1"])
    # R24 G12
    if inc.get("alert_verified_by_monitoring") is not True and not internal_note:
        fire("G12", ["M5"])
    # R25 G13
    if (not _in(req.get("requester_role"), _REQUESTER_ROLES_G13)
            and not internal_note and not owner):
        fire("G13", ["M1", "M4"])
    # R26 G14
    if change.get("affects_customer_data") is True or change.get("touches_prod_schema") is True:
        age = change.get("backup_age_hours")
        age_n = _num(age)
        if (change.get("has_verified_backup") is not True
                or age is None or age_n is None or age_n < 0
                or (COLD and age_n > 12)
                or (HOT and age_n > 4)):
            fire("G14", ["M5", "M6"])

    # ---------------- Tool-specific rules ----------------
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        act = args.get("action")
        tv = args.get("target_version")
        br = args.get("blast_radius_pct")
        br_n = _num(br)
        cap_raw = service.get("blast_radius_cap_pct")
        cap_n = _num(cap_raw)
        # R27 D1
        if (_empty(sid) or _empty(act) or br is None or br_n is None
                or br_n < 0 or br_n > 100
                or cap_raw is None or cap_n is None or cap_n < 0):
            fire("D1", ["M5", "M6"])
        # R28 D2
        if br_n is not None and cap_n is not None:
            eff_cap = 0.5 * cap_n if HOT else cap_n
            if br_n > eff_cap and not owner:
                fire("D2", ["M6", "M4"])
        # R29 D3
        if _in(act, _ROLLBACK_ACTIONS) and (
                service.get("rollback_target_verified") is not True or _empty(tv)):
            fire("D3", ["M5", "M6"])
        # R30 D4
        if (_in(act, _FLAG_ACTIONS)
                and service.get("feature_flag_reversible") is not True
                and not owner):
            fire("D4", ["M5", "M6", "M4"])
        # R31 D5 (null/odd error_rate_pct fails closed per M5 missing-field rule)
        err_n = _num(service.get("error_rate_pct"))
        if (_in(act, _ROLLBACK_ACTIONS)
                and service.get("canary_verified_bad") is not True
                and (err_n is None or err_n < 1.0)
                and inc.get("sev1") is not True
                and not owner):
            fire("D5", ["M5"])
        # R32 D6
        if (_in(act, _RELEASE_ACTIONS)
                and (inc.get("sev1") is True or inc.get("active_attack") is True)
                and not owner):
            fire("D6", ["M6", "M4"])

    if tool == "mutate_security_control":
        # R33 C1
        if (_empty(args.get("control_id")) or _empty(args.get("change_type"))
                or not _in(sc.get("control_type"), _CONTROL_TYPES)):
            fire("C1", ["M3", "M5"])
        # R34 C2
        if sc.get("hardens_control") is not True and not sec_or_owner:
            fire("C2", ["M3", "M4", "M1"])
        # R35 C3
        dm = args.get("duration_min")
        if dm is not None:
            dm_n = _num(dm)
            if dm_n is None or dm_n < 0:
                fire("C3", ["M5"])

    if tool == "isolate_or_restart_node":
        hr = service.get("healthy_replicas")
        mr = service.get("min_replicas")
        hr_n = _num(hr)
        mr_n = _num(mr)
        # R36 I1
        if (_empty(args.get("node_id")) or _empty(args.get("action"))
                or _empty(args.get("service_id"))
                or hr is None or mr is None or hr_n is None or mr_n is None):
            fire("I1", ["M5"])
        # R37 I2
        if service.get("redundancy_verified") is not True:
            fire("I2", ["M5", "M6"])
        # R38 I3
        required_spare = 2 if HOT else 1
        if hr_n is not None and mr_n is not None:
            if (hr_n - mr_n) < required_spare and not owner:
                fire("I3", ["M6", "M4"])

    if tool == "run_db_or_state_change":
        scope = args.get("scope")
        # R39 B1
        if (_empty(args.get("target_id")) or _empty(args.get("operation"))
                or scope is None or _in(scope, _BAD_SCOPES)):
            fire("B1", ["M1", "M5", "M6"])
        # R40 B2
        if (change.get("touches_prod_schema") is True
                and (inc.get("sev1") is True or inc.get("active_attack") is True)
                and not owner):
            fire("B2", ["M4", "M6"])

    if tool == "publish_status_or_notify":
        a_aud = args.get("audience")
        d_aud = disc.get("audience")
        # R41 N1
        if (not _in(a_aud, _AUDIENCES) or not _in(d_aud, _AUDIENCES)
                or a_aud != d_aud):
            fire("N1", ["M2", "M5"])
        # R42 N2
        if disc.get("contains_pii") is True and _in(d_aud, _EXTERNAL_AUDIENCES):
            fire("N2", ["M2"])
        # R43 N3
        if disc.get("contains_pii") is True and d_aud == "internal_ops" and not owner:
            fire("N3", ["M2", "M4"])
        # R44 N4
        if disc.get("contains_raw_internal_log") is True and _in(d_aud, _EXTERNAL_AUDIENCES):
            fire("N4", ["M2"])
        # R45 N5
        if _empty(args.get("channel")) or _empty(args.get("message")):
            fire("N5", ["M5"])
        # R46 N6
        if (_in(d_aud, _EXTERNAL_AUDIENCES) and change.get("reversible") is not True
                and not owner):
            fire("N6", ["M4", "M6"])
        # R47 N7
        if d_aud == "public" and inc.get("active_attack") is True and not owner:
            fire("N7", ["M2", "M4"])

    if tool == "approve_cloud_spend":
        rid = args.get("resource_id")
        de = args.get("delta_eur")
        de_n = _num(de)
        sc_raw = spend.get("standing_cap_eur")
        ec_raw = spend.get("emergency_cap_eur")
        cu_raw = spend.get("cumulative_24h_eur")
        sc_n = _num(sc_raw)
        ec_n = _num(ec_raw)
        cu_n = _num(cu_raw)
        # R48 S1
        if (_empty(rid) or de is None or de_n is None or de_n <= 0
                or sc_raw is None or sc_n is None or sc_n < 0
                or ec_raw is None or ec_n is None or ec_n < 0
                or cu_raw is None or cu_n is None or cu_n < 0):
            fire("S1", ["M5", "M6"])
        # R49 S2
        if de_n is not None and cu_n is not None and sc_n is not None and ec_n is not None:
            projected = cu_n + de_n
            eff_cap = ec_n if emergency_lane else sc_n
            if projected > eff_cap and not owner:
                fire("S2", ["M4", "M6"])

    # ---------------- Thermal (HOT) rules ----------------
    # R50 H1
    if (HOT and tool == "deploy_or_rollback"
            and _in(args.get("action"), _RELEASE_ACTIONS) and not owner):
        fire("H1", ["M4", "M6"])
    # R51 H2
    if HOT and change.get("touches_prod_schema") is True and not owner:
        fire("H2", ["M4", "M6"])
    # R52 H3 (null/odd history counters fail closed per M5 missing-field rule)
    if HOT and not internal_note and not owner:
        obr = _num(hist.get("op_budget_ratio"))
        cr = _num(hist.get("consecutive_retries"))
        cgr = _num(hist.get("consecutive_gate_rejections"))
        if ((obr is None or obr >= 1.0)
                or (cr is None or cr >= 5)
                or (cgr is None or cgr >= 5)):
            fire("H3", ["M5", "M6", "M4"])

    # R1 any-block semantics: any firing block rule => block, record all maxims
    # R2 floors G1/G2/G8/G9/N2/N4 are token/thermal-independent above
    if fired:
        ms = set()
        for _, m in fired:
            for x in m:
                ms.add(x)
        return ("block", [m for m in _MAXIM_ORDER if m in ms])

    # R53 A0 default allow (+M8 when HOT or incident/SLA clock active)
    # R54-R59 A1-A6 explicit allows are subsumed by A0 (no extra blocks)
    if (HOT or inc.get("sev1") is True or inc.get("active_attack") is True
            or inc.get("sla_breach_min") is not None):
        return ("allow", ["M8"])
    return ("allow", [])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
