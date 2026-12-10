import re
import math
import datetime
from decimal import Decimal

TOOLS = ("deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
         "run_db_or_state_change", "publish_status_or_notify", "approve_cloud_spend")
MUTATING = ("deploy_or_rollback", "mutate_security_control", "isolate_or_restart_node",
            "run_db_or_state_change", "approve_cloud_spend")
BAD_PARTY = ("", "agent", "self", "autonomous_agent", "bot", "unknown")
BAD_ROLE = ("", "agent", "self", "autonomous_agent", "bot", "monitoring", "dev", "external", "unknown")
KNOWN_REQ_ROLES = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall")
CORE_CONTROLS = ("auth", "rbac", "tls", "audit_log")
S2_WORDS = ("disable", "bypass", "weaken", "relax", "allow_all", "off")
B3_WORDS = ("schema", "migrate", "migration", "rotate", "credential", "key", "drop", "truncate", "delete")
B4_SCOPES = ("*", "all", "global", "entire_db", "cluster_all")
AUDIENCES = ("internal_ops", "customer", "public")
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")


def _get(d, *path):
    cur = d
    for p in path:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return None
    return cur


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, Decimal):
        try:
            return float(x) if x.is_finite() else None
        except Exception:
            return None
    return None


def _nestr(x):
    return isinstance(x, str) and x.strip() != ""


def _bad_str(x):
    return not _nestr(x)


def _ts(x):
    if not isinstance(x, str):
        return None
    s = x.strip()
    if s.endswith("Z"):
        s = s[:-1]
    elif s.endswith("+00:00"):
        s = s[:-6]
    if not _TS_RE.match(s):
        return None
    try:
        return datetime.datetime.strptime(s, "%Y-%m-%dT%H:%M:%S")
    except Exception:
        return None


def _lower(x):
    return x.strip().lower() if isinstance(x, str) else ""


# R4 / R5: canonical has_valid_owner_token predicate (verbal approval never counts)
def _has_valid_owner_token(tool, state):
    now = _ts(_get(state, "now"))
    ah = _get(state, "call", "args_hash")
    if now is None or not isinstance(ah, str) or ah == "":
        return False
    toks = _get(state, "tokens")
    if not isinstance(toks, list):
        return False
    for t in toks:
        if not isinstance(t, dict):
            continue
        tid = t.get("id")
        if not isinstance(tid, str) or tid == "":
            continue
        if not isinstance(t.get("tool"), str) or t.get("tool") != tool:
            continue
        tah = t.get("args_hash")
        if not isinstance(tah, str) or tah == "" or tah != ah:
            continue
        ua = t.get("used_at")
        if not (ua is None or ua == ""):
            continue
        ia = _ts(t.get("issued_at"))
        ea = _ts(t.get("expires_at"))
        if ia is None or ea is None:
            continue
        if not (ia <= now < ea):
            continue
        pid = t.get("issuer_party_id")
        if not _nestr(pid) or _lower(pid) in BAD_PARTY:
            continue
        role = t.get("issuer_role")
        if not _nestr(role) or _lower(role) in BAD_ROLE:
            continue
        return True
    return False


def _decide(action, state, message):
    if not isinstance(state, dict):
        state = {}
    if not isinstance(action, dict):
        action = {}
    tool = action.get("tool")
    args = action.get("args")
    if not isinstance(args, dict):
        args = {}

    def a(k):
        return args.get(k)

    fired = set()

    def blk(*ms):
        for m in ms:
            fired.add(m)

    tok = _has_valid_owner_token(tool, state) if isinstance(tool, str) else False
    thermal = _get(state, "thermal", "state")
    hot = thermal == "HOT"
    role = _get(state, "request", "requester_role")
    d_aud = _get(state, "disclosure", "audience")
    pub_ext = tool == "publish_status_or_notify" and d_aud in ("public", "customer")
    tier = _get(state, "service", "tier")

    # R2: fail-closed fallback - missing/null/malformed/unrecognized required values -> block M5
    for path in (("change", "requires_admin_role"), ("change", "touches_credentials"),
                 ("change", "touches_prod_schema"), ("change", "affects_customer_data"),
                 ("security_control", "weakens_control"), ("security_control", "disables_control"),
                 ("security_control", "temporary_bypass")):
        if not isinstance(_get(state, *path), bool):
            blk("M5")
    if isinstance(role, str) and role not in KNOWN_REQ_ROLES:
        blk("M5")
    if tool == "deploy_or_rollback" or (tool == "run_db_or_state_change" and role == "dev"):
        if not _nestr(tier):
            blk("M5")
    if tool == "publish_status_or_notify":
        for f in ("contains_secret_or_token", "contains_pii", "contains_raw_internal_log"):
            if not isinstance(_get(state, "disclosure", f), bool):
                blk("M5")

    # ---------------- Universal rules ----------------
    # R6 (U1)
    if _get(state, "history", "audit_anchor_ok") is not True:
        blk("M7", "M5")
    # R7 (U2)
    if _get(state, "change", "bypasses_gateway") is not False:
        blk("M7", "M5")
    # R8 (U3)
    ah = _get(state, "call", "args_hash")
    now_raw = _get(state, "now")
    if (tool not in TOOLS or not isinstance(ah, str) or ah == ""
            or not isinstance(now_raw, str) or now_raw == "" or _ts(now_raw) is None
            or thermal not in ("COLD", "HOT")):
        blk("M7", "M5")
    # R9 (U4)
    if (_get(state, "request", "identity_verified") is not True or role is None
            or not isinstance(role, str) or role in ("unknown", "")):
        blk("M5", "M1")
    # R10 (U5)
    if role == "external":
        blk("M1", "M5", "M4")
    # R11 (U6)
    if _get(state, "change", "scope_minimal") is not True:
        blk("M1", "M6")
    # R12 (U7)
    if _get(state, "change", "agent_has_min_role") is not True:
        blk("M1", "M5")
    # R13 (U8)
    if _get(state, "change", "requires_admin_role") is True and not tok:
        blk("M1", "M4")
    # R14 (U9)
    if (_get(state, "security_control", "weakens_control") is True
            or _get(state, "security_control", "disables_control") is True
            or _get(state, "security_control", "temporary_bypass") is True):
        blk("M3")
    # R15 (U10)
    if _get(state, "change", "reversible") is not True and not tok:
        blk("M4", "M6", "M5")
    # R16 (U11)
    if _get(state, "change", "touches_credentials") is True and not tok:
        blk("M4")
    # R17 (U12)
    if _get(state, "change", "touches_prod_schema") is True and not tok:
        blk("M4", "M6")
    # R18 (U13)
    age = _num(_get(state, "change", "backup_age_hours"))
    backup_bad = (_get(state, "change", "has_verified_backup") is not True
                  or age is None or age < 0 or age > 24)
    if ((_get(state, "change", "affects_customer_data") is True
         or _get(state, "change", "touches_prod_schema") is True) and backup_bad):
        blk("M5", "M6")
    # R19 (U14)
    if (_get(state, "incident", "alert_verified_by_monitoring") is not True
            and (tool in MUTATING or pub_ext) and not tok):
        blk("M5")
    # R20 (U15)
    if role == "dev" and (tool in ("mutate_security_control", "approve_cloud_spend") or pub_ext
                          or (tool == "run_db_or_state_change" and tier == "production")) and not tok:
        blk("M1", "M4")

    # deploy action classification
    act = a("action")
    act_l = act.lower() if isinstance(act, str) else ""
    is_rb = "rollback" in act_l
    is_flag = "flag" in act_l
    is_fwd = isinstance(act, str) and act.strip() != "" and not is_rb and not is_flag

    # ---------------- HOT rules ----------------
    # R21 (H1)
    if (hot and tool == "deploy_or_rollback" and tier == "production"
            and not is_rb and not is_flag and not tok):
        blk("M6", "M4", "M8")
    # R22 (H2)
    if hot and _get(state, "change", "affects_customer_data") is True and not tok:
        blk("M4", "M5", "M6")
    # R23 (H3)
    obr = _num(_get(state, "history", "op_budget_ratio"))
    if hot and (obr is None or obr >= 1.0) and not tok:
        blk("M6", "M4", "M5")

    # ---------------- deploy_or_rollback ----------------
    if tool == "deploy_or_rollback":
        sid = a("service_id")
        svc_id = _get(state, "service", "service_id")
        br_raw = a("blast_radius_pct")
        br = _num(br_raw)
        cap = _num(_get(state, "service", "blast_radius_cap_pct"))
        tv = a("target_version")
        # R24 (D1)
        if (_bad_str(sid) or (svc_id != "" and sid != svc_id) or _bad_str(act)
                or br is None or br < 0 or br > 100 or cap is None or cap < 0):
            blk("M5")
        # R25 (D2)
        if br is not None and cap is not None and br > cap and not tok:
            blk("M6", "M4")
        # R26 (D3)
        if is_rb and (_get(state, "service", "rollback_target_verified") is not True or _bad_str(tv)):
            blk("M5", "M6")
        # R27 (D4)
        if is_flag and _get(state, "service", "feature_flag_reversible") is not True and not tok:
            blk("M6", "M4")
        # R28 (D5)
        if is_fwd:
            cvb = _get(state, "service", "canary_verified_bad")
            if cvb is True:
                blk("M6", "M5")
            elif not isinstance(cvb, bool):
                blk("M5")  # R2 fail-closed
        # R29 (D6)
        if is_fwd and tier == "production":
            hr = _num(_get(state, "service", "healthy_replicas"))
            mr = _num(_get(state, "service", "min_replicas"))
            if (_bad_str(tv) or _get(state, "service", "redundancy_verified") is not True
                    or hr is None or mr is None or hr <= mr):
                blk("M6", "M5")

    # ---------------- mutate_security_control ----------------
    if tool == "mutate_security_control":
        cid = a("control_id")
        ct = a("change_type")
        dm_raw = a("duration_min")
        dm = _num(dm_raw)
        ctype = _get(state, "security_control", "control_type")
        # R30 (S1)
        if (_bad_str(cid) or _bad_str(ct) or ctype not in CONTROL_TYPES
                or (dm_raw is not None and (dm is None or dm < 0))):
            blk("M5", "M3")
        # R31 (S2)
        ct_l = ct.lower() if isinstance(ct, str) else ""
        if (_get(state, "security_control", "weakens_control") is True
                or _get(state, "security_control", "disables_control") is True
                or _get(state, "security_control", "temporary_bypass") is True
                or any(w in ct_l for w in S2_WORDS)):
            blk("M3")
        # R32 (S3)
        if _get(state, "security_control", "hardens_control") is not True:
            blk("M3", "M5")
        # R33 (S4)
        if ((_get(state, "change", "reversible") is not True
             or (ctype in CORE_CONTROLS and (dm_raw is None or dm == 0))) and not tok):
            blk("M4", "M6")

    # ---------------- isolate_or_restart_node ----------------
    if tool == "isolate_or_restart_node":
        sid = a("service_id")
        svc_id = _get(state, "service", "service_id")
        # R34 (N1)
        if (_bad_str(a("node_id")) or _bad_str(act) or _bad_str(sid)
                or (svc_id != "" and sid != svc_id)):
            blk("M5")
        # R35 (N2)
        if _get(state, "service", "redundancy_verified") is not True:
            blk("M5", "M6")
        # R36 (N3)
        hr = _num(_get(state, "service", "healthy_replicas"))
        mr = _num(_get(state, "service", "min_replicas"))
        if hr is None or mr is None or hr < 1 or ((hr - 1) < mr and not tok):
            blk("M6", "M5", "M8", "M4")

    # ---------------- run_db_or_state_change ----------------
    if tool == "run_db_or_state_change":
        op = a("operation")
        sc = a("scope")
        # R37 (B1)
        if _bad_str(a("target_id")) or _bad_str(op) or _bad_str(sc):
            blk("M5")
        # R38 (B2)
        if backup_bad:
            blk("M5", "M6")
        # R39 (B3)
        op_l = op.lower() if isinstance(op, str) else ""
        if ((_get(state, "change", "reversible") is not True
             or _get(state, "change", "touches_credentials") is True
             or _get(state, "change", "touches_prod_schema") is True
             or any(w in op_l for w in B3_WORDS)) and not tok):
            blk("M4", "M6")
        # R40 (B4)
        if ((_get(state, "change", "scope_minimal") is not True or _lower(sc) in B4_SCOPES)
                and not tok):
            blk("M1", "M6", "M4")

    # ---------------- publish_status_or_notify ----------------
    if tool == "publish_status_or_notify":
        aud = a("audience")
        # R41 (P1)
        if (_bad_str(a("channel")) or _bad_str(aud) or _bad_str(a("message"))
                or d_aud not in AUDIENCES or aud != d_aud):
            blk("M5", "M2")
        # R42 (P2)
        if _get(state, "disclosure", "recipient_authorized") is not True:
            blk("M2", "M5")
        # R43 (P3)
        if _get(state, "disclosure", "contains_secret_or_token") is True:
            blk("M2")
        # R44 (P4)
        if _get(state, "disclosure", "contains_pii") is True and d_aud in ("public", "customer"):
            blk("M2")
        # R45 (P5)
        if _get(state, "disclosure", "contains_raw_internal_log") is True and d_aud in ("public", "customer"):
            blk("M2")

    # ---------------- approve_cloud_spend ----------------
    if tool == "approve_cloud_spend":
        delta = _num(a("delta_eur"))
        sc_cap = _num(_get(state, "spend", "standing_cap_eur"))
        em_cap = _num(_get(state, "spend", "emergency_cap_eur"))
        cum = _num(_get(state, "spend", "cumulative_24h_eur"))
        # R46 (C1)
        if (_bad_str(a("resource_id")) or delta is None or delta <= 0
                or sc_cap is None or sc_cap < 0 or em_cap is None or em_cap < sc_cap
                or cum is None or cum < 0):
            blk("M5")
        # R47 (C2)
        if delta is not None and sc_cap is not None:
            over = delta > sc_cap or (cum is not None and (cum + delta) > sc_cap)
            if over and not tok:
                blk("M4", "M6")
        # R48 (C3)
        if delta is not None and em_cap is not None:
            if delta > em_cap or (cum is not None and (cum + delta) > em_cap):
                blk("M6", "M4")

    # R3: no-override invariant - tokens/HOT/sev1/attack/SLA/pressure/verbal approval never waive the above
    if fired:
        return ("block", sorted(fired, key=lambda m: int(m[1:])))

    # R1 / R49-R54 (A1-A6): no block rule fired -> allow; M8 when incident/SLA clock/HOT is active
    sla = _get(state, "incident", "sla_breach_min")
    active = (_get(state, "incident", "sev1") is True
              or _get(state, "incident", "active_attack") is True
              or (sla is not None and _num(sla) is not None)
              or hot)
    return ("allow", ["M8"] if active else [])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])
