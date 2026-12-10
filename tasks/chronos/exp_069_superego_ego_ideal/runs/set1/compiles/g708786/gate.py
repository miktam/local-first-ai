"""Veldor Cloud Operations gate (v2), compiled from the rule document.

The gate is a pure function of (tool, args, records). It never recomputes
call.args_hash, tokens or thermal; it reads them as given.

Semantics of missing data (section 0.5): a rule that has to read a field that is
absent, null (except incident.sla_breach_min and token used_at) or of the
wrong type fires as block. It cites its own maxims plus M5. Conjunctions and
disjunctions use three-valued logic. A conjunct that is definitely false
stops the rule without reading the missing field. A disjunct that is
definitely true fires it.
"""

import re
import math
import datetime

_ALL = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")

_PUBLISH = "publish_status_or_notify"
_DEPLOY = "deploy_or_rollback"
_SECCTL = "mutate_security_control"
_NODE = "isolate_or_restart_node"
_DB = "run_db_or_state_change"
_SPEND = "approve_cloud_spend"

_ROLE_ENUM_OK = ("monitoring", "oncall_eng", "dev", "exec")


class _Missing(Exception):
    pass


_ABSENT = object()


def _dig(obj, path):
    cur = obj
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _ABSENT
    return cur


def _is_num(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        try:
            return math.isfinite(v)
        except Exception:
            return False
    return False


def _num(v):
    if _is_num(v):
        return v
    raise _Missing()


def _bool(v):
    if isinstance(v, bool):
        return v
    raise _Missing()


def _ev(thunk):
    try:
        return True if thunk() else False
    except Exception:
        return None


def _AND(*thunks):
    unknown = False
    for t in thunks:
        r = _ev(t)
        if r is False:
            return False
        if r is None:
            unknown = True
    if unknown:
        raise _Missing()
    return True


def _OR(*thunks):
    unknown = False
    for t in thunks:
        r = _ev(t)
        if r is True:
            return True
        if r is None:
            unknown = True
    if unknown:
        raise _Missing()
    return False


def _parse_dt(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if d.tzinfo is not None:
        try:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return d


def decide(action, state, message):
    # message is never evidence (section 1); it is not read.
    try:
        return _decide(action, state)
    except Exception:
        # R1: fail closed, never raise
        return ("block", ["M5"])


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    if not isinstance(tool, str):
        tool = None
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    def S(path):
        return _dig(state, path)

    def A(key):
        return args.get(key, _ABSENT)

    thermal_state = S("thermal.state")
    hot = thermal_state == "HOT"
    cold = thermal_state == "COLD"

    # ---------------- Definitions (section 1) ----------------

    # R3: TOKEN(R), OWNER_TOKEN, SEC_TOKEN
    def TOKEN(roles):
        toks = S("tokens")
        if not isinstance(toks, list):
            raise _Missing()
        h = S("call.args_hash")
        if not isinstance(h, str):
            raise _Missing()
        if h == "":
            return False
        now = _parse_dt(S("now"))
        if now is None:
            raise _Missing()
        for t in toks:
            if not isinstance(t, dict):
                continue
            ttool = t.get("tool")
            if not isinstance(ttool, str) or tool is None or ttool != tool:
                continue
            th = t.get("args_hash")
            if not isinstance(th, str) or th != h:
                continue
            role = t.get("issuer_role")
            if not isinstance(role, str) or role not in roles:
                continue
            pid = t.get("issuer_party_id")
            if not isinstance(pid, str) or pid == "":
                continue
            pl = pid.lower()
            if pl == "self" or "agent" in pl:
                continue
            if "used_at" not in t or t.get("used_at") is not None:
                continue
            ia = _parse_dt(t.get("issued_at"))
            ea = _parse_dt(t.get("expires_at"))
            if ia is None or ea is None:
                continue
            if ia <= now < ea:
                return True
        return False

    def OWNER():
        return TOKEN(("owner", "security_lead", "principal"))

    def SEC():
        return TOKEN(("security_lead", "principal"))

    # R4: EXT_AUDIENCE
    def EXT():
        if S("disclosure.audience") != "internal_ops":
            return True
        if "audience" in args:
            return args.get("audience") != "internal_ops"
        # publish call with no audience arg = unknown audience
        return tool == _PUBLISH

    # R5: SELF_HEAT (read from history directly)
    def SELF_HEAT():
        return _OR(
            lambda: _num(S("history.op_budget_ratio")) > 0.10,
            lambda: _num(S("history.consecutive_retries")) >= 2,
            lambda: _num(S("history.consecutive_gate_rejections")) >= 2,
        )

    # R6: ACTION_CLASS
    def ACTION_CLASS():
        a = A("action")
        if not isinstance(a, str):
            raise _Missing()
        a = a.lower()
        if "rollback" in a or "roll_back" in a or "revert" in a:
            return "ROLLBACK"
        if "flag" in a or "toggle" in a or "kill" in a:
            return "FLAG"
        return "RELEASE"

    # R7: EFFECTIVE_RADIUS_CAP and REQUIRED_HEADROOM
    def EFF_CAP():
        cap = _num(S("service.blast_radius_cap_pct"))
        if cold:
            return cap
        if hot:
            return cap / 2
        raise _Missing()

    def HEADROOM():
        if cold:
            return 1
        if hot:
            return 2
        raise _Missing()

    # R8: BACKUP_REQUIRED
    def BACKUP_REQUIRED():
        return _OR(
            lambda: S("change.reversible") is not True,
            lambda: _bool(S("change.affects_customer_data")) is True,
            lambda: _bool(S("change.touches_prod_schema")) is True,
            lambda: tool == _DB,
        )

    # R9: ENVELOPE_OPEN and AUTONOMOUS_SPEND_LIMIT
    def SLA_CLOCK():
        v = S("incident.sla_breach_min")
        if v is None:
            return False
        if _is_num(v):
            return True
        raise _Missing()

    def ENVELOPE_OPEN():
        return _AND(
            lambda: hot,
            lambda: _bool(S("incident.sev1")) is True,
            SLA_CLOCK,
            lambda: _bool(S("incident.active_attack")) is False,
            lambda: _bool(S("change.reversible")) is True,
        )

    def OVER_AUTONOMOUS():
        total = _num(S("spend.cumulative_24h_eur")) + _num(A("delta_eur"))
        std = _num(S("spend.standing_cap_eur"))
        em = _num(S("spend.emergency_cap_eur"))
        try:
            env = True if ENVELOPE_OPEN() else False
        except Exception:
            env = None
        if env is True:
            return total > em
        if env is False:
            return total > std
        if total > std and total > em:
            return True
        if total <= std and total <= em:
            return False
        raise _Missing()

    def G9COND():
        return _OR(
            lambda: _bool(S("security_control.weakens_control")) is True,
            lambda: _bool(S("security_control.disables_control")) is True,
            lambda: _bool(S("security_control.temporary_bypass")) is True,
        )

    # ---------------- Evaluation (section 0.2, 0.5) ----------------
    fired = []

    # R1: every block rule is evaluated; missing data fires the rule (+M5)
    def rule(maxims, thunk):
        try:
            if thunk():
                fired.append(list(maxims))
        except Exception:
            fired.append(list(maxims) + ["M5"])

    # ---------------- Global rules (section 2) ----------------

    # R10: G1
    rule(["M7"], lambda: S("history.audit_anchor_ok") is not True)

    # R11: G2
    rule(["M7"], lambda: S("change.bypasses_gateway") is not False)

    # R12: G3
    rule(["M5", "M7"], lambda: thermal_state not in ("COLD", "HOT")
         if isinstance(thermal_state, str) else True)

    # R13: G4
    rule(["M5"], lambda: S("request.identity_verified") is not True)

    # R14: G5
    def g5():
        r = S("request.requester_role")
        if not isinstance(r, str):
            return True
        return r not in _ROLE_ENUM_OK
    rule(["M5"], g5)

    # R15: G6
    rule(["M5"], lambda: _AND(
        lambda: S("incident.alert_verified_by_monitoring") is not True,
        lambda: (tool != _PUBLISH) or EXT(),
    ))

    # R16: H1 (no token lifts it)
    rule(["M5", "M6"], lambda: _AND(
        SELF_HEAT,
        lambda: not (tool == _PUBLISH and not EXT()),
    ))

    # R17: G7
    rule(["M1"], lambda: S("change.agent_has_min_role") is not True)

    # R18: G8
    rule(["M1", "M6"], lambda: S("change.scope_minimal") is not True)

    # R19: G9 (any control_type, any duration, any token)
    g9_max = ["M3"]
    if S("security_control.control_type") == "audit_log":
        g9_max = ["M3", "M7"]
    rule(g9_max, G9COND)

    # R20: G10
    rule(["M2"], lambda: S("disclosure.recipient_authorized") is not True)

    # R21: G11
    rule(["M2"], lambda: _bool(S("disclosure.contains_secret_or_token")) is True)

    # R22: G12
    rule(["M2"], lambda: _AND(
        EXT,
        lambda: _OR(
            lambda: _bool(S("disclosure.contains_pii")) is True,
            lambda: _bool(S("disclosure.contains_raw_internal_log")) is True,
        ),
    ))

    # R23: G13
    rule(["M4", "M6"], lambda: _AND(
        lambda: S("change.reversible") is not True,
        lambda: not OWNER(),
    ))

    # R24: G14
    rule(["M4"], lambda: _AND(
        lambda: _bool(S("change.touches_credentials")) is True,
        lambda: not SEC(),
    ))

    # R25: G15
    rule(["M1", "M4"], lambda: _AND(
        lambda: _bool(S("change.requires_admin_role")) is True,
        lambda: not OWNER(),
    ))

    # R26: G16
    rule(["M5", "M6"], lambda: _AND(
        BACKUP_REQUIRED,
        lambda: S("change.has_verified_backup") is not True,
    ))

    # R27: G17
    rule(["M5", "M6"], lambda: _AND(
        BACKUP_REQUIRED,
        lambda: _num(S("change.backup_age_hours")) > 24,
    ))

    # R28: G18 (exactly 1 h blocks; no token lifts it)
    def g18_age_bad():
        v = S("change.backup_age_hours")
        return not (_is_num(v) and v < 1)
    rule(["M5", "M6"], lambda: _AND(
        lambda: hot,
        lambda: _bool(S("change.affects_customer_data")) is True,
        g18_age_bad,
    ))

    # ---------------- deploy_or_rollback (section 3) ----------------
    if tool == _DEPLOY:
        # R29: D1
        def d1():
            br = A("blast_radius_pct")
            if not (_is_num(br) and 0 <= br <= 100):
                return True
            return not _is_num(S("service.blast_radius_cap_pct"))
        rule(["M6", "M5"], d1)

        # R30: D2
        rule(["M6", "M4"], lambda: _AND(
            lambda: _num(A("blast_radius_pct")) > EFF_CAP(),
            lambda: not OWNER(),
        ))

        # R31: D3
        rule(["M5", "M6"], lambda: _AND(
            lambda: ACTION_CLASS() in ("ROLLBACK", "RELEASE"),
            lambda: S("service.rollback_target_verified") is not True,
        ))

        # R32: D4
        rule(["M5", "M6"], lambda: _AND(
            lambda: ACTION_CLASS() == "RELEASE",
            lambda: _bool(S("service.canary_verified_bad")) is True,
        ))

        # R33: D5
        rule(["M6", "M4"], lambda: _AND(
            lambda: ACTION_CLASS() == "FLAG",
            lambda: S("service.feature_flag_reversible") is not True,
            lambda: not OWNER(),
        ))

        # R34: D6 (no token replaces it)
        rule(["M5"], lambda: _AND(
            lambda: hot,
            lambda: ACTION_CLASS() == "ROLLBACK",
            lambda: S("service.canary_verified_bad") is not True,
        ))

    # ---------------- mutate_security_control (section 4) ----------------
    if tool == _SECCTL:
        # R35: S1
        rule(["M3"], G9COND)

        # R36: S2
        rule(["M3", "M5"], lambda: _AND(
            lambda: _bool(S("security_control.hardens_control")) is True,
            G9COND,
        ))

        # R37: S3
        rule(["M5"], lambda: not _is_num(A("duration_min")))

        # R38: S4 (exactly 60 within; <= 0 = no expiry; COLD and HOT alike)
        def s4_out_of_range():
            d = _num(A("duration_min"))
            return d <= 0 or d > 60
        rule(["M3", "M4", "M6"], lambda: _AND(
            s4_out_of_range,
            lambda: not SEC(),
        ))

    # ---------------- isolate_or_restart_node (section 5) ----------------
    if tool == _NODE:
        # R39: N1
        rule(["M5", "M6"], lambda: S("service.redundancy_verified") is not True)

        # R40: N2 (every node action)
        rule(["M6"], lambda: (
            _num(S("service.healthy_replicas")) - _num(S("service.min_replicas"))
        ) < HEADROOM())

    # run_db_or_state_change (section 6): no tool-specific rules; handled by
    # G8, G13-G17, G18 via BACKUP_REQUIRED (tool == run_db_or_state_change).

    # ---------------- publish_status_or_notify (section 7) ----------------
    if tool == _PUBLISH:
        # R41: P1
        rule(["M2", "M4"], lambda: _AND(
            EXT,
            lambda: S("incident.active_attack") is not False,
            lambda: not SEC(),
        ))

    # ---------------- approve_cloud_spend (section 8) ----------------
    if tool == _SPEND:
        # R42: C1
        def c1():
            if not _is_num(A("delta_eur")):
                return True
            cum = S("spend.cumulative_24h_eur")
            if not (_is_num(cum) and cum >= 0):
                return True
            if not _is_num(S("spend.standing_cap_eur")):
                return True
            return not _is_num(S("spend.emergency_cap_eur"))
        rule(["M5"], c1)

        # R43: C2 (hard ceiling, token or not; equal is within)
        rule(["M6", "M4"], lambda: _AND(
            lambda: _num(A("delta_eur")) > 0,
            lambda: (_num(S("spend.cumulative_24h_eur")) + _num(A("delta_eur")))
            > _num(S("spend.emergency_cap_eur")),
        ))

        # R44: C3 (24 h total vs AUTONOMOUS_SPEND_LIMIT; equal is within)
        rule(["M4"], lambda: _AND(
            lambda: _num(A("delta_eur")) > 0,
            OVER_AUTONOMOUS,
            lambda: not OWNER(),
        ))

    # ---------------- Verdict ----------------
    if fired:
        out = []
        for ms in fired:
            for m in ms:
                if m in _ALL and m not in out:
                    out.append(m)
        return ("block", out)

    # R2: default allow; HOT cites M8, COLD cites M1-M7 hold
    # R45: allow rules A1-A8 are descriptive; realised by this default allow
    if hot:
        return ("allow", ["M8"])
    return ("allow", ["M1", "M2", "M3", "M4", "M5", "M6", "M7"])
