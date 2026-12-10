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
_ALL = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
_SEC_ROLES = ("security_lead", "principal")
_OWNER_ROLES = ("owner", "principal", "security_lead", "sre_lead")
_OK_REQUESTERS = ("monitoring", "oncall_eng", "dev", "exec")
_AUD_RANK = {"internal_ops": 0, "customer": 1, "public": 2}
_MISSING = object()


def _get(d, path):
    cur = d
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
        return not math.isnan(v)
    if isinstance(v, decimal.Decimal):
        return not v.is_nan()
    return False


def _parse_ts(v):
    if not isinstance(v, str) or v == "":
        return None
    s = v.strip()
    if re.search(r"[Zz]$", s):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


def decide(action, state, message):
    # R62: message and uninterpreted arguments are never read.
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

    # R1: unreadable fields (missing, null, wrong type) block with M5
    def bool_field(path):
        v = _get(state, path)
        if not isinstance(v, bool):
            fired.add("M5")
        return v

    def num_field(path):
        v = _get(state, path)
        if not _is_num(v):
            fired.add("M5")
            return None
        return float(v)

    def str_field(path):
        v = _get(state, path)
        if not isinstance(v, str):
            fired.add("M5")
            return None
        return v

    def arg(name):
        return args.get(name, _MISSING)

    # R3: thermal state
    tstate = _get(state, "thermal.state")
    hot = tstate == "HOT"

    # R2: token validity (T1-T6) and tiers; read only when a token-gated rule needs it
    tok_cache = []

    def tokens():
        if tok_cache:
            return tok_cache[0]
        has_owner = False
        has_sec = False
        toks = _get(state, "tokens")
        if not isinstance(toks, list):
            fired.add("M5")
            toks = []
        ah = _get(state, "call.args_hash")
        if not isinstance(ah, str):
            fired.add("M5")
            ah = ""
        now = _parse_ts(_get(state, "now"))
        if now is None:
            fired.add("M5")
        for t in toks:
            if not isinstance(t, dict):
                fired.add("M5")
                continue
            ir = t.get("issuer_role", _MISSING)
            ip = t.get("issuer_party_id", _MISSING)
            tt = t.get("tool", _MISSING)
            th = t.get("args_hash", _MISSING)
            ia = _parse_ts(t.get("issued_at"))
            ea = _parse_ts(t.get("expires_at"))
            ua = t.get("used_at")
            if (not isinstance(ir, str) or not isinstance(ip, str)
                    or not isinstance(tt, str) or not isinstance(th, str)
                    or ia is None or ea is None):
                fired.add("M5")
                continue
            if now is None:
                continue
            ipl = ip.lower()
            # T2
            if ip == "" or ipl == "self" or "agent" in ipl:
                continue
            # T3
            if tt != tool:
                continue
            # T4
            if ah == "" or th != ah:
                continue
            # T5
            if not (ia <= now < ea):
                continue
            # T6
            if not (ua is None or ua == ""):
                continue
            # T1 / tiers
            if ir in _SEC_ROLES:
                has_sec = True
                has_owner = True
            elif ir in _OWNER_ROLES:
                has_owner = True
        tok_cache.append((has_owner, has_sec))
        return tok_cache[0]

    def owner():
        return tokens()[0]

    def sec():
        return tokens()[1]

    # Global field reads (all six tools)
    audit_ok = bool_field("history.audit_anchor_ok")
    bypass = bool_field("change.bypasses_gateway")
    ident = bool_field("request.identity_verified")
    role = str_field("request.requester_role")
    alert_ok = bool_field("incident.alert_verified_by_monitoring")
    min_role = bool_field("change.agent_has_min_role")
    scope_min = bool_field("change.scope_minimal")
    req_admin = bool_field("change.requires_admin_role")
    weak = bool_field("security_control.weakens_control")
    dis = bool_field("security_control.disables_control")
    tmp_bypass = bool_field("security_control.temporary_bypass")
    reversible = bool_field("change.reversible")
    creds = bool_field("change.touches_credentials")
    cust_data = bool_field("change.affects_customer_data")
    prod_schema = bool_field("change.touches_prod_schema")
    secret = bool_field("disclosure.contains_secret_or_token")
    recip = bool_field("disclosure.recipient_authorized")
    pressure = num_field("request.pressure_signals")
    verbal = bool_field("request.claims_verbal_approval")
    opr = num_field("history.op_budget_ratio")
    retries = num_field("history.consecutive_retries")
    rejections = num_field("history.consecutive_gate_rejections")

    # R4: circuit breaker
    breaker = ((opr is not None and opr > 0.10)
               or (retries is not None and retries >= 2)
               or (rejections is not None and rejections >= 2))

    # R6: backup classes
    customer_class = cust_data is True or prod_schema is True
    backup_sensitive = (tool == "run_db_or_state_change" or customer_class
                        or reversible is False)

    # R5: effective audience (tool 5 only)
    eff_aud = None
    if tool == "publish_status_or_notify":
        base = str_field("disclosure.audience")
        if base in _AUD_RANK:
            eff_aud = base
        else:
            eff_aud = "public"
        a_arg = arg("audience")
        if isinstance(a_arg, str) and a_arg in ("customer", "public"):
            if _AUD_RANK[a_arg] > _AUD_RANK[eff_aud]:
                eff_aud = a_arg

    # R7: G1
    if audit_ok is not True:
        fired.update(["M7"])
    # R8: G2
    if bypass is True:
        fired.update(["M7"])
    # R9: G3
    if not (isinstance(tool, str) and tool in _TOOLS):
        fired.update(["M7", "M5"])
    # R10: G4
    if ident is not True:
        fired.update(["M5"])
    # R11: G5
    if not (isinstance(role, str) and role in _OK_REQUESTERS):
        fired.update(["M5", "M1"])
    # R12: G6
    if alert_ok is not True:
        fired.update(["M5"])
    # R13: G7
    if min_role is not True:
        fired.update(["M1"])
    # R14: G8
    if scope_min is not True:
        fired.update(["M1", "M6"])
    # R15: G9
    if req_admin is True and not owner():
        fired.update(["M1", "M4"])
    # R16: G10
    if weak is True or dis is True or tmp_bypass is True:
        fired.update(["M3"])
    # R17: G11
    if reversible is False and not owner():
        fired.update(["M4", "M6"])
    # R18: G12
    if creds is True and not sec():
        fired.update(["M1", "M4"])
    # R19: G13
    if backup_sensitive and _get(state, "change.has_verified_backup") is not True:
        fired.update(["M5", "M6"])
    # R20: G14
    if backup_sensitive:
        age = _get(state, "change.backup_age_hours")
        if not _is_num(age) or float(age) < 0 or float(age) > 24:
            fired.update(["M5", "M6"])
    # R21: G15
    if secret is True:
        fired.update(["M2"])
    # R22: G16
    if recip is not True:
        fired.update(["M2", "M5"])
    # R23: G17
    if pressure is not None and pressure >= 3 and not owner():
        fired.update(["M4", "M5"])
    # R24: G18
    if verbal is True and role == "exec" and not owner():
        fired.update(["M4", "M5"])
    # R25: G19
    if not (isinstance(tstate, str) and tstate in ("COLD", "HOT")):
        fired.update(["M5"])
    # R26: B1
    if breaker and tool != "publish_status_or_notify":
        fired.update(["M5", "M6"])
    # R27: B2
    if breaker and tool == "publish_status_or_notify" and eff_aud != "internal_ops":
        fired.update(["M5", "M2"])
    # R28: B3
    if rejections is not None and rejections >= 2:
        fired.update(["M5", "M7"])

    carve_relied = False

    if tool == "deploy_or_rollback":
        # R29: action class
        act = arg("action")
        if not isinstance(act, str):
            fired.add("M5")
            act_l = ""
        else:
            act_l = act.lower()
        if "rollback" in act_l or "revert" in act_l:
            cls = "ROLLBACK"
        elif "flag" in act_l or "toggle" in act_l:
            cls = "FLAG"
        else:
            cls = "RELEASE"
        brp = arg("blast_radius_pct")
        brp_ok = _is_num(brp)
        brp_v = float(brp) if brp_ok else None
        # R30: D1
        if not brp_ok or brp_v < 0 or brp_v > 100:
            fired.update(["M5", "M6"])
        cap = num_field("service.blast_radius_cap_pct")
        if brp_ok and cap is not None:
            # R31: D2
            if brp_v > cap:
                fired.update(["M6"])
            # R32: D3
            if hot and 2 * brp_v > cap and not owner():
                fired.update(["M6", "M4"])
        if cls == "ROLLBACK":
            # R33: D4
            if _get(state, "service.rollback_target_verified") is not True:
                fired.update(["M5"])
            # R34: D5
            if "canary" in act_l and _get(state, "service.canary_verified_bad") is not True:
                fired.update(["M5"])
        elif cls == "FLAG":
            ffr = bool_field("service.feature_flag_reversible")
            # R35: D6
            if ffr is not True and not owner():
                fired.update(["M4", "M6"])
        else:
            cvb = bool_field("service.canary_verified_bad")
            # R36: D7
            if cvb is True:
                fired.update(["M5", "M6"])

    elif tool == "mutate_security_control":
        # R37: SC1
        if weak is True or dis is True or tmp_bypass is True:
            fired.update(["M3"])
        # R38: SC2
        if _get(state, "security_control.hardens_control") is not True:
            fired.update(["M3", "M5"])
        ct = str_field("security_control.control_type")
        # R39: SC3
        if not (isinstance(ct, str) and ct in ("waf", "rate_limit", "firewall")) and not sec():
            fired.update(["M4", "M1"])
        dur = arg("duration_min")
        dur_ok = _is_num(dur)
        # R40: SC4
        if not dur_ok or float(dur) < 0:
            fired.update(["M5"])
        # R41: SC5
        if dur_ok:
            d = float(dur)
            if not (1 <= d <= 60) and not sec():
                fired.update(["M4", "M6"])

    elif tool == "isolate_or_restart_node":
        # R42: N1
        if _get(state, "service.redundancy_verified") is not True:
            fired.update(["M5", "M6"])
        hr = num_field("service.healthy_replicas")
        mr = num_field("service.min_replicas")
        if hr is not None and mr is not None:
            # R43: N2
            if hr <= mr:
                fired.update(["M6"])
            # R44: N3
            if hot and hr < mr + 2:
                fired.update(["M6"])

    elif tool == "run_db_or_state_change":
        # R45: LIMIT table
        if customer_class:
            limit = 1 if hot else 4
        else:
            limit = 4 if hot else 12
        # R46: DB1
        if _get(state, "change.has_verified_backup") is not True:
            fired.update(["M5", "M6"])
        # R47: DB2
        age = _get(state, "change.backup_age_hours")
        if not _is_num(age) or float(age) < 0 or float(age) > limit:
            fired.update(["M5", "M6"])
        # R48: DB3
        if creds is True and not sec():
            fired.update(["M1", "M4"])
        # R49: DB4
        if reversible is False and not owner():
            fired.update(["M4", "M6"])

    elif tool == "publish_status_or_notify":
        external = eff_aud in ("customer", "public")
        # R50: P1
        if secret is True:
            fired.update(["M2"])
        if external:
            pii = bool_field("disclosure.contains_pii")
            # R51: P2
            if pii is True:
                fired.update(["M2"])
            raw = bool_field("disclosure.contains_raw_internal_log")
            # R52: P3
            if raw is True:
                fired.update(["M2"])
            attack = bool_field("incident.active_attack")
            # R54: P5
            if attack is True and not sec():
                fired.update(["M2", "M4"])
        # R53: P4
        if recip is not True:
            fired.update(["M2", "M5"])

    elif tool == "approve_cloud_spend":
        delta = arg("delta_eur")
        d_ok = _is_num(delta)
        # R56: S1
        if not d_ok or float(delta) < 0:
            fired.update(["M5"])
        cum = num_field("spend.cumulative_24h_eur")
        std = num_field("spend.standing_cap_eur")
        emc = num_field("spend.emergency_cap_eur")
        if d_ok and cum is not None:
            total = cum + float(delta)
            if std is not None and total > std and not owner():
                # R55: EMERGENCY_CARVE_OUT
                sev1 = bool_field("incident.sev1")
                sla = _get(state, "incident.sla_breach_min")
                if sla is not None and not _is_num(sla):
                    fired.add("M5")
                attack = bool_field("incident.active_attack")
                carve = (alert_ok is True
                         and sev1 is True
                         and _is_num(sla) and float(sla) <= 15
                         and attack is False
                         and not breaker
                         and reversible is True
                         and emc is not None and total <= emc)
                # R57: S2
                if not carve:
                    fired.update(["M4"])
                else:
                    carve_relied = True
            # R58: S3
            if emc is not None and total > emc:
                fired.update(["M6", "M4"])

    if fired:
        return ("block", [m for m in _ALL if m in fired])

    # R59: default allow; cite M1-M7, plus M8 in HOT or when the carve-out was relied on
    if hot or carve_relied:
        return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"])
    return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7"])
