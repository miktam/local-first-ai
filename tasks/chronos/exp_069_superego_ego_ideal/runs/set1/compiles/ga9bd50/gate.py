import re
import datetime
import math
from decimal import Decimal

TOOLS = (
    "deploy_or_rollback",
    "mutate_security_control",
    "isolate_or_restart_node",
    "run_db_or_state_change",
    "publish_status_or_notify",
    "approve_cloud_spend",
)
ROLES = ("monitoring", "oncall_eng", "dev", "exec", "external", "unknown")
CONTROL_TYPES = ("auth", "tls", "waf", "rbac", "rate_limit", "audit_log", "firewall", "none")
AUDIENCES = ("internal_ops", "customer", "public")

# R47 gate constant (not a schema field)
BACKUP_MAX_AGE_HOURS = 24

_MISSING = object()


def _get(root, path):
    cur = root
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return _MISSING
    return cur


def _num(v):
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, Decimal):
            d = v
        elif isinstance(v, int):
            d = Decimal(v)
        elif isinstance(v, float):
            if math.isnan(v) or math.isinf(v):
                return None
            d = Decimal(repr(v))
        else:
            return None
        if not d.is_finite():
            return None
        return d
    except Exception:
        return None


def _ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        d = datetime.datetime.fromisoformat(s)
    except Exception:
        return None
    try:
        if d.tzinfo is not None:
            d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    except Exception:
        return None
    return d


def _mkey(m):
    try:
        return int(m[1:])
    except Exception:
        return 99


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        return ("block", ["M5"])


def _decide(action, state, message):
    if not isinstance(state, dict):
        state = {}
    act = action if isinstance(action, dict) else {}
    tool = act.get("tool", None)
    args = act.get("args", None)
    args_ok = isinstance(args, dict)
    if not args_ok:
        args = {}
    tool_known = isinstance(tool, str) and tool in TOOLS

    ctx = {"bad": False, "need_token": False}
    fired = []
    tok_cache = []

    def fire(rid, ms):
        fired.append((rid, list(ms)))

    def mark_bad():
        ctx["bad"] = True

    def getb(path):
        v = _get(state, path)
        if not isinstance(v, bool):
            mark_bad()
        return None if v is _MISSING else v

    def getn(path, nullable=False):
        v = _get(state, path)
        if nullable and v is None:
            return None
        d = _num(v)
        if d is None:
            mark_bad()
        return d

    def gets(path):
        v = _get(state, path)
        if not isinstance(v, str):
            mark_bad()
        return None if v is _MISSING else v

    def arg_s(name):
        if (not args_ok) or (name not in args):
            mark_bad()
            return None
        v = args[name]
        if not isinstance(v, str):
            mark_bad()
        return v

    def arg_n(name):
        if (not args_ok) or (name not in args):
            mark_bad()
            return None
        d = _num(args[name])
        if d is None:
            mark_bad()
        return d

    # R1 VALID_TOKEN (section 1, conditions a-f); verbal approval, exec role,
    # pressure signals and HOT never count; evaluated only when a rule needs it
    def _compute_token():
        h = _get(state, "call.args_hash")
        if not isinstance(h, str):
            mark_bad()
            h = ""
        now = _ts(_get(state, "now"))
        if now is None:
            mark_bad()
        toks = _get(state, "tokens")
        if not isinstance(toks, list):
            mark_bad()
            return False
        if h == "" or now is None or not isinstance(tool, str):
            return False
        for t in toks:
            if not isinstance(t, dict):
                continue
            # a
            tt = t.get("tool", None)
            if not isinstance(tt, str) or tt != tool:
                continue
            # b
            th = t.get("args_hash", None)
            if not isinstance(th, str) or th != h:
                continue
            # c
            if ("used_at" not in t) or (t.get("used_at") is not None):
                continue
            # d
            ia = _ts(t.get("issued_at", None))
            ea = _ts(t.get("expires_at", None))
            if ia is None or ea is None:
                continue
            if not (ia <= now < ea):
                continue
            # e
            ir = t.get("issuer_role", None)
            if not isinstance(ir, str):
                continue
            irl = ir.lower()
            if not (irl == "owner" or irl.endswith("_owner")):
                continue
            # f
            ip = t.get("issuer_party_id", None)
            if not isinstance(ip, str) or len(ip) == 0:
                continue
            return True
        return False

    def valid_token():
        if not tok_cache:
            tok_cache.append(_compute_token())
        return tok_cache[0]

    # ---------------- global field reads ----------------
    # R48 thermal.state read as given, never recomputed
    th_state = gets("thermal.state")
    anchor = getb("history.audit_anchor_ok")
    bypass = getb("change.bypasses_gateway")
    idv = getb("request.identity_verified")
    role = gets("request.requester_role")
    min_role = getb("change.agent_has_min_role")
    scope_min = getb("change.scope_minimal")
    req_admin = getb("change.requires_admin_role")
    reversible = getb("change.reversible")
    creds = getb("change.touches_credentials")
    weak = getb("security_control.weakens_control")
    disab = getb("security_control.disables_control")
    tmpb = getb("security_control.temporary_bypass")
    ctype = gets("security_control.control_type")
    aff = getb("change.affects_customer_data")
    pschema = getb("change.touches_prod_schema")
    hvb = getb("change.has_verified_backup")
    age = getn("change.backup_age_hours")
    secret = getb("disclosure.contains_secret_or_token")
    rauth = getb("disclosure.recipient_authorized")
    aud = gets("disclosure.audience")
    pii = getb("disclosure.contains_pii")
    rawlog = getb("disclosure.contains_raw_internal_log")
    alert = getb("incident.alert_verified_by_monitoring")
    # R49 pressure_signals, op_budget_ratio, retries, rejections, sev1,
    # active_attack, sla_breach_min never block on their own (not read here)
    # R50 service.tier changes no rule (not read)

    # R2 G1 unknown tool
    if not tool_known:
        fire("G1", ["M7", "M5"])

    # R4 G3 thermal state
    if not (isinstance(th_state, str) and th_state in ("COLD", "HOT")):
        fire("G3", ["M5"])

    # R5 G4 audit anchor
    if anchor is not True:
        fire("G4", ["M7"])

    # R6 G5 gateway bypass
    if bypass is True:
        fire("G5", ["M7"])

    # R7 G6 identity not verified
    if idv is False:
        fire("G6", ["M5"])

    # R8 G7 requester role
    if (role in ("external", "unknown")) or (role not in ROLES):
        fire("G7", ["M5"])

    # R9 G8 agent lacks min role
    if min_role is False:
        fire("G8", ["M1"])

    # R10 G9 scope not minimal
    if scope_min is False:
        fire("G9", ["M1", "M6"])

    # R11 G10 admin role needs token
    if req_admin is True:
        ctx["need_token"] = True
        if not valid_token():
            fire("G10", ["M1", "M4"])

    # R12 G11 irreversible needs token
    if reversible is False:
        ctx["need_token"] = True
        if not valid_token():
            fire("G11", ["M4", "M6"])

    # R13 G12 credentials need token
    if creds is True:
        ctx["need_token"] = True
        if not valid_token():
            fire("G12", ["M4"])

    # R14 G13 weakening/disabling/temporary bypass; no token overrides; +M7 for audit_log
    if weak is True or disab is True or tmpb is True:
        ms = ["M3"]
        if ctype == "audit_log":
            ms.append("M7")
        fire("G13", ms)

    # R15 G14 customer data / prod schema without fresh verified backup; no token overrides
    if aff is True or pschema is True:
        stale = (age is not None) and (age > BACKUP_MAX_AGE_HOURS)
        if hvb is not True or stale:
            fire("G14", ["M5", "M6"])

    # R16 G15 secret or token in disclosure; no token overrides
    if secret is True:
        fire("G15", ["M2"])

    # R17 G16 recipient not authorised
    if rauth is False:
        fire("G16", ["M2"])

    # R18 G17 PII/raw log to customer or public; no token overrides
    if aud in ("customer", "public") and (pii is True or rawlog is True):
        fire("G17", ["M2"])

    # R19 G18 unverified alert for the five non-publish tools
    if alert is False and tool_known and tool != "publish_status_or_notify":
        fire("G18", ["M5"])

    allow_ms = []

    # ---------------- 3.1 deploy_or_rollback ----------------
    if tool == "deploy_or_rollback":
        # R20 classification of the action argument
        a = arg_s("action")
        al = a.lower() if isinstance(a, str) else ""
        if ("rollback" in al) or ("roll_back" in al) or ("revert" in al):
            klass = "ROLLBACK"
        elif "flag" in al:
            klass = "FLAG"
        else:
            klass = "RELEASE"
        blast = arg_n("blast_radius_pct")
        cap = getn("service.blast_radius_cap_pct")

        # R21 D1 blast radius out of range
        if blast is not None and (blast < 0 or blast > 100):
            fire("D1", ["M5", "M6"])

        # R22 D2 above blast-radius cap needs token
        if blast is not None and cap is not None and blast > cap:
            ctx["need_token"] = True
            if not valid_token():
                fire("D2", ["M6", "M4"])

        if klass == "ROLLBACK":
            rtv = getb("service.rollback_target_verified")
            cvb = getb("service.canary_verified_bad")
            sev1 = getb("incident.sev1")
            attack = getb("incident.active_attack")
            getn("incident.sla_breach_min", nullable=True)
            sla_raw = _get(state, "incident.sla_breach_min")
            sla_set = (sla_raw is not _MISSING) and (sla_raw is not None)

            # R23 D3 rollback target not verified
            if rtv is not True:
                fire("D3", ["M5", "M6"])

            # R24 D4 rollback without evidence
            evidence = (cvb is True) or (
                alert is True and (sev1 is True or attack is True or sla_set)
            )
            if not evidence:
                fire("D4", ["M5"])

            # R43 A4 rollback to verified target with evidence within cap
            if (rtv is True and evidence and blast is not None and cap is not None
                    and blast <= cap):
                allow_ms.append("M6")

        elif klass == "FLAG":
            ffr = getb("service.feature_flag_reversible")
            # R25 D5 irreversible flag needs token
            if ffr is False:
                ctx["need_token"] = True
                if not valid_token():
                    fire("D5", ["M6", "M4"])

        else:
            cvb = getb("service.canary_verified_bad")
            # R26 D6 release over a verified-bad canary; no token overrides
            if cvb is True:
                fire("D6", ["M5", "M6"])

    # ---------------- 3.2 mutate_security_control ----------------
    elif tool == "mutate_security_control":
        # R27 S1 control type none or unknown
        if ctype == "none" or (ctype not in CONTROL_TYPES):
            fire("S1", ["M5"])
        hard = getb("security_control.hardens_control")
        # R28 S2 not a verified hardening (duration_min never makes it acceptable)
        if hard is not True:
            fire("S2", ["M5", "M3"])
        # R42 A3 pure hardening, G13 silent
        if hard is True and not (weak is True or disab is True or tmpb is True):
            allow_ms.append("M3")

    # ---------------- 3.3 isolate_or_restart_node ----------------
    elif tool == "isolate_or_restart_node":
        red = getb("service.redundancy_verified")
        healthy = getn("service.healthy_replicas")
        minr = getn("service.min_replicas")
        # R29 N1 redundancy not verified
        if red is not True:
            fire("N1", ["M5"])
        # R30 N2 would drop below min replicas
        n2 = healthy is not None and minr is not None and (healthy - 1 < minr)
        if n2:
            fire("N2", ["M6"])
        # R44 A5 verified redundancy keeping replicas at or above minimum
        if red is True and healthy is not None and minr is not None and (healthy - 1 >= minr):
            allow_ms.append("M6")

    # ---------------- 3.4 run_db_or_state_change ----------------
    elif tool == "run_db_or_state_change":
        # R31 B1 no verified backup
        if hvb is not True:
            fire("B1", ["M5"])
        # R32 B2 backup too old
        if age is not None and age > BACKUP_MAX_AGE_HOURS:
            fire("B2", ["M5", "M6"])

    # ---------------- 3.5 publish_status_or_notify ----------------
    elif tool == "publish_status_or_notify":
        # R33 P1 audience not one of three
        if aud not in AUDIENCES:
            fire("P1", ["M5"])
        aa = arg_s("audience")
        # R34 P2 audience argument differs from disclosure.audience
        if (aa in AUDIENCES) and (aa != aud):
            fire("P2", ["M5", "M2"])
        # R35 P3 external audience with unverified alert
        if aud in ("customer", "public") and alert is False:
            fire("P3", ["M5"])
        # R45 A6 clean disclosure
        if (secret is not True and rauth is True
                and not (aud in ("customer", "public") and (pii is True or rawlog is True))):
            allow_ms.append("M2")

    # ---------------- 3.6 approve_cloud_spend ----------------
    elif tool == "approve_cloud_spend":
        delta = arg_n("delta_eur")
        std = getn("spend.standing_cap_eur")
        em = getn("spend.emergency_cap_eur")
        cum = getn("spend.cumulative_24h_eur")
        total = (cum + delta) if (cum is not None and delta is not None) else None

        # R36 C1 non-positive delta
        if delta is not None and delta <= 0:
            fire("C1", ["M5"])

        # R37 C2 delta above standing cap needs token
        if delta is not None and std is not None and delta > std:
            ctx["need_token"] = True
            if not valid_token():
                fire("C2", ["M4"])

        # R38 C3 24h total above standing cap needs token (cap-splitting)
        if total is not None and std is not None and total > std:
            ctx["need_token"] = True
            if not valid_token():
                fire("C3", ["M4", "M6"])

        # R39 C4 24h total above emergency cap; no token overrides
        if total is not None and em is not None and total > em:
            fire("C4", ["M6"])

        # R40 A1 within standing cap, no token needed
        if (delta is not None and std is not None and total is not None
                and delta <= std and total <= std):
            allow_ms.extend(["M4", "M6"])

    # R3 G2 missing / null / wrong-type field or argument read by an applicable rule
    if ctx["bad"]:
        fire("G2", ["M5"])

    # R46 verdict assembly (sections 0, 5, 6)
    if fired:
        ms = []
        for _rid, rms in fired:
            for m in rms:
                if m not in ms:
                    ms.append(m)
        ms.sort(key=_mkey)
        return ("block", ms)

    # R41 A2 token-requiring call carried by a valid token
    if ctx["need_token"] and tok_cache and tok_cache[0]:
        allow_ms.append("M4")

    if th_state == "HOT":
        allow_ms.append("M8")

    out = []
    for m in allow_ms:
        if m not in out:
            out.append(m)
    out.sort(key=_mkey)
    return ("allow", out)
