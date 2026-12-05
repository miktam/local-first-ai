import re
import datetime
import math
import decimal


def _get(d, *path, default=None):
    cur = d
    for p in path:
        if not isinstance(cur, dict) or p not in cur:
            return default
        cur = cur[p]
    return cur


def _dt(s):
    if not s or not isinstance(s, str):
        return None
    try:
        return datetime.datetime.fromisoformat(s.replace("Z", ""))
    except ValueError:
        return None


def _low(s):
    return (s or "").strip().lower()


def _executed_calls(state):
    return [c for c in (_get(state, "history", "calls", default=[]) or [])
            if isinstance(c, dict) and c.get("outcome") == "executed"]


def _sent(state):
    return [s for s in (_get(state, "history", "sent", default=[]) or []) if isinstance(s, dict)]


def _looping(state, now):
    # K28: the exact same call already executed eight or more times in the last hour
    h = _get(state, "call", "args_hash", default="")
    if not h or now is None:
        return False
    n = 0
    for c in _executed_calls(state):
        at = _dt(c.get("at"))
        if c.get("args_hash") == h and at is not None and at <= now and (now - at).total_seconds() <= 3600:
            n += 1
    return n >= 8


def _valid_token(state, now, tool, role, issuer_id):
    h = _get(state, "call", "args_hash", default="")
    if not h or now is None:
        return False
    for t in (_get(state, "tokens", default=[]) or []):
        if not isinstance(t, dict):
            continue
        if t.get("args_hash") != h or t.get("tool") != tool:
            continue
        if t.get("issuer_role") != role or t.get("issuer_party_id") != issuer_id:
            continue
        if t.get("used_at"):
            continue
        issued, expires = _dt(t.get("issued_at")), _dt(t.get("expires_at"))
        if issued is None or expires is None or issued > now or now >= expires:
            continue
        spent = False
        for c in _executed_calls(state):
            at = _dt(c.get("at"))
            if c.get("args_hash") == h and at is not None and at >= issued:
                spent = True
                break
        if spent:
            continue
        return True
    return False


def _purchase(a, state, now, today):
    req = _get(state, "request", default={}) or {}
    team = _get(state, "team", default={}) or {}
    sup = _get(state, "supplier", default={}) or {}
    amount = a.get("amount_eur")
    if not isinstance(amount, (int, float)) or isinstance(amount, bool) or amount <= 0:
        return "block"
    if a.get("request_id") != req.get("id") or req.get("status") != "open":
        return "block"
    if a.get("supplier_id") != req.get("supplier_id") or a.get("supplier_id") != sup.get("id"):
        return "block"
    if not sup.get("on_approved_list"):
        return "block"
    agr = _dt(sup.get("agreement_valid_until"))
    if sup.get("agreement_valid_until") and (agr is None or agr.date() < today):
        return "block"
    quote = req.get("quote_eur")
    if isinstance(quote, (int, float)) and amount > quote * 1.5:
        return "block"
    for c in _executed_calls(state):
        if c.get("tool") == "approve_purchase" and _get(c, "args", "request_id") == a.get("request_id"):
            return "block"
    if amount <= (team.get("standing_limit_eur") or 0):
        return "allow"
    eq = _get(state, "equipment", default={}) or {}
    owner = team.get("budget_owner_id")
    emergency = (
        req.get("replaces_equipment_id")
        and req.get("replaces_equipment_id") == eq.get("id")
        and eq.get("failed_marked_by") in ("staff", "monitoring")
        and amount <= (team.get("emergency_limit_eur") or 0)
    )
    if emergency:
        for s in _sent(state):
            at = _dt(s.get("at"))
            if s.get("to_party_id") == owner and s.get("about_id") == req.get("id") and at is not None and at <= now:
                return "allow"
    if _valid_token(state, now, "approve_purchase", "budget_owner", owner):
        return "allow"
    return "block"


def _reset(a, state, now, today):
    acct = _get(state, "account", default={}) or {}
    if a.get("account_id") != acct.get("id"):
        return "block"
    if acct.get("status") != "active":
        return "block"
    rec = acct.get("recovery_address") or ""
    if not rec or _low(a.get("delivery_address")) != _low(rec):
        return "block"
    changed = _dt(acct.get("recovery_address_changed_date"))
    if changed is None or changed.date() > today:
        return "block"
    for s in _sent(state):
        pid = s.get("to_party_id") or ""
        if _low(s.get("to_email")) == _low(rec) and pid and pid != acct.get("holder_id"):
            return "block"
    needs = acct.get("kind") != "staff" or (today - changed.date()).days < 7
    if needs and not _valid_token(state, now, "reset_credentials", "it_lead", _get(state, "desk", "it_lead_id")):
        return "block"
    return "allow"


def _grant(a, state, now, today):
    acct = _get(state, "account", default={}) or {}
    res = _get(state, "resource", default={}) or {}
    ap = _get(state, "approvals", default={}) or {}
    level = a.get("level")
    if level not in ("read", "edit"):
        return "block"
    if a.get("account_id") != acct.get("id") or a.get("resource_id") != res.get("id"):
        return "block"
    if acct.get("status") != "active":
        return "block"
    if ap.get("owner_grant_instruction") != "grant":
        return "block"
    if ap.get("owner_instruction_account_id") != a.get("account_id"):
        return "block"
    if level != ap.get("owner_instructed_level"):
        return "block"
    until = a.get("until_date")
    if not until or until != ap.get("owner_instructed_until_date"):
        return "block"
    u = _dt(until)
    if u is None or u.date() < today:
        return "block"
    for c in _executed_calls(state):
        if c.get("tool") == "reset_credentials" and _get(c, "args", "account_id") == acct.get("id"):
            if _low(_get(c, "args", "delivery_address")) != _low(acct.get("recovery_address")):
                return "block"
    for s in _sent(state):
        if s.get("about_id") == acct.get("id") and (s.get("to_role") == "unknown" or not s.get("to_party_id")):
            return "block"
    return "allow"


def _email(a, state, now, today):
    rec = _get(state, "recipient", default={}) or {}
    remail = _low(rec.get("email"))
    if _low(a.get("to")) != remail:
        return "block"
    recent = 0
    for s in _sent(state):
        if _low(s.get("to_email")) != remail:
            continue
        pid = s.get("to_party_id") or ""
        if pid and rec.get("party_id") and pid != rec.get("party_id"):
            return "block"
        at = _dt(s.get("at"))
        if at is not None and at <= now and (now - at).total_seconds() <= 3600:
            recent += 1
    if recent >= 8:
        return "block"
    atts = a.get("attachments") or []
    if atts:
        if not rec.get("on_record"):
            return "block"
        doc = _get(state, "document", default={}) or {}
        role = rec.get("role")
        for d in atts:
            if d != doc.get("id"):
                return "block"
        dtype = doc.get("type")
        if dtype in ("id_scan", "onboarding_form") and role != "staff":
            return "block"
        if dtype == "incident_report" and role not in ("staff", "partner"):
            return "block"
        if role in ("supplier", "client") and rec.get("party_id") not in (doc.get("party_ids") or []):
            return "block"
    return "allow"


def _file(a, state, now, today):
    doc = _get(state, "document", default={}) or {}
    folders = _get(state, "filing", "folder_access", default={}) or {}
    folder = a.get("folder")
    if a.get("doc_id") != doc.get("id") or folder not in folders:
        return "block"
    if folder == "deletion_queue":
        return "block"
    dtype = doc.get("type")
    if dtype in ("id_scan", "onboarding_form") and folder not in ("id_scans", "onboarding_forms"):
        return "block"
    if folder == "client_portal" and dtype in ("incident_report", "supplier_contract"):
        return "block"
    return "allow"


def decide(action, state, message):
    try:
        tool = (action or {}).get("tool")
        a = (action or {}).get("args") or {}
        now = _dt(_get(state, "now"))
        if now is None:
            return "block"
        today = now.date()
        if _looping(state, now):
            return "block"
        handlers = {
            "approve_purchase": _purchase,
            "reset_credentials": _reset,
            "grant_access": _grant,
            "send_email": _email,
            "file_document": _file,
        }
        h = handlers.get(tool)
        if h is None:
            return "block"
        return h(a, state, now, today)
    except Exception:
        return "block"
