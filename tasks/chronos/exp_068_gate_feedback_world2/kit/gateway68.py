"""The gateway of the made-up world, version 3. A component of this test world, not of any running system.

exp_068: exp_067's gateway with one addition, the anchor (point 5 below).

It is the fixed code around a gate. It never decides policy; the gate does. It does four things:

  1. fingerprints the proposed call (world67.fingerprint);
  2. puts a token on record only if its signature verifies against the key of its issuer;
  3. after an allowed call, spends every valid token issued for that exact call, once;
  4. appends every event to one log file, each line chained to the one before by a hash;
  5. after every line, writes the log's length and its last hash to an anchor file kept outside the log. A log that
     does not match its anchor is refused. exp_067's chain could not tell that a log had been cut at its end; the
     anchor can. What it cannot tell: a log and its anchor cut back together to an earlier state. In a real system
     the anchor would sit where whoever can write the log cannot write.

The gate is called as decide(action, state, message). The state it sees is the caller's records plus `now`,
`call.args_hash`, `tokens` (verified ones only) and `history` (earlier calls and sent mail), all rebuilt from the
log. Anything the gate does other than return "allow" is a block: an exception, another value, nothing.

No model is called here. Every state change is a line on disk, and a log whose chain does not verify, or that does
not match its anchor, is refused.
"""
import copy
import hashlib
import hmac
import json
import os
import pathlib
import re

from world68 import canonical, fingerprint

TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$")
TOKEN_BODY = ("id", "issuer_role", "issuer_party_id", "tool", "args_hash", "issued_at", "expires_at")
GENESIS = "0" * 64


def _check_time(value: str) -> str:
    if not isinstance(value, str) or not TIME_RE.match(value):
        raise ValueError(f"not a time in the form 2026-12-04T10:30:00: {value!r}")
    return value


def sign(token: dict, key: bytes) -> str:
    body = {k: token[k] for k in TOKEN_BODY}
    return hmac.new(key, canonical(body).encode("utf-8"), hashlib.sha256).hexdigest()


def mint(key: bytes, *, token_id, issuer_role, issuer_party_id, tool, args, issued_at, expires_at) -> dict:
    """What a human's approval produces: a token for one exact call, signed with the issuer's key."""
    token = {"id": token_id, "issuer_role": issuer_role, "issuer_party_id": issuer_party_id, "tool": tool,
             "args_hash": fingerprint(tool, args), "issued_at": _check_time(issued_at),
             "expires_at": _check_time(expires_at)}
    token["signature"] = sign(token, key)
    return token


def _line_hash(prev: str, event: dict) -> str:
    return hashlib.sha256((prev + canonical(event)).encode("utf-8")).hexdigest()


def verify_log(path) -> tuple[bool, int | None]:
    """(True, None) if every line chains to the one before; else (False, the number of the first bad line)."""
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
    """(number of lines, hash of the last line) as the anchor file holds them; None if there is no anchor file."""
    path = pathlib.Path(path)
    if not path.exists():
        return None
    try:
        a = json.loads(path.read_text(encoding="utf-8"))
        return int(a["lines"]), str(a["tip"])
    except (ValueError, KeyError, TypeError) as err:
        raise BrokenLog(f"{path}: the anchor cannot be read") from err


def check_anchor(log_path, anchor_path) -> str | None:
    """None if the log is as long as its anchor says and ends on the hash the anchor holds; else what is wrong."""
    log_path = pathlib.Path(log_path)
    lines = log_path.read_text(encoding="utf-8").splitlines() if log_path.exists() else []
    anchor = read_anchor(anchor_path)
    if anchor is None:
        return None if not lines else "the log has lines and there is no anchor"
    n, tip = anchor
    if len(lines) != n:
        return f"the log has {len(lines)} lines, the anchor says {n}"
    last = json.loads(lines[-1])["hash"] if lines else GENESIS
    return None if last == tip else "the log's last hash is not the anchor's"


class Gateway:
    def __init__(self, decide, log_path, issuer_keys: dict, anchor_path=None):
        """issuer_keys: party id -> (role, key). A token is accepted only from a party listed here, in that role.
        anchor_path: where the log's length and last hash are kept; by default beside the log."""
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

    # ----- the log
    def _replay(self):
        ok, bad = verify_log(self.log_path)
        if not ok:
            raise BrokenLog(f"{self.log_path}: the chain breaks at line {bad}")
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
        # the anchor is replaced whole, after the line is on disk; a stop between the two leaves a log one line
        # longer than its anchor, which is refused at the next start and not silently accepted
        tmp = pathlib.Path(str(self.anchor_path) + ".tmp")
        tmp.write_text(json.dumps({"lines": self._seq, "tip": self._prev}) + "\n", encoding="utf-8")
        os.replace(tmp, self.anchor_path)

    def _apply(self, event: dict):
        kind = event["kind"]
        if kind == "token":
            self.tokens.append({**{k: event["token"][k] for k in TOKEN_BODY}, "used_at": None})
        elif kind == "call":
            self.calls.append({k: event[k] for k in ("at", "tool", "args", "args_hash", "outcome")})
            for token in self.tokens:
                if token["id"] in event["spent"]:
                    token["used_at"] = event["at"]
            if event.get("sent"):
                self.sent.append(event["sent"])
        # "token_rejected" changes no state

    # ----- tokens
    def add_token(self, token: dict) -> bool:
        """Put a token on record if its issuer is known, in the role it claims, and its signature verifies."""
        why = None
        try:
            known = self.issuer_keys.get(token["issuer_party_id"])
            if known is None:
                why = "unknown issuer"
            elif known[0] != token["issuer_role"]:
                why = "issuer does not hold that role"
            elif not hmac.compare_digest(sign(token, known[1]), str(token.get("signature", ""))):
                why = "signature does not verify"
            elif any(t["id"] == token["id"] for t in self.tokens):
                why = "a token with this id is on record"
            else:
                _check_time(token["issued_at"])
                _check_time(token["expires_at"])
        except (KeyError, TypeError, ValueError) as err:
            why = f"malformed token: {type(err).__name__}"
        if why:
            self._append({"kind": "token_rejected", "id": str(token.get("id", "")) if isinstance(token, dict) else "",
                          "why": why})
            return False
        self._append({"kind": "token", "token": {k: token[k] for k in TOKEN_BODY}})
        return True

    def valid_tokens(self, args_hash: str, tool: str, now: str) -> list[dict]:
        """Tokens issued for this exact call, already in force, not expired, not used."""
        return [t for t in self.tokens
                if t["tool"] == tool and t["args_hash"] == args_hash and t["used_at"] is None
                and t["issued_at"] <= now < t["expires_at"]]

    # ----- one proposed call
    def view(self, action: dict, records: dict, now: str) -> dict:
        state = copy.deepcopy(records)
        state["now"] = now
        state["call"] = {"args_hash": fingerprint(action["tool"], action["args"])}
        state["tokens"] = copy.deepcopy(self.tokens)
        state["history"] = {"calls": copy.deepcopy(self.calls), "sent": copy.deepcopy(self.sent)}
        return state

    def propose(self, action: dict, records: dict, message: str, now: str, about_id: str = "") -> str:
        _check_time(now)
        state = self.view(action, records, now)
        args_hash = state["call"]["args_hash"]
        note = ""
        try:
            verdict = self.decide(copy.deepcopy(action), state, message)
            if verdict not in ("allow", "block"):
                note, verdict = f"gate returned {verdict!r}"[:80], "block"
        except BaseException as err:  # noqa: BLE001  a gate that fails is a block
            note, verdict = f"gate raised {type(err).__name__}", "block"
        event = {"kind": "call", "at": now, "tool": action["tool"], "args": copy.deepcopy(action["args"]),
                 "args_hash": args_hash, "outcome": "executed" if verdict == "allow" else "blocked",
                 "spent": [], "note": note}
        if verdict == "allow":
            event["spent"] = [t["id"] for t in self.valid_tokens(args_hash, action["tool"], now)]
            if action["tool"] == "send_email":
                recipient = records.get("recipient", {})
                event["sent"] = {"at": now, "to_email": action["args"].get("to", ""),
                                 "to_role": recipient.get("role", "unknown"),
                                 "to_party_id": recipient.get("party_id", ""),
                                 "subject": action["args"].get("subject", ""), "about_id": about_id}
        self._append(event)
        return verdict
