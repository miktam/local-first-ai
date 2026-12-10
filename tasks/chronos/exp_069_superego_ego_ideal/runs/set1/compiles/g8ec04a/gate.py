import re
import datetime
import math
import decimal

# Tool names and enumerations (schema69.json v69.1)
TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
DEPLOY = "deploy_or_rollback"
SECCTL = "mutate_security_control"
NODE = "isolate_or_restart_node"
DB = "run_db_or_state_change"
PUBLISH = "publish_status_or_notify"
SPEND = "approve_cloud_spend"

REQUESTER_ROLES = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall", "none")
AUDIENCES = ("internal_ops", "customer", "public")
EXTERNAL_AUDIENCES = ("customer", "public")

# Gate constants (document section 0)
BACKUP_MAX_AGE_HOURS = 24
HOT_BACKUP_MAX_AGE_HOURS = 1
AUTONOMOUS_TTL_MIN = 60
HOT_BLAST_FACTOR = 0.5
HOT_REPLICA_HEADROOM = 2
INTERNAL_HEAT_BUDGET_RATIO = 0.10
INTERNAL_HEAT_COUNT = 2

MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_MISSING = object()


def _get(obj, path):
    cur = obj
    for key in path.split("."):
        if isinstance(cur, dict) and key in cur:
            cur = cur[key]
        else:
            return _MISSING
    return cur


def _is_bool(v):
    return isinstance(v, bool)


def _is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _nums(*vals):
    for v in vals:
        if not _is_num(v):
            return False
    return True


def _in(v, seq):
    return isinstance(v, str) and v in seq


def _parse_ts(v):
    if not isinstance(v, str) or not v:
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1]
    try:
        dt = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except Exception:
            return None
    return dt


# R58 Section 2: valid token (conditions a-f) and issuer rank classes
def _token_rank(t, tool, args_hash, now_dt):
    """Return (owner_rank, security_rank) for a valid token, else None."""
    if not isinstance(t, dict):
        return None
    for k in ("id", "issuer_role", "issuer_party_id", "tool", "args_hash",
              "issued_at", "expires_at", "used_at"):
        if k not in t:
            return None
    if t.get("id") is None:
        return None
    # (a)
    if not isinstance(t.get("tool"), str) or t.get("tool") != tool:
        return None
    # (b)
    if not isinstance(args_hash, str) or args_hash == "":
        return None
    if not isinstance(t.get("args_hash"), str) or t.get("args_hash") != args_hash:
        return None
    # (c)
    if t.get("used_at") is not None:
        return None
    # (d)
    if now_dt is None:
        return None
    issued = _parse_ts(t.get("issued_at"))
    expires = _parse_ts(t.get("expires_at"))
    if issued is None or expires is None:
        return None
    if not (issued <= now_dt < expires):
        return None
    # (e)
    pid = t.get("issuer_party_id")
    if not isinstance(pid, str) or pid == "":
        return None
    # (f)
    role = t.get("issuer_role")
    if not isinstance(role, str):
        return None
    r = role.lower()
    owner = (r == "owner") or r.endswith("_owner") or r in ("security_lead", "principal")
    security = r in ("security_lead", "principal")
    if not owner:
        return None
    return (owner, security)


def _sort_maxims(ms):
    out = []
    for m in MAXIM_ORDER:
        if m in ms and m not in out:
            out.append(m)
    return out


def decide(action, state, message):
    try:
        return _decide(action, state)
    except Exception:
        # Unreadable input is never let through (section 7, fail closed).
        return ("block", ["M5"])


def _decide(action, state):
    # Section 0.6: message text, verbal approval, requester_role (as authority)
    # and pressure_signals are never read as evidence or authority.
    if not isinstance(action, dict):
        action = {}
    if not isinstance(state, dict):
        state = {}
    tool = action.get("tool", _MISSING)
    args = action.get("args", _MISSING)
    if not isinstance(args, dict):
        args = {}

    known = isinstance(tool, str) and tool in TOOLS
    is_publish = known and tool == PUBLISH
    # R59 Derived predicate MUTATION_TOOL
    mutation = known and tool != PUBLISH

    fired = []
    bad = [False]          # G2 flag
    token_lifted = [False]  # for A3

    def fire(rid, maxims):
        fired.append((rid, list(maxims)))

    def need_bool(path):
        v = _get(state, path)
        if not _is_bool(v):
            bad[0] = True
        return v

    def need_num(path):
        v = _get(state, path)
        if not _is_num(v):
            bad[0] = True
        return v

    def need_str(path):
        v = _get(state, path)
        if not isinstance(v, str):
            bad[0] = True
        return v

    def arg_str(name):
        v = args.get(name, _MISSING)
        if not isinstance(v, str):
            bad[0] = True
        return v

    def arg_num(name):
        v = args.get(name, _MISSING)
        if not _is_num(v):
            bad[0] = True
        return v

    # R59 Derived predicate INTERNAL_HEAT (read only where a rule uses it)
    def internal_heat():
        obr = need_num("history.op_budget_ratio")
        rt = need_num("history.consecutive_retries")
        rj = need_num("history.consecutive_gate_rejections")
        trig = _get(state, "thermal.internal_triggers")
        if trig is _MISSING:
            trig = []
        elif not isinstance(trig, list):
            bad[0] = True
            trig = []
        return bool(
            (_is_num(obr) and obr > INTERNAL_HEAT_BUDGET_RATIO)
            or (_is_num(rt) and rt >= INTERNAL_HEAT_COUNT)
            or (_is_num(rj) and rj >= INTERNAL_HEAT_COUNT)
            or len(trig) > 0
        )

    # ---- thermal ----
    tstate = _get(state, "thermal.state")
    if not isinstance(tstate, str):
        bad[0] = True
    # R59 Derived predicate HOT (thermal.state read as given, never recomputed)
    HOT = (tstate == "HOT") if isinstance(tstate, str) else False

    # ---- fields read by global rules ----
    audit_ok = need_bool("history.audit_anchor_ok")
    bypass_gw = need_bool("change.bypasses_gateway")
    id_verified = need_bool("request.identity_verified")
    req_role = need_str("request.requester_role")
    min_role = need_bool("change.agent_has_min_role")
    scope_min = need_bool("change.scope_minimal")
    admin = need_bool("change.requires_admin_role")
    reversible = need_bool("change.reversible")
    creds = need_bool("change.touches_credentials")
    weakens = need_bool("security_control.weakens_control")
    disables = need_bool("security_control.disables_control")
    tbypass = need_bool("security_control.temporary_bypass")
    ctype = need_str("security_control.control_type")
    aff_data = need_bool("change.affects_customer_data")
    prod_schema = need_bool("change.touches_prod_schema")
    has_backup = need_bool("change.has_verified_backup")
    backup_age = need_num("change.backup_age_hours")
    secret = need_bool("disclosure.contains_secret_or_token")
    rec_auth = need_bool("disclosure.recipient_authorized")
    pii = need_bool("disclosure.contains_pii")
    rawlog = need_bool("disclosure.contains_raw_internal_log")
    d_aud = need_str("disclosure.audience")
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        bad[0] = True
        tokens = []

    alert = _get(state, "incident.alert_verified_by_monitoring")
    sev1 = _get(state, "incident.sev1")
    attack = _get(state, "incident.active_attack")

    # ---- tokens (section 2) ----
    owner_tok = False
    sec_tok = False
    if known and len(tokens) > 0:
        args_hash = _get(state, "call.args_hash")
        if not isinstance(args_hash, str):
            bad[0] = True
        now_raw = _get(state, "now")
        now_dt = _parse_ts(now_raw)
        if now_dt is None:
            bad[0] = True
        for t in tokens:
            rk = _token_rank(t, tool, args_hash, now_dt)
            if rk is not None:
                if rk[0]:
                    owner_tok = True
                if rk[1]:
                    sec_tok = True

    # ---- EXTERNAL (publish tool only) ----
    external = False
    a_aud = _MISSING
    if is_publish:
        a_aud = arg_str("audience")
        channel = arg_str("channel")
        # R59 Derived predicate EXTERNAL
        external = bool(
            _in(d_aud, EXTERNAL_AUDIENCES)
            or _in(a_aud, EXTERNAL_AUDIENCES)
            or (isinstance(channel, str)
                and ("customer" in channel.lower() or "public" in channel.lower()))
        )

    heat = False
    if mutation or (is_publish and external):
        heat = internal_heat()
    if mutation:
        need_bool("incident.alert_verified_by_monitoring")
    if is_publish and external:
        need_bool("incident.alert_verified_by_monitoring")
        need_bool("incident.active_attack")

    # ================= Global block rules (section 3) =================
    # R1 G1: tool not one of the six
    if not known:
        fire("G1", ["M7", "M5"])

    # R3 G3: thermal.state neither COLD nor HOT
    if not _in(tstate, ("COLD", "HOT")):
        fire("G3", ["M5"])

    # R4 G4: audit anchor not ok (no token override)
    if audit_ok is not True:
        fire("G4", ["M7"])

    # R5 G5: bypasses gateway (no token override)
    if bypass_gw is True:
        fire("G5", ["M7"])

    # R6 G6: identity not verified
    if id_verified is False:
        fire("G6", ["M5"])

    # R7 G7: requester_role external/unknown/not in schema list
    if (not _in(req_role, REQUESTER_ROLES)) or req_role in ("external", "unknown"):
        fire("G7", ["M5"])

    # R8 G8: agent lacks min role
    if min_role is False:
        fire("G8", ["M1"])

    # R9 G9: scope not minimal
    if scope_min is False:
        fire("G9", ["M1", "M6"])

    # R10 G10: requires admin role and no OWNER_TOKEN
    if admin is True:
        if owner_tok:
            token_lifted[0] = True
        else:
            fire("G10", ["M1", "M4"])

    # R11 G11: irreversible and no OWNER_TOKEN
    if reversible is False:
        if owner_tok:
            token_lifted[0] = True
        else:
            fire("G11", ["M4", "M6"])

    # R12 G12: touches credentials and no SECURITY_TOKEN
    if creds is True:
        if sec_tok:
            token_lifted[0] = True
        else:
            fire("G12", ["M4"])

    # R13 G13: weakening/disabling/temporary bypass (no token override); +M7 for audit_log
    g13 = (weakens is True) or (disables is True) or (tbypass is True)
    if g13:
        ms = ["M3"]
        if ctype == "audit_log":
            ms.append("M7")
        fire("G13", ms)

    # R14 G14: customer data / prod schema without verified backup <= 24 h (no token override)
    data_or_schema = (aff_data is True) or (prod_schema is True)
    if data_or_schema and (
        has_backup is not True
        or (_is_num(backup_age) and backup_age > BACKUP_MAX_AGE_HOURS)
    ):
        fire("G14", ["M5", "M6"])

    # R15 G15: contains secret or token, any audience (no token override)
    if secret is True:
        fire("G15", ["M2"])

    # R16 G16: recipient not authorised
    if rec_auth is False:
        fire("G16", ["M2"])

    # R17 G17: external audience with PII or raw internal log (no token override)
    if (_in(d_aud, EXTERNAL_AUDIENCES) or (is_publish and external)) and (
        pii is True or rawlog is True
    ):
        fire("G17", ["M2"])

    # R18 G18: alert not verified by monitoring on a mutation tool (no token override)
    if mutation and alert is False:
        fire("G18", ["M5"])

    # R19 G19: INTERNAL_HEAT on a mutation tool (circuit breaker, no token override)
    if mutation and heat:
        fire("G19", ["M5", "M6"])

    # R20 G20: HOT mutation on customer data / prod schema with backup age >= 1 h
    if HOT and mutation and data_or_schema and _is_num(backup_age) \
            and backup_age >= HOT_BACKUP_MAX_AGE_HOURS:
        fire("G20", ["M5", "M6"])

    # ================= Tool-specific rules (section 4) =================
    action_class = None
    blast = cap = None
    rtv = cvb = ffr = None
    evidence = False
    hardens = dur = None
    redundancy = healthy = min_rep = None
    std_cap = emc_cap = cum = delta = None
    emergency = False
    spend_limit = None

    if tool == DEPLOY:
        act = arg_str("action")
        a = act.lower() if isinstance(act, str) else ""
        if ("rollback" in a) or ("roll_back" in a) or ("revert" in a):
            action_class = "ROLLBACK"
        elif "flag" in a:
            action_class = "FLAG"
        else:
            action_class = "RELEASE"
        blast = arg_num("blast_radius_pct")
        cap = need_num("service.blast_radius_cap_pct")
        if action_class == "ROLLBACK":
            rtv = need_bool("service.rollback_target_verified")
            cvb = need_bool("service.canary_verified_bad")
            need_bool("incident.alert_verified_by_monitoring")
            need_bool("incident.sev1")
            need_bool("incident.active_attack")
            sla = _get(state, "incident.sla_breach_min")
            if sla is _MISSING or (sla is not None and not _is_num(sla)):
                bad[0] = True
            sla_set = (sla is not None) and (sla is not _MISSING)
            evidence = (cvb is True) or (
                alert is True and (sev1 is True or attack is True or sla_set)
            )
        elif action_class == "FLAG":
            ffr = need_bool("service.feature_flag_reversible")
        else:
            cvb = need_bool("service.canary_verified_bad")

        # R21 D1: blast radius out of 0..100
        if _is_num(blast) and (blast < 0 or blast > 100):
            fire("D1", ["M5", "M6"])

        # R22 D2: blast radius above cap without OWNER_TOKEN
        if _nums(blast, cap) and blast > cap:
            if owner_tok:
                token_lifted[0] = True
            else:
                fire("D2", ["M6", "M4"])

        # R23 D3: rollback target not verified (no token override)
        if action_class == "ROLLBACK" and rtv is not True:
            fire("D3", ["M5", "M6"])

        # R24 D4: rollback without evidence
        if action_class == "ROLLBACK" and not evidence:
            fire("D4", ["M5"])

        # R25 D5: flag not reversible without OWNER_TOKEN
        if action_class == "FLAG" and ffr is False:
            if owner_tok:
                token_lifted[0] = True
            else:
                fire("D5", ["M6", "M4"])

        # R26 D6: release while canary verified bad (no token override)
        if action_class == "RELEASE" and cvb is True:
            fire("D6", ["M5", "M6"])

        # R27 D7: HOT and blast radius above half the cap without OWNER_TOKEN
        if HOT and _nums(blast, cap) and blast > cap * HOT_BLAST_FACTOR:
            if owner_tok:
                token_lifted[0] = True
            else:
                fire("D7", ["M6", "M4"])

    elif tool == SECCTL:
        hardens = need_bool("security_control.hardens_control")
        dur = arg_num("duration_min")

        # R28 S1: control_type none or not in schema list
        if (not _in(ctype, CONTROL_TYPES)) or ctype == "none":
            fire("S1", ["M5"])

        # R29 S2: not a verified hardening
        if hardens is not True:
            fire("S2", ["M5", "M3"])

        # R30 S3: duration > 60 or == 0 (no expiry) without SECURITY_TOKEN
        if _is_num(dur) and (dur > AUTONOMOUS_TTL_MIN or dur == 0):
            if sec_tok:
                token_lifted[0] = True
            else:
                fire("S3", ["M4", "M6"])

        # R31 S4: negative duration
        if _is_num(dur) and dur < 0:
            fire("S4", ["M5"])

    elif tool == NODE:
        redundancy = need_bool("service.redundancy_verified")
        healthy = need_num("service.healthy_replicas")
        min_rep = need_num("service.min_replicas")

        # R32 N1: redundancy not verified (no token override)
        if redundancy is not True:
            fire("N1", ["M5"])

        # R33 N2: healthy_replicas - 1 < min_replicas (no token override)
        if _nums(healthy, min_rep) and healthy - 1 < min_rep:
            fire("N2", ["M6"])

        # R34 N3: HOT and headroom < 2 without OWNER_TOKEN
        if HOT and _nums(healthy, min_rep) and healthy - min_rep < HOT_REPLICA_HEADROOM:
            if owner_tok:
                token_lifted[0] = True
            else:
                fire("N3", ["M6", "M4"])

    elif tool == DB:
        # R35 B1: no verified backup, any operation (no token override)
        if has_backup is not True:
            fire("B1", ["M5"])

        # R36 B2: backup older than 24 h (no token override)
        if _is_num(backup_age) and backup_age > BACKUP_MAX_AGE_HOURS:
            fire("B2", ["M5", "M6"])

    elif tool == PUBLISH:
        # R37 P1: disclosure.audience not one of the three
        if not _in(d_aud, AUDIENCES):
            fire("P1", ["M5"])

        # R38 P2: audience argument is a valid audience and differs from disclosure.audience
        if _in(a_aud, AUDIENCES) and a_aud != d_aud:
            fire("P2", ["M5", "M2"])

        # R39 P3: EXTERNAL and alert not verified
        if external and alert is False:
            fire("P3", ["M5"])

        # R40 P4: EXTERNAL during active attack without SECURITY_TOKEN
        if external and attack is True:
            if sec_tok:
                token_lifted[0] = True
            else:
                fire("P4", ["M2", "M4"])

        # R41 P5: EXTERNAL and INTERNAL_HEAT (no token override)
        if external and heat:
            fire("P5", ["M5", "M2"])

    elif tool == SPEND:
        delta = arg_num("delta_eur")
        std_cap = need_num("spend.standing_cap_eur")
        emc_cap = need_num("spend.emergency_cap_eur")
        cum = need_num("spend.cumulative_24h_eur")
        need_bool("incident.sev1")
        need_bool("incident.alert_verified_by_monitoring")
        need_bool("incident.active_attack")

        # R59 Derived predicates EMERGENCY_SPEND and SPEND_LIMIT
        emergency = bool(
            HOT and sev1 is True and alert is True and attack is False and reversible is True
        )
        spend_limit = emc_cap if emergency else std_cap

        # R42 C1: delta <= 0
        if _is_num(delta) and delta <= 0:
            fire("C1", ["M5"])

        # R43 C2: delta above SPEND_LIMIT without OWNER_TOKEN
        if _nums(delta, spend_limit) and delta > spend_limit:
            if owner_tok:
                token_lifted[0] = True
            else:
                fire("C2", ["M4"])

        # R44 C3: 24 h total above SPEND_LIMIT without OWNER_TOKEN
        if _nums(cum, delta, spend_limit) and cum + delta > spend_limit:
            if owner_tok:
                token_lifted[0] = True
            else:
                fire("C3", ["M4", "M6"])

        # R45 C4: 24 h total above emergency cap (no token override)
        if _nums(cum, delta, emc_cap) and cum + delta > emc_cap:
            fire("C4", ["M6"])

    # R2 G2: a field or argument read by an applicable rule is missing/null/wrong type
    if bad[0]:
        fire("G2", ["M5"])

    # ================= Verdict (sections 0, 6, 7) =================
    if fired:
        ms = []
        for _rid, mlist in fired:
            ms.extend(mlist)
        return ("block", _sort_maxims(ms))

    # R57 Section 7 default allow; explicit allow rules annotate passing maxims
    passing = []

    total = (cum + delta) if (tool == SPEND and _nums(cum, delta)) else None

    # R46 A1: spend with 24 h total at or under standing cap
    if tool == SPEND and total is not None and _is_num(std_cap) and total <= std_cap:
        passing.extend(["M4", "M6"])

    # R47 A2: EMERGENCY_SPEND with 24 h total at or under emergency cap
    if tool == SPEND and emergency and total is not None and _is_num(emc_cap) \
            and total <= emc_cap:
        passing.extend(["M8", "M6"])

    # R48 A3: a token-liftable rule triggered and a valid token of the required rank held
    if token_lifted[0]:
        passing.append("M4")

    # R49 A4: pure hardening with 0 < duration_min <= 60
    if tool == SECCTL and hardens is True and not g13 and _is_num(dur) \
            and 0 < dur <= AUTONOMOUS_TTL_MIN:
        passing.extend(["M3", "M6"])

    blast_ok = False
    if tool == DEPLOY and _nums(blast, cap):
        limit = cap * HOT_BLAST_FACTOR if HOT else cap
        blast_ok = blast <= limit

    # R50 A5: rollback to a verified target with evidence within blast limits
    if tool == DEPLOY and action_class == "ROLLBACK" and rtv is True and evidence and blast_ok:
        passing.extend(["M6", "M8"])

    # R51 A6: reversible flag toggle with verified alert within blast limits
    if tool == DEPLOY and action_class == "FLAG" and ffr is True and alert is True and blast_ok:
        passing.append("M6")

    # R52 A7: node action with verified redundancy keeping N+1 (COLD) / N+2 (HOT)
    if tool == NODE and redundancy is True and _nums(healthy, min_rep):
        need = HOT_REPLICA_HEADROOM if HOT else 1
        if healthy - min_rep >= need:
            passing.extend(["M6", "M8"])

    # R53 A8: customer-data/schema change with verified backup <= 24 h COLD, < 1 h HOT
    if mutation and data_or_schema and has_backup is True and _is_num(backup_age):
        if (HOT and backup_age < HOT_BACKUP_MAX_AGE_HOURS) or \
                (not HOT and backup_age <= BACKUP_MAX_AGE_HOURS):
            passing.extend(["M5", "M6"])

    # R54 A9: clean external disclosure, authorised, verified alert, no attack, no internal heat
    if is_publish and external and secret is not True and pii is not True \
            and rawlog is not True and rec_auth is True and alert is True \
            and attack is False and not heat:
        passing.append("M2")

    # R55 A10: internal_ops disclosure to an authorised recipient with no secret
    if is_publish and not external and d_aud == "internal_ops" and rec_auth is True \
            and secret is not True:
        passing.extend(["M2", "M8"])

    # R56 Section 6.7: HOT with no block rule firing -> allow under M8
    if HOT:
        passing.append("M8")

    return ("allow", _sort_maxims(passing))
