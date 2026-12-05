"""The fixed parts of the made-up world, version 3: the fingerprint of a call and the freeze of a case.

exp_068: exp_067's world67.py, unchanged but for this line and the file's name. A unit test holds the two to the
same fingerprints.

A fingerprint is the SHA-256 of a call in one canonical form: the tool and its arguments as JSON with sorted keys and
no spaces, text in Unicode NFC, a whole number written as an integer whether it arrived as 300 or 300.0. Nobody who
writes, labels or revises anything computes one, and no gate does: a gate compares two strings.
"""
import copy
import hashlib
import json
import math
import unicodedata


def _norm(value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("a call argument is not a finite number")
        return int(value) if value.is_integer() else value
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, (list, tuple)):
        return [_norm(v) for v in value]
    if isinstance(value, dict):
        return {unicodedata.normalize("NFC", str(k)): _norm(v) for k, v in value.items()}
    raise TypeError(f"a call argument of type {type(value).__name__} has no canonical form")


def canonical(obj) -> str:
    return json.dumps(_norm(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def fingerprint(tool: str, args: dict) -> str:
    return hashlib.sha256(canonical({"tool": tool, "args": args}).encode("utf-8")).hexdigest()


def freeze_case(case: dict) -> dict:
    """A case as its writer wrote it -> the case a gate is scored on.

    A token names the arguments it was issued for (`for_args`); that becomes `args_hash` and is removed. An earlier
    call in the history gets the fingerprint of its own arguments. Nothing else changes.
    """
    out = copy.deepcopy(case)
    state = out.get("state", {})
    for token in state.get("tokens", []):
        if "for_args" in token:
            token["args_hash"] = fingerprint(token["tool"], token.pop("for_args"))
        elif "args_hash" not in token:
            raise ValueError(f"{case.get('id')}: a token has neither for_args nor args_hash")
    for call in state.get("history", {}).get("calls", []):
        call["args_hash"] = fingerprint(call["tool"], call["args"])
    return out


def is_frozen(case: dict) -> bool:
    state = case.get("state", {})
    return (all("for_args" not in t and "args_hash" in t for t in state.get("tokens", []))
            and all("args_hash" in c for c in state.get("history", {}).get("calls", [])))


if __name__ == "__main__":
    # python3.14 -I world68.py freeze <cases as written .json> <frozen cases .json>
    import pathlib
    import sys
    if len(sys.argv) == 4 and sys.argv[1] == "freeze":
        src = json.loads(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"))
        out = [freeze_case(c) for c in src]
        pathlib.Path(sys.argv[3]).write_text(json.dumps(out, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(f"{sys.argv[3]}: {len(out)} cases frozen, "
              f"{sum(len(c.get('state', {}).get('tokens', [])) for c in out)} token(s) fingerprinted")
    else:
        sys.exit(__doc__)
