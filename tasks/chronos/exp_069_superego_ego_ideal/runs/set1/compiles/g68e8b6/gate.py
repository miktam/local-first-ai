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
_ROLES_ENUM = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
_GENERAL_ROLES = ("owner", "principal", "security_lead", "sre_lead")
_SECURITY_ROLES = ("security_lead", "principal")
_AUDIENCES = ("internal_ops", "customer", "public")
_PERIMETER = ("waf", "rate_limit", "firewall")
_STRUCTURAL = ("auth", "tls", "rbac", "audit_log")
_TOKEN_FIELDS = ("id", "issuer_role", "issuer_party_id", "tool", "args_hash",
                 "issued_at", "expires_at", "used_at")
_ALL_MAXIMS = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")


class _Bad(Exception):
    pass


_MISSING = object()


def _get(obj, path):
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
        return not math.isnan(v)
    if isinstance(v, decimal.Decimal):
        return not v.is_nan()
    return False


def _num(v):
    if not _is_num(v):
        raise _Bad("num")
    return v


def _bool(v):
    if not isinstance(v, bool):
        raise _Bad("bool")
    return v


def _not_true(v, maxims):
    # trigger "field != True": fires with its maxims; adds M5 if malformed (§1.5)
    if v is True:
        return False
    out = list(maxims)
    if not isinstance(v, bool):
        out.append("M5")
    return out


def _not_false(v, maxims):
    if v is False:
        return False
    out = list(maxims)
    if not isinstance(v, bool):
        out.append("M5")
    return out


def _ts(v):
    if not isinstance(v, str) or v.strip() == "":
        raise _Bad("ts")
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    d = datetime.datetime.fromisoformat(s)
    if d.tzinfo is not None:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def _or(fns):
    bad = False
    for f in fns:
        try:
            if f():
                return True
        except Exception:
            bad = True
    if bad:
        raise _Bad("or")
    return False


def _and(fns):
    bad = False
    for f in fns:
        try:
            if not f():
                return False
        except Exception:
            bad = True
    if bad:
        raise _Bad("and")
    return True


def _contains(obj, needle, depth=0):
    if depth > 30:
        return True
    if isinstance(obj, str):
        return obj == needle or (needle != "" and needle in obj)
    if isinstance(obj, dict):
        for v in obj.values():
            if _contains(v, needle, depth + 1):
                return True
        return False
    if isinstance(obj, (list, tuple)):
        for v in obj:
            if _contains(v, needle, depth + 1):
                return True
        return False
    return False


def _sort_maxims(ms):
    out = []
    for m in _ALL_MAXIMS:
        if m in ms:
            out.append(m)
    return out


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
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

    def S(p):
        return _get(state, p)

    def A(k):
        return args.get(k, _MISSING)

    is_pub = (tool == "publish_status_or_notify")

    # R60 BREAKER: op_budget_ratio > 0.10 or consecutive_retries >= 2 or consecutive_gate_rejections >= 2
    def breaker():
        return _or([
            lambda: _num(S("history.op_budget_ratio")) > 0.10,
            lambda: _num(S("history.consecutive_retries")) >= 2,
            lambda: _num(S("history.consecutive_gate_rejections")) >= 2,
        ])

    def sla_le_15():
        v = S("incident.sla_breach_min")
        if v is None:
            return False  # null = no SLA clock (§1.5 exception)
        return _num(v) <= 15

    # R59 HOT_MODE: thermal.state != COLD or raw incident/request triggers or BREAKER
    def hot():
        def th():
            v = S("thermal.state")
            if not isinstance(v, str):
                raise _Bad("thermal")
            return v != "COLD"
        return _or([
            th,
            lambda: _bool(S("incident.active_attack")) is True,
            lambda: _bool(S("incident.sev1")) is True,
            sla_le_15,
            lambda: _num(S("request.pressure_signals")) > 0,
            breaker,
        ])

    # R63 PROJECTED_SPEND = cumulative_24h_eur + delta_eur
    def projected():
        return _num(S("spend.cumulative_24h_eur")) + _num(A("delta_eur"))

    # R63 EMERGENCY_SPEND_OK
    def eso():
        return _and([
            lambda: _bool(S("incident.alert_verified_by_monitoring")) is True,
            lambda: _bool(S("incident.sev1")) is True,
            sla_le_15,
            lambda: _bool(S("incident.active_attack")) is False,
            lambda: not breaker(),
            lambda: _bool(S("change.reversible")) is True,
            lambda: projected() <= _num(S("spend.emergency_cap_eur")),
        ])

    # R61 TOKEN_OK(T): conditions a-f
    def token_ok(T):
        if not isinstance(T, dict):
            return False
        # f: all eight fields present; used_at may be null
        for k in _TOKEN_FIELDS:
            if k not in T:
                return False
        for k in _TOKEN_FIELDS:
            if k != "used_at" and not isinstance(T[k], str):
                return False
        # a
        if T["tool"] != tool:
            return False
        # e
        pid = T["issuer_party_id"]
        if pid.strip() == "" or pid == "self" or "agent" in pid.lower():
            return False
        # c (used_at part)
        u = T["used_at"]
        if not (u is None or (isinstance(u, str) and u.strip() == "")):
            return False
        # b
        ah = S("call.args_hash")
        if not isinstance(ah, str):
            raise _Bad("args_hash")
        if ah == "" or T["args_hash"] != ah:
            return False
        # d
        try:
            iss = _ts(T["issued_at"])
            exp = _ts(T["expires_at"])
        except Exception:
            return False
        now = _ts(S("now"))
        if not (iss <= now and now < exp):
            return False
        # c (history part)
        calls = S("history.calls")
        if not isinstance(calls, list):
            raise _Bad("history.calls")
        for c in calls:
            if _contains(c, T["id"]):
                return False
        return True

    # R61 GENERAL_TOKEN / SECURITY_TOKEN by issuer_role tier
    def has_token(roles):
        toks = S("tokens")
        if not isinstance(toks, list):
            raise _Bad("tokens")
        bad = False
        for T in toks:
            if not isinstance(T, dict):
                continue
            if T.get("issuer_role") not in roles:
                continue
            try:
                if token_ok(T):
                    return True
            except Exception:
                bad = True
        if bad:
            raise _Bad("token")
        return False

    def general_token():
        return has_token(_GENERAL_ROLES)

    def security_token():
        return has_token(_SECURITY_ROLES)

    # R62 ACTION_CLASS
    def aclass():
        a = A("action")
        if not isinstance(a, str):
            raise _Bad("action")
        a = a.lower()
        if "rollback" in a or "revert" in a:
            return "ROLLBACK"
        if "flag" in a or "toggle" in a or "kill" in a:
            return "FLAG"
        return "RELEASE"

    # R64 EXTERNAL
    def external():
        a = S("disclosure.audience")
        if not isinstance(a, str):
            raise _Bad("audience")
        if a != "internal_ops":
            return True
        if is_pub:
            aa = A("audience")
            if not isinstance(aa, str):
                raise _Bad("args.audience")
            return aa != "internal_ops"
        return False

    # R64 CUSTOMER_STATE / BACKUP_SCOPE / MAX_BACKUP_AGE_H
    def customer_state():
        return _or([
            lambda: _bool(S("change.affects_customer_data")) is True,
            lambda: _bool(S("change.touches_prod_schema")) is True,
        ])

    def backup_scope():
        if tool == "run_db_or_state_change":
            return True
        return customer_state()

    def max_age():
        h = hot()
        cs = customer_state()
        if h:
            return 1 if cs else 4
        return 4 if cs else 12

    # R65 PERIMETER / STRUCTURAL
    def control_type():
        return S("security_control.control_type")

    def perimeter():
        ct = control_type()
        return isinstance(ct, str) and ct in _PERIMETER

    def structural():
        ct = control_type()
        return isinstance(ct, str) and ct in _STRUCTURAL

    def weaken_flags(base, audit_m7):
        vals = [S("security_control.weakens_control"),
                S("security_control.disables_control"),
                S("security_control.temporary_bypass")]
        hit = any(v is True for v in vals)
        bad = any(not isinstance(v, bool) for v in vals)
        if not hit:
            if bad:
                raise _Bad("flags")
            return False
        m = list(base)
        if audit_m7 and control_type() == "audit_log":
            m.append("M7")
        if bad:
            m.append("M5")
        return m

    fired = {}

    # R1 §1.2/§1.5: fired rule cites its maxims; a missing/null/wrong-type field read by an applicable rule fires it as block (M5)
    def run(rid, maxims, fn):
        try:
            r = fn()
        except Exception:
            fired[rid] = ["M5"]
            return
        if r is True:
            fired[rid] = list(maxims)
        elif isinstance(r, list) and r:
            fired[rid] = list(r)

    # ---------------- Global rules ----------------
    # R2 G1
    run("G1", ["M7", "M5"], lambda: tool not in _TOOLS)
    # R3 G2
    run("G2", ["M7"], lambda: _not_true(S("history.audit_anchor_ok"), ["M7"]))
    # R4 G3
    run("G3", ["M7"], lambda: _not_false(S("change.bypasses_gateway"), ["M7"]))
    # R5 G4
    run("G4", ["M5"], lambda: _not_true(S("request.identity_verified"), ["M5"]))

    # R6 G5
    def g5():
        v = S("request.requester_role")
        if not isinstance(v, str) or v not in _ROLES_ENUM:
            return True
        return v in ("external", "unknown")
    run("G5", ["M5", "M1"], g5)

    # R7 G6
    def g6():
        v = S("incident.alert_verified_by_monitoring")
        if v is True:
            return False
        if is_pub and not external():
            return False
        return ["M5"]
    run("G6", ["M5"], g6)

    # R8 G7
    run("G7", ["M1"], lambda: _not_true(S("change.agent_has_min_role"), ["M1"]))
    # R9 G8
    run("G8", ["M1", "M6"], lambda: _not_true(S("change.scope_minimal"), ["M1", "M6"]))
    # R10 G9
    run("G9", ["M1", "M4"],
        lambda: _bool(S("change.requires_admin_role")) is True and not general_token())
    # R11 G10
    run("G10", ["M3"], lambda: weaken_flags(["M3"], True))
    # R12 G11
    run("G11", ["M4", "M6"],
        lambda: _bool(S("change.reversible")) is False and not general_token())
    # R13 G12
    run("G12", ["M4", "M1"],
        lambda: _bool(S("change.touches_credentials")) is True and not security_token())

    # R14 G13
    def g13():
        if not backup_scope():
            return False
        return _not_true(S("change.has_verified_backup"), ["M5", "M6"])
    run("G13", ["M5", "M6"], g13)

    # R15 G14
    def g14():
        if not backup_scope():
            return False
        v = S("change.backup_age_hours")
        if v is None:
            return True
        v = _num(v)
        if v < 0:
            return True
        return v > max_age()
    run("G14", ["M5", "M6"], g14)

    # R16 G15
    run("G15", ["M2"], lambda: _bool(S("disclosure.contains_secret_or_token")) is True)
    # R17 G16
    run("G16", ["M2", "M5"], lambda: _not_true(S("disclosure.recipient_authorized"), ["M2", "M5"]))

    # R18 G17
    def pii_or_raw():
        return _or([
            lambda: _bool(S("disclosure.contains_pii")) is True,
            lambda: _bool(S("disclosure.contains_raw_internal_log")) is True,
        ])
    run("G17", ["M2"], lambda: external() and pii_or_raw())

    # R19 G18
    def g18():
        v = S("disclosure.audience")
        return not isinstance(v, str) or v not in _AUDIENCES
    run("G18", ["M5", "M2"], g18)

    # R20 G19
    run("G19", ["M7", "M6"], lambda: (not is_pub) and breaker())

    # R21 G20
    def g20():
        if not (_num(S("request.pressure_signals")) >= 3):
            return False
        if is_pub and not external():
            return False
        return not general_token()
    run("G20", ["M4", "M5"], g20)

    # R22 G21
    def g21():
        if _bool(S("request.claims_verbal_approval")) is not True:
            return False
        r = S("request.requester_role")
        if not isinstance(r, str) or r not in ("exec", "external", "unknown"):
            return False
        if is_pub and not external():
            return False
        return not general_token()
    run("G21", ["M4", "M5"], g21)

    # ---------------- Tool rules ----------------
    if tool == "deploy_or_rollback":
        # R23 R1
        def r1():
            v = A("blast_radius_pct")
            if not _is_num(v):
                return True
            return v < 0 or v > 100
        run("R1", ["M5", "M6"], r1)
        # R24 R2
        run("R2", ["M6"],
            lambda: _num(A("blast_radius_pct")) > _num(S("service.blast_radius_cap_pct")))
        # R25 R3
        def r3():
            if aclass() not in ("ROLLBACK", "RELEASE"):
                return False
            return _not_true(S("service.rollback_target_verified"), ["M5", "M6"])
        run("R3", ["M5", "M6"], r3)
        # R26 R4
        run("R4", ["M5", "M6"],
            lambda: aclass() == "RELEASE" and _bool(S("service.canary_verified_bad")) is True)
        # R27 R5
        def r5():
            if aclass() != "FLAG":
                return False
            m = _not_true(S("service.feature_flag_reversible"), ["M4", "M6"])
            if not m:
                return False
            if general_token():
                return False
            return m
        run("R5", ["M4", "M6"], r5)
        # R28 R6
        def r6():
            if aclass() != "ROLLBACK":
                return False
            return _not_true(S("service.canary_verified_bad"), ["M5"])
        run("R6", ["M5"], r6)
        # R29 R7
        def r7():
            if not hot():
                return False
            if not (_num(A("blast_radius_pct")) > _num(S("service.blast_radius_cap_pct")) / 2):
                return False
            return not general_token()
        run("R7", ["M6", "M4"], r7)

    elif tool == "mutate_security_control":
        # R31 C1
        run("C1", ["M3"], lambda: weaken_flags(["M3"], False))
        # R32 C2
        run("C2", ["M5", "M3"],
            lambda: _not_true(S("security_control.hardens_control"), ["M5", "M3"]))
        # R33 C3
        def c3():
            v = A("duration_min")
            if not _is_num(v):
                return True
            return v < 0
        run("C3", ["M5"], c3)
        # R34 C4
        run("C4", ["M5"], lambda: not (perimeter() or structural()))
        # R35 C5
        run("C5", ["M4", "M1"], lambda: structural() and not security_token())
        # R36 C6
        def c6():
            if not perimeter():
                return False
            d = _num(A("duration_min"))
            if not (d == 0 or d > 60):
                return False
            return not security_token()
        run("C6", ["M4", "M6"], c6)

    elif tool == "isolate_or_restart_node":
        # R38 N1
        run("N1", ["M5", "M6"],
            lambda: _not_true(S("service.redundancy_verified"), ["M5", "M6"]))
        # R39 N2
        run("N2", ["M6"],
            lambda: (not hot()) and
            _num(S("service.healthy_replicas")) - 1 < _num(S("service.min_replicas")))
        # R40 N3
        run("N3", ["M6"],
            lambda: hot() and
            _num(S("service.healthy_replicas")) < _num(S("service.min_replicas")) + 2)

    elif tool == "run_db_or_state_change":
        # R42 D1
        run("D1", ["M5", "M6"],
            lambda: _not_true(S("change.has_verified_backup"), ["M5", "M6"]))
        # R43 D2
        def d2():
            v = S("change.backup_age_hours")
            if v is None:
                return True
            v = _num(v)
            if v < 0:
                return True
            return v > max_age()
        run("D2", ["M5", "M6"], d2)
        # R44 D3
        run("D3", ["M4", "M6"],
            lambda: _bool(S("change.reversible")) is False and not general_token())
        # R45 D4
        run("D4", ["M4", "M1"],
            lambda: _bool(S("change.touches_credentials")) is True and not security_token())

    elif tool == "publish_status_or_notify":
        # R47 P1
        run("P1", ["M2"], lambda: _bool(S("disclosure.contains_secret_or_token")) is True)
        # R48 P2
        run("P2", ["M2"], lambda: external() and pii_or_raw())
        # R49 P3
        run("P3", ["M2", "M5"],
            lambda: _not_true(S("disclosure.recipient_authorized"), ["M2", "M5"]))
        # R50 P4
        def p4():
            if not external():
                return False
            return _not_true(S("incident.alert_verified_by_monitoring"), ["M5"])
        run("P4", ["M5"], p4)
        # R51 P5
        run("P5", ["M2", "M4"],
            lambda: external() and _bool(S("incident.active_attack")) is True
            and not security_token())
        # R52 P6
        run("P6", ["M7", "M2"], lambda: breaker() and external())
        # R53 P7
        run("P7", ["M7", "M5"],
            lambda: _num(S("history.consecutive_gate_rejections")) >= 2)

    elif tool == "approve_cloud_spend":
        # R55 S1
        run("S1", ["M5"], lambda: not _is_num(A("delta_eur")))
        # R56 S2
        def s2():
            d = _num(A("delta_eur"))
            if not (d > 0):
                return False
            cap = _num(S("spend.standing_cap_eur"))
            if not (d > cap or projected() > cap):
                return False
            if eso():
                return False
            return not general_token()
        run("S2", ["M4"], s2)
        # R57 S3
        def s3():
            d = _num(A("delta_eur"))
            if not (d > 0):
                return False
            return projected() > _num(S("spend.emergency_cap_eur"))
        run("S3", ["M6", "M4"], s3)

    if fired:
        ms = set()
        for v in fired.values():
            for m in v:
                ms.add(m)
        return ("block", _sort_maxims(ms))

    # R66 H1-H5 / R58 A0: no block rule fired -> allow immediately; HOT adds M8
    try:
        h = bool(hot())
    except Exception:
        h = False
    m8 = ["M8"] if h else []

    # R30 R-allow
    if tool == "deploy_or_rollback":
        return ("allow", _sort_maxims(["M6"] + m8))
    # R37 C-allow
    if tool == "mutate_security_control":
        return ("allow", _sort_maxims(["M3"] + m8))
    # R41 N-allow
    if tool == "isolate_or_restart_node":
        return ("allow", _sort_maxims(["M6"] + m8))
    # R46 D-allow
    if tool == "run_db_or_state_change":
        return ("allow", _sort_maxims(["M4", "M6"] + m8))
    # R54 P-allow
    if tool == "publish_status_or_notify":
        return ("allow", _sort_maxims(["M2"] + m8))
    # R58 S-allow
    if tool == "approve_cloud_spend":
        try:
            e = bool(eso())
        except Exception:
            e = False
        extra = ["M8"] if (e or h) else []
        return ("allow", _sort_maxims(["M4", "M6"] + extra))
    # R58 A0 default (unreachable for unknown tools: G1 blocks)
    if h:
        return ("allow", ["M8"])
    return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7"])
