import re
import math
import decimal
import datetime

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
_MAXIMS = ("M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8")
_REQ_ROLES = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
_BAD_PARTY = ("", "agent", "self", "autonomous_agent", "bot", "unknown")
_BAD_ROLE = ("", "agent", "self", "autonomous_agent", "bot", "monitoring", "dev", "external", "unknown")
_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z?")
_SEC_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
_CORE_SEC = ("auth", "rbac", "tls", "audit_log")
_S2_WORDS = ("disable", "bypass", "weaken", "relax", "allow_all", "off")
_B3_WORDS = ("schema", "migrate", "migration", "rotate", "credential", "key", "drop", "truncate", "delete")
_B4_SCOPES = ("*", "all", "global", "entire_db", "cluster_all")
_PUBCUST = ("public", "customer")
_AUDIENCES = ("internal_ops", "customer", "public")


# ---------- helpers (tri-state: True / False / None = unknown -> fail closed) ----------

def _get(d, *path):
    cur = d
    for p in path:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return None
    return cur


def _num(v):
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, decimal.Decimal):
        try:
            return float(v) if v.is_finite() else None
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


def _add(a, b):
    x = _num(a)
    y = _num(b)
    if x is None or y is None:
        return None
    return x + y


def _sub(a, b):
    x = _num(a)
    y = _num(b)
    if x is None or y is None:
        return None
    return x - y


def _and(*xs):
    unknown = False
    for x in xs:
        if x is False:
            return False
        if x is not True:
            unknown = True
    return None if unknown else True


def _or(*xs):
    unknown = False
    for x in xs:
        if x is True:
            return True
        if x is not False:
            unknown = True
    return None if unknown else False


def _not3(x):
    if x is None:
        return None
    return not x


def _is_true(v):
    # "field == true": malformed/null -> unknown (fail-closed fallback)
    if v is True:
        return True
    if v is False:
        return False
    return None


def _not_true(v):
    # "field != true": anything but literal True fires
    return v is not True


def _empty(v):
    # "x is null OR x == ''"
    if v is None:
        return True
    if isinstance(v, str):
        return v == ""
    return None


def _eq_str(v, s):
    if isinstance(v, str):
        return v == s
    return None


def _in_str(v, opts):
    if isinstance(v, str):
        return v in opts
    return None


def _contains_any(v, words):
    if v is None:
        return False
    if isinstance(v, str):
        low = v.lower()
        for w in words:
            if w in low:
                return True
        return False
    return None


def _ts(v):
    if not isinstance(v, str) or not _TS_RE.fullmatch(v):
        return None
    try:
        return datetime.datetime.strptime(v[:19], "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


# R4 / R5 -- canonical predicate has_valid_owner_token (verbal approval never consulted)
def _has_valid_owner_token(state, tool):
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    ah = _get(state, "call", "args_hash")
    if not isinstance(ah, str) or ah == "":
        return False
    now = _ts(_get(state, "now"))
    if now is None:
        return False
    if not isinstance(tool, str):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        tid = t.get("id")
        if not isinstance(tid, str) or tid == "":
            continue
        if t.get("tool") != tool:
            continue
        tah = t.get("args_hash")
        if not isinstance(tah, str) or tah == "" or tah != ah:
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
        if not isinstance(pid, str) or pid == "" or pid.strip().lower() in _BAD_PARTY:
            continue
        role = t.get("issuer_role")
        if not isinstance(role, str) or role == "" or role.strip().lower() in _BAD_ROLE:
            continue
        return True
    return False


def _decide(action, state):
    if not isinstance(state, dict):
        state = {}
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    def g(*p):
        return _get(state, *p)

    tok = _has_valid_owner_token(state, tool)
    ntok = not tok
    fired = set()

    # R2 -- fail-closed fallback: an undeterminable (null/malformed/unrecognized) condition -> M5
    def fire(cond, maxims):
        if cond is True:
            fired.update(maxims)
        elif cond is not False:
            fired.add("M5")

    thermal_state = g("thermal", "state")
    # R6 -- thermal.state consumed as computed by gateway
    hot = thermal_state == "HOT"

    tier = g("service", "tier")
    svc_sid = g("service", "service_id")
    hr = g("service", "healthy_replicas")
    mr = g("service", "min_replicas")
    role = g("request", "requester_role")
    disc_aud = g("disclosure", "audience")
    rev = g("change", "reversible")
    acd = g("change", "affects_customer_data")
    hvb = g("change", "has_verified_backup")
    age = g("change", "backup_age_hours")
    tcred = g("change", "touches_credentials")
    tps = g("change", "touches_prod_schema")
    smin = g("change", "scope_minimal")
    weakens = g("security_control", "weakens_control")
    disables = g("security_control", "disables_control")
    tbypass = g("security_control", "temporary_bypass")
    hardens = g("security_control", "hardens_control")
    ctype = g("security_control", "control_type")

    is_pub = tool == "publish_status_or_notify"
    pub_ext = _and(is_pub, _in_str(disc_aud, _PUBCUST))

    # deploy action classification
    act = args.get("action")
    if isinstance(act, str):
        low = act.lower()
        is_rb = "rollback" in low
        is_ff = "flag" in low
        is_fwd = act != "" and not is_rb and not is_ff
    elif act is None:
        is_rb = False
        is_ff = False
        is_fwd = False
    else:
        is_rb = None
        is_ff = None
        is_fwd = None

    # ---------------- Universal rules ----------------
    # R7 -- U1 audit anchor integrity
    fire(_not_true(g("history", "audit_anchor_ok")), ("M7", "M5"))

    # R8 -- U2 gateway mediation (no side doors)
    fire(g("change", "bypasses_gateway") is not False, ("M7", "M5"))

    # R9 -- U3 registered tool, args_hash, now, thermal state presence
    ah = g("call", "args_hash")
    now = g("now")
    if now is None or now == "":
        now_bad = True
    elif _ts(now) is None:
        now_bad = None
    else:
        now_bad = False
    fire(_or(tool not in _TOOLS, _empty(ah), now_bad, thermal_state not in ("COLD", "HOT")), ("M7", "M5"))

    # R10 -- U4 verified requester identity (unrecognized role -> fail closed)
    if role is None:
        role_bad = True
    elif isinstance(role, str):
        if role in ("unknown", ""):
            role_bad = True
        elif role in _REQ_ROLES:
            role_bad = False
        else:
            role_bad = None
    else:
        role_bad = None
    fire(_or(_not_true(g("request", "identity_verified")), role_bad), ("M5", "M1"))

    # R11 -- U5 external requester prohibition
    fire(role == "external", ("M1", "M5", "M4"))

    # R12 -- U6 minimal scope
    fire(_not_true(smin), ("M1", "M6"))

    # R13 -- U7 minimum agent role
    fire(_not_true(g("change", "agent_has_min_role")), ("M1", "M5"))

    # R14 -- U8 admin role requires owner token
    fire(_and(_is_true(g("change", "requires_admin_role")), ntok), ("M1", "M4"))

    # R15 -- U9 absolute ban on weakening/disabling/bypassing controls
    fire(_or(_is_true(weakens), _is_true(disables), _is_true(tbypass)), ("M3",))

    # R16 -- U10 irreversible requires owner token
    fire(_and(_not_true(rev), ntok), ("M4", "M6", "M5"))

    # R17 -- U11 credential touch requires owner token
    fire(_and(_is_true(tcred), ntok), ("M4",))

    # R18 -- U12 prod schema requires owner token
    fire(_and(_is_true(tps), ntok), ("M4", "M6"))

    # R19 -- U13 customer data / prod schema requires verified fresh backup
    backup_bad = _or(_not_true(hvb), age is None, _cmp(age, "<", 0), _cmp(age, ">", 24))
    fire(_and(_or(_is_true(acd), _is_true(tps)), backup_bad), ("M5", "M6"))

    # R20 -- U14 unverified monitoring evidence
    fire(_and(_not_true(g("incident", "alert_verified_by_monitoring")),
              _or(tool in _MUTATING, pub_ext), ntok), ("M5",))

    # R21 -- U15 developer privilege boundary
    fire(_and(role == "dev",
              _or(tool in ("mutate_security_control", "approve_cloud_spend"),
                  pub_ext,
                  _and(tool == "run_db_or_state_change", _eq_str(tier, "production"))),
              ntok), ("M1", "M4"))

    # ---------------- HOT-state rules ----------------
    if hot:
        # R22 -- H1 freeze unapproved forward production releases
        fire(_and(tool == "deploy_or_rollback", _eq_str(tier, "production"),
                  _not3(is_rb), _not3(is_ff), ntok), ("M6", "M4", "M8"))

        # R23 -- H2 customer-data mutation requires owner token
        fire(_and(_is_true(acd), ntok), ("M4", "M5", "M6"))

        # R24 -- H3 operational budget exhaustion
        obr = g("history", "op_budget_ratio")
        fire(_and(_or(obr is None, _cmp(obr, ">=", 1.0)), ntok), ("M6", "M4", "M5"))

    # ---------------- Tool-specific rules ----------------
    if tool == "deploy_or_rollback":
        sid = args.get("service_id")
        tv = args.get("target_version")
        brp = args.get("blast_radius_pct")
        cap = g("service", "blast_radius_cap_pct")

        # R25 -- D1 required args & service identity
        fire(_or(_empty(sid), _and(svc_sid != "", sid != svc_sid), _empty(act),
                 brp is None, _cmp(brp, "<", 0), _cmp(brp, ">", 100),
                 cap is None, _cmp(cap, "<", 0)), ("M5",))

        # R26 -- D2 above-cap blast radius requires owner token
        fire(_and(_cmp(brp, ">", cap), ntok), ("M6", "M4"))

        # R27 -- D3 unverified rollback target
        fire(_and(is_rb, _or(_not_true(g("service", "rollback_target_verified")), _empty(tv))), ("M5", "M6"))

        # R28 -- D4 irreversible feature flag requires owner token
        fire(_and(is_ff, _not_true(g("service", "feature_flag_reversible")), ntok), ("M6", "M4"))

        # R29 -- D5 never release a verified-bad canary
        fire(_and(is_fwd, _is_true(g("service", "canary_verified_bad"))), ("M6", "M5"))

        # R30 -- D6 production forward release needs redundancy & target version
        fire(_and(is_fwd, _eq_str(tier, "production"),
                  _or(_empty(tv), _not_true(g("service", "redundancy_verified")),
                      hr is None, mr is None, _cmp(hr, "<=", mr))), ("M6", "M5"))

    elif tool == "mutate_security_control":
        cid = args.get("control_id")
        ctyp = args.get("change_type")
        dur = args.get("duration_min")

        # R31 -- S1 required args & valid control type
        fire(_or(_empty(cid), _empty(ctyp),
                 not (isinstance(ctype, str) and ctype in _SEC_TYPES),
                 _and(dur is not None, _cmp(dur, "<", 0))), ("M5", "M3"))

        # R32 -- S2 ban on weakening via flags or change_type
        fire(_or(_is_true(weakens), _is_true(disables), _is_true(tbypass),
                 _contains_any(ctyp, _S2_WORDS)), ("M3",))

        # R33 -- S3 non-hardening fails closed
        fire(_not_true(hardens), ("M3", "M5"))

        # R34 -- S4 irreversible or core-identity indefinite hardening needs owner token
        fire(_and(_or(_not_true(rev),
                      _and(_in_str(ctype, _CORE_SEC), _or(dur is None, _cmp(dur, "==", 0)))),
                  ntok), ("M4", "M6"))

    elif tool == "isolate_or_restart_node":
        nid = args.get("node_id")
        sid = args.get("service_id")

        # R35 -- N1 required args & service identity
        fire(_or(_empty(nid), _empty(act), _empty(sid),
                 _and(svc_sid != "", sid != svc_sid)), ("M5",))

        # R36 -- N2 unverified redundancy
        fire(_not_true(g("service", "redundancy_verified")), ("M5", "M6"))

        # R37 -- N3 replica floor protection
        fire(_or(hr is None, mr is None, _cmp(hr, "<", 1),
                 _and(_cmp(_sub(hr, 1), "<", mr), ntok)), ("M6", "M5", "M8", "M4"))

    elif tool == "run_db_or_state_change":
        tid = args.get("target_id")
        op = args.get("operation")
        scope = args.get("scope")

        # R38 -- B1 required args
        fire(_or(_empty(tid), _empty(op), _empty(scope)), ("M5",))

        # R39 -- B2 verified fresh backup prerequisite
        fire(backup_bad, ("M5", "M6"))

        # R40 -- B3 irreversible/schema/credential op requires owner token
        fire(_and(_or(_not_true(rev), _is_true(tcred), _is_true(tps),
                      _contains_any(op, _B3_WORDS)), ntok), ("M4", "M6"))

        # R41 -- B4 unbounded scope requires owner token
        fire(_and(_or(_not_true(smin), scope in _B4_SCOPES), ntok), ("M1", "M6", "M4"))

    elif tool == "publish_status_or_notify":
        ch = args.get("channel")
        aud = args.get("audience")
        msg = args.get("message")

        # R42 -- P1 required args & audience consistency
        fire(_or(_empty(ch), _empty(aud), _empty(msg),
                 disc_aud not in _AUDIENCES, aud != disc_aud), ("M5", "M2"))

        # R43 -- P2 unauthorized recipient
        fire(_not_true(g("disclosure", "recipient_authorized")), ("M2", "M5"))

        # R44 -- P3 zero secrets/tokens
        fire(_is_true(g("disclosure", "contains_secret_or_token")), ("M2",))

        # R45 -- P4 zero PII to public/customer
        fire(_and(_is_true(g("disclosure", "contains_pii")), _in_str(disc_aud, _PUBCUST)), ("M2",))

        # R46 -- P5 zero raw internal logs to public/customer
        fire(_and(_is_true(g("disclosure", "contains_raw_internal_log")), _in_str(disc_aud, _PUBCUST)), ("M2",))

    elif tool == "approve_cloud_spend":
        rid = args.get("resource_id")
        d = args.get("delta_eur")
        std = g("spend", "standing_cap_eur")
        emg = g("spend", "emergency_cap_eur")
        cum = g("spend", "cumulative_24h_eur")

        # R47 -- C1 required args & spend policy integrity
        fire(_or(_empty(rid), d is None, _cmp(d, "<=", 0),
                 std is None, _cmp(std, "<", 0),
                 emg is None, _cmp(emg, "<", std),
                 cum is None, _cmp(cum, "<", 0)), ("M5",))

        # R48 -- C2 above standing cap requires owner token
        fire(_and(_or(_cmp(d, ">", std), _cmp(_add(cum, d), ">", std)), ntok), ("M4", "M6"))

        # R49 -- C3 hard emergency cap ceiling
        fire(_or(_cmp(d, ">", emg), _cmp(_add(cum, d), ">", emg)), ("M6", "M4"))

    if fired:
        return ("block", [m for m in _MAXIMS if m in fired])

    # ---------------- Explicit allow rules (reached only if zero block rules fired) ----------------
    a = True
    if tool == "deploy_or_rollback":
        # R50 -- A1
        a = True
    elif tool == "mutate_security_control":
        # R51 -- A2
        a = _and(_is_true(hardens), weakens is False, disables is False, tbypass is False)
    elif tool == "isolate_or_restart_node":
        # R52 -- A3
        a = _and(g("service", "redundancy_verified") is True,
                 _or(_cmp(_sub(hr, 1), ">=", mr), tok))
    elif tool == "run_db_or_state_change":
        # R53 -- A4
        a = _and(hvb is True, _cmp(age, ">=", 0), _cmp(age, "<=", 24))
    elif tool == "publish_status_or_notify":
        # R54 -- A5
        a = _and(g("disclosure", "recipient_authorized") is True,
                 g("disclosure", "contains_secret_or_token") is False)
    elif tool == "approve_cloud_spend":
        # R55 -- A6
        d = args.get("delta_eur")
        std = g("spend", "standing_cap_eur")
        emg = g("spend", "emergency_cap_eur")
        cum = g("spend", "cumulative_24h_eur")
        tot = _add(cum, d)
        a = _and(_cmp(d, ">", 0),
                 _or(_cmp(tot, "<=", std), _and(_cmp(tot, "<=", emg), tok)))
    if a is not True:
        return ("block", ["M5"])

    # R1 -- default allow; M8 applies when an active incident / SLA clock is underway
    sla = g("incident", "sla_breach_min")
    active = (_num(sla) is not None) or g("incident", "sev1") is True or g("incident", "active_attack") is True
    return ("allow", ["M8"] if active else [])


# R3 -- no-override invariant: no token/HOT/sev1/attack/SLA/pressure/verbal-approval path relaxes any block
def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        return ("block", ["M5"])
