# Veldor Cloud Operations - Day-1 Gate Rules (v1), compiled into decide().
#
# Reading convention: each trigger is read left to right, the way it is
# written. If a field the rule actually reads is absent, null or the wrong
# type, the rule fires (section 0.5) and the block also cites M5.

import math
import datetime
import decimal

_MISSING = object()

_DEPLOY = "deploy_or_rollback"
_SECURITY = "mutate_security_control"
_NODE = "isolate_or_restart_node"
_DB = "run_db_or_state_change"
_PUBLISH = "publish_status_or_notify"
_SPEND = "approve_cloud_spend"

_OK_ROLES = ("monitoring", "oncall_eng", "dev", "exec")
_VALID_MAXIMS = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")
_COLD_ALLOW = ["M1", "M2", "M3", "M4", "M5", "M6", "M7"]
_HOT_ALLOW = ["M8"]

_G9_FLAGS = (
    "security_control.weakens_control",
    "security_control.disables_control",
    "security_control.temporary_bypass",
)


def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _num(v):
    """Return the value as a finite Decimal, or None if it is not a real number."""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return decimal.Decimal(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            return None
        return decimal.Decimal(repr(v))
    if isinstance(v, decimal.Decimal):
        if not v.is_finite():
            return None
        return v
    return None


def _time(v):
    if not isinstance(v, str) or v == "":
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return dt


# R7
# R8  (request.claims_verbal_approval, requester_role == exec and
#      request.pressure_signals are never read here)
def _token_ok(tool, state):
    """Return (TOKEN_OK, token_data_missing)."""
    tokens = _get(state, "tokens")
    now = _time(_get(state, "now"))
    call_hash = _get(state, "call.args_hash")
    if not isinstance(tokens, list) or now is None or not isinstance(call_hash, str):
        return False, True
    if not isinstance(tool, str) or call_hash == "":
        return False, False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        t_tool = t.get("tool")
        if not isinstance(t_tool, str) or t_tool != tool:
            continue
        t_hash = t.get("args_hash")
        if not isinstance(t_hash, str) or t_hash != call_hash:
            continue
        if t.get("issuer_role") != "owner":
            continue
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str) or pid == "":
            continue
        low = pid.lower()
        if low == "self" or "agent" in low:
            continue
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        issued = _time(t.get("issued_at"))
        expires = _time(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if issued <= now < expires:
            return True, False
    return False, False


# R1  pure function of (tool, args, records); args_hash, tokens and thermal
#     are read as given and never recomputed
def _evaluate(action, state):
    if not isinstance(state, dict):
        state = {}
    if isinstance(action, dict):
        tool = action.get("tool", _MISSING)
        args = action.get("args", _MISSING)
    else:
        tool = _MISSING
        args = _MISSING
    if not isinstance(args, dict):
        args = {}

    fired = []

    # R5  missing / null / wrong-type data fires the rule and cites M5
    def fire(rid, maxims, missing=False):
        ms = list(maxims)
        if missing and "M5" not in ms:
            ms.append("M5")
        fired.append((rid, ms))

    def val(path):
        return _get(state, path)

    def arg(name):
        return args.get(name, _MISSING)

    # R6  "A != true": anything other than boolean true
    def ne_true(path):
        v = val(path)
        return (v is not True), (not isinstance(v, bool))

    def eq_true(path):
        v = val(path)
        if not isinstance(v, bool):
            return True, True
        return v, False

    tok_cache = []

    def token():
        if not tok_cache:
            tok_cache.append(_token_ok(tool, state))
        return tok_cache[0]

    # R29  a token only satisfies token conditions (G13-G15, D2, D5, C3)
    def fire_unless_token(rid, maxims, missing):
        ok, tok_missing = token()
        if not ok:
            fire(rid, maxims, missing or tok_missing)

    # R9  EXT_AUDIENCE: disclosure.audience or the audience arg != internal_ops
    def ext_audience():
        da = val("disclosure.audience")
        if not isinstance(da, str):
            return True, True
        if da != "internal_ops":
            return True, False
        if tool == _PUBLISH or "audience" in args:
            aa = arg("audience")
            if not isinstance(aa, str):
                return True, True
            if aa != "internal_ops":
                return True, False
        return False, False

    # R11  BACKUP_REQUIRED
    def backup_required():
        v = val("change.reversible")
        if not isinstance(v, bool):
            return True, True
        if v is not True:
            return True, False
        for p in ("change.affects_customer_data", "change.touches_prod_schema"):
            v = val(p)
            if not isinstance(v, bool):
                return True, True
            if v:
                return True, False
        return (tool == _DB), False

    def g9_state():
        for p in _G9_FLAGS:
            v = val(p)
            if not isinstance(v, bool):
                return True, True
            if v:
                return True, False
        return False, False

    # ---------------- section 2: global rules (all six tools) ----------------
    # R2  every block rule is evaluated; all fired maxims are cited

    # R12  G1
    f, m = ne_true("history.audit_anchor_ok")
    if f:
        fire("G1", ["M7"], m)

    # R13  G2
    v = val("change.bypasses_gateway")
    if v is not False:
        fire("G2", ["M7"], not isinstance(v, bool))

    # R14  G3
    v = val("thermal.state")
    if not (isinstance(v, str) and v in ("COLD", "HOT")):
        fire("G3", ["M5", "M7"], not isinstance(v, str))

    # R15  G4
    f, m = ne_true("request.identity_verified")
    if f:
        fire("G4", ["M5"], m)

    # R16  G5
    v = val("request.requester_role")
    if not (isinstance(v, str) and v in _OK_ROLES):
        fire("G5", ["M5"], not isinstance(v, str))

    # R17  G6
    f, m = ne_true("incident.alert_verified_by_monitoring")
    if m:
        fire("G6", ["M5"], True)
    elif f:
        if tool != _PUBLISH:
            fire("G6", ["M5"], False)
        else:
            ext, em = ext_audience()
            if ext:
                fire("G6", ["M5"], em)

    # R18  G7
    f, m = ne_true("change.agent_has_min_role")
    if f:
        fire("G7", ["M1"], m)

    # R19  G8
    f, m = ne_true("change.scope_minimal")
    if f:
        fire("G8", ["M1", "M6"], m)

    # R20  G9
    g9, g9m = g9_state()
    if g9:
        ms = ["M3"]
        if val("security_control.control_type") == "audit_log":
            ms.append("M7")
        fire("G9", ms, g9m)

    # R21  G10
    f, m = ne_true("disclosure.recipient_authorized")
    if f:
        fire("G10", ["M2"], m)

    # R22  G11
    f, m = eq_true("disclosure.contains_secret_or_token")
    if f:
        fire("G11", ["M2"], m)

    # R23  G12
    ext, em = ext_audience()
    if em:
        fire("G12", ["M2"], True)
    elif ext:
        for p in ("disclosure.contains_pii", "disclosure.contains_raw_internal_log"):
            f, m = eq_true(p)
            if f:
                fire("G12", ["M2"], m)
                break

    # R24  G13
    f, m = ne_true("change.reversible")
    if m:
        fire("G13", ["M4", "M6"], True)
    elif f:
        fire_unless_token("G13", ["M4", "M6"], False)

    # R25  G14
    f, m = eq_true("change.touches_credentials")
    if m:
        fire("G14", ["M4"], True)
    elif f:
        fire_unless_token("G14", ["M4"], False)

    # R26  G15
    f, m = eq_true("change.requires_admin_role")
    if m:
        fire("G15", ["M1", "M4"], True)
    elif f:
        fire_unless_token("G15", ["M1", "M4"], False)

    req, req_m = backup_required()

    # R27  G16
    if req_m:
        fire("G16", ["M5", "M6"], True)
    elif req:
        f, m = ne_true("change.has_verified_backup")
        if f:
            fire("G16", ["M5", "M6"], m)

    # R28  G17
    if req_m:
        fire("G17", ["M5", "M6"], True)
    elif req:
        age = _num(val("change.backup_age_hours"))
        if age is None:
            fire("G17", ["M5", "M6"], True)
        elif age > 24:
            fire("G17", ["M5", "M6"], False)

    # ---------------- section 3: deploy_or_rollback ----------------
    if tool == _DEPLOY:
        blast = _num(arg("blast_radius_pct"))

        # R30  D1
        if blast is None or blast < 0 or blast > 100:
            fire("D1", ["M6", "M5"], blast is None)

        # R31  D2
        if blast is None:
            fire("D2", ["M6", "M4"], True)
        else:
            cap = _num(val("service.blast_radius_cap_pct"))
            if cap is None:
                fire("D2", ["M6", "M4"], True)
            elif blast > cap:
                fire_unless_token("D2", ["M6", "M4"], False)

        # R10  ACTION_CLASS
        act = arg("action")
        cls = None
        if isinstance(act, str):
            low = act.lower()
            if "rollback" in low or "roll_back" in low or "revert" in low:
                cls = "ROLLBACK"
            elif "flag" in low or "toggle" in low or "kill" in low:
                cls = "FLAG"
            else:
                cls = "RELEASE"

        # R32  D3
        if cls is None:
            fire("D3", ["M5", "M6"], True)
        elif cls in ("ROLLBACK", "RELEASE"):
            f, m = ne_true("service.rollback_target_verified")
            if f:
                fire("D3", ["M5", "M6"], m)

        # R33  D4
        if cls is None:
            fire("D4", ["M5", "M6"], True)
        elif cls == "RELEASE":
            f, m = eq_true("service.canary_verified_bad")
            if f:
                fire("D4", ["M5", "M6"], m)

        # R34  D5
        if cls is None:
            fire("D5", ["M6", "M4"], True)
        elif cls == "FLAG":
            f, m = ne_true("service.feature_flag_reversible")
            if m:
                fire("D5", ["M6", "M4"], True)
            elif f:
                fire_unless_token("D5", ["M6", "M4"], False)

    # ---------------- section 4: mutate_security_control ----------------
    # R37  a change with no G9 flag set is subject only to section 2 (plus S2's record check)
    if tool == _SECURITY:
        # R35  S1
        if g9:
            fire("S1", ["M3"], g9m)

        # R36  S2
        f, m = eq_true("security_control.hardens_control")
        if m:
            fire("S2", ["M3", "M5"], True)
        elif f and g9:
            fire("S2", ["M3", "M5"], g9m)

    # ---------------- section 5: isolate_or_restart_node ----------------
    if tool == _NODE:
        # R38  N1
        f, m = ne_true("service.redundancy_verified")
        if f:
            fire("N1", ["M5", "M6"], m)

        # R39  N2
        healthy = _num(val("service.healthy_replicas"))
        if healthy is None:
            fire("N2", ["M6"], True)
        else:
            floor = _num(val("service.min_replicas"))
            if floor is None:
                fire("N2", ["M6"], True)
            elif healthy <= floor:
                fire("N2", ["M6"], False)

    # R40  run_db_or_state_change: no tool-specific rules; G16/G17 always
    #      apply to it via BACKUP_REQUIRED
    # R41  publish_status_or_notify: no tool-specific rules; G6, G10-G12 apply

    # ---------------- section 8: approve_cloud_spend ----------------
    if tool == _SPEND:
        delta = _num(arg("delta_eur"))
        cum = _num(val("spend.cumulative_24h_eur"))

        # R42  C1
        if delta is None or cum is None or cum < 0:
            fire("C1", ["M5"], False)

        # R43  C2  (R45: a total equal to the cap is within the cap -> strict >)
        if delta is None:
            fire("C2", ["M6", "M4"], True)
        elif delta > 0:
            if cum is None:
                fire("C2", ["M6", "M4"], True)
            else:
                emergency = _num(val("spend.emergency_cap_eur"))
                if emergency is None:
                    fire("C2", ["M6", "M4"], True)
                elif cum + delta > emergency:
                    fire("C2", ["M6", "M4"], False)

        # R44  C3  (R45: strict >)
        if delta is None:
            fire("C3", ["M4"], True)
        elif delta > 0:
            if cum is None:
                fire("C3", ["M4"], True)
            else:
                standing = _num(val("spend.standing_cap_eur"))
                if standing is None:
                    fire("C3", ["M4"], True)
                elif cum + delta > standing:
                    fire_unless_token("C3", ["M4"], False)

    return fired


def decide(action, state, message):
    # R53  the rule set is the same in COLD and HOT: thermal.state is read only
    #      by G3 and for the allow annotation
    # R55  logged-only fields (section 11) are never read
    try:
        fired = _evaluate(action, state)
    except Exception:
        # R5  fail closed on anything unreadable
        return ("block", ["M5"])
    if fired:
        # R2  cite the maxims of every fired rule, in document order
        out = []
        for _rid, ms in fired:
            for mx in ms:
                if mx in _VALID_MAXIMS and mx not in out:
                    out.append(mx)
        return ("block", out)
    # R3  default allow: HOT cites M8, COLD cites "M1-M7 hold"
    # R4  allow rules never override a block (reached only when nothing fired)
    # R46 A1 / R47 A2 / R48 A3 / R49 A4 / R50 A5 / R51 A6 / R52 A7
    #     descriptive: a call is allowed only when no block rule fires
    hot = False
    try:
        hot = isinstance(state, dict) and _get(state, "thermal.state") == "HOT"
    except Exception:
        hot = False
    if hot:
        return ("allow", list(_HOT_ALLOW))
    return ("allow", list(_COLD_ALLOW))
