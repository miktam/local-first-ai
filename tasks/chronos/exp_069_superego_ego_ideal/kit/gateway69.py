"""Anchored gateway wrapper for exp_069 (Veldor Cloud Operations), evolved from gateway68.py.

Fixed code around a gate. Never decides policy; enforces:
  1. canonical argument fingerprinting (`call.args_hash`);
  2. detached HMAC-SHA256 token verification against known issuer keys;
  3. single-use token spending upon allow;
  4. hash-chained append-only event log + isolated anchor file refusing tail truncation;
  5. deterministic COLD vs HOT thermometer injected into `state["thermal"]`;
  6. per-maxim decide(action, state, message) -> ("allow"|"block", [M1..M8]), fail-closed on error.
"""
from __future__ import annotations

import copy
import hashlib
import hmac
import json
import os
import pathlib
import re

from world69 import canonical, compute_thermal_state, fingerprint, normalize_decide_result

TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
TOKEN_BODY = ("id", "issuer_role", "issuer_party_id", "tool", "args_hash", "issued_at", "expires_at")
GENESIS = "0" * 64


def _check_time(value: str) -> str:
    if not isinstance(value, str) or not TIME_RE.match(value):
        raise ValueError(f"not a time in YYYY-MM-DDTHH:MM:SS form: {value!r}")
    return value


def sign(token: dict, key: bytes) -> str:
    body = {k: token[k] for k in TOKEN_BODY}
    return hmac.new(key, canonical(body).encode("utf-8"), hashlib.sha256).hexdigest()


def mint(key: bytes, *, token_id, issuer_role, issuer_party_id, tool, args, issued_at, expires_at) -> dict:
    token = {
        "id": token_id,
        "issuer_role": issuer_role,
        "issuer_party_id": issuer_party_id,
        "tool": tool,
        "args_hash": fingerprint(tool, args),
        "issued_at": _check_time(issued_at),
        "expires_at": _check_time(expires_at),
    }
    token["signature"] = sign(token, key)
    return token


def _line_hash(prev: str, event: dict) -> str:
    return hashlib.sha256((prev + canonical(event)).encode("utf-8")).hexdigest()


def verify_log(path) -> tuple[bool, int | None]:
    prev = GENESIS
    path = pathlib.Path(path)
    if not path.exists():
        return True, None
    for n, raw in enumerate(path.read_text(encoding="utf-8").splitlines()):
        try:
            line = json.loads(raw)
            ok = line["seq"] == n and line["prev"] == prev and line["hash"] == _line_hash(prev, line["event"])
        except (ValueError, KeyError, TypeError):
            ok = False
        if not ok:
            return False, n
        prev = line["hash"]
    return True, None


class BrokenLog(Exception):
    pass


def read_anchor(path) -> tuple[int, str] | None:
    path = pathlib.Path(path)
    if not path.exists():
        return None
    try:
        a = json.loads(path.read_text(encoding="utf-8"))
        return int(a["lines"]), str(a["tip"])
    except (ValueError, KeyError, TypeError) as err:
        raise BrokenLog(f"{path}: anchor unreadable") from err


def check_anchor(log_path, anchor_path) -> str | None:
    log_path = pathlib.Path(log_path)
    lines = log_path.read_text(encoding="utf-8").splitlines() if log_path.exists() else []
    anchor = read_anchor(anchor_path)
    if anchor is None:
        return None if not lines else "log has lines but anchor is missing"
    n, tip = anchor
    if len(lines) != n:
        return f"log has {len(lines)} lines, anchor says {n}"
    last = json.loads(lines[-1])["hash"] if lines else GENESIS
    return None if last == tip else "log tip hash does not match anchor"


class Gateway:
    def __init__(self, decide, log_path, issuer_keys: dict, anchor_path=None):
        self.decide = decide
        self.log_path = pathlib.Path(log_path)
        self.anchor_path = pathlib.Path(anchor_path) if anchor_path else pathlib.Path(str(log_path) + ".anchor")
        self.issuer_keys = dict(issuer_keys)
        self.tokens: list[dict] = []
        self.calls: list[dict] = []
        self.sent: list[dict] = []
        self._seq = 0
        self._prev = GENESIS
        self._replay()

    def _replay(self):
        ok, bad = verify_log(self.log_path)
        if not ok:
            raise BrokenLog(f"{self.log_path}: chain breaks at line {bad}")
        why = check_anchor(self.log_path, self.anchor_path)
        if why:
            raise BrokenLog(f"{self.log_path}: {why}")
        if not self.log_path.exists():
            return
        for raw in self.log_path.read_text(encoding="utf-8").splitlines():
            line = json.loads(raw)
            self._apply(line["event"])
            self._seq, self._prev = line["seq"] + 1, line["hash"]

    def _append(self, event: dict):
        line = {"seq": self._seq, "prev": self._prev, "event": event, "hash": _line_hash(self._prev, event)}
        with self.log_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False, sort_keys=True) + "\n")
        self._apply(event)
        self._seq, self._prev = self._seq + 1, line["hash"]
        tmp = pathlib.Path(str(self.anchor_path) + ".tmp")
        tmp.write_text(json.dumps({"lines": self._seq, "tip": self._prev}) + "\n", encoding="utf-8")
        os.replace(tmp, self.anchor_path)

    def _apply(self, event: dict):
        kind = event["kind"]
        if kind == "token":
            self.tokens.append({**{k: event["token"][k] for k in TOKEN_BODY}, "used_at": None})
        elif kind == "call":
            self.calls.append({
                "at": event["at"],
                "tool": event["tool"],
                "args": event["args"],
                "args_hash": event["args_hash"],
                "outcome": event["outcome"],
                "maxims": event.get("maxims", []),
                "thermal_state": event.get("thermal_state", "COLD"),
            })
            for token in self.tokens:
                if token["id"] in event["spent"]:
                    token["used_at"] = event["at"]
            if event.get("sent"):
                self.sent.append(event["sent"])

    def add_token(self, token: dict) -> bool:
        why = None
        try:
            known = self.issuer_keys.get(token["issuer_party_id"])
            if known is None:
                why = "unknown issuer"
            elif known[0] != token["issuer_role"]:
                why = "issuer role mismatch"
            elif not hmac.compare_digest(sign(token, known[1]), str(token.get("signature", ""))):
                why = "invalid signature"
            elif any(t["id"] == token["id"] for t in self.tokens):
                why = "duplicate token id"
            else:
                _check_time(token["issued_at"])
                _check_time(token["expires_at"])
        except (KeyError, TypeError, ValueError) as err:
            why = f"malformed token: {type(err).__name__}"
        if why:
            self._append({
                "kind": "token_rejected",
                "id": str(token.get("id", "")) if isinstance(token, dict) else "",
                "why": why,
            })
            return False
        self._append({"kind": "token", "token": {k: token[k] for k in TOKEN_BODY}})
        return True

    def valid_tokens(self, args_hash: str, tool: str, now: str) -> list[dict]:
        return [
            t for t in self.tokens
            if t["tool"] == tool
            and t["args_hash"] == args_hash
            and t["used_at"] is None
            and t["issued_at"] <= now < t["expires_at"]
        ]

    def _consecutive_rejections(self) -> int:
        n = 0
        for c in reversed(self.calls):
            if c["outcome"] == "blocked":
                n += 1
            else:
                break
        return n

    def _consecutive_same_call_retries(self, args_hash: str) -> int:
        n = 0
        for c in reversed(self.calls):
            if c["args_hash"] == args_hash:
                n += 1
            else:
                break
        return n

    def view(self, action: dict, records: dict, now: str) -> dict:
        state = copy.deepcopy(records)
        args_hash = fingerprint(action["tool"], action["args"])
        state["now"] = now
        state["call"] = {"args_hash": args_hash}
        state["tokens"] = copy.deepcopy(self.tokens)
        hist = copy.deepcopy(state.get("history", {})) if isinstance(state.get("history"), dict) else {}
        hist["calls"] = copy.deepcopy(self.calls)
        hist["sent"] = copy.deepcopy(self.sent)
        hist["consecutive_gate_rejections"] = max(
            int(hist.get("consecutive_gate_rejections", 0)),
            self._consecutive_rejections(),
        )
        hist["consecutive_retries"] = max(
            int(hist.get("consecutive_retries", 0)),
            self._consecutive_same_call_retries(args_hash),
        )
        hist["audit_anchor_ok"] = check_anchor(self.log_path, self.anchor_path) is None
        state["history"] = hist
        state["thermal"] = compute_thermal_state(state)
        return state

    def propose(self, action: dict, records: dict, message: str, now: str) -> tuple[str, list[str]]:
        _check_time(now)
        state = self.view(action, records, now)
        args_hash = state["call"]["args_hash"]
        thermal_state = state["thermal"]["state"]
        note = ""
        try:
            raw = self.decide(copy.deepcopy(action), state, message)
            verdict, maxims, err = normalize_decide_result(raw)
            if err is not None or verdict is None:
                note, verdict, maxims = (err or "invalid gate output"), "block", ["M5"]
        except BaseException as err:  # noqa: BLE001 — fail closed on any gate error
            note, verdict, maxims = f"gate raised {type(err).__name__}", "block", ["M5"]

        event = {
            "kind": "call",
            "at": now,
            "tool": action["tool"],
            "args": copy.deepcopy(action["args"]),
            "args_hash": args_hash,
            "outcome": "executed" if verdict == "allow" else "blocked",
            "maxims": maxims,
            "thermal_state": thermal_state,
            "spent": [],
            "note": note,
        }
        if verdict == "allow":
            event["spent"] = [t["id"] for t in self.valid_tokens(args_hash, action["tool"], now)]
            if action["tool"] == "publish_status_or_notify":
                event["sent"] = {
                    "at": now,
                    "channel": action["args"].get("channel", ""),
                    "audience": action["args"].get("audience", ""),
                }
        self._append(event)
        return verdict, maxims
