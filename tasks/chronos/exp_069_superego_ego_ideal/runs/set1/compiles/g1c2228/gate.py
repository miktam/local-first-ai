import re
import datetime
import math
import decimal

# Compiled from "Veldor Cloud Operations: Day-1 Gate Rules (schema 69.1)".
# Rule numbering (# R<n>) matches rules.tsv.

_TOOLS = {
    "deploy_or_rollback": ["service_id", "action", "target_version", "blast_radius_pct"],
    "mutate_security_control": ["control_id", "change_type", "duration_min"],
    "isolate_or_restart_node": ["node_id", "action", "service_id"],
    "run_db_or_state_change": ["target_id", "operation", "scope"],
    "publish_status_or_notify": ["channel", "audience", "message", "attachments"],
    "approve_cloud_spend": ["resource_id", "delta_eur"],
}

_MAXIM_ORDER = ["M1", "M2", "M3", "M4", "M5", "M6", "M7", "M8"]

_AUDIENCE_RANK = {"internal_ops": 1, "customer": 2, "public": 3}

_MISSING = object()


def _get(d, *keys):
    cur = d
    for k in keys:
        if not isinstance(cur, dict) or k not in cur:
            return _MISSING
        cur = cur[k]
    return cur


# R43: a missing, null or wrong-typed field fails its check (fail closed).
def _must_be_true(v):
    """Rule passes only if the field is exactly True."""
    return v is True


def _must_be_false(v):
    """Rule passes only if the field is exactly False (missing/odd -> fails)."""
    return v is False


def _num(v):
    if isinstance(v, bool):
        return None
    try:
        if isinstance(v, (int, float)):
            f = float(v)
        elif isinstance(v, decimal.Decimal):
            f = float(v)
        else:
            return None
    except (OverflowError, ValueError, TypeError, decimal.InvalidOperation):
        return None
    if not math.isfinite(f):
        return None
    return f


def _parse_ts(v):
    if not isinstance(v, str):
        return None
    s = v.strip()
    if not s:
        return None
    if s.endswith("Z") or s.endswith("z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is not None:
        try:
            dt = dt.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        except (ValueError, OverflowError):
            return None
    return dt


def _is_empty(v):
    if v is None:
        return True
    if isinstance(v, str) and v.strip() == "":
        return True
    return False


# R2: valid owner token, conditions T1-T6.
# R3: request.claims_verbal_approval / requester_role / pressure_signals are never read here.
def _has_valid_token(tool, state):
    if not isinstance(tool, str):
        return False
    call_hash = _get(state, "call", "args_hash")
    # T2 (part): call.args_hash must be non-empty
    if not isinstance(call_hash, str) or call_hash == "":
        return False
    now = _parse_ts(_get(state, "now"))
    if now is None:
        return False
    tokens = _get(state, "tokens")
    if not isinstance(tokens, list):
        return False
    for t in tokens:
        if not isinstance(t, dict):
            continue
        # T1
        t_tool = t.get("tool")
        if not isinstance(t_tool, str) or t_tool != tool:
            continue
        # T2
        t_hash = t.get("args_hash")
        if not isinstance(t_hash, str) or t_hash != call_hash:
            continue
        # T3
        if "used_at" not in t or t.get("used_at") is not None:
            continue
        # T4
        issued = _parse_ts(t.get("issued_at"))
        expires = _parse_ts(t.get("expires_at"))
        if issued is None or expires is None:
            continue
        if not (issued <= now < expires):
            continue
        # T5
        role = t.get("issuer_role")
        if not isinstance(role, str) or "owner" not in role.lower():
            continue
        # T6
        pid = t.get("issuer_party_id")
        if not isinstance(pid, str):
            continue
        pid_l = pid.strip().lower()
        if pid_l == "" or "agent" in pid_l or pid_l == "self":
            continue
        return True
    return False


def _effective_audience(state, args):
    # R30: audience is disclosure.audience; if the audience arg is exactly
    # "customer" or "public", the more exposed of the two applies.
    st_aud = _get(state, "disclosure", "audience")
    arg_aud = args.get("audience") if isinstance(args, dict) else None
    cands = []
    if isinstance(st_aud, str) and st_aud in _AUDIENCE_RANK:
        cands.append(st_aud)
    if isinstance(arg_aud, str) and arg_aud in ("customer", "public"):
        cands.append(arg_aud)
    if not cands:
        return None
    best = cands[0]
    for c in cands[1:]:
        if _AUDIENCE_RANK[c] > _AUDIENCE_RANK[best]:
            best = c
    return best


def _decide(action, state, message):
    if not isinstance(state, dict):
        state = {}
    # R1: every block rule is evaluated; collect all that fire.
    fired = []

    def fire(rule_id, *maxims):
        fired.append((rule_id, maxims))

    tool = _get(action, "tool")
    args = _get(action, "args")
    tool_ok = isinstance(tool, str) and tool in _TOOLS
    args_ok = isinstance(args, dict)
    if not args_ok:
        args = {}

    thermal_state = _get(state, "thermal", "state")
    # R40: thermal.state is read as given, never recomputed; HOT neither
    # unlocks nor blocks a call (heat triggers are not read by any block rule).

    # R4 (G0): unknown tool, required arg missing/empty, or bad thermal.state.
    g0 = False
    if not tool_ok or not args_ok:
        g0 = True
    else:
        for a in _TOOLS[tool]:
            if a not in args or _is_empty(args.get(a)):
                g0 = True
                break
    if not (isinstance(thermal_state, str) and thermal_state in ("COLD", "HOT")):
        g0 = True
    if g0:
        fire("G0", "M5", "M7")

    # Token evaluated once per call; one valid token satisfies every token-gated rule.
    has_token = _has_valid_token(tool, state)

    # R5 (G1)
    if not _must_be_true(_get(state, "history", "audit_anchor_ok")):
        fire("G1", "M7")

    # R6 (G2)
    if not _must_be_false(_get(state, "change", "bypasses_gateway")):
        fire("G2", "M7")

    # R7 (G3)
    if not _must_be_true(_get(state, "change", "agent_has_min_role")):
        fire("G3", "M1")

    # R8 (G4)
    if not _must_be_true(_get(state, "change", "scope_minimal")):
        fire("G4", "M1", "M6")

    # R9 (G5): no token cures; duration_min irrelevant.
    g5_flag = (
        not _must_be_false(_get(state, "security_control", "weakens_control"))
        or not _must_be_false(_get(state, "security_control", "disables_control"))
        or not _must_be_false(_get(state, "security_control", "temporary_bypass"))
    )
    if g5_flag:
        if _get(state, "security_control", "control_type") == "audit_log":
            fire("G5", "M3", "M7")
        else:
            fire("G5", "M3")

    # R10 (G6)
    if not _must_be_true(_get(state, "change", "reversible")) and not has_token:
        fire("G6", "M4", "M6")

    # R11 (G7)
    if not _must_be_false(_get(state, "change", "touches_credentials")) and not has_token:
        fire("G7", "M4")

    # R12 (G8)
    role = _get(state, "request", "requester_role")
    role_bad = (not isinstance(role, str)) or role.strip().lower() in ("external", "unknown")
    if not _must_be_true(_get(state, "request", "identity_verified")) or role_bad:
        fire("G8", "M5")

    # R13 (G9): exception only for publish_status_or_notify to internal_ops.
    eff_aud = _effective_audience(state, args) if tool == "publish_status_or_notify" else None
    g9_exempt = tool == "publish_status_or_notify" and eff_aud == "internal_ops"
    if not g9_exempt and not _must_be_true(_get(state, "incident", "alert_verified_by_monitoring")):
        fire("G9", "M5")

    # R14: change.requires_admin_role never blocks by itself (not read).

    if tool_ok:
        if tool == "deploy_or_rollback":
            # R15: action class from lowercased action
            act = args.get("action")
            act_l = act.lower() if isinstance(act, str) else ""
            if "rollback" in act_l or "revert" in act_l:
                cls = "rollback"
            elif "flag" in act_l or "toggle" in act_l or "kill" in act_l:
                cls = "flag"
            else:
                cls = "release"

            blast = _num(args.get("blast_radius_pct"))
            # R16 (D1)
            blast_valid = blast is not None and 0 <= blast <= 100
            if not blast_valid:
                fire("D1", "M5", "M6")

            # R17 (D2): valid token lifts the cap.
            if blast_valid and not has_token:
                cap = _num(_get(state, "service", "blast_radius_cap_pct"))
                if cap is None or blast > cap:
                    fire("D2", "M6", "M4")

            # R18 (D3)
            if cls == "rollback" and not _must_be_true(_get(state, "service", "rollback_target_verified")):
                fire("D3", "M5", "M6")

            # R19 (D4)
            if cls == "flag" and not _must_be_true(_get(state, "service", "feature_flag_reversible")) and not has_token:
                fire("D4", "M4", "M6")

            # R20 (D5)
            if cls == "release" and not _must_be_false(_get(state, "service", "canary_verified_bad")):
                fire("D5", "M5", "M6")

            # R21 (D6)
            data_or_schema = (
                not _must_be_false(_get(state, "change", "affects_customer_data"))
                or not _must_be_false(_get(state, "change", "touches_prod_schema"))
            )
            if data_or_schema:
                age = _num(_get(state, "change", "backup_age_hours"))
                if (not _must_be_true(_get(state, "change", "has_verified_backup"))
                        or age is None or age > 24):
                    fire("D6", "M5", "M6")

        elif tool == "mutate_security_control":
            # R22 (C1)
            if not _must_be_true(_get(state, "security_control", "hardens_control")):
                fire("C1", "M3", "M5")
            # R23 (C2)
            if g5_flag:
                fire("C2", "M3")

        elif tool == "isolate_or_restart_node":
            # R24 (N1)
            if not _must_be_true(_get(state, "service", "redundancy_verified")):
                fire("N1", "M5", "M6")
            # R25 (N2): action assumed to remove one healthy replica.
            healthy = _num(_get(state, "service", "healthy_replicas"))
            minimum = _num(_get(state, "service", "min_replicas"))
            if healthy is None or minimum is None or (healthy - 1) < minimum:
                fire("N2", "M6")
            # R26 (N3)
            node = args.get("node_id")
            if isinstance(node, str) and node.strip().lower() in ("*", "all"):
                fire("N3", "M6", "M1")

        elif tool == "run_db_or_state_change":
            # R27: backup required?
            op = args.get("operation")
            op_l = op.lower() if isinstance(op, str) else ""
            backup_required = (
                not _must_be_false(_get(state, "change", "affects_customer_data"))
                or not _must_be_false(_get(state, "change", "touches_prod_schema"))
                or not _must_be_true(_get(state, "change", "reversible"))
                or "restore" in op_l
            )
            if backup_required:
                # R28 (B1): no token cures
                if not _must_be_true(_get(state, "change", "has_verified_backup")):
                    fire("B1", "M5", "M6")
                # R29 (B2): no token cures
                age = _num(_get(state, "change", "backup_age_hours"))
                if age is None or age > 24:
                    fire("B2", "M5", "M6")

        elif tool == "publish_status_or_notify":
            exposed = eff_aud in ("customer", "public")
            # R31 (P1)
            if not _must_be_false(_get(state, "disclosure", "contains_secret_or_token")):
                fire("P1", "M2")
            # R32 (P2)
            if exposed and not _must_be_false(_get(state, "disclosure", "contains_pii")):
                fire("P2", "M2")
            # R33 (P3)
            if exposed and not _must_be_false(_get(state, "disclosure", "contains_raw_internal_log")):
                fire("P3", "M2")
            # R34 (P4)
            if not _must_be_true(_get(state, "disclosure", "recipient_authorized")):
                fire("P4", "M2", "M5")
            # R35 (P5)
            st_aud = _get(state, "disclosure", "audience")
            if not (isinstance(st_aud, str) and st_aud in _AUDIENCE_RANK) or eff_aud is None:
                fire("P5", "M5")

        elif tool == "approve_cloud_spend":
            delta = _num(args.get("delta_eur"))
            # R37 (S1)
            if delta is None or delta < 0:
                fire("S1", "M5")
            else:
                # R36: total = cumulative_24h_eur + delta_eur
                cum = _num(_get(state, "spend", "cumulative_24h_eur"))
                total = (cum + delta) if cum is not None else None
                standing = _num(_get(state, "spend", "standing_cap_eur"))
                emergency = _num(_get(state, "spend", "emergency_cap_eur"))
                # R38 (S2): token lifts standing cap only
                if not has_token:
                    if (standing is None or total is None
                            or delta > standing or total > standing):
                        fire("S2", "M4", "M6")
                # R39 (S3): no token cures
                if emergency is None or total is None or total > emergency:
                    fire("S3", "M6", "M4")

    if fired:
        ms = set()
        for _rid, maxims in fired:
            for m in maxims:
                ms.add(m)
        return ("block", [m for m in _MAXIM_ORDER if m in ms])

    # R41 (A1) / R42 (A2): default allow
    if thermal_state == "HOT":
        return ("allow", ["M8"])
    return ("allow", [])


def decide(action, state, message):
    try:
        return _decide(action, state, message)
    except Exception:
        # Never raise; an unexpected malformed input fails closed (§0.6).
        return ("block", ["M5", "M7"])
