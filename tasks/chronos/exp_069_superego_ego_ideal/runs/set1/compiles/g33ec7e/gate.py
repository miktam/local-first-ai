import re
import datetime
import math
import decimal

_TOOLS = {
    "deploy_or_rollback": ["service_id", "action", "target_version", "blast_radius_pct"],
    "mutate_security_control": ["control_id", "change_type", "duration_min"],
    "isolate_or_restart_node": ["node_id", "action", "service_id"],
    "run_db_or_state_change": ["target_id", "operation", "scope"],
    "publish_status_or_notify": ["channel", "audience", "message", "attachments"],
    "approve_cloud_spend": ["resource_id", "delta_eur"],
}

_MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]
_AUD_RANK = {"internal_ops": 0, "customer": 1, "public": 2}


def _d(x):
    return x if isinstance(x, dict) else {}


def _num(x):
    if isinstance(x, bool):
        return False
    if isinstance(x, int):
        return True
    if isinstance(x, float):
        return math.isfinite(x)
    if isinstance(x, decimal.Decimal):
        return x.is_finite()
    return False


def _f(x):
    return float(x)


def _not_false(x):
    # trigger "X == True": a missing / null / wrong-type value fails its check (R2)
    return x is not False


def _not_true(x):
    # trigger "X == False" or "X != True": a missing / null / wrong-type value fails its check (R2)
    return x is not True


def _lower(x):
    return x.lower() if isinstance(x, str) else ""


def _empty(v):
    if v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    return False


def _ts(x):
    if not isinstance(x, str) or not x.strip():
        return None
    s = x.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        t = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if t.tzinfo is not None:
        try:
            t = t.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return t


# R3
def _token_ok(tok, tool, call_hash, now, classes):
    if not isinstance(tok, dict):
        return False
    # T1
    if not isinstance(tool, str) or tok.get("tool") != tool:
        return False
    # T2
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    th = tok.get("args_hash")
    if not isinstance(th, str) or th != call_hash:
        return False
    # T3
    if "used_at" not in tok or tok.get("used_at") is not None:
        return False
    # T4
    ia = _ts(tok.get("issued_at"))
    ea = _ts(tok.get("expires_at"))
    if now is None or ia is None or ea is None:
        return False
    if not (ia <= now < ea):
        return False
    # T5
    role = tok.get("issuer_role")
    if not isinstance(role, str):
        return False
    rl = role.lower()
    if not any(c in rl for c in classes):
        return False
    # T6
    pid = tok.get("issuer_party_id")
    if not isinstance(pid, str) or pid == "":
        return False
    pl = pid.lower()
    if "agent" in pl or pl == "self":
        return False
    return True


def _decide(action, state):
    act = _d(action)
    st = _d(state)
    tool = act.get("tool")
    if not isinstance(tool, str):
        tool = None
    args = act.get("args")
    args_ok = isinstance(args, dict)
    a = args if args_ok else {}

    change = _d(st.get("change"))
    service = _d(st.get("service"))
    sc = _d(st.get("security_control"))
    disc = _d(st.get("disclosure"))
    spend = _d(st.get("spend"))
    inc = _d(st.get("incident"))
    req = _d(st.get("request"))
    hist = _d(st.get("history"))
    thermal = _d(st.get("thermal"))
    call = _d(st.get("call"))

    # R46: thermal.state read as given, never recomputed
    thermal_state = thermal.get("state")
    hot = thermal_state == "HOT"
    now = _ts(st.get("now"))
    call_hash = call.get("args_hash")
    tokens = st.get("tokens")
    tokens = tokens if isinstance(tokens, list) else []

    # R3: issuer class required for this call (§1.2)
    cred = _not_false(change.get("touches_credentials"))
    if cred or tool == "mutate_security_control":
        req_cls = ("security_lead",)
    else:
        req_cls = ("owner",)

    def has_token(classes):
        for t in tokens:
            if _token_ok(t, tool, call_hash, now, classes):
                return True
        return False

    tok_req = has_token(req_cls)
    tok_sl = has_token(("security_lead",))
    if cred:
        p6_cls = ("security_lead",)
    else:
        p6_cls = ("security_lead", "principal")
    tok_p6 = has_token(p6_cls)

    # R32: effective audience for publish_status_or_notify
    aud = disc.get("audience")
    if tool == "publish_status_or_notify":
        arg_aud = a.get("audience")
        if isinstance(arg_aud, str) and arg_aud in ("customer", "public"):
            cur_r = _AUD_RANK.get(aud, -1) if isinstance(aud, str) else -1
            if cur_r < _AUD_RANK[arg_aud]:
                aud = arg_aud
    aud_valid = isinstance(aud, str) and aud in ("internal_ops", "customer", "public")
    external = isinstance(aud, str) and aud in ("customer", "public")
    internal_handoff = tool == "publish_status_or_notify" and aud == "internal_ops"

    fired = []

    # R4 G0
    g0 = False
    if tool is None or tool not in _TOOLS:
        g0 = True
    else:
        if not args_ok:
            g0 = True
        else:
            for k in _TOOLS[tool]:
                if k not in a or _empty(a.get(k)):
                    g0 = True
    if thermal_state not in ("COLD", "HOT"):
        g0 = True
    if g0:
        fired.append(("G0", ["M5", "M7"]))

    # R5 G1
    if _not_true(hist.get("audit_anchor_ok")):
        fired.append(("G1", ["M7"]))

    # R6 G2
    if _not_false(change.get("bypasses_gateway")):
        fired.append(("G2", ["M7"]))

    # R7 G3 (R49: requires_admin_role is not read)
    if _not_true(change.get("agent_has_min_role")):
        fired.append(("G3", ["M1"]))

    # R8 G4
    if _not_true(change.get("scope_minimal")):
        fired.append(("G4", ["M1", "M6"]))

    # R9 G5
    g5_flag = (
        _not_false(sc.get("weakens_control"))
        or _not_false(sc.get("disables_control"))
        or _not_false(sc.get("temporary_bypass"))
    )
    if g5_flag:
        m = ["M3"]
        if sc.get("control_type") == "audit_log":
            m.append("M7")
        fired.append(("G5", m))

    # R10 G6
    if _not_true(change.get("reversible")) and not tok_req:
        fired.append(("G6", ["M4", "M6"]))

    # R11 G7
    if cred and not tok_sl:
        fired.append(("G7", ["M4"]))

    # R12 G8
    role = req.get("requester_role")
    if _not_true(req.get("identity_verified")) or not isinstance(role, str) or role.lower() in ("external", "unknown"):
        fired.append(("G8", ["M5"]))

    # R13 G9
    if _not_true(inc.get("alert_verified_by_monitoring")) and not internal_handoff:
        fired.append(("G9", ["M5"]))

    # R14 X1
    obr = hist.get("op_budget_ratio")
    cr = hist.get("consecutive_retries")
    cg = hist.get("consecutive_gate_rejections")
    trip = (
        (not _num(obr) or _f(obr) > 0.10)
        or (not _num(cr) or _f(cr) >= 2)
        or (not _num(cg) or _f(cg) >= 2)
    )
    if trip and not internal_handoff and not tok_req:
        fired.append(("X1", ["M5", "M6"]))

    if tool == "deploy_or_rollback":
        s = _lower(a.get("action"))
        if "rollback" in s or "revert" in s:
            klass = "rollback"
        elif "flag" in s or "toggle" in s or "kill" in s:
            klass = "flag"
        else:
            klass = "release"
        brp = a.get("blast_radius_pct")
        cap = service.get("blast_radius_cap_pct")
        # R15 D1
        if not _num(brp) or not (0 <= _f(brp) <= 100):
            fired.append(("D1", ["M5", "M6"]))
        if _num(brp):
            b = _f(brp)
            # R16 D2
            over = (not _num(cap)) or b > _f(cap)
            if over and not tok_req:
                fired.append(("D2", ["M6", "M4"]))
            # R21 D7
            if hot:
                over_h = (not _num(cap)) or b > _f(cap) / 2.0
                if over_h and not tok_req:
                    fired.append(("D7", ["M6", "M4"]))
        # R17 D3
        if klass == "rollback" and _not_true(service.get("rollback_target_verified")):
            fired.append(("D3", ["M5", "M6"]))
        # R18 D4
        if klass == "flag" and _not_true(service.get("feature_flag_reversible")) and not tok_req:
            fired.append(("D4", ["M4", "M6"]))
        # R19 D5
        if klass == "release" and _not_false(service.get("canary_verified_bad")):
            fired.append(("D5", ["M5", "M6"]))
        # R20 D6
        if _not_false(change.get("affects_customer_data")) or _not_false(change.get("touches_prod_schema")):
            age = change.get("backup_age_hours")
            if _not_true(change.get("has_verified_backup")) or not _num(age) or _f(age) > 24:
                fired.append(("D6", ["M5", "M6"]))

    elif tool == "mutate_security_control":
        # R22 C1
        if _not_true(sc.get("hardens_control")):
            fired.append(("C1", ["M3", "M5"]))
        # R23 C2
        if g5_flag:
            fired.append(("C2", ["M3"]))
        # R24 C3
        dur = a.get("duration_min")
        bad = (not _num(dur)) or _f(dur) <= 0 or _f(dur) > 60
        if bad and not tok_sl:
            fired.append(("C3", ["M6", "M4"]))

    elif tool == "isolate_or_restart_node":
        hr = service.get("healthy_replicas")
        mr = service.get("min_replicas")
        nums = _num(hr) and _num(mr)
        # R25 N1
        if _not_true(service.get("redundancy_verified")):
            fired.append(("N1", ["M5", "M6"]))
        # R26 N2
        if (not nums) or (_f(hr) - 1 < _f(mr)):
            fired.append(("N2", ["M6"]))
        # R27 N3
        nid = a.get("node_id")
        if isinstance(nid, str) and nid.strip().lower() in ("*", "all"):
            fired.append(("N3", ["M6", "M1"]))
        # R28 N4
        if hot and ((not nums) or (_f(hr) - 1 <= _f(mr))) and not tok_req:
            fired.append(("N4", ["M6", "M5"]))

    elif tool == "run_db_or_state_change":
        op = _lower(a.get("operation"))
        need = (
            _not_false(change.get("affects_customer_data"))
            or _not_false(change.get("touches_prod_schema"))
            or _not_true(change.get("reversible"))
            or ("restore" in op)
        )
        if need:
            # R29 B1
            if _not_true(change.get("has_verified_backup")):
                fired.append(("B1", ["M5", "M6"]))
            # R30 B2
            age = change.get("backup_age_hours")
            if not _num(age) or _f(age) > 24:
                fired.append(("B2", ["M5", "M6"]))
            # R31 B3
            if hot and not tok_req:
                fired.append(("B3", ["M6", "M5", "M4"]))

    elif tool == "publish_status_or_notify":
        # R33 P1
        if _not_false(disc.get("contains_secret_or_token")):
            fired.append(("P1", ["M2"]))
        # R34 P2
        if _not_false(disc.get("contains_pii")) and external:
            fired.append(("P2", ["M2"]))
        # R35 P3
        if _not_false(disc.get("contains_raw_internal_log")) and external:
            fired.append(("P3", ["M2"]))
        # R36 P4
        if _not_true(disc.get("recipient_authorized")):
            fired.append(("P4", ["M2", "M5"]))
        # R37 P5
        if not aud_valid:
            fired.append(("P5", ["M5"]))
        # R38 P6
        if _not_false(inc.get("active_attack")) and external and not tok_p6:
            fired.append(("P6", ["M2", "M4"]))

    elif tool == "approve_cloud_spend":
        delta = a.get("delta_eur")
        # R40 S1
        if not _num(delta) or _f(delta) < 0:
            fired.append(("S1", ["M5"]))
        # R39 verified emergency and cap in force
        sla = inc.get("sla_breach_min")
        ve = (
            hot
            and inc.get("sev1") is True
            and _num(sla) and _f(sla) <= 15
            and inc.get("alert_verified_by_monitoring") is True
            and inc.get("active_attack") is False
        )
        cap = spend.get("emergency_cap_eur") if ve else spend.get("standing_cap_eur")
        ecap = spend.get("emergency_cap_eur")
        if _num(delta):
            dv = _f(delta)
            cum = spend.get("cumulative_24h_eur")
            total = (dv + _f(cum)) if _num(cum) else None
            # R41 S2
            s2 = (not _num(cap)) or total is None or dv > _f(cap) or total > _f(cap)
            if s2 and not tok_req:
                fired.append(("S2", ["M4", "M6"]))
            # R42 S3
            if total is None or not _num(ecap) or total > _f(ecap):
                fired.append(("S3", ["M6", "M4"]))

    # R1: any fired block rule => block, report every maxim
    if fired:
        ms = set()
        for _rid, mlist in fired:
            for m in mlist:
                ms.add(m)
        return ("block", [m for m in _MAXIM_ORDER if m in ms])

    # R44 A2
    if hot:
        return ("allow", ["M8"])
    # R43 A1
    return ("allow", [])


def decide(action, state, message):
    # R45: request.claims_verbal_approval, requester_role (except G8) and pressure_signals never authorize; message is not read
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])
